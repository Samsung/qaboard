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
         token: str | None = None) -> dict[str, int]:
  """
  Sends a commit's artifacts. `groups`: {group: (manifest path in the repository, [file paths in the repository])},
  paths relative to the current directory, the repository's root as `qa save-artifacts` sees it. `known`: what the
  server has (`listing`). Each file the server doesn't have, once, then the groups' manifests
  ({path: {"sha256", "st_size", "executable"}}), so that manifests only list files the server has.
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
        files[path] = {"sha256": sha256_of(Path(path)), "st_size": Path(path).stat().st_size, "executable": is_executable(Path(path))}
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



@click.command(name='fetch-artifacts')
@click.option('--project', required=True, help="The project's id on QA-Board, like group/repo/subproject.")
@click.option('--commit', required=True, help="The commit's full id.")
@click.option('--root', 'repository_root', is_flag=True, help="Print the folder of the repository, not the project's.")
def fetch_artifacts(project, commit, repository_root):
  """
  Download a commit's artifacts from QA-Board, once per cache ($QABOARD_ARTIFACTS_CACHE), and print their folder.
  For pods and machines without the storage the server keeps them in: cd "$(qa fetch-artifacts --project P --commit C)"
  """
  from .api import qaboard_url
  if not re.fullmatch(r'[0-9a-f]{40}', commit):
    from .ui import fail
    fail(f"--commit {commit}: give the commit's full id, 40 characters.", hint="`git rev-parse HEAD` gives it")
  if not project.strip('/ '):
    from .ui import fail
    fail("--project takes the project's id on QA-Board, like group/repo.")
  try:
    root = fetch(qaboard_url, project, commit, echo=lambda message: click.echo(message, err=True))
  except (ArtifactsError, OSError) as e:
    from .ui import fail
    fail(str(e))
  marker = read_marker(root) or {}
  click.echo(str(root if repository_root else root / (marker.get('subproject') or '')))
