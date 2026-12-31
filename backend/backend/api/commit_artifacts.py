"""
A commit's artifacts sent over HTTP, for projects without a storage shared with the server (`storage: upload` in
qaboard.yaml): the files that runs QA-Board starts itself (tuning, runs done again) need, like qaboard.yaml, the batch
files and the binaries the CI built.

- `qa save-artifacts` sends each file with PUT /api/v1/commit/<commit>/artifacts/files/<path>?project=<project>,
  then the manifests that list them (<subproject>/manifests/<group>.json), then POST /api/v1/commit/ as before.
  The server saves them in a folder it chooses for the commit (backend/uploads.py, commit_artifacts_dir), and
  remembers it (CiCommit.uploaded_artifacts_dir): from there on they are artifacts like those in a shared storage,
  checked, listed, read and deleted by the same code (backend/artifacts.py, CiCommit).
- Pods and machines without that folder fetch them (`qa fetch-artifacts`, qaboard/commit_artifacts.py): GET
  /api/v1/commit/<commit>/artifacts?project=<project> lists the files with their SHA-256, and the hash of the whole
  that clients cache them by; the files are downloaded from the storage's URL (/s/..., with its access checks).
- When the project connected a bucket for artifacts (backend/buckets.py, purpose "artifacts"), `qa save-artifacts`
  asks where each file goes (POST .../artifacts/upload-plan) and sends most of them there with URLs signed for one
  file, its size and its SHA-256; the commit remembers where (ci_commits.storage_url). The server keeps the manifests
  and the files it reads itself (`server_keeps`: qaboard.yaml, the batch files, the entrypoint). The listing gives a
  short-lived signed URL for each file in the bucket: pods download them from there, without our token.
  Design: docs/design/bring-your-own-bucket.md.
- The web app shows people what was saved, wherever it is (a shared storage too), group by group: GET
  /api/v1/commit/<commit>/artifacts/groups?project=<project>.
- Scripts find those of a branch, a milestone or a commit with `qaboard.artifacts()` (qaboard/commit_artifacts.py): GET
  /api/v1/project/artifacts?project=<project>&commit=<any of them>. Nothing is hashed: they download a file or two.
"""
import datetime
import fnmatch
import logging
import os
import re
import time
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from typing import Callable, Optional

from flask import request, jsonify, g
from sqlalchemy.orm.attributes import flag_modified

from backend.flask_app import app
from backend.database import db_session
from ..access import invalid_project
from .auth import is_authorized_user, ingest_access, forbidden_project
from ..actor import batch_token_refused
from ..commit_ids import id_filter
from ..git_refs import on_branch
from ..models import CiCommit
from ..artifacts import CONFIG_NAMES, UPLOADED_ARTIFACTS, ARTIFACTS_SENT_BY, manifests, normalize, read_manifest, saved_files
from .. import sender_trust
from .. import buckets, locations, quotas, uploads, tokens
from ..uploads import FULL_COMMIT_ID
from qaboard.api import dir_to_url
from qaboard.commit_artifacts import bundle_hash, listed_hash, sha256_of
from qaboard.conventions import Reason
from qaboard.file_stats import stat_many

logger = logging.getLogger(__name__)

# How long the URLs that read artifacts in a bucket work: a batch downloads them all when it starts, through slow links too
DOWNLOAD_URL_LIFETIME = 3600


def find_commit(project_id, hexsha):
  return CiCommit.query.filter(CiCommit.project_id == project_id, CiCommit.hexsha == hexsha).one_or_none()


def uploaded_files(ci_commit, in_bucket: Optional[dict] = None) -> dict:
  """
  {path in the repository: {"sha256", "size", "executable"}} for the files the commit's manifests list, that exist.
  Paths are checked like the deletion checks them: never out of the folder.
  `in_bucket`: {path: size} of the commit's objects in its bucket (bucket_objects): the files the manifests list that
  aren't on the server but are there, with "bucket": true. Their SHA-256 is the manifest's: the bucket checked it
  when they were sent.
  """
  root = ci_commit.repo_artifacts_dir
  files = {}
  for manifest in manifests(ci_commit.artifacts_dir):
    try:
      listed = read_manifest(manifest)
    except Exception:
      continue
    manifest_mtime = manifest.stat().st_mtime_ns
    # the manifest itself too (hashed here: it doesn't list itself), so that the copy is the folder the server has
    listed = {**listed, manifest.relative_to(root).as_posix(): None}
    candidates = []
    for path, info in listed.items():
      relative = normalize(path)
      if relative.startswith(('/', '..')) or relative == '.' or relative in files:
        continue
      candidates.append((relative, root / relative, info if isinstance(info, dict) else {}))
    # once per file: storages can be slow
    stats = stat_many((file for _, file, _ in candidates), follow_symlinks=False)
    for (posix, file, info), stat in zip(candidates, stats):
      if posix in files:
        continue
      if stat is None or not S_ISREG(stat.st_mode) or is_stale_server_copy(stat.st_size, info, in_bucket.get(posix) if in_bucket else None):
        sha256 = info.get('sha256')
        if in_bucket and posix in in_bucket and isinstance(sha256, str) and re.fullmatch(r'[0-9a-f]{64}', sha256):
          files[posix] = {"sha256": sha256, "size": in_bucket[posix], "executable": info.get('executable') is True, "bucket": True}
        continue
      sha256 = info.get('sha256')
      # The SHA-256 `qa save-artifacts` listed, unless the file changed since the manifest was written: sent again
      # with another group, or by a save that failed before its manifest. Else, or restored by the server, we hash it.
      if not (isinstance(sha256, str) and re.fullmatch(r'[0-9a-f]{64}', sha256) and stat.st_mtime_ns <= manifest_mtime):
        sha256 = sha256_of(file)
      # the mode the client said, else the file's here (artifacts the server restored from the source code)
      executable = info['executable'] if isinstance(info.get('executable'), bool) else bool(stat.st_mode & 0o111)
      files[posix] = {"sha256": sha256, "size": stat.st_size, "executable": executable}
  return dict(sorted(files.items()))


# ==========================================
# Artifacts in a bucket
def shared_artifacts(ci_commit) -> bool:
  """Whether the commit's artifacts are in a storage folder of ours, with manifests that list them"""
  from ..storage import is_storage_path
  try:
    folder = ci_commit.artifacts_dir
    return is_storage_path(folder) and bool(manifests(folder))
  except Exception:
    return False


def artifacts_storage_url(bucket: buckets.Bucket, project_id: str, hexsha: str) -> str:
  """Where a commit's artifacts go in a bucket: the same path as their folder on the server (uploads.commit_artifacts_dir), from its root"""
  relative = PurePosixPath(project_id.strip('/'), uploads.RUNS_FOLDER, *uploads.commit_folder(hexsha).parts, uploads.ARTIFACTS_FOLDER)
  return buckets.run_storage_url(bucket, relative.as_posix())


def commit_bucket(ci_commit) -> Optional[buckets.Bucket]:
  """The bucket that has the commit's artifacts, None when they are all on the server. Raises BucketError when it isn't connected anymore"""
  if not ci_commit.storage_url:
    return None
  bucket = buckets.of_url(ci_commit.storage_url, ci_commit.project_id)
  if bucket is None:
    raise buckets.BucketError(f"The bucket that has the artifacts of {ci_commit.hexsha[:8]} isn't connected anymore ({ci_commit.storage_url}): "
                              "ask the project's owners (Admin → Storage).", Reason.BUCKET_REFUSED, 409)
  return bucket


def bucket_for_new_files(ci_commit) -> Optional[buckets.Bucket]:
  """
  Where the commit's new artifacts go: where they already are, else the project's bucket for artifacts (remembered in
  ci_commits.storage_url: the caller commits), else None for the server. A bucket for runs alone never takes them.
  """
  bucket = commit_bucket(ci_commit)
  if bucket is not None:
    return bucket
  bucket = buckets.for_project(ci_commit.project_id, 'artifacts')
  if bucket is not None:
    ci_commit.storage_url = artifacts_storage_url(bucket, ci_commit.project_id, ci_commit.hexsha)
  return bucket


def bucket_objects(ci_commit, bucket: buckets.Bucket) -> dict:
  """{path in the repository: size} of what the bucket has of the commit's artifacts"""
  prefix = buckets.key_of(ci_commit.storage_url)
  return {item['key'][len(prefix):]: item['size'] for item in buckets.list_objects(bucket, prefix) if 'key' in item}


def _matches(path: str, pattern: str) -> bool:
  """Whether a path matches a pattern like glob.glob does: "*" in one folder, the same number of folders"""
  parts, pattern_parts = path.split('/'), [p for p in pattern.split('/') if p not in ('', '.')]
  return len(parts) == len(pattern_parts) and all(fnmatch.fnmatchcase(part, p) for part, p in zip(parts, pattern_parts))


def server_keeps(ci_commit) -> Callable[[str], bool]:
  """
  A function that says whether one of the commit's artifacts (its path) stays on the server whatever its bucket: what
  the server reads itself. Its manifests (what the commit has), every qaboard.yaml (the projects' settings: artifacts.artifacts_status), the batch
  files of `inputs.batches` and the entrypoint (the tests of a batch, Run Tests: api/tuning.py), found like
  api/tuning.py finds them, from the commit's qaboard.yaml. The rest, code and binaries, only batches read: they fetch it.
  """
  from .tuning import commit_qaboard_config, commit_interpolation_vars
  from qaboard.conventions import location_from_spec
  config = commit_qaboard_config(ci_commit) or {}
  inputs = value if isinstance(value := config.get('inputs'), dict) else {}
  specs = inputs.get('groups', inputs.get('batches')) or []
  specs = specs if isinstance(specs, (list, tuple)) else [specs]
  kept, patterns = set(), []
  for spec in specs:
    try:
      location = os.path.normpath(str(location_from_spec(spec, commit_interpolation_vars(ci_commit.project))))
    except Exception:
      continue
    kept.add(location)
    if '*' in location or '?' in location or '[' in location:
      patterns.append(location)
  entrypoint = (config.get('project') or {}).get('entrypoint') if isinstance(config.get('project'), dict) else None
  if entrypoint:
    kept.add(os.path.normpath(str(entrypoint)))

  def keeps(path: str) -> bool:
    path = PurePosixPath(path).as_posix()
    parts = path.split('/')
    if parts[-1] in CONFIG_NAMES or (len(parts) >= 2 and parts[-2] == 'manifests' and parts[-1].endswith('.json')):
      return True
    return path in kept or any(_matches(path, pattern) for pattern in patterns)
  return keeps


def is_stale_server_copy(server_size: int, info: dict, bucket_size: Optional[int]) -> bool:
  """
  Whether the server's copy of a file is older than the bucket's, as the manifest says: the bucket has the size the
  manifest lists and the server's copy doesn't. Without a size to tell, the server's copy is the one read, as before
  """
  size = info.get('st_size')
  if bucket_size is None or not isinstance(size, int) or bucket_size != size:
    return False
  return server_size != size


def remove_stale_server_copies(ci_commit, root: Path, manifest_path: Path) -> int:
  """
  When a manifest is sent (last, once its files are where they go): the server's copies (in `root`) of the files it
  lists that are older than the bucket's go. Not when files are planned: if the client then fails to send one, the
  manifest sent before still lists the server's copy. Kept: copies the manifest says are current (same SHA-256).
  Never raises.
  """
  try:
    bucket = commit_bucket(ci_commit)
    if bucket is None:
      return 0
    listed = read_manifest(manifest_path)
    in_bucket = bucket_objects(ci_commit, bucket)
  except Exception as e:
    logger.warning("Could not check the server's copies of the artifacts of %s: %s", ci_commit, buckets.describe(e))
    return 0
  removed = 0
  keeps = server_keeps(ci_commit)
  for path, info in (listed or {}).items():
    relative = os.path.normpath(str(path))
    info = info if isinstance(info, dict) else {}
    if relative.startswith(('/', '..')) or relative == '.' or not isinstance(info.get('st_size'), int):
      continue
    posix = Path(relative).as_posix()
    file = root / relative
    if in_bucket.get(posix) != info['st_size'] or keeps(posix) or not file.is_file() or file.is_symlink():
      continue
    try:
      # a copy of the same size may still be the current one (sent to the server since): its SHA-256 says
      if file.stat().st_size == info['st_size'] and sha256_of(file) == info.get('sha256'):
        continue
      file.unlink()
      removed += 1
    except OSError as e:
      logger.warning("Could not remove the previous copy of %s: %s", file, e)
  return removed


def check_sender(commit_id: str, project_id: Optional[str]):
  """(the commit, who sends it, None) or (None, None, the response that refuses): who may send a commit's artifacts"""
  if error := invalid_project(project_id):
    return None, None, error
  if not isinstance(commit_id, str) or not FULL_COMMIT_ID.fullmatch(commit_id):
    return None, None, (jsonify({"error": "Artifacts are saved for a git commit, named by its full id (40 hexadecimal characters).", "reason": Reason.INVALID_COMMIT}), 400)
  # who can't see the project doesn't learn whether the commit exists
  if not is_authorized_user(None, project_id):
    return None, None, forbidden_project(project_id)
  submitted_by, error = ingest_access(project_id, require_token=True)
  if error:
    return None, None, error
  # batches only fetch them (`qa fetch-artifacts`): a batch's token can't change what other batches run
  if tokens.is_batch_token(getattr(g.get('actor'), 'token', None)):
    return None, None, batch_token_refused("send a commit's artifacts")
  if not uploads.enabled(project_id):
    return None, None, (jsonify({"error": uploads.disabled_message(), "reason": Reason.UPLOADS_DISABLED}), 400)
  ci_commit = find_commit(project_id, commit_id)
  if ci_commit is None:
    return None, None, (jsonify({"error": f"QA-Board doesn't know the commit {commit_id} of {project_id}: send it first (POST /api/v1/commit/), as `qa save-artifacts` does.", "reason": Reason.UNKNOWN_COMMIT}), 404)
  if refused := claim_artifacts(ci_commit):
    return None, None, refused
  return ci_commit, (submitted_by or {}).get('user_name'), None


def claim_artifacts(ci_commit):
  """
  A commit's artifacts are what the batches started on it run, for everyone: once sent, they are their sender's.
  - The project's owners and service accounts (its CI) always send them (backend/sender_trust.py), and what they
    sent is only replaced by them.
  - A developer sends them for a commit that has none, and sends again what they sent. When the CI then sends the
    commit's, the developer's are removed: a new set.
  Returns the response that refuses, or None after noting who sends (in the session: committed here).
  """
  import shutil
  actor = g.get('actor')
  if sender_trust.is_anonymous(actor):
    # (check_sender always asks for a token: there is a sender. Without one there is nobody to tell apart)
    return None
  user = actor.user
  trusted = sender_trust.is_trusted(ci_commit.project_id, actor)
  sent_by = (ci_commit.data or {}).get(ARTIFACTS_SENT_BY)
  sent_by = sent_by if isinstance(sent_by, dict) else None
  has_artifacts = ci_commit.uploaded_artifacts_dir is not None or bool(ci_commit.storage_url)
  mine = sent_by is not None and sent_by.get('user_id') == user.id
  if not trusted:
    if sent_by is None and has_artifacts:
      who = "before QA-Board noted who sends them"
    elif sent_by is not None and not mine:
      who = f"by {sent_by.get('user_name')}"
    else:
      who = None
    if who:
      return jsonify({
        "error": f"The artifacts of {ci_commit.hexsha[:8]} were sent {who}: batches started on this commit run them, so only who sent them, "
                 f"the owners of {ci_commit.project_id} and its service accounts (its CI) replace them.",
        "reason": Reason.ARTIFACTS_OWNED,
      }), 403
  elif sent_by is not None and not sent_by.get('trusted') and not mine:
    # the project's own artifacts replace a developer's: none of theirs stay listed
    directory = ci_commit.uploaded_artifacts_dir
    if directory is not None:
      logger.info("Removing the artifacts %s sent for %s %s: %s sends the project's", sent_by.get('user_name'), ci_commit.project_id, ci_commit.hexsha, user.user_name)
      shutil.rmtree(directory, ignore_errors=True)
  # noted once per sender (and when a sender became trusted: their set stays theirs if they later lose the role)
  if not (mine and (sent_by.get('trusted') or not trusted)):
    ci_commit.data = {**(ci_commit.data or {}), ARTIFACTS_SENT_BY: {"user_id": user.id, "user_name": user.user_name, "trusted": trusted}}
    flag_modified(ci_commit, "data")
    db_session.add(ci_commit)
    db_session.commit()
  return None


@app.route("/api/v1/commit/<commit_id>/artifacts/upload-plan", methods=['POST'])
@app.route("/api/v1/commit/<commit_id>/artifacts/upload-plan/", methods=['POST'])
def plan_commit_artifacts(commit_id):
  """
  Where `qa save-artifacts` sends a commit's artifacts: {"files": [{"path", "size", "sha256"}]} (paths in the
  repository) gets, for those that go to the project's bucket for artifacts, a URL to PUT each one to, signed for
  that file, its size and its SHA-256:
    {"direct": true, "max_file_size": ..., "expires_in": 3600, "files": {"<path>": {"url", "headers"}}, "refused": {"<path>": {"error", "reason"}}}
  The files it doesn't list are sent to the server (PUT .../files/<path>), like the manifests, always.
  {"direct": false} when the project has no bucket for artifacts. Same rules as sending the server a file.
  """
  ci_commit, submitted_by, error = check_sender(commit_id, request.args.get('project'))
  if error:
    return error
  project_id = ci_commit.project_id
  try:
    bucket = bucket_for_new_files(ci_commit)
  except buckets.BucketError as e:
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status
  if bucket is None:
    return jsonify({"direct": False})
  body = request.get_json(silent=True) or {}
  files = body.get('files')
  if not isinstance(files, list) or len(files) > buckets.MAX_PLANNED_FILES:
    return jsonify({"error": f"`files` is a list of at most {buckets.MAX_PLANNED_FILES} {{path, size, sha256}}."}), 400
  planned, refused_files, total = {}, {}, 0
  keeps = server_keeps(ci_commit)
  try:
    for file in files:
      if not isinstance(file, dict) or isinstance(file.get('size'), bool) or not isinstance(file.get('size'), int) or file['size'] < 0:
        return jsonify({"error": "Each file is {path, size, sha256}, with its size in bytes.", "reason": Reason.INVALID_SIZE}), 400
      path, size, sha256 = file.get('path'), file['size'], file.get('sha256')
      relative = uploads.clean_path(path).as_posix()
      # pods check what they download against it
      if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', sha256):
        return jsonify({"error": "`sha256` is the file's SHA-256, in hexadecimal: pods that fetch the artifacts check it.", "reason": Reason.DIGEST_REQUIRED}), 400
      if keeps(relative) or size < bucket.inline_max:
        continue
      # artifacts go in one request each (not in parts, like runs' big files): the bucket's limit, and that request's
      limit = min(bucket.max_file_size, buckets.SINGLE_PUT_MAX)
      if size > limit:
        # raising the bucket's limit can't help above one request's
        message = (buckets.too_large_message(path, size, limit, bucket, artifact=True) if limit < buckets.SINGLE_PUT_MAX else
                   f"{path} is {buckets.human_size(size)}: artifacts are sent in one request, at most {buckets.human_size(limit)} each. "
                   "Leave it out of `artifacts` in qaboard.yaml, or split it.")
        refused_files[path] = {"error": message, "reason": Reason.TOO_LARGE, "max_file_size": limit}
        continue
      total += size
      planned[path] = (relative, size, sha256.lower())
    if refusal := quotas.admit(project_id, submitted_by, total, 'bucket', bucket=bucket):
      return jsonify({"error": refusal.message, "reason": Reason.QUOTA_EXCEEDED, **refusal.details}), 507
    signed = {path: buckets.sign_upload(bucket, buckets.key_of(ci_commit.storage_url, relative), size, sha256)
              for path, (relative, size, sha256) in planned.items()}
  except uploads.UploadError as e:
    db_session.rollback()
    return jsonify({"error": str(e), "reason": e.reason, **e.details}), e.status
  except buckets.BucketError as e:
    db_session.rollback()
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status if e.status >= 500 else 502
  # the server's older copies stay until the manifest that lists the new files is sent (remove_stale_server_copies)
  db_session.add(ci_commit)
  db_session.commit()
  return jsonify({"direct": True, "max_file_size": bucket.max_file_size, "min_size": bucket.inline_max, "expires_in": buckets.UPLOAD_URL_LIFETIME,
                  "files": signed, "refused": refused_files})


@app.route("/api/v1/commit/<commit_id>/artifacts/files/<path:path>", methods=['PUT'])
def upload_commit_artifact(commit_id, path):
  """
  Saves one of a commit's artifacts: `path` is its path in the repository (a subproject's files under its folder).
  The request's body is the file, `X-Content-SHA256` its SHA-256 (required). Sending a file again replaces it.
  The commit must exist (POST /api/v1/commit/ first). Always with a token that can send results to the project.
  A file that belongs in the project's bucket for artifacts (clients that don't ask where files go: older `qa`) is
  passed on to it, like runs' files (api/outputs.py upload_output_file).
  """
  if refused := uploads.unchecked_by_proxy(request.environ):
    return jsonify({"error": str(refused), "reason": refused.reason}), refused.status
  project_id = request.args.get('project') or ''
  ci_commit, submitted_by, error = check_sender(commit_id, project_id)
  if error:
    return error
  if request.content_length is None:
    return jsonify({"error": "Send the file's size (Content-Length): chunked uploads aren't supported."}), 411
  sha256 = request.headers.get('X-Content-SHA256')
  if not sha256 or not re.fullmatch(r'[0-9a-fA-F]{64}', sha256):
    return jsonify({"error": "Send the file's SHA-256 (X-Content-SHA256): pods that fetch the artifacts check it.", "reason": Reason.DIGEST_REQUIRED}), 400
  try:
    relative = uploads.clean_path(path).as_posix()
    bucket = bucket_for_new_files(ci_commit)
  except uploads.UploadError as e:
    return jsonify({"error": str(e), "reason": e.reason, **e.details}), e.status
  except buckets.BucketError as e:
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status
  to_bucket = bucket is not None and not server_keeps(ci_commit)(relative) and request.content_length >= bucket.inline_max
  if to_bucket and request.content_length > bucket.max_file_size:
    db_session.rollback()
    return jsonify({"error": buckets.too_large_message(path, request.content_length, bucket.max_file_size, bucket, artifact=True), "reason": Reason.TOO_LARGE, "max_file_size": bucket.max_file_size}), 413
  if refusal := quotas.admit(project_id, submitted_by, request.content_length, 'bucket' if to_bucket else 'server', bucket=bucket if to_bucket else None):
    db_session.rollback()
    return jsonify({"error": refusal.message, "reason": Reason.QUOTA_EXCEEDED, **refusal.details}), 507

  # Where they are already: they stay there, even when the project's new runs go to another storage location since
  directory = ci_commit.uploaded_artifacts_dir
  try:
    if directory is None:
      directory = uploads.commit_artifacts_dir(project_id, commit_id)
    started = time.monotonic()
    size = uploads.save_file(directory, path, request.stream, request.content_length, sha256=sha256, artifact=True, relayed=to_bucket)
  except uploads.UploadError as e:
    db_session.rollback()
    return jsonify({"error": str(e), "reason": e.reason, **e.details}), e.status
  logger.debug("Uploaded to the artifacts of %s %s: %s, %s bytes in %.1fs", project_id, commit_id, path, size, time.monotonic() - started)
  if to_bucket:
    # where files are never depends on who sent them: recent clients send them straight there (plan_commit_artifacts)
    saved = directory / relative
    try:
      buckets.upload_file(bucket, buckets.key_of(ci_commit.storage_url, relative), saved)
    except buckets.BucketError as e:
      db_session.rollback()
      return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status
    finally:
      try:
        saved.unlink()
      except OSError:
        pass
  parts = relative.split('/')
  if len(parts) >= 2 and parts[-2] == 'manifests' and parts[-1].endswith('.json'):
    remove_stale_server_copies(ci_commit, directory, directory / relative)
  location = locations.location_of(directory)
  if (ci_commit.data or {}).get(UPLOADED_ARTIFACTS) != location:
    ci_commit.data = {**(ci_commit.data or {}), UPLOADED_ARTIFACTS: location}
    flag_modified(ci_commit, "data")
  db_session.add(ci_commit)
  db_session.commit()
  return jsonify({"path": path, "size": size})


@app.route("/api/v1/commit/<commit_id>/artifacts", methods=['GET'])
def get_commit_artifacts(commit_id):
  """
  The artifacts `qa save-artifacts` sent for a commit: {"files": {path: {"sha256", "size", "executable"}}, "hash", "url",
  "subproject"}. Download each file from <server><url>/<path>, or for files in the project's bucket, from their
  "download" URL (signed for that file, for an hour: send it nothing of QA-Board's, no token). `hash` changes when any
  file does: clients cache the files by it. `subproject`: where the project is in the repository ("" at its root).
  """
  if not FULL_COMMIT_ID.fullmatch(commit_id or ''):
    # a branch whose name ends with "/artifacts": the commit's results, as before this endpoint
    from .commit import api_ci_commit
    return api_ci_commit(f"{commit_id}/artifacts")
  project_id = request.args.get('project')
  if error := invalid_project(project_id):
    return error
  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)
  ci_commit = find_commit(project_id, commit_id)
  if ci_commit is None:
    return jsonify({"error": f"QA-Board doesn't know the commit {commit_id} of {project_id}.", "reason": Reason.UNKNOWN_COMMIT}), 404
  shared = False
  if ci_commit.uploaded_artifacts_dir is None:
    # In a storage the server shares with whoever saved them: served too when asked (`?shared=1`: agents, which run
    # elsewhere and don't see that storage), as their manifests list them. Not by default: `qa save-artifacts` asks
    # what was *sent*.
    shared = request.args.get('shared') in ('1', 'true') and shared_artifacts(ci_commit)
    if not shared:
      return jsonify({"error": f"The artifacts of {commit_id[:8]} weren't sent to QA-Board: they are in a storage it shares with its runs, or weren't saved (`qa save-artifacts`).", "reason": Reason.NOT_UPLOADED}), 404
  if ci_commit.artifacts_deleted:
    return jsonify({"error": f"The artifacts of {commit_id[:8]} were deleted. Run `qa save-artifacts` on this commit again.", "reason": Reason.DELETED}), 404
  in_bucket = None
  try:
    bucket = commit_bucket(ci_commit)
    if bucket is not None:
      in_bucket = bucket_objects(ci_commit, bucket)
    files = uploaded_files(ci_commit, in_bucket)
    for relative, info in files.items():
      if bucket is not None and info.pop('bucket', False):
        info['download'] = buckets.sign_download(bucket, buckets.key_of(ci_commit.storage_url, relative), lifetime=DOWNLOAD_URL_LIFETIME)
  except buckets.BucketError as e:
    return jsonify({"error": str(e), "reason": Reason.BUCKET_REFUSED}), e.status
  except Exception as e:
    logger.warning("Could not list the artifacts of %s in %s: %s", ci_commit, ci_commit.storage_url, buckets.describe(e))
    return jsonify({"error": f"The project's bucket ({ci_commit.storage_url}) can't be reached: {buckets.describe(e)}", "reason": Reason.BUCKET_REFUSED}), 502
  if not files:
    return jsonify({"error": f"No artifacts of {commit_id[:8]} are left: run `qa save-artifacts` on this commit again.", "reason": Reason.DELETED}), 404
  return jsonify({
    "files": files,
    "hash": bundle_hash(files),
    "url": dir_to_url(ci_commit.repo_artifacts_dir),
    "subproject": ci_commit.project.id_relative or "",
    # who sent them (claim_artifacts), for clients that only take the project's own: its CI's or an owner's.
    # In a shared storage, the filesystem says who could write them: we don't know
    **({"shared_storage": True} if shared else {}),
    **sent_by(ci_commit),
  })


def sent_by(ci_commit) -> dict:
  sender = (ci_commit.data or {}).get(ARTIFACTS_SENT_BY)
  return {"sent_by": {"user_name": sender.get('user_name'), "trusted": bool(sender.get('trusted'))}} if isinstance(sender, dict) else {}


@app.route("/api/v1/commit/<commit_id>/artifacts/groups", methods=['GET'])
def get_commit_artifact_groups(commit_id):
  """
  What `qa save-artifacts` saved for a commit, in a shared storage or sent to the server, for people: {"files":
  {path in the repository: {"st_size", "md5" or "sha256", "in_git", "groups"}}, "groups", "saved_at", "sent_by",
  "problems"}. As its manifests list them, without reading the files. `in_git`: whether the file is the commit's own,
  unchanged; missing when an older `qa` saved it. Nothing saved, or deleted: no files.
  """
  project_id = request.args.get('project')
  if error := invalid_project(project_id):
    return error
  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)
  ci_commit = find_commit(project_id, commit_id)
  if ci_commit is None:
    return jsonify({"error": f"QA-Board doesn't know the commit {commit_id} of {project_id}.", "reason": Reason.UNKNOWN_COMMIT}), 404
  return jsonify(artifact_groups(ci_commit))


def artifact_groups(ci_commit) -> dict:
  empty = {"files": {}, "groups": [], "saved_at": None, "problems": []}
  if ci_commit.artifacts_deleted:
    return {**empty, "deleted": True}
  try:
    if not ci_commit.artifacts_dir.is_dir():
      return empty
    # commits say where their artifacts are: only our storage is read
    ci_commit.check_artifacts_dir()
    saved = saved_files(ci_commit.artifacts_dir)
  except Exception as e:
    logger.warning("Could not list the artifacts of %s %s: %s", ci_commit.project_id, ci_commit.hexsha, e)
    return {**empty, "problems": [f"Could not read the artifacts: {e}"]}
  if saved["saved_at"] is not None:
    saved["saved_at"] = datetime.datetime.fromtimestamp(saved["saved_at"], datetime.timezone.utc).isoformat()
  # what the runs that ran from them say (data.artifacts)
  return {**saved, "hash": listed_hash(saved["files"]), **(sent_by(ci_commit) if saved["files"] else {})}


# How many of a branch's latest commits we look at to find one with artifacts: the CI of the latest may still be building
MAX_BRANCH_COMMITS = 50


def usable_artifacts(ci_commit) -> dict:
  saved = artifact_groups(ci_commit)
  return saved if saved["files"] else {}


@app.route("/api/v1/project/artifacts", methods=['GET'])
def get_project_artifacts():
  """
  The artifacts of a commit named like people do, `commit`: a sha (or its start), a branch (its latest commit with
  artifacts) or a shared milestone (its label, `#<number>` for any). Default: the project's reference branch.
  {"project", "commit", "branch", "subproject", "url", "hash", "files", "groups", "saved_at", "sent_by"}: files as in
  .../artifacts/groups, each at <server><url>/<path>, but those in a project's bucket (GET /commit/<commit>/artifacts).
  """
  from ..models import Project
  from ..reference_branch import reference_branch_of
  from .compare import find_milestone
  project_id = request.args.get('project') or ''
  if error := invalid_project(project_id):
    return error
  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)

  def absent(message, reason=Reason.NOT_UPLOADED):
    return jsonify({"error": message, "reason": reason}), 404
  project = Project.query.filter(Project.id == project_id).one_or_none()
  if project is None:
    return absent(f"QA-Board doesn't know the project {project_id}.", Reason.UNKNOWN_COMMIT)
  name = (request.args.get('commit') or '').strip() or reference_branch_of(project.data)

  ci_commit, saved = None, {}
  milestone = find_milestone(project_id, name)
  if milestone is not None:
    # it can be another project's commit
    commit_project = milestone.commit_project_id or project_id
    if commit_project != project_id and not is_authorized_user(None, commit_project):
      return forbidden_project(commit_project)
    ci_commit = find_commit(commit_project, milestone.commit_hexsha)
  elif re.fullmatch(r'[0-9a-fA-F]{7,40}', name):
    matches = CiCommit.query.filter(CiCommit.project_id == project_id, id_filter(CiCommit.hexsha, name.lower())).limit(2).all()
    if len(matches) > 1:
      return jsonify({"error": f"Several commits of {project_id} start with {name}: give more of its id."}), 400
    ci_commit = matches[0] if matches else None
  if ci_commit is not None:
    saved = usable_artifacts(ci_commit)
    if not saved:
      what = "were deleted" if ci_commit.artifacts_deleted else "weren't saved"
      return absent(f"The artifacts of {ci_commit.hexsha[:8]} of {ci_commit.project_id} {what}: run `qa save-artifacts` on this commit (the CI usually does).",
                    Reason.DELETED if ci_commit.artifacts_deleted else Reason.NOT_UPLOADED)
  else:
    query = CiCommit.query.filter(CiCommit.project_id == project_id, on_branch(db_session, name, project_id))
    commits = query.order_by(CiCommit.authored_datetime.desc()).limit(MAX_BRANCH_COMMITS).all()
    if not commits:
      return absent(f"{project_id} has no commit, branch or shared milestone named {name} on QA-Board.", Reason.UNKNOWN_COMMIT)
    for ci_commit in commits:
      if saved := usable_artifacts(ci_commit):
        break
    else:
      return absent(f"None of the latest commits of {name} in {project_id} has artifacts: run `qa save-artifacts` in its CI.")
  return jsonify({
    **saved,
    "project": ci_commit.project_id,
    "commit": ci_commit.hexsha,
    "branch": re.sub('^origin/', '', ci_commit.branch) if ci_commit.branch else None,
    "subproject": ci_commit.project.id_relative or "",
    "url": dir_to_url(ci_commit.repo_artifacts_dir),
  })
