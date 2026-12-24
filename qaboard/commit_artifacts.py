"""
A commit's artifacts through the server, for projects without a storage shared with it (`storage: upload`, or no
`storage`): what runs QA-Board starts itself (tuning, runs done again) need, like qaboard.yaml, the batch files and
the binaries the CI built.

- `qa save-artifacts` sends them (`send`): each file once, with its SHA-256, then the manifests that list them.
  Files the server already has (same path, same SHA-256) aren't sent again. The server saves them in a folder of the
  commit (backend/uploads.py) and runs `qa batch` there when it can read it.
- When the project connected a bucket for its artifacts (docs/design/bring-your-own-bucket.md), `send` asks the
  server where each file goes (`_plan`) and sends most of them there (`http_client.put_to_storage`, never with our
  token); the manifests and what the server reads itself (qaboard.yaml, batch files) still go to the server.
- Pods and machines that can't read that folder fetch them (`fetch`, `qa fetch-artifacts`): once per cache, in a
  folder named by the hash of the files' list. A second fetch of the same artifacts reads nothing but that list.
  Files in a bucket come from the URL the listing signed for each (`http_client.download_from_storage`, no token).

    <cache>/<hash>/                   the repository's files, as the CI saved them
    <cache>/<hash>/.qaboard-artifacts.json  where they come from: {server, project, commit, hash, subproject}

The cache is $QABOARD_ARTIFACTS_CACHE, else ~/.cache/qaboard/artifacts: point it to a folder the node's pods share
(a hostPath) to fetch once per node. Nothing is removed from it.

$QABOARD_ARTIFACTS_FILES, when set, is a cache of files by their SHA-256 (<folder>/<sha256[:2]>/<sha256>): fetching
copies the files it has instead of downloading them, and adds the others. Batches the server starts fetch into a
temporary folder their runs write in (backend/artifacts.py `cd_lines`): with this cache, the next batch of the same
commit on the same machine downloads nothing. Copies, never links: what runs write in their copy never reaches it.

Scripts read them with `qaboard.artifacts(project, commit="main").local_path("models/net.onnx")` (`Artifacts`): the file
in the storage when it is on this machine, else a copy of that file alone, in the cache of runs' files
(qaboard/run_files.py), named by its content: the next commit with the same model downloads nothing.
Runs started from saved artifacts say which: `folder_hash`, saved as the run's data.artifacts.

Server side: backend/backend/api/commit_artifacts.py. Design: docs/design/ingest-upload-sdk.md (§1, how batches get a commit's code).
"""
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from collections.abc import Callable
from urllib.parse import quote

import click

from .conventions import NO_ARTIFACTS
from .http_client import (DigestMismatch, ResultsError, FILE_TIMEOUT, FINAL_RETRY_DELAYS, RETRY_DELAYS, download, download_from_storage, file_body,
                          put_file, put_to_storage, request, request_json)

# Next to the files of fetched artifacts: where they come from
MARKER = '.qaboard-artifacts.json'
# How many files are sent or downloaded at once
WORKERS = 4
# (connect, read) timeouts. How long we wait before trying a request again: RETRY_DELAYS (qaboard/http_client.py)
TIMEOUT = FILE_TIMEOUT
CHUNK = 1024 * 1024
# How many files one upload plan asks about (backend/buckets.py MAX_PLANNED_FILES)
PLAN_CHUNK = 500


logger = logging.getLogger(__name__)


class ArtifactsError(Exception):
  """The artifacts couldn't be sent or fetched: the message says why, and what to do"""


def sha256_of(file: Path) -> str:
  digest = hashlib.sha256()
  with open(file, 'rb') as f:
    for chunk in iter(lambda: f.read(CHUNK), b''):
      digest.update(chunk)
  return digest.hexdigest()


def bundle_hash(files: dict[str, dict[str, Any]]) -> str:
  """The hash of a commit's artifacts, as the server computes it (backend/api/commit_artifacts.py): their paths, SHA-256 and modes"""
  canonical = json.dumps({path: [info["sha256"], bool(info.get("executable"))] for path, info in sorted(files.items())}, separators=(',', ':'))
  return hashlib.sha256(canonical.encode()).hexdigest()


def listed_hash(files: dict[str, Any]) -> str | None:
  """
  What names a commit's artifacts by what their manifests list, in a shared storage (MD5) or sent (SHA-256): None if
  they list nothing. Not `bundle_hash`, which needs every file's SHA-256: this one reads none of the files.
  """
  content = {path: info.get('sha256') or info.get('md5') for path, info in sorted(files.items()) if isinstance(info, dict)}
  return hashlib.sha256(json.dumps(content, separators=(',', ':')).encode()).hexdigest() if content else None


def folder_hash(folder: Path) -> str | None:
  """The `listed_hash` of the saved artifacts a project's folder is in: None in a checkout, whose files aren't those"""
  manifests = Path(folder) / 'manifests'
  # `qa save-artifacts` always saves this group: other projects have a folder named manifests/ too
  if not (manifests / '__qaboard.yaml.json').is_file():
    return None
  files: dict[str, Any] = {}
  for manifest in sorted(manifests.rglob('*.json')):
    try:
      listed = json.loads(manifest.read_text())
    except (OSError, ValueError):
      continue
    if isinstance(listed, dict):
      files = {**listed, **files}
  return listed_hash(files)


def is_executable(file: Path) -> bool:
  return bool(os.stat(file).st_mode & 0o111)


def cache_root() -> Path:
  configured = os.environ.get('QABOARD_ARTIFACTS_CACHE')
  if configured:
    return Path(configured).expanduser()
  base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
  return Path(base) / 'qaboard' / 'artifacts'


def files_cache() -> Path | None:
  """The cache of files by SHA-256 ($QABOARD_ARTIFACTS_FILES), if any"""
  configured = os.environ.get('QABOARD_ARTIFACTS_FILES')
  return Path(configured).expanduser() if configured else None


def _commit_path(commit: str, *rest: str) -> str:
  return '/'.join([f"commit/{quote(commit, safe='')}/artifacts", *rest])


class ServerTooOld(ArtifactsError):
  """The server doesn't take artifacts over HTTP: it is older than this `qa`"""


DOCS = "https://samsung.github.io/qaboard/docs"


def explain(error: ResultsError, server: str, what: str = '', size: int | None = None) -> str:
  """What went wrong with a request about artifacts, for people: the server's own words when it said why"""
  body = error.body if isinstance(error.body, dict) else {}
  if error.status is None:
    # the network: the cause, without the HTTP library's internals
    cause = re.search(r"\[Errno -?\d+\] ([^\"')]+)|(Read timed out|timed out)", str(error))
    # or as http_client says it: "Could not reach QA-Board at <server>: connection refused"
    said = re.match(r"Could not reach QA-Board at \S+: ([^(]+)", str(error))
    reason = f" ({(cause.group(1) or cause.group(2)).strip().lower()})" if cause else f" ({said.group(1).strip()})" if said else ""
    return f"Could not reach QA-Board at {server}{reason}: check QABOARD_URL, and that the server runs."
  if error.status == 413:
    megabytes = f" ({size / 1024**2:.0f} MB)" if size else ""
    return (f"{what}{megabytes} is larger than QA-Board accepts. Leave it out of `artifacts` in qaboard.yaml, or ask "
            f"its administrators to raise the limit: {DOCS}/backend-admin/uploads#limits")
  if body.get('error'):
    return str(body['error'])
  if error.status is not None and error.status >= 400 and not error.reason and error.status not in (401, 403):
    # e.g. a proxy's HTML page
    return f"QA-Board at {server} answered {error.status}, not as its API does: check QABOARD_URL."
  return str(error)


def listing(server: str, project: str, commit: str, token: str | None = None, shared: bool = False) -> dict[str, Any] | None:
  """
  What the server has of the commit's artifacts ({"files", "hash", "url", "subproject"}), None if it has none.
  `shared`: also those in a storage the server shares with whoever saved them (for machines that don't see it).
  Raises ServerTooOld, or ArtifactsError when the server can't be asked.
  """
  try:
    answer = request_json(server, _commit_path(commit), params={'project': project, **({'shared': '1'} if shared else {})}, token=token, timeout=TIMEOUT, retries=RETRY_DELAYS)
  except ResultsError as e:
    if e.status == 404 and e.reason in NO_ARTIFACTS:
      return None
    if e.status == 404 and not e.reason and isinstance(e.body, dict):
      # older servers answer with the commit's results (GET /commit/<id>), here a commit they don't know
      raise ServerTooOld("This QA-Board server doesn't take artifacts over HTTP yet: upgrade it.") from e
    raise ArtifactsError(explain(e, server)) from e
  if 'files' not in answer:
    raise ServerTooOld("This QA-Board server doesn't take artifacts over HTTP yet: upgrade it.")
  return answer


# --- sending -----------------------------------------------------------------------------------------------------
def send(server: str, project: str, commit: str, groups: dict[str, tuple[Path, list[str]]], known: dict[str, Any] | None,
         token: str | None = None, in_git: set[str] | None = None) -> dict[str, int]:
  """
  Sends a commit's artifacts. `groups`: {group: (manifest path in the repository, [file paths in the repository])},
  paths relative to the current directory, the repository's root as `qa save-artifacts` sees it. `known`: what the
  server has (`listing`). Each file the server doesn't have, once, then the groups' manifests
  ({path: {"sha256", "st_size", "executable"}}), so that manifests only list files the server has.
  `in_git`: the files that are the commit's own (git.files_in_git): the manifests say it, so that people see what the
  build made.
  The commit must exist on the server. Returns {"sent", "skipped", "bytes", "to_bucket"} (files, not manifests).
  Raises ArtifactsError.
  """
  has = {path: info['sha256'] for path, info in ((known or {}).get('files') or {}).items()}

  def put(path: str, content: Callable[[], Any], sha256: str, size: int) -> None:
    try:
      put_file(server, _commit_path(commit, 'files'), path, content, saved=size, params={'project': project}, token=token,
               headers={'X-Content-SHA256': sha256}, timeout=TIMEOUT,
               # idempotent, and a CI job that fails here has nothing to run its batches on
               retries=FINAL_RETRY_DELAYS, outlast_maintenance=True)
    except ResultsError as e:
      raise ArtifactsError(f"QA-Board refused {path}: {explain(e, server, path, size)}") from e

  # the server doesn't keep modes: manifests say which files are programs, so that fetched copies run
  files: dict[str, dict[str, Any]] = {}
  for _, paths in groups.values():
    for path in paths:
      if path not in files:
        files[path] = {"sha256": sha256_of(Path(path)), "st_size": Path(path).stat().st_size, "executable": is_executable(Path(path)),
                       **({"in_git": path in in_git} if in_git is not None else {})}
  missing = [(path, info) for path, info in files.items() if has.get(path) != info['sha256']]
  plans = _plan(server, project, commit, missing, token)

  def send_one(item: tuple[str, dict[str, Any]]) -> None:
    path, info = item
    plan = plans.get(path)
    if plan is None:
      return put(path, file_body(Path(path), info['st_size']), info['sha256'], info['st_size'])
    for again in (False, True):
      try:
        put_to_storage(plan['url'], file_body(Path(path), info['st_size']), plan.get('headers') or {}, timeout=TIMEOUT, retries=FINAL_RETRY_DELAYS)
        return None
      except ResultsError as e:
        # URLs are signed for an hour, all before the first file: a long save outlives them. Once more with a new one
        if e.status == 403 and not again:
          plan = _plan(server, project, commit, [item], token).get(path)
          if plan is not None:
            continue
        raise ArtifactsError(f"{path}: {e}") from e
    return None

  if missing:
    with ThreadPoolExecutor(max_workers=min(WORKERS, len(missing)), thread_name_prefix='qaboard-artifacts') as pool:
      list(pool.map(send_one, missing))
  for manifest_path, paths in groups.values():
    # what earlier calls listed stays listed, like `qa save-artifacts` in a shared storage: manifests only grow
    previous = _previous_manifest(server, known, manifest_path, token)
    content = json.dumps({**previous, **{path: files[path] for path in paths}}, indent=1, sort_keys=True).encode()
    sha256 = hashlib.sha256(content).hexdigest()
    if has.get(manifest_path.as_posix()) != sha256:
      put(manifest_path.as_posix(), lambda: content, sha256, len(content))
  return {"sent": len(missing), "skipped": len(files) - len(missing), "bytes": sum(info['st_size'] for _, info in missing), "to_bucket": len(plans)}


def _plan(server: str, project: str, commit: str, files: list[tuple[str, dict[str, Any]]], token: str | None) -> dict[str, dict[str, Any]]:
  """
  {path: {"url", "headers"}} for the files the server wants in the project's bucket for artifacts; the others go to
  the server. {} for servers from before buckets, and projects without one. Raises ArtifactsError for the files the
  bucket won't take (too large), or when the server can't sign for it: sending the files to the server would fail too.
  """
  plans: dict[str, dict[str, Any]] = {}
  for start in range(0, len(files), PLAN_CHUNK):
    chunk = files[start:start + PLAN_CHUNK]
    try:
      answer = request_json(server, _commit_path(commit, 'upload-plan'), method='POST', params={'project': project}, token=token,
                            json={"files": [{"path": path, "size": info['st_size'], "sha256": info['sha256']} for path, info in chunk]},
                            timeout=TIMEOUT, retries=RETRY_DELAYS)
    except ResultsError as e:
      if e.status in (404, 405) and not e.reason:
        return {}  # a server from before buckets: everything goes to it
      raise ArtifactsError(f"QA-Board can't say where the artifacts go: {explain(e, server)}") from e
    if not answer.get('direct'):
      return {}
    refused = answer.get('refused') or {}
    if refused:
      path, why = next(iter(refused.items()))
      more = f" (and {len(refused) - 1} other files)" if len(refused) > 1 else ""
      raise ArtifactsError(f"QA-Board refused {path}{more}: {(why or {}).get('error') or 'refused by the server'}")
    sent = {path for path, _ in chunk}
    plans.update({path: plan for path, plan in (answer.get('files') or {}).items() if path in sent and isinstance(plan, dict) and plan.get('url')})
  return plans


def _previous_manifest(server: str, known: dict[str, Any] | None, manifest_path: Path, token: str | None) -> dict[str, Any]:
  if not known or manifest_path.as_posix() not in (known.get('files') or {}):
    return {}
  try:
    content = request(server, f"{known['url']}/{quote(manifest_path.as_posix())}", token=token, timeout=TIMEOUT, retries=RETRY_DELAYS).content
  except ResultsError as e:
    if e.status == 404:
      return {}
    # not an empty manifest: it would forget what earlier calls listed
    raise ArtifactsError(f"Could not read what QA-Board lists in {manifest_path.as_posix()}: {explain(e, server)}") from e
  try:
    previous = json.loads(content)
  except ValueError:
    return {}
  return previous if isinstance(previous, dict) else {}


# --- fetching ----------------------------------------------------------------------------------------------------
def fetch(server: str, project: str, commit: str, token: str | None = None, cache: Path | None = None,
          echo: Callable[[str], None] = lambda message: None, known: dict[str, Any] | None = None) -> Path:
  """
  The folder of a commit's artifacts, fetched into the cache if they aren't there yet: the repository's root.
  The project's folder is under it, at the `subproject` in its marker. Raises ArtifactsError.
  """
  known = known or listing(server, project, commit, token=token)
  if not known:
    raise ArtifactsError(f"QA-Board has no artifacts for the commit {commit[:8]} of {project}: run `qa save-artifacts` on it (the CI usually does).")
  files: dict[str, dict[str, Any]] = known['files']
  bundle = bundle_hash(files)
  if bundle != known.get('hash'):
    raise ArtifactsError("The list of artifacts QA-Board sent doesn't match its hash: try again.")
  cache = Path(cache) if cache is not None else cache_root()
  target = cache / bundle[:32]
  if (target / MARKER).is_file():
    return target
  for path in files:
    if not _is_relative_path(path):
      raise ArtifactsError(f"QA-Board listed an artifact outside of the commit's folder: {path!r}")
  cache.mkdir(parents=True, exist_ok=True)
  # next to where they go, so that renaming the folder is atomic. Pods fetching at once each download, one keeps its copy
  staging = Path(tempfile.mkdtemp(prefix=f".{bundle[:32]}.", dir=cache))
  try:
    total = sum(info['size'] for info in files.values())
    echo(f"Fetching the artifacts of {commit[:8]} from QA-Board: {len(files)} files, {total / 1024**2:.1f} MB")
    by_sha256 = files_cache()
    with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix='qaboard-artifacts') as pool:
      list(pool.map(lambda item: _download(server, known['url'], item[0], item[1], staging, token, by_sha256), files.items()))
    marker = {"server": server, "project": project, "commit": commit, "hash": bundle, "subproject": known.get('subproject') or ''}
    (staging / MARKER).write_text(json.dumps(marker, indent=1))
    os.chmod(staging, 0o755)  # mkdtemp's is 0o700: other users of a shared cache read it too
    try:
      os.rename(staging, target)
    except OSError:
      if not (target / MARKER).is_file():
        raise
  finally:
    shutil.rmtree(staging, ignore_errors=True)
  return target


def _is_relative_path(path: str) -> bool:
  parts = path.split('/')
  return bool(path) and '\\' not in path and '\0' not in path and not any(part in ('', '.', '..') for part in parts)


def _download(server: str, url: str, path: str, info: dict[str, Any], folder: Path, token: str | None, by_sha256: Path | None = None) -> None:
  file = folder.joinpath(*path.split('/'))
  file.parent.mkdir(parents=True, exist_ok=True)
  address = f"{url}/{quote(path)}"
  if not (by_sha256 is not None and _copy_cached(by_sha256, info['sha256'], file)):
    try:
      if info.get('download'):
        # in the project's bucket: a URL signed for this file, that gets nothing of ours
        download_from_storage(info['download'], file, sha256=info['sha256'], timeout=TIMEOUT, retries=RETRY_DELAYS)
      else:
        download(server, address, file, sha256=info['sha256'], token=token, timeout=TIMEOUT, retries=RETRY_DELAYS)
    except DigestMismatch as e:
      raise ArtifactsError(f"{path} doesn't have the SHA-256 QA-Board listed: it was replaced while we fetched it? Try again.") from e
    except ResultsError as e:
      source = "the project's bucket" if info.get('download') else f"{server}{address}"
      raise ArtifactsError(f"Could not download {path} ({source}): {e}") from e
    if by_sha256 is not None:
      _add_cached(by_sha256, info['sha256'], file)
  os.chmod(file, 0o755 if info.get('executable') else 0o644)


def _cached(by_sha256: Path, sha256: str) -> Path | None:
  if not re.fullmatch(r'[0-9a-f]{64}', sha256 or ''):
    return None
  return by_sha256 / sha256[:2] / sha256


def _copy_cached(by_sha256: Path, sha256: str, file: Path) -> bool:
  """Copies the file of this SHA-256 from the files cache, if it has it, checking it while copying: False if it hasn't"""
  cached = _cached(by_sha256, sha256)
  if cached is None:
    return False
  digest = hashlib.sha256()
  try:
    with open(cached, 'rb') as source, open(file, 'wb') as target:
      for chunk in iter(lambda: source.read(CHUNK), b''):
        target.write(chunk)
        digest.update(chunk)
  except FileNotFoundError:
    return False
  except OSError as e:
    logger.debug("Could not copy %s from the artifacts' files cache: %s", file.name, e)
    return False
  if digest.hexdigest() != sha256:
    # damaged, or changed by someone: we download it again, and replace it
    logger.info("%s in the artifacts' files cache doesn't have its SHA-256: removed", cached)
    try:
      cached.unlink()
    except OSError:
      pass
    return False
  return True


def _add_cached(by_sha256: Path, sha256: str, file: Path) -> None:
  """Adds a downloaded file to the files cache, at once: who reads it there gets all of it. Never raises"""
  cached = _cached(by_sha256, sha256)
  if cached is None or cached.is_file():
    return
  try:
    cached.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{sha256[:16]}.", dir=cached.parent)
    try:
      with os.fdopen(handle, 'wb') as target, open(file, 'rb') as source:
        shutil.copyfileobj(source, target, CHUNK)
      os.chmod(temporary, 0o644)  # other users of a shared cache read it too
      os.replace(temporary, cached)
    finally:
      if os.path.exists(temporary):
        os.unlink(temporary)
  except OSError as e:
    logger.debug("Could not add %s to the artifacts' files cache: %s", file.name, e)


def read_marker(folder: Path) -> dict[str, Any] | None:
  """Where fetched artifacts come from, if `folder` is in a fetched copy: (the marker, with its `root`)"""
  for directory in (folder, *folder.parents):
    marker = directory / MARKER
    if marker.is_file():
      try:
        data = json.loads(marker.read_text())
      except (OSError, ValueError):
        return None
      return {**data, "root": str(directory)} if isinstance(data, dict) else None
  return None



# --- from scripts --------------------------------------------------------------------------------------------------
class Artifacts:
  """
  The artifacts of a commit, as `qaboard.artifacts()` found them. `commit` is its full id, `project` its project,
  `files` their paths in the repository, `hash` changes when any of them does.
  """
  def __init__(self, server: str, answer: dict[str, Any], token: str | None = None):
    self.server = server
    self.project: str = answer['project']
    self.commit: str = answer['commit']
    self.branch: str | None = answer.get('branch')
    self.subproject: str = answer.get('subproject') or ''
    self.hash: str | None = answer.get('hash')
    self._listed: dict[str, dict[str, Any]] = answer['files']
    self._url: str = answer['url']
    self._saved_at = answer.get('saved_at')
    self._token = token

  @property
  def files(self) -> list[str]:
    return list(self._listed)

  def __repr__(self) -> str:
    return f"<Artifacts of {self.project}@{self.commit[:8]}: {len(self._listed)} files>"

  def _find(self, name: str) -> tuple[str, list[str]]:
    """(path in the repository, the files there): `name` is in the project's folder, else in the repository's"""
    import posixpath
    inside = posixpath.normpath(name)
    if not name or name.startswith('/') or inside == '..' or inside.startswith('../') or Path(name).is_absolute():
      raise ValueError(f"local_path() takes the path of an artifact, like 'models/net.onnx', not {name!r}")
    if inside == '.':
      # also those outside the project's folder, which its runs may need
      return self.subproject or '.', list(self._listed)
    for path in dict.fromkeys((posixpath.normpath(posixpath.join(self.subproject, inside)), inside)):
      found = [f for f in self._listed if f == path or f.startswith(f"{path}/")]
      if found:
        return path, found
    import difflib
    by_name = [f for f in self._listed if posixpath.basename(f) == posixpath.basename(inside)]
    close = (by_name or difflib.get_close_matches(inside, list(self._listed), n=3))[:3]
    hint = f" Did you mean {' or '.join(close)}?" if close else " Is it in `artifacts` in qaboard.yaml?"
    raise FileNotFoundError(f"{name}: not in the artifacts of the commit {self.commit[:8]} of {self.project}.{hint}")

  def local_path(self, name: str | os.PathLike = '.') -> Path:
    """
    An artifact as a path on this machine: `onnx.load(artifacts.local_path("models/net.onnx"))`.

    `name` is its path in the project's folder, or in the repository. When the storage the artifacts are in is on this
    machine, it is the file there. Otherwise the file is downloaded once from QA-Board, into a cache
    (*~/.cache/qaboard/files*, at most `$QABOARD_CACHE_MAX_GB`, 20 by default). Either way: read it, don't change it.
    A folder (`"models"`) gives a folder with the artifacts in it. Without a name: all of them, the project's folder.

    Raises FileNotFoundError when the commit has no such artifact, ArtifactsError when it can't be downloaded.
    """
    from . import run_files
    from .compat import url_to_dir
    path, wanted = self._find(os.fspath(name).replace(os.sep, '/'))
    for file in wanted:
      if not _is_relative_path(file):
        raise ArtifactsError(f"QA-Board listed an artifact outside of the commit's folder: {file!r}")
    folder = url_to_dir(self._url)
    if all((folder / file).is_file() for file in wanted):
      return folder / path
    # by content: a file that is the same in another commit is there already
    content = {file: self._listed[file].get('sha256') or self._listed[file].get('md5') or [self.commit, self._saved_at] for file in wanted}
    key = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:32]
    base = run_files.cache_root() / 'files' / f'artifacts-{key}'
    missing = []
    for file in wanted:
      if (base / file).is_file():
        run_files._used(base / file)
      else:
        missing.append(file)
    if missing:
      # sent to the server: their SHA-256, mode, and the URLs of those in the project's bucket
      sent = (listing(self.server, self.project, self.commit, token=self._token) or {}) if any(self._listed[f].get('sha256') for f in missing) else {}
      with ThreadPoolExecutor(max_workers=min(WORKERS, len(missing)), thread_name_prefix='qaboard-artifacts') as pool:
        list(pool.map(lambda file: self._fetch(file, (sent.get('files') or {}).get(file), base / file), missing))
    run_files.evict(keep=base)
    return base / path

  def _fetch(self, file: str, sent: dict[str, Any] | None, target: Path) -> None:
    from . import run_files
    with run_files._fetching(target):
      if target.is_file():
        return
      with tempfile.TemporaryDirectory(prefix='.fetching-', dir=target.parent) as staging:
        if sent and sent['sha256'] == self._listed[file].get('sha256'):
          _download(self.server, self._url, file, sent, Path(staging), self._token)
          os.replace(Path(staging, *file.split('/')), target)
          return
        if self._listed[file].get('sha256'):
          raise ArtifactsError(f"{file} changed on QA-Board since we listed the artifacts of {self.commit[:8]}: try again.")
        # in a shared storage: manifests have the MD5 of texts with their line ends normalized, which can only be shorter
        partial = Path(staging) / 'file'
        try:
          download(self.server, f"{self._url}/{quote(file)}", partial, token=self._token, timeout=TIMEOUT, retries=RETRY_DELAYS)
        except ResultsError as e:
          raise ArtifactsError(f"Could not download {file} ({self.server}{self._url}/{quote(file)}): {e}") from e
        size = self._listed[file].get('st_size')
        if isinstance(size, int) and partial.stat().st_size + 1 < size:
          raise ArtifactsError(f"{file}: got {partial.stat().st_size} bytes from QA-Board, {size} were saved: the download was cut, or the file changed. Try again.")
        os.replace(partial, target)


def artifacts(project: str | None = None, commit: str | None = None, *, server: str | None = None, token: str | None = None) -> Artifacts:
  """
  The artifacts of a commit (experimental): what its CI saved with `qa save-artifacts`, e.g. its models.

      model = qaboard.artifacts("group/repo", commit="main").local_path("models/net.onnx")

  `project`: its id on QA-Board, by default the one of the current folder. `commit`: a commit's id (or its start), a
  branch (its latest commit with artifacts) or a milestone (its label, or `#12`). By default, the reference branch.
  The answer's `commit` says which one it is: write it down to get the same files later.

  `server`, `token`: by default those `qa` uses. Raises ArtifactsError when there are none, or QA-Board can't be asked.
  """
  from .credentials import default_server
  from .results import _token_for
  if project is None:
    from .config import project as current
    project = Path(current).as_posix() if current else ''
  project = str(project).strip('/ ')
  if project in ('', '.'):
    raise ValueError("Which project? qaboard.artifacts('group/repo', commit='main')")
  server = (server or default_server()[0]).rstrip('/')
  token = _token_for(server, token)
  try:
    answer = request_json(server, 'project/artifacts', params={'project': project, **({'commit': commit} if commit else {})}, token=token,
                          timeout=TIMEOUT, retries=RETRY_DELAYS)
  except ResultsError as e:
    if e.status == 404 and not e.reason:
      raise ServerTooOld("This QA-Board server can't find a commit's artifacts for scripts yet: upgrade it.") from e
    raise ArtifactsError(explain(e, server)) from e
  return Artifacts(server, answer, token=token)


@click.command(name='fetch-artifacts')
@click.option('--project', required=True, help="The project's id on QA-Board, like group/repo/subproject.")
@click.option('--commit', help="A commit's id, a branch (its latest commit with artifacts) or a milestone (its label, or #12). Default: the reference branch.")
@click.option('--file', 'files', multiple=True, help="Download only this artifact, a file or a folder, and print its path. Can be repeated.")
@click.option('--root', 'repository_root', is_flag=True, help="Print the folder of the repository, not the project's.")
def fetch_artifacts(project, commit, files, repository_root):
  """
  Download a commit's artifacts from QA-Board, once, and print their folder: cd "$(qa fetch-artifacts --project P --commit C)".
  They are a copy, in $QABOARD_ARTIFACTS_CACHE. With --file, only some, in the cache of runs' files, or where they are
  when their storage is on this machine: read those, don't change them.
  """
  from .api import qaboard_url
  from .ui import fail
  if not project.strip('/ '):
    fail("--project takes the project's id on QA-Board, like group/repo.")
  if files and repository_root:
    fail("--root is for the folder of all the artifacts: use it without --file.")
  try:
    # a full id needs no search: what batches the server starts and pods use, with servers of any version
    if files or not re.fullmatch(r'[0-9a-f]{40}', commit or ''):
      found = artifacts(project, commit, server=qaboard_url)
      if found.commit != commit:
        click.echo(f"The artifacts of {found.commit}{f' ({found.branch})' if found.branch else ''}", err=True)
      if files:
        for path in [found.local_path(file) for file in files]:
          click.echo(str(path))
        return
      project, commit = found.project, found.commit
    # also those in a storage the server shares with whoever saved them
    known = listing(qaboard_url, project, commit, shared=True)
    root = fetch(qaboard_url, project, commit, echo=lambda message: click.echo(message, err=True), known=known)
  except (ArtifactsError, OSError, ValueError) as e:
    fail(str(e))
  marker = read_marker(root) or {}
  click.echo(str(root if repository_root else root / (marker.get('subproject') or '')))
