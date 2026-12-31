"""
What `qa` and `qaboard.start_run()` send to QA-Board with results: one definition for both (qaboard/api.py,
qaboard/active_run.py), read by the server's POST /api/v1/output/, /batch/ and /commit/ (backend/api/).

No side effects, and nothing read from the current project: callers give what they know (qaboard/config.py).
"""
import os
from pathlib import Path
from typing import Any
from collections.abc import Mapping

from .public_ids import is_public_id


def serialize_path(path: Any) -> str:
  """Paths as the server expects them: linux-style, also from Windows clients"""
  value = path
  if os.name == 'nt':
    from .compat import windows_to_linux_path
    try:
      value = windows_to_linux_path(path)
    except Exception:
      pass
    if issubclass(type(value), Path):
      value = value.as_posix()
  return str(value)


def serialize_paths(data: Any) -> Any:
  """Serialize recursively Path to strings"""
  if issubclass(type(data), Path):
    data = serialize_path(data)
  elif isinstance(data, dict):
    data = {key: serialize_paths(value) for key, value in data.items()}
  elif isinstance(data, list):
    data = [serialize_paths(value) for value in data]
  return data


# Saved with the run's data on the server (outputs.data, like job_options): the collection its input comes from,
# as the batch wrote it (`night/hard@2`, `a/b:night/hard`), the version it resolved to when the batch started, and
# its id. `qa batch` sends them when it creates its runs, nulls for runs of plain inputs (the server then forgets the
# collection of before); `qa run` never sends them.
# `annotations`: those the run used, as it got them, [{id, set, project, labels, description, color, version, region: {type, ...}}]: the one it's
# about first, then those its batch gave it, at most 100. `annotations_used`: {version, digest, count, sets, at} of them all (qaboard/run_annotations.py). What run() can
# read is in the hash of the run's folder, but for them: when they change, `qa batch` does the run again, in its place.
RUN_DATA_FIELDS = ('collection', 'collection_version', 'collection_id', 'annotations', 'annotations_used')


# Where the client saved results: the server chooses the folder of runs that send it their files (qaboard/upload.py)
CLIENT_FOLDERS = ('output_directory', 'artifacts_commit', 'ci_commit_dir', 'commit_ci_dir', 'outputs_commit', 'batch_dir', 'batch_conf_dir')


def results_payload(fields: Mapping[str, Any], *, is_ci: bool, run_context: Mapping[str, Any], commit_id: str | None,
                    commit: Mapping[str, Any], config: Mapping[str, Any] | None, metrics_file: Mapping[str, Any] | None,
                    uploads_files: bool = False, default_branch: str | None = None) -> dict[str, Any]:
  """
  The body of a request that sends results: `fields` (the run, batch or commit), with where it comes from and what
  the server needs to create its commit, batch and project when it doesn't know them.
  - commit: what we know about the commit, as `commit_*` fields (config.commit_data()). Only the date is required.
  - config, metrics_file: the project's qaboard.yaml and metrics file. None when there is none, e.g. a notebook
    outside a project: the project then keeps the configuration it has.
  - default_branch: the repository's default branch (git.default_branch): the server keeps the first it gets, the
    reference of projects whose qaboard.yaml doesn't set project.reference_branch.
  - fields' `public_id`: the run's public id, sent only if it is one (qaboard/public_ids.py)
  - uploads_files: the results aren't in a storage the server reads, their files are sent to it ("storage": "upload").
    The folders of this computer mean nothing to the server: they aren't sent.
  """
  if uploads_files:
    fields = {key: value for key, value in fields.items() if key not in CLIENT_FOLDERS}
  payload: dict[str, Any] = {
    'job_type': 'ci' if is_ci else 'local',
    # where it runs, more precisely: older servers ignore it
    'run_context': dict(run_context),
    'commit_sha': commit_id,
    'git_commit_sha': commit_id, # backward compat for now
    # with some light custom serialization for Path objects
    **serialize_paths(dict(fields)),
    # Will help initialize/update the commit/batch in QA-Board.
    # We send it with every object type, even if it's wasteful: it makes init easier
    **serialize_paths(dict(commit)),
  }
  # The run's public id, chosen here before the server knows the run (qaboard/public_ids.py): new runs take it, runs it
  # knows keep theirs, servers older than it ignore it. Callers send the one the server answered once they have it
  if not is_public_id(payload.get('public_id')):
    payload.pop('public_id', None)
  # top-level fields the server doesn't read go in the run's `data`, that it keeps as they are
  run_data = {key: payload.pop(key) for key in RUN_DATA_FIELDS if key in payload}
  if run_data:
    payload['data'] = {**(payload.get('data') or {}), **run_data}
  if uploads_files:
    payload['storage'] = 'upload'
  if default_branch:
    payload['project_default_branch'] = default_branch
  if config is not None:
    payload['qaboard_config'] = serialize_paths(plain(config))
    payload['qaboard_metrics'] = metrics_file
  return payload


def sent_input_metadata(metadata: Mapping[str, Any]) -> dict[str, Any]:
  """
  What we send of an input's metadata (`input_metadata`): the entrypoint's metadata() for `qa run`, start_run(metadata=)
  and `qa upload --metadata`. `qa inputs add` sends the same before any run (the server merges it). Keys that start with "_" only filter batches, and the input's paths are sent already.
  The server keeps the metadata with the input, for all its runs, and replaces what it had: nothing is sent when empty.
  """
  return {key: value for key, value in metadata.items() if not str(key).startswith('_') and key not in ('input_path', 'rel_input_path')}


def plain(value: Any) -> Any:
  """A copy with plain dicts and lists: configurations are read-only for us"""
  if isinstance(value, Mapping):
    return {key: plain(v) for key, v in value.items()}
  if isinstance(value, (list, tuple)):
    return [plain(v) for v in value]
  return value
