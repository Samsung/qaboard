"""
Tests for the files runs send over HTTP: backend/uploads.py, and its endpoints in backend/api/outputs.py.
"""
import hashlib
import importlib.util
import io
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend import config, uploads
from backend.uploads import UploadError, save_file

COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
def upload_root(tmp_path, monkeypatch):
  root = tmp_path / "uploads"
  root.mkdir()
  monkeypatch.setattr(config, "upload_root", root)
  monkeypatch.setattr(config, "upload_min_free_space", 0)
  return root


@pytest.fixture
def run_dir(upload_root):
  directory = run_dir_of()
  directory.mkdir(parents=True)
  return directory


def run_dir_of(project="group/repo", commit=COMMIT, batch="default", platform="linux", configurations=(), extra_parameters=None, input_path="input", database="/datasets"):
  return uploads.run_dir(project, commit, batch, platform, list(configurations), extra_parameters or {}, input_path, database=database)


def send(run_dir, path, content: bytes, **kwargs):
  return save_file(run_dir, path, io.BytesIO(content), len(content), **kwargs)


# --- where files go ----------------------------------------------------------------------------------------------
def test_disabled_without_a_root(monkeypatch):
  monkeypatch.setattr(config, "upload_root", None)
  assert not uploads.enabled()
  assert uploads.project_of("/uploads/group/repo/-/01/23") is None


def test_run_dir_layout(upload_root):
  directory = run_dir_of(input_path="unit-tests")
  assert directory.parent.parent == upload_root / "group/repo/-/01/23456789abcdef0123456789abcdef01234567/output"
  assert directory.name == "unit-tests"
  labelled = run_dir_of("group/repo/sub", batch="nightly")
  assert labelled.is_relative_to(upload_root / "group/repo/sub/-/01/23456789abcdef0123456789abcdef01234567/output/nightly")


def test_runs_that_differ_have_their_own_folder(upload_root):
  runs = [
    {}, {"input_path": "Input"}, {"input_path": "in/put"}, {"input_path": "in-put"}, {"input_path": "input.jpg"}, {"input_path": "v1.2"}, {"input_path": "v1.3"},
    {"platform": "windows"}, {"configurations": ["O3"]}, {"configurations": ["o3"]}, {"configurations": [{"lr": 0.1}]},
    {"extra_parameters": {"seed": 1}}, {"extra_parameters": {"forwarded_args": ["-v"]}}, {"batch": "nightly"}, {"batch": "Nightly"},
    {"commit": "f" * 40}, {"commit": "<local:alice>"}, {"commit": "<local:bob>"}, {"project": "group/other"},
    {"database": "/other-datasets"},
  ]
  directories = [run_dir_of(**run) for run in runs]
  assert len(set(directories)) == len(runs)
  assert run_dir_of() == run_dir_of()


def test_run_dir_without_a_git_commit(upload_root):
  directory = run_dir_of(commit="<local:alice>")
  assert directory.is_relative_to(upload_root / "group/repo/-/local")


HOSTILE = ["..", ".", "../../../../../../victim/secret/-", "/etc", "a/../../b", "", "-", "\\..\\..", "..%2f..", "." * 70, "../" * 40]


@pytest.mark.parametrize("field", ["input_path", "batch", "platform", "commit", "configurations", "extra_parameters"])
@pytest.mark.parametrize("value", HOSTILE)
def test_nothing_a_client_says_about_a_run_leads_elsewhere(upload_root, field, value):
  value = {"configurations": [value], "extra_parameters": {value: value}}.get(field, value)
  directory = run_dir_of(**{field: value})
  runs = upload_root / "group/repo/-"
  assert os.path.normpath(directory) == str(directory)
  assert directory.is_relative_to(runs) and len(directory.relative_to(runs).parts) >= 4
  assert ".." not in directory.parts and "." not in directory.parts
  assert uploads.is_run_dir(directory, "group/repo") and not uploads.is_run_dir(directory, "victim/secret")


def test_is_run_dir(upload_root):
  runs = upload_root / "group/repo/-"
  assert uploads.is_run_dir(runs / "01/23/output/a/b", "group/repo")
  for directory in (runs, upload_root, upload_root / "group/repo", runs / "../../../victim/secret/-/01", f"{runs}/01/../../../../x", "/etc", "", None,
                    upload_root / "victim/secret/-/01/23/output/a/b"):
    assert not uploads.is_run_dir(directory, "group/repo"), directory
  assert not uploads.is_run_dir(runs / "01", "")
  assert not uploads.is_run_dir(upload_root / "a/-/b/-/01", "a/-/b")


@pytest.mark.parametrize("project", ["group/repo", "group/repo/sub/project", "solo"])
def test_project_of_reads_the_project_from_a_run_file(upload_root, project):
  path = run_dir_of(project) / "plots" / "loss.png"
  assert uploads.project_of(str(path)) == (str(upload_root / project), project)


def test_project_of_other_paths(upload_root):
  assert uploads.project_of(str(upload_root / "group/repo")) is None        # a project's folder, without runs
  assert uploads.project_of(str(upload_root)) is None
  assert uploads.project_of("/elsewhere/group/repo/-/01/23") is None
  # a sub-project can't be mistaken for a commit's folder: the first "-" ends the project
  assert uploads.project_of(str(upload_root / "group/repo/-/ab/-/x"))[1] == "group/repo"


def test_storage_settings_that_say_upload():
  # one definition for `qa` and the server (qaboard/conventions.py)
  from qaboard.conventions import sends_files, storage_setting
  assert sends_files({"storage": "upload"}) and sends_files({"ci_root": " Upload "}) and sends_files(None) and sends_files({})
  assert sends_files({"storage": "/mnt/qaboard"}, qa_storage="upload")
  assert storage_setting({"storage": "/a", "ci_root": "/b"}) == "/b"
  # how long results are kept isn't where they are
  assert sends_files({"storage": {"garbage": {"after": "1month"}}})
  assert not sends_files({"storage": {"garbage": {"after": "1month"}, "linux": "/mnt/qaboard"}})
  for settings in ({"storage": "/mnt/upload"}, {"storage": {"linux": "upload"}}):
    assert not sends_files(settings)


def test_projects_with_a_dash_folder_are_not_supported():
  assert uploads.supports_project("group/repo-name/sub-project")
  assert not uploads.supports_project("group/-/repo")


# --- which paths clients can name ---------------------------------------------------------------------------------
@pytest.mark.parametrize("path", [
  "", "/etc/passwd", "../other-run/log.txt", "a/../../b", "a//b", "a/./b", "a/", "a\\b", "a\0b",
  "x" * 2000, "a/" + "x" * 300, ".qaboard-upload-1234", "plots/.qaboard-upload-1234",
])
def test_refused_paths(path):
  with pytest.raises(UploadError) as e:
    uploads.clean_path(path)
  assert e.value.status == 400 and e.value.reason == "invalid_path"


@pytest.mark.parametrize("path", ["log.txt", "plots/loss.png", "a b/é.txt", ".hidden", "deep/er/and/deeper.bin"])
def test_accepted_paths(path):
  assert str(uploads.clean_path(path)) == path


# --- saving files -------------------------------------------------------------------------------------------------
def test_save_replaces_the_file(run_dir):
  assert send(run_dir, "plots/loss.json", b"first") == 5
  assert send(run_dir, "plots/loss.json", b"second!") == 7
  assert (run_dir / "plots/loss.json").read_bytes() == b"second!"
  assert [p.name for p in (run_dir / "plots").iterdir()] == ["loss.json"]   # no temporary file left


def test_save_checks_the_digest(run_dir):
  send(run_dir, "a.bin", b"kept")
  assert send(run_dir, "b.bin", b"data", sha256=hashlib.sha256(b"data").hexdigest().upper()) == 4
  with pytest.raises(UploadError) as e:
    send(run_dir, "a.bin", b"corrupted", sha256=hashlib.sha256(b"other").hexdigest())
  assert e.value.status == 422 and e.value.reason == "digest_mismatch"
  # the previous file is still there, and nothing else
  assert (run_dir / "a.bin").read_bytes() == b"kept"
  assert sorted(p.name for p in run_dir.iterdir()) == ["a.bin", "b.bin"]


def test_save_refuses_incomplete_uploads(run_dir):
  with pytest.raises(UploadError) as e:
    save_file(run_dir, "a.bin", io.BytesIO(b"short"), 100)
  assert e.value.reason == "incomplete"
  assert list(run_dir.iterdir()) == []


def test_save_ignores_what_follows_the_declared_size(run_dir):
  save_file(run_dir, "a.bin", io.BytesIO(b"0123456789"), 4)
  assert (run_dir / "a.bin").read_bytes() == b"0123"


def test_save_refuses_large_files(run_dir, monkeypatch):
  monkeypatch.setattr(config, "upload_max_file_size", 10)
  with pytest.raises(UploadError) as e:
    send(run_dir, "a.bin", b"x" * 11)
  assert e.value.status == 413 and e.value.details == {"max_file_size": 10}
  send(run_dir, "log.txt", b"x" * 8, offset=0)
  with pytest.raises(UploadError) as e:
    send(run_dir, "log.txt", b"x" * 3, offset=8)
  assert e.value.status == 413


def test_files_too_large_say_what_to_do_on_this_server(monkeypatch):
  from backend import storage
  from backend.uploads import too_large_message
  monkeypatch.setattr(config, "upload_max_file_size", 1024 ** 3)
  monkeypatch.setenv('QABOARD_URL', 'https://qa.example.com')
  monkeypatch.delenv('QABOARD_PROJECT_BUCKETS', raising=False)
  size, shared = 3 * 1024 ** 3 // 2, "in a storage shared with the server"
  for has_shared_storage in (True, False):
    monkeypatch.setattr(storage, 'shared_folders', lambda: has_shared_storage)
    said = too_large_message('core.1', size)
    assert said.startswith("core.1 is 1.5 GB: this server takes files up to 1 GB, so it wasn't kept.")
    assert "remove it or write it outside the run's folder" in said
    assert "a project owner can connect the project's own bucket (https://qa.example.com/docs/storage/buckets)" in said
    assert (shared in said) is has_shared_storage and said.endswith("or QA-Board's administrators can raise QABOARD_UPLOAD_MAX_FILE_MB.")
  for policy in ('admins', 'off'):
    monkeypatch.setenv('QABOARD_PROJECT_BUCKETS', policy)
    said = too_large_message('core.1', size)
    assert "own bucket" not in said and "If it belongs with the results, QA-Board's administrators can raise" in said
  monkeypatch.delenv('QABOARD_PROJECT_BUCKETS')
  # the server keeps logs also with a bucket; artifacts are chosen in qaboard.yaml; older qa send through us what goes to a bucket
  assert "own bucket" not in too_large_message('log.txt', size) and "Write less in it" in too_large_message('log.txt', size)
  assert "leave it out of `artifacts` in qaboard.yaml" in too_large_message('build/tool', size, artifact=True)
  assert "pip install -U qaboard" in too_large_message('core.1', size, relayed=True)


def test_save_refuses_when_the_disk_is_full(run_dir, monkeypatch):
  monkeypatch.setattr(config, "upload_min_free_space", 10 ** 18)
  with pytest.raises(UploadError) as e:
    send(run_dir, "a.bin", b"x")
  assert e.value.status == 507


def test_a_file_cant_replace_a_folder_or_be_under_a_file(run_dir):
  send(run_dir, "plots/loss.json", b"{}")
  for path in ("plots", "plots/loss.json/nested.txt"):
    with pytest.raises(UploadError) as e:
      send(run_dir, path, b"x")
    assert e.value.status == 409 and e.value.reason == "path_conflict"
  assert (run_dir / "plots/loss.json").read_bytes() == b"{}"


def test_symlinks_dont_take_files_out_of_the_run(run_dir, tmp_path):
  outside = tmp_path / "outside"
  outside.mkdir()
  (run_dir / "link").symlink_to(outside)
  with pytest.raises(UploadError) as e:
    send(run_dir, "link/stolen.txt", b"x")
  assert e.value.reason == "invalid_path"
  assert list(outside.iterdir()) == []
  # a link named like the file is replaced, not followed
  (outside / "target.txt").write_text("untouched")
  (run_dir / "file.txt").symlink_to(outside / "target.txt")
  send(run_dir, "file.txt", b"new")
  assert (outside / "target.txt").read_text() == "untouched"
  assert not (run_dir / "file.txt").is_symlink() and (run_dir / "file.txt").read_bytes() == b"new"
  # and never appended through
  (run_dir / "log.txt").symlink_to(outside / "target.txt")
  with pytest.raises((UploadError, OSError)):
    send(run_dir, "log.txt", b"more", offset=9)
  assert (outside / "target.txt").read_text() == "untouched"


def test_commits_that_start_alike_have_their_own_folders(upload_root):
  # anyone who can send results creates commits: one named like another's first characters must not share its runs
  twin = COMMIT[:16] + "f" * 24
  assert run_dir_of(commit=twin) != run_dir_of()
  assert uploads.commit_artifacts_dir("group/repo", twin) != uploads.commit_artifacts_dir("group/repo", COMMIT)
  # artifacts saved before, in folders named by 16 characters, are still theirs
  assert uploads.is_commit_artifacts_dir(upload_root / "group/repo/-/01/23456789abcdef/artifacts", "group/repo")


def test_names_that_look_hashed_arent_the_folders_of_other_names(upload_root):
  hashed = uploads.folder_name("A/b")
  assert hashed.startswith("a-b-") and len(hashed) == len("a-b-") + uploads.HASH_LENGTH
  assert uploads.folder_name(hashed) != hashed
  assert run_dir_of(input_path=hashed) != run_dir_of(input_path="A/b")
  assert run_dir_of(batch=hashed) != run_dir_of(batch="A/b")
  assert uploads.folder_name("a-b-1f2e3d4c") != "a-b-1f2e3d4c"
  # names without a hash stay readable
  assert uploads.folder_name("unit-tests") == "unit-tests"


def test_symlinks_dont_create_folders_out_of_the_run(run_dir, tmp_path):
  outside = tmp_path / "outside"
  outside.mkdir()
  (run_dir / "link").symlink_to(outside)
  with pytest.raises(UploadError) as e:
    send(run_dir, "link/a/b/stolen.txt", b"x")
  assert e.value.reason == "invalid_path"
  assert list(outside.iterdir()) == []


def test_append_interrupted_leaves_the_file_as_it_was(run_dir):
  class Broken(io.BytesIO):
    def read(self, size=-1):
      if self.tell() >= 2:
        raise OSError("the client went away")
      return super().read(2)
  send(run_dir, "log.txt", b"one\n")
  with pytest.raises(OSError):
    save_file(run_dir, "log.txt", Broken(b"two\n"), 4, offset=4)
  assert (run_dir / "log.txt").read_bytes() == b"one\n"


def test_authorize_upload(outputs_api, dummy_app):
  """What nginx asks before it receives a file: only who may send results"""
  from flask import g
  def ask(actor):
    with dummy_app.test_request_context("/api/v1/uploads/authorize", method="PUT"):
      g.actor = actor
      response = outputs_api.authorize_upload()
    return response[1] if isinstance(response, tuple) else 200
  assert ask(None) == 401
  assert ask(SimpleNamespace(user=None, token=None)) == 401
  scopes = lambda *names: SimpleNamespace(user="u", token="t", has_scope=lambda scope: scope in names)
  assert ask(scopes("read")) == 403
  assert ask(scopes("ingest")) == 204
  assert ask(SimpleNamespace(user="u", token=None)) == 204


def test_authorize_upload_never_accepts_a_file_nginx_didnt_receive(outputs_api, dummy_app):
  """@qaboard_upload_refused answers the client with this: a 204 would mean its file is saved (snippets/qaboard-files-server.conf)"""
  from flask import g
  def ask(actor):
    with dummy_app.test_request_context("/api/v1/uploads/authorize", method="PUT", environ_base={"QABOARD_UPLOAD_REFUSED": "1"}):
      g.actor = actor
      response, status, *_ = outputs_api.authorize_upload()
      return status, response.get_json()["reason"]
  assert ask(SimpleNamespace(user="u", token=None)) == (503, "unavailable")
  assert ask(None) == (401, "login_required")


def test_authorize_upload_tells_nginx_it_checked(outputs_api, dummy_app):
  """nginx passes the header of the answer on with the file (snippets/qaboard-uploads-auth.conf)"""
  from flask import g
  with dummy_app.test_request_context("/api/v1/uploads/authorize", method="PUT"):
    g.actor = SimpleNamespace(user="u", token=None)
    _, status, headers = outputs_api.authorize_upload()
  assert status == 204 and headers == {"X-QABoard-Upload-Checked": "1"}
  with dummy_app.test_request_context("/api/v1/uploads/authorize", method="PUT"):
    g.actor = None
    assert len(outputs_api.authorize_upload()) == 2


UWSGI = {"uwsgi.version": b"2.0.28"}


@pytest.mark.parametrize("environ, refused", [
  # through nginx: refused unless it checked the token first
  (UWSGI, True),
  ({**UWSGI, "QABOARD_UPLOAD_CHECKED": ""}, True),  # without snippets/qaboard-files-server.conf
  ({**UWSGI, "QABOARD_UPLOAD_CHECKED": "1"}, False),
  # `flask run` on its own
  ({}, False),
])
def test_uploads_nginx_didnt_check_are_refused(outputs_api, dummy_app, upload_root, environ, refused):
  start(outputs_api, dummy_app)
  directory = Path(outputs_api.test_output.output_dir_override)
  with dummy_app.test_request_context("/api/v1/output/7/files/a.txt", method="PUT", data=b"x", environ_base=environ):
    response = outputs_api.upload_output_file(7, "a.txt")
  response, status = response if isinstance(response, tuple) else (response, 200)
  if refused:
    assert status == 500 and response.get_json()["reason"] == "proxy_misconfigured"
    assert "snippets/qaboard-files-server.conf" in response.get_json()["error"]
    assert not (directory / "a.txt").exists()
  else:
    assert status == 200 and (directory / "a.txt").read_bytes() == b"x"


def test_every_upload_endpoint_needs_nginx_to_check_it():
  """The endpoints behind snippets/qaboard-uploads-auth.conf (services/nginx/conf.d/qaboard.conf)"""
  import ast
  api = Path(__file__).parent.parent / "backend" / "api"
  for file, function in [("outputs.py", "upload_output_file"), ("commit_artifacts.py", "upload_commit_artifact"), ("batch.py", "append_submission_log")]:
    tree = ast.parse((api / file).read_text())
    body = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function).body
    # the first thing it does, after its docstring
    first = body[1] if isinstance(body[0], ast.Expr) else body[0]
    assert "uploads.unchecked_by_proxy(request.environ)" in ast.unparse(first), (file, function)


def test_append(run_dir):
  assert send(run_dir, "log.txt", b"one\n", offset=0) == 4
  assert send(run_dir, "log.txt", b"two\n", offset=4) == 8
  assert (run_dir / "log.txt").read_bytes() == b"one\ntwo\n"


@pytest.mark.parametrize("offset", [0, 2, 100])
def test_append_at_the_wrong_offset_says_the_size(run_dir, offset):
  send(run_dir, "log.txt", b"one\n")
  with pytest.raises(UploadError) as e:
    send(run_dir, "log.txt", b"two\n", offset=offset)
  assert e.value.status == 409 and e.value.details == {"size": 4}
  assert (run_dir / "log.txt").read_bytes() == b"one\n"


def test_append_to_a_file_removed_while_it_waited_is_refused(run_dir, monkeypatch):
  """The file moved to the run's bucket (backend/bucket_moves.py) while the append waited for its lock: nothing is lost"""
  send(run_dir, "log.txt", b"one\n")
  flock = uploads.fcntl.flock

  def moved_meanwhile(f, operation):
    os.unlink(run_dir / "log.txt")
    flock(f, operation)

  monkeypatch.setattr(uploads.fcntl, "flock", moved_meanwhile)
  with pytest.raises(UploadError) as e:
    send(run_dir, "log.txt", b"two\n", offset=4)
  assert e.value.status == 409 and e.value.reason == 'offset_mismatch' and e.value.details == {"size": 0}


def test_append_that_fails_leaves_the_file_as_it_was(run_dir):
  send(run_dir, "log.txt", b"one\n")
  with pytest.raises(UploadError):
    send(run_dir, "log.txt", b"two\n", offset=4, sha256="0" * 64)
  with pytest.raises(UploadError):
    save_file(run_dir, "log.txt", io.BytesIO(b"tw"), 10, offset=4)
  assert (run_dir / "log.txt").read_bytes() == b"one\n"


def test_clean_run_dir(run_dir, upload_root, tmp_path):
  send(run_dir, "a.txt", b"x")
  send(run_dir, "plots/b.txt", b"x")
  outside = tmp_path / "outside"
  outside.mkdir()
  (outside / "kept.txt").write_text("kept")
  (run_dir / "link").symlink_to(outside)
  uploads.clean_run_dir(run_dir, "group/repo")
  assert run_dir.is_dir() and list(run_dir.iterdir()) == []
  assert (outside / "kept.txt").exists()
  uploads.clean_run_dir(run_dir / "missing", "group/repo")


def test_clean_only_the_projects_own_run_folders(run_dir, upload_root, tmp_path):
  send(run_dir, "kept.txt", b"x")
  victim = run_dir_of("victim/secret")
  victim.mkdir(parents=True)
  (victim / "kept.txt").write_text("kept")
  outside = tmp_path / "outside"
  outside.mkdir()
  (outside / "kept.txt").write_text("kept")
  runs = upload_root / "group/repo/-"
  (runs / "link").symlink_to(victim)
  for directory, project in [
    (victim, "group/repo"), (run_dir, "victim/secret"), (outside, "group/repo"), (upload_root, "group/repo"), (runs, "group/repo"),
    (runs / "../../../victim/secret/-" / victim.relative_to(upload_root / "victim/secret/-"), "group/repo"),
    (runs / "link", "group/repo"),   # a symlink out of the project's runs
  ]:
    uploads.clean_run_dir(Path(directory), project)
  assert (victim / "kept.txt").exists() and (outside / "kept.txt").exists() and (run_dir / "kept.txt").exists()


# --- the API ------------------------------------------------------------------------------------------------------
@pytest.fixture
def outputs_api(monkeypatch, upload_root):
  """The real backend/api/outputs.py, with one run of group/repo"""
  models = sys.modules['backend.models']
  for name in ("TestInput", "CiCommit", "Output"):
    monkeypatch.setattr(models, name, MagicMock(), raising=False)
  path = Path(__file__).parent.parent / "backend" / "api" / "outputs.py"
  spec = importlib.util.spec_from_file_location("backend.api._outputs_uploads_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  module.required_tokens = []
  # like the real one: files are sent with a token, others without unless a test says so
  module.token_user = None
  def ingest_access(project_id, require_token=False):
    module.required_tokens.append(require_token)
    return ({"user_id": 1, "user_name": "ci"} if require_token else module.token_user), None
  monkeypatch.setattr(module, "ingest_access", ingest_access)
  monkeypatch.setattr(module, "hidden_refusal", lambda project_id, not_found: None)
  monkeypatch.setattr(module, "invalid_project", lambda project_id: None)
  ci_commit = module.CiCommit.get_or_create.return_value
  ci_commit.project.latest_output_datetime = None
  ci_commit.latest_output_datetime = None
  ci_commit.project_id = "group/repo"
  ci_commit.hexsha = COMMIT
  ci_commit.get_or_create_batch.return_value.label = "default"
  output = SimpleNamespace(
    id=7, batch_id=3, data={}, deleted=False, is_failed=False, is_pending=False, is_running=False, metrics={},
    output_dir_override=None, storage_url=None, batch=SimpleNamespace(ci_commit=ci_commit), queued_at=None,
    started_at=None,
  )
  output.to_dict = lambda: {"id": output.id, "output_dir": output.output_dir_override}
  output.set_status = lambda is_pending, is_running, **kwargs: output.__dict__.update(is_pending=bool(is_pending or is_running), is_running=bool(is_running))
  module.Output.get_or_create.return_value = output
  module.Output.query.filter.return_value.one.return_value = output
  module.Output.query.filter.return_value.one_or_none.return_value = output
  module.test_output = output
  return module


def start(outputs_api, dummy_app, **data):
  body = {
    "git_commit_sha": COMMIT, "project": "group/repo", "batch_label": "default", "job_type": "ci",
    "user": "ci", "platform": "linux", "configurations": [], "extra_parameters": {},
    "input_path": "input", "database": "/datasets", "storage": "upload", "is_pending": True, "is_running": True,
    **data,
  }
  with dummy_app.test_request_context("/api/v1/output/", method="POST", json=body):
    response = outputs_api.new_output_webhook()
  return response if isinstance(response, tuple) else (response, 200)


def put(outputs_api, dummy_app, path, content=b"data", query="", headers=None, output_id=7):
  with dummy_app.test_request_context(f"/api/v1/output/{output_id}/files/{path}{query}", method="PUT", data=content, headers=headers or {}):
    response = outputs_api.upload_output_file(output_id, path)
  response, status = response if isinstance(response, tuple) else (response, 200)
  return response.get_json(), status


def test_run_that_uploads_gets_its_folder_from_the_server(outputs_api, dummy_app, upload_root):
  # what the client says about folders is ignored
  response, status = start(outputs_api, dummy_app, output_directory="/etc", artifacts_commit="/etc")
  assert status == 200
  directory = Path(response.get_json()["output_dir"])
  assert directory == run_dir_of() and uploads.is_run_dir(directory, "group/repo")
  assert outputs_api.test_output.data["uploads_files"] is True
  assert outputs_api.CiCommit.get_or_create.return_value.commit_dir_override is None


def test_uploads_always_need_a_token(outputs_api, dummy_app):
  start(outputs_api, dummy_app)
  put(outputs_api, dummy_app, "log.txt")
  assert outputs_api.required_tokens == [True, True]
  # runs saved in a shared storage: what ingest.auth says
  start(outputs_api, dummy_app, storage=None, output_directory=None)
  assert outputs_api.required_tokens[-1] is False


def test_uploads_need_the_server_to_accept_them(outputs_api, dummy_app, monkeypatch):
  monkeypatch.setattr(config, "upload_root", None)
  response, status = start(outputs_api, dummy_app)
  assert status == 400 and response.get_json()["reason"] == "uploads_disabled"
  body, status = put(outputs_api, dummy_app, "log.txt")
  assert status == 400 and body["reason"] == "uploads_disabled"


def test_servers_without_a_shared_storage_only_take_uploads(outputs_api, dummy_app, upload_root, monkeypatch):
  """storage.shared_folders off: a run that says where its files are is told to send them"""
  monkeypatch.setattr(outputs_api, "shared_folders", lambda: False)
  response, status = start(outputs_api, dummy_app, storage=None, output_directory="/algo/group/repo/x")
  assert status == 400 and response.get_json()["reason"] == "no_shared_storage"
  assert "storage: upload" in response.get_json()["error"]
  # runs that upload, and clients that name no folder, are taken as before
  assert start(outputs_api, dummy_app, output_directory="/etc")[1] == 200
  response, _ = start(outputs_api, dummy_app, storage=None, output_directory=None)
  assert (response.get_json() or {}).get("reason") != "no_shared_storage"


def test_starting_again_removes_the_previous_files(outputs_api, dummy_app, upload_root):
  start(outputs_api, dummy_app)
  assert put(outputs_api, dummy_app, "plots/a.png") == ({"path": "plots/a.png", "size": 4}, 200)
  directory = Path(outputs_api.test_output.output_dir_override)
  # the end of the run, `qa batch` saying it's pending again, a run that continues: the files stay
  start(outputs_api, dummy_app, is_pending=False, is_running=False)
  start(outputs_api, dummy_app, is_pending=True, is_running=False)
  start(outputs_api, dummy_app, keep_previous=True)
  assert (directory / "plots/a.png").exists()
  start(outputs_api, dummy_app)
  assert directory.is_dir() and list(directory.iterdir()) == []


def test_put_saves_appends_and_checks(outputs_api, dummy_app):
  start(outputs_api, dummy_app)
  directory = Path(outputs_api.test_output.output_dir_override)
  assert put(outputs_api, dummy_app, "log.txt", b"one\n", "?offset=0")[0] == {"path": "log.txt", "size": 4}
  assert put(outputs_api, dummy_app, "log.txt", b"two\n", "?offset=4")[0]["size"] == 8
  body, status = put(outputs_api, dummy_app, "log.txt", b"three\n", "?offset=4")
  assert status == 409 and body["reason"] == "offset_mismatch" and body["size"] == 8
  assert (directory / "log.txt").read_bytes() == b"one\ntwo\n"
  body, status = put(outputs_api, dummy_app, "a.bin", b"data", headers={"X-Content-SHA256": "0" * 64})
  assert status == 422 and body["reason"] == "digest_mismatch"
  assert put(outputs_api, dummy_app, "../a.bin")[1] == 400
  assert put(outputs_api, dummy_app, "log.txt", query="?offset=abc")[1] == 400


def a_batch_token(batch="default", commit=COMMIT, **data):
  return SimpleNamespace(kind="batch", data={"command_id": "c0ffee00-1", "project": "group/repo", "commit": commit, "batch": batch, **data})


def test_batch_tokens_only_send_their_batchs_runs(outputs_api, dummy_app):
  """The token of a batch QA-Board started (tokens.mint_for_batch) can't reach other batches' runs"""
  from flask import g
  outputs_api.test_output.batch.label = "default"
  def as_token(token, call):
    with dummy_app.test_request_context("/"):
      g.actor = SimpleNamespace(user="alice", token=token)
      return call()
  start(outputs_api, dummy_app)
  # its own batch
  own = a_batch_token()
  assert as_token(own, lambda: start(outputs_api, dummy_app))[1] == 200
  assert as_token(own, lambda: put(outputs_api, dummy_app, "log.txt"))[1] == 200
  # another batch, another commit
  for token in (a_batch_token("nightly"), a_batch_token(commit="f" * 40)):
    response, status = as_token(token, lambda: start(outputs_api, dummy_app))
    assert status == 403 and response.get_json()["reason"] == "batch_token_limited"
    body, status = as_token(token, lambda: put(outputs_api, dummy_app, "log.txt"))
    assert status == 403 and body["reason"] == "batch_token_limited" and "token of a batch" in body["error"]
  # other tokens: as before
  assert as_token(SimpleNamespace(kind="personal", data={}), lambda: put(outputs_api, dummy_app, "log.txt"))[1] == 200


def test_authorize_upload_with_a_batch_token(outputs_api, dummy_app):
  """nginx says which URL (QABOARD_ORIGINAL_URI): a batch token only sends its own batch's files"""
  from flask import g
  outputs_api.test_output.batch.label = "default"
  def ask(token, uri):
    environ = {"QABOARD_ORIGINAL_URI": uri} if uri is not None else {}
    with dummy_app.test_request_context("/api/v1/uploads/authorize", method="PUT", environ_base=environ):
      g.actor = SimpleNamespace(user="u", token=token, has_scope=lambda scope: True)
      response = outputs_api.authorize_upload()
    if isinstance(response, tuple) and response[1] == 403:
      assert response[0].get_json()["reason"] == "batch_token_limited"
    return response[1] if isinstance(response, tuple) else 200
  own, other = a_batch_token(), a_batch_token("nightly")
  assert ask(own, "/api/v1/output/7/files/log.txt?offset=4") == 204
  assert ask(other, "/api/v1/output/7/files/log.txt") == 403
  # runs named by their public id (with api.hide_integer_ids, `qa` knows no other)
  assert ask(own, "/api/v1/output/flvzxwr6rjpi3hw4/files/log.txt") == 204
  assert ask(other, "/api/v1/output/flvzxwr6rjpi3hw4/files/log.txt") == 403
  # artifacts: only `qa save-artifacts` sends them
  assert ask(own, f"/api/v1/commit/{COMMIT}/artifacts/files/qaboard.yaml?project=group/repo") == 403
  # its own log only (tokens.batch_token_for)
  with_log = a_batch_token(log_dir="/logs/x")
  with_log.projects = ["group/repo"]
  assert ask(with_log, "/api/v1/batch/submissions/c0ffee00-1/log?offset=0") == 204
  assert ask(with_log, "/api/v1/batch/submissions/c0ffee00-2/log?offset=0") == 403
  # nginx says the path it routes ($uri: decoded, `..` resolved, no query), file names may have `?` or `#`
  assert ask(own, "/api/v1/output/7/files/a?b#c.txt") == 204
  assert ask(own, "/api/v1/output/7/files/sub\nname") == 204
  assert ask(other, "/api/v1/output/7/files/a?b#c.txt") == 403
  assert ask(with_log, "/api/v1/batch/submissions/c0ffee00-1/log") == 204
  assert ask(with_log, "/api/v1/batch/submissions/c0ffee00-2/log") == 403
  assert ask(own, "/api/v1/output/x/files/a") == 403
  # nginx didn't say
  assert ask(own, None) == 403
  # other tokens don't depend on the URL
  assert ask("t", None) == 204


def test_put_only_for_running_runs_that_upload(outputs_api, dummy_app):
  start(outputs_api, dummy_app)
  start(outputs_api, dummy_app, is_pending=False, is_running=False)
  body, status = put(outputs_api, dummy_app, "late.txt")
  assert status == 409 and body["reason"] == "not_running"
  # a run saved in a shared storage
  outputs_api.test_output.is_pending = True
  outputs_api.test_output.output_dir_override = "/mnt/storage/group/repo/output"
  body, status = put(outputs_api, dummy_app, "a.txt")
  assert status == 409 and body["reason"] == "not_uploaded"
  assert not os.path.exists("/mnt/storage/group/repo/output/a.txt")


def test_hostile_runs_stay_in_their_projects_folder(outputs_api, dummy_app, upload_root):
  victim = run_dir_of("victim/secret")
  victim.mkdir(parents=True)
  (victim / "kept.txt").write_text("kept")
  # the review's attack: an input that climbs to another project's runs, with is_running so that the folder is emptied
  for attack in ({"input_path": "../../../../../../../victim/secret/-"}, {"input_path": "../" * 12}, {"platform": ".."}, {"batch_label": "../../.."}):
    response, status = start(outputs_api, dummy_app, **attack)
    assert status == 200
    directory = Path(response.get_json()["output_dir"])
    assert uploads.is_run_dir(directory, "group/repo") and os.path.normpath(directory) == str(directory)
    assert put(outputs_api, dummy_app, "kept.txt", b"pwned")[1] == 200
    assert (victim / "kept.txt").read_text() == "kept"
    assert (directory / "kept.txt").read_bytes() == b"pwned"


def test_the_database_cant_send_files_elsewhere(outputs_api, dummy_app, upload_root, tmp_path):
  """Other clients say where they saved their runs: a PUT only writes in a folder we could have chosen for the project"""
  start(outputs_api, dummy_app)
  victim = run_dir_of("victim/secret")
  victim.mkdir(parents=True)
  own = Path(outputs_api.test_output.output_dir_override)
  for directory in (victim, f"{own}/../../../../../../../victim/secret/-/x", tmp_path / "elsewhere", upload_root, f"{upload_root}/../outside"):
    outputs_api.test_output.output_dir_override = str(directory)
    body, status = put(outputs_api, dummy_app, "a.txt")
    assert (status, body["reason"]) == (409, "not_uploaded"), directory
  assert list(victim.iterdir()) == []
  # nor a run that didn't say it uploads, even in a folder of its project
  outputs_api.test_output.output_dir_override = str(own)
  outputs_api.test_output.data.pop("uploads_files")
  assert put(outputs_api, dummy_app, "a.txt")[0]["reason"] == "not_uploaded"


def test_clients_cant_say_their_results_are_in_the_uploads_folders(outputs_api, dummy_app, upload_root, monkeypatch):
  monkeypatch.setattr(outputs_api, "check_storage_path", lambda path: path)
  victim = run_dir_of("victim/secret")
  monkeypatch.setattr(outputs_api, "all_project_ids", lambda: ["victim/secret", "group/repo"])
  # nor above them: deleting the run would delete all the project's uploaded runs
  for directory in (victim, f"{upload_root}/x/../victim/secret/-/01", upload_root / "victim/secret", upload_root / "victim", upload_root, upload_root.parent):
    response, status = start(outputs_api, dummy_app, storage=None, output_directory=str(directory))
    assert status == 400 and response.get_json()["reason"] == "uploads_folder", directory
    response, status = start(outputs_api, dummy_app, storage=None, output_directory="/mnt/storage/x", artifacts_commit=str(directory))
    assert status == 400 and response.get_json()["reason"] == "uploads_folder", directory
  # through a symlink too
  (upload_root / "victim/secret").mkdir(parents=True)
  link = upload_root.parent / "link"
  link.symlink_to(upload_root / "victim", target_is_directory=True)
  for directory in (link, link / "secret"):
    response, status = start(outputs_api, dummy_app, storage=None, output_directory=str(directory))
    assert status == 400, directory
  response, status = start(outputs_api, dummy_app, storage=None, output_directory="/mnt/storage/group/repo/01/23/output/x")
  assert status == 200 and "uploads_files" not in outputs_api.test_output.data
  # the uploads folder can also be a storage that runs write to directly, like the quickstart's
  for directory in (upload_root / "group/repo/01/23456789abcdef0123456789abcdef01234567/output/linux/red", upload_root / "victim/secret/ab/cdef/output"):
    response, status = start(outputs_api, dummy_app, storage=None, output_directory=str(directory), artifacts_commit=str(directory.parent))
    assert status == 200, (directory, response.get_json())
  # and clients can't say that a run uploads
  start(outputs_api, dummy_app, storage=None, output_directory="/mnt/storage/x", data={"uploads_files": True})
  assert "uploads_files" not in outputs_api.test_output.data


def test_put_needs_access_to_the_project(outputs_api, dummy_app, monkeypatch):
  start(outputs_api, dummy_app)
  directory = Path(outputs_api.test_output.output_dir_override)
  monkeypatch.setattr(outputs_api, "ingest_access", lambda project_id, require_token=False: (None, ("refused", 403)))
  with dummy_app.test_request_context("/api/v1/output/7/files/a.txt", method="PUT", data=b"x"):
    assert outputs_api.upload_output_file(7, "a.txt") == ("refused", 403)
  # who can't see the project gets what runs that don't exist get
  monkeypatch.setattr(outputs_api, "hidden_refusal", lambda project_id, not_found: not_found)
  with dummy_app.test_request_context("/api/v1/output/7/files/a.txt", method="PUT", data=b"x"):
    response, status = outputs_api.upload_output_file(7, "a.txt")
    assert status == 404 and response.get_json()["reason"] == "not_found"
  assert not (directory / "a.txt").exists()


# --- storage locations (backend/locations.py) --------------------------------------------------------------------
@pytest.fixture
def team_bucket(monkeypatch, tmp_path, upload_root):
  """group/'s runs go to a bucket, mounted on the server"""
  from backend import locations
  mount = tmp_path / "team-bucket"
  mount.mkdir()
  monkeypatch.setattr(locations, "_load", lambda: (locations.Location("s3://team-bucket/qaboard/", mount, ("group/",), id=1),))
  locations.invalidate()
  yield mount
  locations.invalidate()


def test_projects_runs_go_to_their_location(team_bucket, upload_root):
  directory = run_dir_of()
  assert directory.is_relative_to(team_bucket / "group/repo/-")
  assert uploads.is_run_dir(directory, "group/repo")
  assert uploads.project_of(str(directory / "log.txt")) == (str(team_bucket / "group/repo"), "group/repo")
  # their older runs are still theirs
  assert uploads.is_run_dir(upload_root / "group/repo/-/01/23/output/a/b", "group/repo")
  # the others' go to the upload root
  assert run_dir_of("other/repo").is_relative_to(upload_root / "other/repo/-")
  # a project's folder in a location is its own, wherever its new runs go
  assert not uploads.is_run_dir(team_bucket / "group/repo/-/01/23/output/a/b", "other/repo")


def test_projects_with_a_location_upload_without_an_upload_root(team_bucket, monkeypatch):
  monkeypatch.setattr(config, "upload_root", None)
  assert uploads.enabled("group/repo") and uploads.enabled()
  assert not uploads.enabled("other/repo")


def test_runs_in_a_location_store_its_url(outputs_api, dummy_app, team_bucket):
  response, status = start(outputs_api, dummy_app)
  assert status == 200
  location = outputs_api.test_output.output_dir_override
  assert location.startswith("s3://team-bucket/qaboard/group/repo/-/01/23456789abcdef0123456789abcdef01234567/output/")
  assert put(outputs_api, dummy_app, "log.txt", b"one\n", "?offset=0")[1] == 200
  assert list(team_bucket.rglob("log.txt"))[0].read_bytes() == b"one\n"
  # a run whose location the server can't reach takes no file
  outputs_api.test_output.output_dir_override = "s3://another-bucket/qaboard/group/repo/-/01/run"
  body, status = put(outputs_api, dummy_app, "a.txt")
  assert status == 409 and body["reason"] == "not_uploaded"


def test_a_location_that_takes_no_new_runs_still_owns_its_files(team_bucket, monkeypatch, upload_root):
  from backend import locations
  directory = run_dir_of()
  monkeypatch.setattr(locations, "_load", lambda: (locations.Location("s3://team-bucket/qaboard/", team_bucket, (), id=1),))
  locations.invalidate()
  # who can read them, and where the run's files can be written, don't change
  assert uploads.project_of(str(directory / "log.txt")) == (str(team_bucket / "group/repo"), "group/repo")
  assert uploads.is_run_dir(directory, "group/repo")
  # new runs go to the upload root
  assert run_dir_of().is_relative_to(upload_root)


def test_a_run_that_ends_stays_where_it_sent_its_files(outputs_api, dummy_app, upload_root, team_bucket, monkeypatch):
  from backend import locations
  monkeypatch.setattr(locations, "_load", lambda: ())
  locations.invalidate()
  start(outputs_api, dummy_app)
  started_in = outputs_api.test_output.output_dir_override
  assert started_in.startswith(str(upload_root))
  # meanwhile, the project's new runs go to a bucket
  monkeypatch.setattr(locations, "_load", lambda: (locations.Location("s3://team-bucket/qaboard/", team_bucket, ("group/",), id=1),))
  locations.invalidate()
  start(outputs_api, dummy_app, is_pending=False, is_running=False)
  assert outputs_api.test_output.output_dir_override == started_in
  # its next attempt goes there
  start(outputs_api, dummy_app)
  assert outputs_api.test_output.output_dir_override.startswith("s3://team-bucket/")


@pytest.fixture
def default_storage(tmp_path, monkeypatch):
  monkeypatch.setattr(config, "default_storage_root", tmp_path)
  return tmp_path


def test_a_server_with_the_default_storage_takes_uploads(default_storage):
  assert config._upload_root({}) == (default_storage, None)
  assert config._upload_root({"QABOARD_UPLOAD_ROOT": " "}) == (default_storage, None)


def test_sites_that_chose_their_storage_choose_where_uploads_go(default_storage):
  root, reason = config._upload_root({"QABOARD_STORAGE_ROOTS": "/algo:/data"})
  assert root is None and "QABOARD_UPLOAD_ROOT" in reason
  assert config._upload_root({"QABOARD_STORAGE_ROOTS": "/algo", "QABOARD_UPLOAD_ROOT": "/algo/uploads"}) == (Path("/algo/uploads"), None)


@pytest.mark.parametrize("value", ["off", "OFF", "false", "0", "none"])
def test_uploads_can_be_turned_off(default_storage, value):
  root, reason = config._upload_root({"QABOARD_UPLOAD_ROOT": value})
  assert root is None and "off" in reason


def test_no_uploads_where_the_server_cant_write(tmp_path, monkeypatch):
  monkeypatch.setattr(config, "default_storage_root", tmp_path / "missing")
  root, reason = config._upload_root({})
  assert root is None and "can't write" in reason


def test_refusals_say_why_and_where_to_read_more(monkeypatch):
  monkeypatch.setattr(config, "upload_off_reason", "QABOARD_UPLOAD_ROOT is off")
  message = uploads.disabled_message()
  assert "QABOARD_UPLOAD_ROOT is off" in message and "/docs/backend-admin/uploads" in message


@pytest.mark.parametrize("layout", ["uploaded", "shared-storage"])
def test_the_storage_scan_finds_commit_folders(layout):
  # the storage scan's (jobs/scan.py's commit_dirs_re)
  from qaboard.conventions import commit_dir_name
  commit_dirs_re = uploads.COMMIT_FOLDERS_IN_PATH
  hexsha = "0123456789abcdef0123456789abcdef01234567"
  # uploaded runs: the commit's full id; a shared storage: 16 characters of it
  commit_dir = uploads.commit_folder(hexsha) if layout == "uploaded" else commit_dir_name(hexsha)
  for path in (f"/root/group/repo/{commit_dir}", f"/root/group/repo/-/{commit_dir}/output/run/log.txt"):
    match = commit_dirs_re.search(path)
    assert match is not None, path
    assert hexsha.startswith(match.group('a') + match.group('b'))
    assert len(match.group('a') + match.group('b')) == len(str(commit_dir)) - 1
  # not folders that only start like one
  assert commit_dirs_re.search(f"/root/{commit_dir}0") is None


def test_is_commit_artifacts_dir_in_both_layouts(upload_root):
  hexsha = "0123456789abcdef0123456789abcdef01234567"
  directory = uploads.commit_artifacts_dir("group/repo", hexsha)
  assert uploads.is_commit_artifacts_dir(directory, "group/repo")
  short = directory.parent.parent / hexsha[2:16] / directory.name
  assert uploads.is_commit_artifacts_dir(short, "group/repo")
  assert not uploads.is_commit_artifacts_dir(directory.parent.parent / hexsha[2:20] / directory.name, "group/repo")


# --- the audit's fixes ---------------------------------------------------------------------------------------------
def test_anonymous_clients_cant_replace_uploaded_runs(outputs_api, dummy_app, monkeypatch):
  """Runs are found by what anyone can say about them: without a token, a run that sent its files stays as it is"""
  monkeypatch.setattr(outputs_api, "check_storage_path", lambda path: path)
  start(outputs_api, dummy_app)
  output = outputs_api.test_output
  directory = output.output_dir_override
  for data in ({"storage": None, "output_directory": "/mnt/storage/elsewhere"}, {"storage": None, "is_pending": False, "is_running": False}):
    response, status = start(outputs_api, dummy_app, **data)
    assert status == 403 and response.get_json()["reason"] == "ingest_token_required"
    assert "with a token too" in response.get_json()["error"]
    assert output.output_dir_override == directory and output.data["uploads_files"] is True and output.data["submitted_by"]
  # with a token: the client decides
  outputs_api.token_user = {"user_id": 1, "user_name": "ci"}
  assert start(outputs_api, dummy_app, storage=None, output_directory="/mnt/storage/elsewhere")[1] == 200
  assert output.output_dir_override == "/mnt/storage/elsewhere" and "uploads_files" not in output.data
  # runs in a shared storage, even sent with a token before: as before
  outputs_api.token_user = None
  assert start(outputs_api, dummy_app, storage=None, output_directory="/mnt/storage/again")[1] == 200
  assert output.output_dir_override == "/mnt/storage/again"


@pytest.fixture
def manifest_api(outputs_api, tmp_path, monkeypatch):
  monkeypatch.setattr(outputs_api, "check_storage_path", lambda path: path)
  output = outputs_api.test_output
  output.output_dir = tmp_path / "run"
  output.output_dir.mkdir()
  (output.output_dir / "out.txt").write_text("out")
  output.update_manifest = MagicMock(return_value={"rewritten": {}})
  output.batch.ci_commit.project.data = {}
  return outputs_api


def get_manifest(api, dummy_app, query="", actor=None, method="GET"):
  from flask import g
  with dummy_app.test_request_context(f"/api/v1/output/7/manifest{query}", method=method):
    g.actor = actor
    response = (api.refresh_output_manifest if method == "POST" else api.get_output_manifest)(7)
  response, status = response if isinstance(response, tuple) else (response, 200)
  return response.get_json(), status


def an_ended_run(output):
  output.is_pending = output.is_running = False
  (output.output_dir / "manifest.outputs.json").write_text('{"out.txt": {"st_size": 3, "md5": "abc"}}')


def test_reading_a_manifest_writes_nothing(manifest_api, dummy_app):
  output = manifest_api.test_output
  manifest_path = output.output_dir / "manifest.outputs.json"
  # none saved, or while it runs: its folder listed now
  assert get_manifest(manifest_api, dummy_app) == ({"out.txt": {"st_size": 3}}, 200)
  output.is_running = True
  manifest_path.write_text('{"saved": {}}')
  assert set(get_manifest(manifest_api, dummy_app)[0]) == {"out.txt", "manifest.outputs.json"}
  output.is_running = False
  assert get_manifest(manifest_api, dummy_app)[0] == {"saved": {}}
  # older qa refreshed with a GET: ignored
  user = SimpleNamespace(user="alice", token=None)
  assert get_manifest(manifest_api, dummy_app, "?refresh=1", actor=user) == ({"saved": {}}, 200)
  # half written: its folder listed now, and the file stays as it is
  manifest_path.write_text('{"saved": {')
  assert set(get_manifest(manifest_api, dummy_app)[0]) == {"out.txt", "manifest.outputs.json"}
  assert manifest_path.read_text() == '{"saved": {'
  output.update_manifest.assert_not_called()


def test_only_signed_in_users_refresh_manifests(manifest_api, dummy_app):
  user = SimpleNamespace(user="alice", token=None)
  assert get_manifest(manifest_api, dummy_app, method="POST")[1] == 401
  assert get_manifest(manifest_api, dummy_app, actor=SimpleNamespace(user=None, token=None), method="POST")[1] == 401
  an_ended_run(manifest_api.test_output)
  manifest_api.test_output.update_manifest.assert_not_called()
  assert get_manifest(manifest_api, dummy_app, actor=user, method="POST") == ({"rewritten": {}}, 200)
  manifest_api.test_output.update_manifest.assert_called_once_with(compute_hashes=False)


def test_refreshing_never_creates_a_manifest_without_hashes(manifest_api, dummy_app):
  """
  `qa batch` creates its runs as pending, and people open them. What asks for a refresh when the manifest is missing
  must not replace the one `qa run` saves meanwhile, with hashes
  """
  output = manifest_api.test_output
  manifest_path = output.output_dir / "manifest.outputs.json"
  user = SimpleNamespace(user="alice", token=None)
  listed = ({"out.txt": {"st_size": 3}}, 200)
  # not started or running, as far as we know, then ended without a manifest we can see
  for output.is_pending, output.is_running in ((True, False), (True, True), (False, False)):
    assert get_manifest(manifest_api, dummy_app, actor=user, method="POST") == listed
    assert not manifest_path.exists()
  # the run saved it before we heard that it ended
  output.is_pending = True
  manifest_path.write_text('{"out.txt": {"st_size": 3, "md5": "abc"}}')
  assert get_manifest(manifest_api, dummy_app, actor=user, method="POST")[0] == {"out.txt": {"st_size": 3, "md5": "abc"}}
  # half written
  output.is_pending = False
  manifest_path.write_text('{"out.txt": {')
  assert get_manifest(manifest_api, dummy_app, actor=user, method="POST")[1] == 200
  assert manifest_path.read_text() == '{"out.txt": {'
  output.update_manifest.assert_not_called()


def test_viewers_and_read_only_tokens_dont_rewrite_manifests(manifest_api, dummy_app, monkeypatch):
  """A manifest saved by its run (with hashes) stays: only who sends results to the project lists the files again"""
  from flask import jsonify
  asked = []
  def require_project_access(user_info, project_id, permission='runs.act'):
    asked.append((project_id, permission))
    return jsonify({"error": "Forbidden", "reason": "forbidden_project"}), 403
  monkeypatch.setattr(manifest_api, "require_project_access", require_project_access)
  viewer = SimpleNamespace(user="carol", token=None)
  assert get_manifest(manifest_api, dummy_app, actor=viewer, method="POST")[1] == 403
  assert asked == [("group/repo", "runs.ingest")]
  manifest_api.test_output.update_manifest.assert_not_called()


def test_batch_tokens_refresh_their_batchs_manifests_only(manifest_api, dummy_app):
  """run.log_artifact() in a batch the server started"""
  output = manifest_api.test_output
  output.batch.label = "default"
  output.batch.ci_commit.project_id, output.batch.ci_commit.hexsha = "group/repo", COMMIT
  an_ended_run(output)
  own = SimpleNamespace(user="alice", token=a_batch_token())
  assert get_manifest(manifest_api, dummy_app, actor=own, method="POST") == ({"rewritten": {}}, 200)
  other = SimpleNamespace(user="alice", token=a_batch_token("nightly"))
  body, status = get_manifest(manifest_api, dummy_app, actor=other, method="POST")
  assert status == 403 and body["reason"] == "batch_token_limited"
  output.update_manifest.assert_called_once()


def test_manifests_of_uploaded_runs_that_ended_stay_as_sent(manifest_api, dummy_app):
  output = manifest_api.test_output
  output.data["uploads_files"] = True
  user = SimpleNamespace(user="alice", token=None)
  # none sent: listed, not written
  body, status = get_manifest(manifest_api, dummy_app, actor=user, method="POST")
  assert status == 200 and set(body) == {"out.txt"}
  assert not (output.output_dir / "manifest.outputs.json").exists()
  (output.output_dir / "manifest.outputs.json").write_text('{"out.txt": {"md5": "sent"}}')
  assert get_manifest(manifest_api, dummy_app, actor=user, method="POST")[0] == {"out.txt": {"md5": "sent"}}
  output.update_manifest.assert_not_called()
  # while it runs: its files now, not saved
  output.is_running = True
  assert set(get_manifest(manifest_api, dummy_app, actor=user, method="POST")[0]) == {"out.txt", "manifest.outputs.json"}
  output.update_manifest.assert_not_called()


def test_manifests_of_runs_with_a_bucket_list_both_places_and_save_nothing(manifest_api, dummy_app, monkeypatch):
  """Runs that keep files in their project's bucket: never listed from the folder alone (backend/CLAUDE.md, Buckets)"""
  output = manifest_api.test_output
  output.storage_url = "s3://bucket/runs/7/"
  listed = MagicMock(return_value={"out.txt": {"st_size": 3}, "big.bin": {"st_size": 10 ** 9}})
  monkeypatch.setattr(manifest_api.bucket_files, "run_manifest", listed)
  # none saved, or while it runs: the folder's and the bucket's files
  assert get_manifest(manifest_api, dummy_app)[0] == listed.return_value
  output.is_running = True
  assert get_manifest(manifest_api, dummy_app)[0] == listed.return_value
  assert not (output.output_dir / "manifest.outputs.json").exists()
  # uploaded runs that ended: what they sent, else both places, still not saved
  output.is_running, output.data["uploads_files"] = False, True
  user = SimpleNamespace(user="alice", token=None)
  assert get_manifest(manifest_api, dummy_app, actor=user, method="POST")[0] == listed.return_value
  assert not (output.output_dir / "manifest.outputs.json").exists()
  output.update_manifest.assert_not_called()


def test_a_run_that_starts_again_during_an_upload_isnt_a_server_error(run_dir, monkeypatch):
  copy = uploads._copy
  def copy_then_start_again(source, target, length, sha256):
    copy(source, target, length, sha256)
    uploads.clean_run_dir(run_dir, "group/repo")
  monkeypatch.setattr(uploads, "_copy", copy_then_start_again)
  with pytest.raises(UploadError) as e:
    send(run_dir, "plots/a.png", b"data")
  assert e.value.status == 409 and e.value.reason == "path_conflict" and "start again" in str(e.value)


def test_put_logs_each_file(outputs_api, dummy_app, caplog):
  start(outputs_api, dummy_app)
  with caplog.at_level(logging.DEBUG, logger="backend"):
    put(outputs_api, dummy_app, "plots/a.png", b"data")
  assert "Uploaded to output 7: plots/a.png, 4 bytes in " in caplog.text


def test_stale_temporary_files_are_removed(run_dir, upload_root, tmp_path):
  old = 2 * 24 * 3600
  def temporary(folder, age):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uploads.TEMPORARY_PREFIX}{'0' * 32}"
    path.write_bytes(b"half")
    os.utime(path, (path.stat().st_mtime - age,) * 2)
    return path
  stale = [temporary(run_dir, old), temporary(run_dir / "plots", old), temporary(uploads.commit_artifacts_dir("group/repo", COMMIT) / "build", old)]
  receiving = temporary(run_dir / "new", 0)
  (run_dir / "log.txt").write_text("log")
  # not ours: outside the projects' runs, and behind symlinks
  outside = temporary(upload_root / "group/repo/aa", old)
  elsewhere = temporary(tmp_path / "elsewhere", old)
  (run_dir / "link").symlink_to(elsewhere.parent)
  assert uploads.remove_stale_temporary_files() == 3
  assert not any(path.exists() for path in stale)
  assert receiving.exists() and outside.exists() and elsewhere.exists() and (run_dir / "log.txt").exists()


@pytest.mark.parametrize("level, status", [("patch", 200), ("summary", 422), ("off", 422)])
def test_patches_of_local_changes_are_refused_above_the_level(outputs_api, dummy_app, upload_root, monkeypatch, level, status):
  from backend import local_changes
  monkeypatch.setattr(local_changes, "setting", lambda key: level if key == "runs.local_changes" else None)
  start(outputs_api, dummy_app)
  body, got = put(outputs_api, dummy_app, ".qaboard/local-changes.patch", content=b"diff --git a/x b/x\n")
  assert got == status, body
  if status == 422:
    assert body["reason"] == "local_changes_not_allowed"
    # not a way around it
    assert put(outputs_api, dummy_app, ".QABoard/x.DIFF", content=b"diff")[1] == 200 or local_changes.refuses_file(".QABoard/x.DIFF", level)
  # the run's other files are still taken
  assert put(outputs_api, dummy_app, "metrics.json", content=b"{}")[1] == 200
