"""
Tests for the file browser: folder listings (backend/files.py), and who can read files (backend/api/files.py)
"""
import re
import time
import os
import sys
import importlib.util
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import MagicMock

import pytest
import requests # before the auth fixture stubs simplejson, that requests would use

from backend import files
from backend.files import normalize, path_from_url, path_from_nginx, image_server_path, longest_prefix, FolderIndex, list_directory, is_readable


@pytest.mark.parametrize("path, expected", [
  ("/algo/x", "/algo/x"),
  ("/algo/x/", "/algo/x"),
  ("algo//x/../y/", "/algo/y"),
  ("/../../etc", "/etc"),
  ("", "/"),
])
def test_normalize(path, expected):
  assert normalize(path) == expected


@pytest.mark.parametrize("url, expected", [
  ("/s/algo/a%20b/c.txt", "/algo/a b/c.txt"),
  ("/s/algo/x/?token=abc", "/algo/x"),
  ("/s/algo/../etc/passwd", "/etc/passwd"),
  ("/s/", "/"),
  ("/api/v1/config", None),
  ("/sim/x", None),
  # read like nginx reads it: decoded once, then `..` and `//` resolved, before we look for /s/
  ("/s/%2e%2e/s/algo/x", "/algo/x"),
  ("/s/../s/algo/x", "/algo/x"),
  ("//s/algo/x", "/algo/x"),
  ("/x/../s/algo/x", "/algo/x"),
  ("/s/algo%2fx", "/algo/x"),
  ("/s/algo/%252e%252e/x", "/algo/%2e%2e/x"),
  ("/s/../../algo", None),
  ("http://qaboard/s/algo/x?y=1", "/algo/x"),
])
def test_path_from_url(url, expected):
  assert path_from_url(url) == expected


@pytest.mark.parametrize("uri, expected", [
  ("/s/algo/a b/c.txt", "/algo/a b/c.txt"),
  # nginx decoded it: not again
  ("/s/algo/a%20b", "/algo/a%20b"),
  ("/s/algo/%2e%2e/x", "/algo/%2e%2e/x"),
  # parts of the name, not a query
  ("/s/algo/a?b#c", "/algo/a?b#c"),
  ("/s/", "/"),
  ("/api/v1/x", None),
  ("", None),
])
def test_path_from_nginx(uri, expected):
  assert path_from_nginx(uri) == expected


@pytest.mark.parametrize("url, expected", [
  ("/iiif/2/algo%2Fx.png/full/max/0/default.jpg", "/algo/x.png"),
  ("/iiif/3/algo%2Fx.png/info.json?x=1", "/algo/x.png"),
  ("/iiif/2/", ""),
  ("/iiif/2/algo%2F..%2Fx.png/info.json", None),
  # the image server's web server resolves them: the image it reads isn't the first part's
  ("/iiif/2/algo%2Fpublic.png/../algo%2Fsecret.png/info.json", None),
  ("/iiif/2/x/%2e%2e/algo%2Fsecret.png/info.json", None),
  ("/iiif/2/x/..;/algo%2Fsecret.png/info.json", None),
  ("/iiif/2/algo%2Fpublic.png;/../algo%2Fsecret.png/info.json", None),
  ("/iiif/2//algo%2Fsecret.png/info.json", None),
  ("/iiif/2/./algo%2Fsecret.png/info.json", None),
])
def test_image_server_path(url, expected):
  assert image_server_path(url) == expected


def test_longest_prefix():
  prefixes = {"/algo": "algo", "/algo/secret/": "secret", "/algo/secret/public": "public"}
  assert longest_prefix("/algo/x", prefixes) == "algo"
  assert longest_prefix("/algo", prefixes) == "algo"
  assert longest_prefix("/algo/secret", prefixes) == "secret"
  assert longest_prefix("/algo/secret/run/log.txt", prefixes) == "secret"
  assert longest_prefix("/algo/secret/public/log.txt", prefixes) == "public"
  # not a folder of the prefix
  assert longest_prefix("/algo/secretive", {"/algo/secret": "secret"}) is None
  assert longest_prefix("/stage/x", prefixes) is None
  assert longest_prefix("/anything", {"/": "root"}) == "root"


@pytest.mark.parametrize("pattern, path, expected", [
  ("/algo/group/repo", "/elsewhere", None),
  ("/algo/group/repo", "/algo/group/repo", "/algo/group/repo"),
  ("/algo/group/repo", "/algo/group/repo/run", "/algo/group/repo"),
  ("/algo/group/repo", "/algo/group/repository", None),
  ("/algo/outputs/{user}/group/repo", "/algo/outputs/alice/group/repo/commit/run/log.txt", "/algo/outputs/alice/group/repo"),
  ("/algo/outputs/{user}/group/repo", "/algo/outputs/alice/group/repo", "/algo/outputs/alice/group/repo"),
  ("/algo/outputs/{user}/group/repo", "/algo/outputs/alice/group/repository", None),
  ("/algo/outputs/{user}/group/repo", "/algo/outputs/alice/other/repo", None),
  ("/algo/outputs/{user}/group/repo", "/algo/outputs/alice", None),
  ("/algo/outputs/{user}/group/repo", "/algo/outputs/a/b/group/repo", None), # {user} is 1 folder
  ("/algo/outputs/{user}/group/repo", "/algo/outputs//group/repo", None),
  ("/algo/{user}_outputs/repo", "/algo/bob_outputs/repo/x", "/algo/bob_outputs/repo"),
  ("/algo/{user}_outputs/repo", "/algo/_outputs/repo/x", None),
  ("/algo/a+b/{user}.out", "/algo/a+b/xout", None), # not a regular expression
  ("/", "/algo", "/"),
])
def test_folder_index(pattern, path, expected):
  found = FolderIndex({pattern: "it"}).find(path)
  assert found == ((expected, "it") if expected else None)


@pytest.mark.parametrize('folder', ['/', '/a', '/a/b', '/a/bc', '/ab'])
@pytest.mark.parametrize('path', ['/', '/a', '/a/b', '/a/b/c', '/a/bc', '/abc'])
def test_is_inside(path, folder):
  assert files.is_inside(path, folder) == Path(path).is_relative_to(folder)


def test_folder_index_takes_the_most_specific_folder():
  """Like going through every folder: the deepest one, and the first one given for the same folder"""
  import itertools
  import random
  import re
  segments = ['a', 'b', '{user}', 'x{user}']
  patterns = ['/', *('/' + '/'.join(p) for n in (1, 2, 3) for p in itertools.product(segments, repeat=n))]
  paths = ['/', *('/' + '/'.join(p) for n in (1, 2, 3, 4) for p in itertools.product(['a', 'b', 'xa', 'x'], repeat=n))]
  def through_all(folders, path):
    rules = {}
    for pattern, value in folders.items():
      match = re.match('(' + re.escape(pattern.rstrip('/')).replace(re.escape('{user}'), '[^/]+') + ')(?:/|$)', path)
      if match:
        rules.setdefault(match.group(1) or '/', value)
    return max(rules.items(), key=lambda item: len(item[0]), default=None)
  rng = random.Random(0)
  for _ in range(60):
    folders = {pattern: index for index, pattern in enumerate(rng.sample(patterns, 8))}
    index = FolderIndex(folders)
    for path in paths:
      assert index.find(path) == through_all(folders, path), (folders, path)


def test_list_directory(tmp_path):
  (tmp_path / "folder").mkdir()
  (tmp_path / "file.txt").write_text("hello")
  (tmp_path / "link-to-folder").symlink_to(tmp_path / "folder")
  (tmp_path / "broken-link").symlink_to(tmp_path / "missing")
  listing = list_directory(str(tmp_path))
  assert listing["path"] == str(tmp_path)
  assert listing["truncated"] is False
  entries = {e["name"]: e for e in listing["entries"]}
  assert entries.keys() == {"folder", "file.txt", "link-to-folder", "broken-link"}
  assert entries["folder"]["type"] == "directory"
  assert "size" not in entries["folder"]
  assert entries["file.txt"]["type"] == "file"
  assert entries["file.txt"]["size"] == 5
  assert entries["file.txt"]["mode"].startswith("-rw")
  assert isinstance(entries["file.txt"]["mtime"], int)
  assert entries["file.txt"]["owner"]
  assert entries["link-to-folder"]["type"] == "directory"
  assert entries["link-to-folder"]["link"] == str(tmp_path / "folder")
  assert entries["broken-link"]["broken"] is True
  assert "broken" not in entries["link-to-folder"]


def test_list_directory_truncates(tmp_path):
  for i in range(5):
    (tmp_path / f"{i}.txt").touch()
  listing = list_directory(str(tmp_path), max_entries=3)
  assert len(listing["entries"]) == 3
  assert listing["truncated"] is True


def test_list_directory_errors(tmp_path):
  (tmp_path / "file.txt").touch()
  with pytest.raises(FileNotFoundError):
    list_directory(str(tmp_path / "missing"))
  with pytest.raises(NotADirectoryError):
    list_directory(str(tmp_path / "file.txt"))


def test_is_readable(tmp_path, monkeypatch):
  for d in ["storage/project", "server/data", "elsewhere"]:
    (tmp_path / d).mkdir(parents=True)
  (tmp_path / "storage/escape").symlink_to(tmp_path / "elsewhere")
  monkeypatch.setattr(files, "storage_roots", [tmp_path / "storage"])
  monkeypatch.setattr(files, "private_dirs", lambda: [tmp_path / "server/data", tmp_path / "storage/project/.qaboard"])
  assert is_readable(str(tmp_path / "storage"))
  assert is_readable(str(tmp_path / "storage/project"))
  assert not is_readable(str(tmp_path / "storage/project/.qaboard"))
  assert not is_readable(str(tmp_path / "storage/escape"))
  assert not is_readable(str(tmp_path / "elsewhere"))
  assert not is_readable("/etc")


# ==========================================
# Rules from QABOARD_LOGIN_RESTRICTED_YAML
# ==========================================

@pytest.fixture(scope="module")
def auth():
  """Loads the real backend/api/auth.py (conftest.py replaces it by a mock)."""
  stubs = {name: MagicMock() for name in ("ldap", "ldap.filter", "simplejson")}
  previous = {name: sys.modules.get(name) for name in stubs}
  sys.modules.update(stubs)
  models = sys.modules['backend.models']
  models.User, models.Token = MagicMock(), MagicMock()
  path = Path(__file__).parent.parent / "backend" / "api" / "auth.py"
  spec = importlib.util.spec_from_file_location("backend.api._auth_files_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  yield module
  for name, mod in previous.items():
    if mod is None:
      sys.modules.pop(name, None)
    else:
      sys.modules[name] = mod


RESTRICTIONS = {
  "login": {},
  "projects": {
    "secret": {"user_name": ["alice"]},
    "group/repo": {"email": ["bob@example.com"]},
    "group/open": None,
  },
}

def test_restricted_project_key(auth, monkeypatch):
  monkeypatch.setattr(auth, "users_restrict_config", RESTRICTIONS)
  assert auth.restricted_project_key("secret") == "secret"
  assert auth.restricted_project_key("secret/project") == "secret"
  assert auth.restricted_project_key("group/repo/subproject") == "group/repo"
  assert auth.restricted_project_key("group/other") is None
  monkeypatch.setattr(auth, "users_restrict_config", {})
  assert auth.restricted_project_key("secret") is None


def test_is_authorized_user(auth, monkeypatch):
  """Without a project: the "login" rules. Projects' rules are checked by backend/access/ (integration_tests/test_access.py)"""
  monkeypatch.setattr(auth, "users_restrict_config", RESTRICTIONS)
  bob = {"user_name": "bob", "email": "bob@example.com"}
  # no "login" rules: anyone can sign in
  assert auth.is_authorized_user(bob)
  monkeypatch.setattr(auth, "users_restrict_config", {"login": {"user_name": ["alice"]}})
  assert not auth.is_authorized_user(bob)
  assert auth.is_authorized_user({"user_name": "alice"})


def test_matches_rules(auth):
  rules = {"user_name": ["alice"], "data": {"Department": ["ISP", "CV"]}}
  assert auth.matches_rules({"user_name": "alice"}, rules)
  assert not auth.matches_rules({"user_name": "bob"}, rules)
  assert auth.matches_rules({"user_name": "bob", "data": {"Department": ["CV"]}}, rules)
  assert not auth.matches_rules({"user_name": "bob", "data": {"Department": ["HR"]}}, rules)


# ==========================================
# Who can read files: backend/api/files.py
# ==========================================

@pytest.fixture
def api_files(monkeypatch):
  import backend.api.files as api_files
  config = {
    "paths": {
      "/algo/secret": {"user_name": ["alice"]},
      "/algo/secret/shared": None, # anyone
    },
    "projects": {"group/repo": {"user_name": ["bob"]}},
  }
  monkeypatch.setattr(api_files, "restrictions", lambda section: config.get(section) or {})
  monkeypatch.setattr(api_files, "project_dirs", lambda: {"/algo/group/repo": {"group/repo"}, "/algo/outputs/{user}/group/repo": {"group/repo"}})
  monkeypatch.setattr(api_files, "matches_rules", lambda user_info, rules: user_info.get("user_name") in rules["user_name"])
  monkeypatch.setattr(api_files, "get_current_user", lambda to_jsonify: {"is_authenticated": False})
  # group/repo is private, bob can see it (the roles are tested in integration_tests/test_access.py)
  monkeypatch.setattr(api_files, "current_actor", lambda: None)
  monkeypatch.setattr(api_files, "effective_visibility", lambda project_id: {"effective": "private" if project_id == "group/repo" else "public"})
  def authorize(actor, permission, project_id):
    from backend.access import Decision
    user = api_files.get_current_user(to_jsonify=False)
    if project_id != "group/repo" or user.get("user_name") == "bob":
      return Decision(allowed=True, permission=permission, project_id=project_id)
    return Decision(allowed=False, permission=permission, project_id=project_id, reason="missing_role" if user.get("is_authenticated") else "sign_in_required")
  monkeypatch.setattr(api_files, "authorize", authorize)
  # which projects it leaves out of asking `authorize`: integration_tests/test_access.py
  monkeypatch.setattr(api_files, "to_decide", lambda actor, permission, project_ids: project_ids)
  api_files.config = config
  return api_files


def login(monkeypatch, api_files, user_name):
  monkeypatch.setattr(api_files, "get_current_user", lambda to_jsonify: {"is_authenticated": True, "user_name": user_name})


def status(response):
  return 200 if response is None else response[1]


def test_file_restriction(api_files):
  assert api_files.file_restriction("/algo/public/x") is None
  assert api_files.file_restriction("/algo/secret/x")[1] == "the folder /algo/secret"
  assert api_files.file_restriction("/algo/secret/shared/x") is None
  assert api_files.file_restriction("/algo/group/repo/commit/output")[:2] == ("projects", "the project group/repo")
  # outputs saved per user, with storage.outputs: /algo/outputs/{user}
  assert api_files.file_restriction("/algo/outputs/alice/group/repo/commit/output")[2] == {"group/repo"}
  assert api_files.file_restriction("/algo/outputs/alice/other/repo/commit/output") is None


def test_uploaded_files_are_their_projects(api_files, dummy_app, monkeypatch):
  """The files runs sent over HTTP (backend/uploads.py): their path says their project"""
  from backend import config
  monkeypatch.setattr(config, "upload_root", Path("/uploads"))
  assert api_files.file_restriction("/uploads/group/repo/-/01/23/output/x/junit.xml")[:3] == ("projects", "the project group/repo", {"group/repo"})
  assert api_files.file_restriction("/uploads/public/repo/-/01/23/output/x/junit.xml")[2] == {"public/repo"}
  # a sub-project's files are its own, not its repository's
  assert api_files.file_restriction("/uploads/group/repo/sub/-/01/x")[2] == {"group/repo/sub"}
  assert api_files.file_restriction("/uploads/group/repo") is None
  with dummy_app.test_request_context("/"):
    assert status(api_files.check_read_access("/uploads/group/repo/-/01/23/output/x/junit.xml")) == 401
    assert status(api_files.check_read_access("/uploads/public/repo/-/01/23/output/x/junit.xml")) == 200
    login(monkeypatch, api_files, "alice")
    assert status(api_files.check_read_access("/uploads/group/repo/-/01/23/output/x/junit.xml")) == 403
    login(monkeypatch, api_files, "bob")
    assert status(api_files.check_read_access("/uploads/group/repo/-/01/23/output/x/junit.xml")) == 200
  # the upload folder can be a storage that runs also write to directly: the YAML's folders still win
  monkeypatch.setattr(config, "upload_root", Path("/algo"))
  assert api_files.file_restriction("/algo/secret/-/x")[1] == "the folder /algo/secret"


def test_projects_cant_claim_uploaded_files(api_files, dummy_app, monkeypatch):
  """A project's qaboard.yaml (written by whoever sends results) names its storage: not other projects' uploaded files"""
  from backend import config
  monkeypatch.setattr(config, "upload_root", Path("/uploads"))
  monkeypatch.setattr(api_files, "project_dirs", lambda: {
    "/uploads/group/repo": {"public/attacker"}, "/uploads/group/repo/-/01": {"public/attacker"}, "/uploads": {"public/attacker"},
  })
  assert api_files.file_restriction("/uploads/group/repo/-/01/23/output/x/junit.xml")[2] == {"group/repo"}
  with dummy_app.test_request_context("/"):
    assert status(api_files.check_read_access("/uploads/group/repo/-/01/23/output/x/junit.xml")) == 401


def test_without_a_shared_storage(api_files, dummy_app, monkeypatch):
  """storage.shared_folders off: only the files the server stored (and its data folders), whatever qaboard.yaml says"""
  from backend import config
  monkeypatch.setattr(config, "upload_root", Path("/uploads"))
  monkeypatch.setattr(api_files, "shared_folders", lambda: False)
  monkeypatch.setattr(api_files.data_folders, "contains", lambda real: str(real).startswith("/datasets"))
  with dummy_app.test_request_context("/"):
    # uploaded files: their project's rules, as before
    assert status(api_files.check_read_access("/uploads/public/repo/-/01/23/output/x/junit.xml")) == 200
    assert status(api_files.check_read_access("/uploads/group/repo/-/01/23/output/x/junit.xml")) == 401
    # no project's file: nobody's, even in the storage
    assert status(api_files.check_read_access("/algo/public/x")) == 403
    assert status(api_files.check_read_access("/uploads/group/repo")) == 403
    # the admins' own rules and data folders still apply
    assert status(api_files.check_read_access("/algo/secret/x")) == 401
    assert status(api_files.check_read_access("/datasets/night/a.png")) == 200


def test_qaboard_yaml_folders_are_ignored_without_a_shared_storage(monkeypatch):
  import backend.api.files as api_files
  monkeypatch.setattr(api_files, "shared_folders", lambda: False)
  assert api_files.project_dirs() == {}


def test_check_read_access(api_files, dummy_app, monkeypatch):
  with dummy_app.test_request_context("/"):
    assert status(api_files.check_read_access("/algo/public/x")) == 200
    assert status(api_files.check_read_access("/algo/secret/shared/x")) == 200
    assert status(api_files.check_read_access("/algo/secret/x")) == 401
    assert status(api_files.check_read_access("/algo/group/repo/x")) == 401
    login(monkeypatch, api_files, "alice")
    assert status(api_files.check_read_access("/algo/secret/x")) == 200
    assert status(api_files.check_read_access("/algo/group/repo/x")) == 403
    login(monkeypatch, api_files, "bob")
    assert status(api_files.check_read_access("/algo/secret/x")) == 403
    assert status(api_files.check_read_access("/algo/group/repo/x")) == 200


def test_check_read_access_without_restrictions(api_files, dummy_app, monkeypatch):
  monkeypatch.setattr(api_files, "restrictions", lambda section: {})
  monkeypatch.setattr(api_files, "project_dirs", lambda: {})
  get_current_user = MagicMock()
  monkeypatch.setattr(api_files, "get_current_user", get_current_user)
  with dummy_app.test_request_context("/"):
    assert api_files.check_read_access("/algo/secret/x") is None
  # we don't even look at who the user is
  get_current_user.assert_not_called()


def test_check_read_access_follows_symlinks(api_files, dummy_app, monkeypatch, tmp_path):
  (tmp_path / "secret").mkdir()
  (tmp_path / "public").mkdir()
  (tmp_path / "public/link").symlink_to(tmp_path / "secret")
  api_files.config["paths"] = {str(tmp_path / "secret"): {"user_name": ["alice"]}}
  with dummy_app.test_request_context("/"):
    assert status(api_files.check_read_access(str(tmp_path / "public/link/file"))) == 401
    login(monkeypatch, api_files, "alice")
    assert status(api_files.check_read_access(str(tmp_path / "public/link/file"))) == 200


def test_authorize_files_from_nginx(api_files, dummy_app):
  def authorize(original_uri):
    with dummy_app.test_request_context("/api/v1/files/authorize", environ_base={"QABOARD_ORIGINAL_URI": original_uri}):
      response = api_files.authorize_files()
      return response[1]
  assert authorize("/s/algo/public/log.txt") == 204
  assert authorize("/s/algo/secret/log.txt?download=1") == 401
  # nginx normalizes URLs, but let's not rely on it
  assert authorize("/s/algo/public/../secret/log.txt") == 401
  assert authorize("/s/algo/sec%72et/log.txt") == 401
  # the image server's URLs (snippets/qaboard-iiif-auth.conf): the identifier is the path, its slashes encoded
  assert authorize("/iiif/2/algo%2Fpublic%2Fimage.png/full/max/0/default.jpg") == 204
  assert authorize("/iiif/2/algo%2Fsecret%2Fimage.png/info.json") == 401
  assert authorize("/iiif/3/algo%2Fsec%2572et%2Fimage.png/info.json") == 204  # decoded once, like the image server: another folder
  assert authorize("/iiif/cde/algo%2Fsecret%2Fimage.raw/full/max/0/default.jpg") == 401
  assert authorize("/iiif/2/algo%2Fpublic%2F..%2Fsecret%2Fimage.png/info.json") == 403
  assert authorize("/iiif/2/algo%2Fpublic%2Fimage.png/../algo%2Fsecret%2Fimage.png/info.json") == 403
  assert authorize("/iiif/2/") == 204
  # nginx configurations from before QABOARD_ORIGINAL_PATH: the URL read like nginx reads it. These were let through
  assert authorize("/s/%2e%2e/s/algo/secret/log.txt") == 401
  assert authorize("//s/algo/secret/log.txt") == 401
  assert authorize("/x/../s/algo/secret/log.txt") == 401
  assert authorize("//iiif/2/algo%2Fsecret%2Fimage.png/info.json") == 403
  assert authorize("/x/../iiif/2/algo%2Fsecret%2Fimage.png/info.json") == 403


def test_authorize_files_from_nginx_with_the_path_it_serves(api_files, dummy_app):
  """QABOARD_ORIGINAL_PATH: nginx's $uri, decoded and `..` resolved (snippets/qaboard-files-auth.conf)"""
  def authorize(path):
    with dummy_app.test_request_context("/api/v1/files/authorize", environ_base={"QABOARD_ORIGINAL_PATH": path}):
      return api_files.authorize_files()[1]
  assert authorize("/s/algo/public/log.txt") == 204
  assert authorize("/s/algo/secret/log.txt") == 401
  # not decoded again: another folder
  assert authorize("/s/algo/sec%72et/log.txt") == 204
  # the bytes of UTF-8 names come as latin-1, like every WSGI variable
  assert authorize("/s/algo/secret/é.txt".encode().decode('latin-1')) == 401
  # what isn't a file under /s/ is refused (before, other URLs were let through)
  assert authorize("") == 403
  assert authorize("/iiif/2/algo%2Fsecret%2Fimage.png/info.json") == 403


def test_hidden_projects_files(api_files, dummy_app, monkeypatch, tmp_path):
  """projects.hide_from_outsiders: who can't see a project gets the answers of paths that don't exist"""
  monkeypatch.setattr(api_files, "hides_projects", lambda: True)
  monkeypatch.setattr(api_files, "is_readable", lambda path: True)
  monkeypatch.setattr(api_files.bucket_files, "find", lambda path: None)
  monkeypatch.setattr(api_files, "Output", MagicMock())
  api_files.Output.query.filter.return_value.all.return_value = []
  hidden, absent = "/algo/group/repo/run", f"{tmp_path}/absent/run"

  def call(view, url, *args, **environ):
    """(status, body with the paths replaced, headers)"""
    with dummy_app.test_request_context(url, environ_base=environ):
      response = view(*args)
    if not isinstance(response, tuple):
      response = (response, response.status_code)
    body, status, headers = (*response, {})[:3]
    body = body if isinstance(body, str) else body.get_data(as_text=True)
    return status, body.replace(hidden, "<path>").replace(absent, "<path>"), dict(headers)

  for user in (None, "alice"):
    if user:
      login(monkeypatch, api_files, user)
    # nginx's check: refused, with the header that makes nginx answer like for a file that doesn't exist
    status, _, headers = call(api_files.authorize_files, "/", QABOARD_ORIGINAL_PATH=f"/s{hidden}/log.txt")
    assert (status, headers) == (403, {"X-QABoard-Hidden": "1"}), user
    # the others: the same answers as for a path that doesn't exist
    for view, url in ((api_files.authorize_files, "/api/v1/files/authorize?path={}/log.txt"), (api_files.run_of_folder, "/api/v1/files/run?path={}"),
                      (api_files.object_location, "/api/v1/files/object?path={}/log.txt")):
      answers = [call(view, url.format(folder)) for folder in (hidden, absent)]
      assert answers[0] == answers[1] and answers[0][0] in (200, 404), (user, url, answers)
    answers = [call(api_files.list_files, "/", f"{folder}/") for folder in (hidden, absent)]
    assert answers[0] == answers[1] and answers[0][0] == 404, (user, answers)
  # who can see it
  login(monkeypatch, api_files, "bob")
  assert call(api_files.authorize_files, "/", QABOARD_ORIGINAL_PATH=f"/s{hidden}/log.txt")[0] == 204
  # without the setting: the refusal says why, and ?path= doesn't look at the disk
  monkeypatch.setattr(api_files, "hides_projects", lambda: False)
  login(monkeypatch, api_files, "alice")
  assert call(api_files.authorize_files, "/", QABOARD_ORIGINAL_PATH=f"/s{hidden}/log.txt")[0::2] == (403, {})
  assert call(api_files.authorize_files, f"/api/v1/files/authorize?path={absent}/log.txt")[0] == 204


def test_hidden_projects_images(api_files, dummy_app, monkeypatch, tmp_path):
  """projects.hide_from_outsiders, for the image server: images that don't exist are refused like the hidden ones"""
  from urllib.parse import quote
  monkeypatch.setattr(api_files, "hides_projects", lambda: True)
  in_a_bucket = f"{tmp_path}/bucket/a.png"
  monkeypatch.setattr(api_files.bucket_files, "find", lambda path: MagicMock() if path == in_a_bucket else None)
  (tmp_path / "a.png").write_text("image")
  hidden = "/algo/group/repo/run/a.png"

  def check(path, rest="/info.json"):
    """(status, headers) of what nginx asks: it reads nothing else (snippets/qaboard-iiif-auth.conf)"""
    uri = f"/iiif/2/{quote(str(path).lstrip('/'), safe='')}{rest}"
    with dummy_app.test_request_context("/", environ_base={"QABOARD_ORIGINAL_URI": uri}):
      answer = api_files.authorize_files()
    return answer[1], (answer[2] if len(answer) > 2 else {})

  like_missing = (403, {"X-QABoard-Hidden": "1"})
  for user in (None, "alice"):
    if user:
      login(monkeypatch, api_files, user)
    # folders too: the image server says that they aren't images
    for path in (hidden, "/algo/group/absent/run/a.png", tmp_path / "absent.png", tmp_path):
      for rest in ("/info.json", "/full/max/0/default.jpg", "", "/bad/max/0/default.jpg"):
        assert check(path, rest) == like_missing, (user, path, rest)
    for path in (tmp_path / "a.png", in_a_bucket):
      assert check(path) == (204, {}), (user, path)
  # who can see the project: its image isn't on this disk
  login(monkeypatch, api_files, "bob")
  assert check(hidden) == like_missing
  monkeypatch.setattr(api_files, "exists", lambda path: True)
  assert check(hidden) == (204, {})

  # without the setting: the refusals as they were, and the image server says what doesn't exist
  monkeypatch.setattr(api_files, "hides_projects", lambda: False)
  monkeypatch.setattr(api_files, "exists", MagicMock(side_effect=AssertionError("not asked")))
  assert check(tmp_path / "absent.png") == check(tmp_path) == (204, {})
  login(monkeypatch, api_files, "alice")
  assert check(hidden) == (403, {})
  monkeypatch.setattr(api_files, "get_current_user", lambda to_jsonify=True: {"is_authenticated": False})
  assert check(hidden) == (401, {})


def test_authorize_files_from_users(api_files, dummy_app):
  with dummy_app.test_request_context("/api/v1/files/authorize?path=/algo/secret/x"):
    assert api_files.authorize_files()[1] == 401
  with dummy_app.test_request_context("/api/v1/files/authorize?path=/algo/public/x"):
    assert api_files.authorize_files()[1] == 204
  with dummy_app.test_request_context("/api/v1/files/authorize"):
    assert api_files.authorize_files()[1] == 400


def test_list_files(api_files, dummy_app, monkeypatch, tmp_path):
  (tmp_path / "run").mkdir()
  (tmp_path / "run/log.txt").write_text("hello")
  (tmp_path / "secret").mkdir()
  api_files.config["paths"] = {str(tmp_path / "secret"): {"user_name": ["alice"]}}
  monkeypatch.setattr(api_files, "is_readable", lambda path: path.startswith(str(tmp_path)))
  with dummy_app.test_request_context("/"):
    response = api_files.list_files(f"{tmp_path}/run/")
    assert response.status_code == 200
    assert response.get_json()["path"] == f"{tmp_path}/run"
    assert [e["name"] for e in response.get_json()["entries"]] == ["log.txt"]
    assert api_files.list_files(f"{tmp_path}/missing/")[1] == 404
    assert api_files.list_files(f"{tmp_path}/run/log.txt/")[1] == 404
    assert api_files.list_files("etc/")[1] == 403
    response, status_code = api_files.list_files(f"{tmp_path}/secret/")
    assert status_code == 401
    assert response.get_json()["reason"] == "login"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_list_files_without_permissions(api_files, dummy_app, monkeypatch, tmp_path):
  (tmp_path / "locked").mkdir(mode=0o000)
  monkeypatch.setattr(api_files, "is_readable", lambda path: True)
  try:
    with dummy_app.test_request_context("/"):
      response, status_code = api_files.list_files(f"{tmp_path}/locked/")
      assert status_code == 403
      assert response.get_json()["reason"] == "permissions"
  finally:
    (tmp_path / "locked").chmod(0o700)


def fake_output(id, folder, project="group/repo", label="default"):
  from types import SimpleNamespace
  ci_commit = SimpleNamespace(project_id=project, hexsha="a" * 40)
  return SimpleNamespace(
    id=id, public_id=None, output_dir_override=folder, is_failed=True, missed=[{"reason": "too dark"}], is_pending=False, is_running=False, deleted=False,
    platform="linux", configurations=["base"], data={"user": "alice"},
    test_input=SimpleNamespace(path=Path("inputs/a b.raw")), batch=SimpleNamespace(label=label, ci_commit=ci_commit),
  )


def test_run_of_folder(api_files, dummy_app, monkeypatch):
  queried = []
  outputs = [fake_output(1, "/algo/public/batch/run"), fake_output(2, "/algo/public/batch/run/nested", label="tuning")]
  def query(folders):
    queried.append(folders)
    return [o for o in outputs if o.output_dir_override in folders]
  monkeypatch.setattr(api_files, "Output", MagicMock())
  api_files.Output.query.filter.side_effect = lambda condition: MagicMock(all=lambda: query(condition.folders))
  api_files.Output.output_dir_override.in_ = lambda folders: MagicMock(folders=folders)
  monkeypatch.setattr(api_files, "is_authorized_user", lambda user_info, project: project != "secret/repo")
  def run(path):
    with dummy_app.test_request_context(f"/api/v1/files/run?path={path}"):
      response = api_files.run_of_folder()
    return response if isinstance(response, tuple) else response.get_json()

  # the run's folder, or a folder inside it
  assert run("/algo/public/batch/run/")["run"]["id"] == 1
  assert run("/algo/public/batch/run/images/")["run"]["id"] == 1
  assert {"/algo/public/batch/run/images", "/algo/public/batch/run", "/algo/public/batch", "/algo/public", "/algo"} <= queried[-1]
  # the most specific run
  described = run("/algo/public/batch/run/nested/x")["run"]
  assert described["id"] == 2
  assert described["url"] == f"/group/repo/commit/{'a' * 40}?batch=tuning&filter=inputs%2Fa+b.raw&selected_views=logs"
  assert described["missed"] == [{"reason": "too dark"}]
  assert described["is_failed"] and described["input"] == "inputs/a b.raw" and described["user"] == "alice"
  # who sent it with a token, not who the run says it is
  assert described["sent_by"] is None
  outputs[1].data = {"user": "alice", "submitted_by": {"user_name": "bob", "user_id": 2}}
  assert run("/algo/public/batch/run/nested/x")["run"]["sent_by"] == "bob"
  assert run("/algo/public/batch/")["run"] is None
  # projects users can't see
  outputs.append(fake_output(3, "/algo/public/secret-run", project="secret/repo"))
  assert run("/algo/public/secret-run")["run"] is None
  # folders users can't read
  assert run("/algo/secret/run")[1] == 401


def test_project_dirs(api_files, monkeypatch):
  import backend.api.files as module
  monkeypatch.undo() # the real project_dirs
  monkeypatch.setattr(module, "_project_dirs", {"expires": 0.0, "dirs": {}})
  # storage_settings, storage_roots: integration_tests/test_access.py test_folders_of_projects
  def make_project(id, data):
    p = MagicMock()
    p.storage_roots.side_effect = lambda user_name: {kind: Path(data[kind].format(user=user_name)) for kind in ("outputs", "artifacts")}
    return p
  monkeypatch.setattr(module, "Project", make_project)
  repository = {"outputs": "/algo/outputs/group/repo", "artifacts": "/algo/artifacts/group/repo/"}
  projects = [
    ("group/repo", repository),
    ("group/repo/subproject", repository),
    # Folders per user stay patterns, see test_folder_index
    ("other/repo", {"outputs": "/algo/{user}/other/repo", "artifacts": "/algo/{user}/other/repo"}),
    ("group/misconfigured", {"outputs": "group/misconfigured", "artifacts": "group/misconfigured"}),
  ]
  monkeypatch.setattr(module, "storage_settings", lambda: projects)
  # sub-projects share their repository's folders
  group = {"group/repo", "group/repo/subproject"}
  expected = {"/algo/outputs/group/repo": group, "/algo/artifacts/group/repo": group, "/algo/{user}/other/repo": {"other/repo"}}
  assert module.project_dirs() == expected
  # cached
  monkeypatch.setattr(module, "storage_settings", lambda: [])
  assert module.project_dirs() == expected


# ==========================================
# Unix permissions (QABOARD_FILES_UNIX_PERMISSIONS)
# ==========================================

from backend.files import UnixAccount, NOBODY, unix_can_read, unix_account


@pytest.fixture
def home(tmp_path):
  """A home folder with private and shared files, owned by the user running the tests"""
  home = tmp_path / "home"
  (home / "alice/private").mkdir(parents=True)
  (home / "alice/shared").mkdir(parents=True)
  (home / "alice/private/secret.txt").write_text("x")
  (home / "alice/shared/notes.txt").write_text("x")
  (home / "alice/group.txt").write_text("x")
  (home / "alice/public.txt").write_text("x")
  home.chmod(0o755)
  (home / "alice").chmod(0o711)  # others can traverse, not list
  (home / "alice/private").chmod(0o700)
  (home / "alice/private/secret.txt").chmod(0o644)  # readable, but behind a private folder
  (home / "alice/shared").chmod(0o755)
  (home / "alice/shared/notes.txt").chmod(0o644)
  (home / "alice/group.txt").chmod(0o640)
  (home / "alice/public.txt").chmod(0o600)
  yield home
  (home / "alice/private").chmod(0o700)


def test_unix_can_read(home):
  alice = UnixAccount(uid=os.getuid(), gids=frozenset())
  colleague = UnixAccount(uid=os.getuid() + 12345, gids=frozenset([(home / "alice/group.txt").stat().st_gid]))
  stranger = UnixAccount(uid=os.getuid() + 12345, gids=frozenset())
  root = str(home)
  for account in (alice, colleague, stranger, NOBODY):
    assert unix_can_read(str(home / "alice/shared/notes.txt"), root, account)
    assert unix_can_read(str(home / "alice/shared"), root, account)
  assert unix_can_read(str(home / "alice/private/secret.txt"), root, alice)
  assert not unix_can_read(str(home / "alice/private/secret.txt"), root, stranger)
  assert not unix_can_read(str(home / "alice/private"), root, stranger)
  # alice's home can be traversed, but not listed
  assert unix_can_read(str(home / "alice"), root, alice)
  assert not unix_can_read(str(home / "alice"), root, stranger)
  assert unix_can_read(str(home / "alice/group.txt"), root, colleague)
  assert not unix_can_read(str(home / "alice/group.txt"), root, stranger)
  assert not unix_can_read(str(home / "alice/public.txt"), root, colleague)
  # nginx will answer 404
  assert unix_can_read(str(home / "alice/missing.txt"), root, stranger)


def test_unix_account(monkeypatch):
  import pwd
  from backend import accounts
  monkeypatch.setattr(accounts, "accounts_dir", Path("/does/not/exist"))
  monkeypatch.setattr(accounts, "_state", {**accounts._state, "checked": 0.0})
  files._unix_account.cache_clear()
  entry = type("pw", (), {"pw_uid": 1000, "pw_gid": 100})
  monkeypatch.setattr(pwd, "getpwnam", lambda name: entry if name == "alice" else (_ for _ in ()).throw(KeyError(name)))
  monkeypatch.setattr(os, "getgrouplist", lambda name, gid: [gid, 10])
  assert unix_account("alice") == UnixAccount(uid=1000, gids=frozenset([100, 10]))
  assert unix_account("unknown") == NOBODY
  assert unix_account(None) == NOBODY
  files._unix_account.cache_clear()


def test_check_read_access_unix_permissions(api_files, dummy_app, monkeypatch, home):
  api_files.config["paths"] = {}
  api_files.config["projects"] = {}
  monkeypatch.setattr(api_files, "project_dirs", lambda: {})
  monkeypatch.setattr(api_files, "files_unix_permissions_roots", [str(home)])
  me = UnixAccount(uid=os.getuid(), gids=frozenset())
  stranger = UnixAccount(uid=os.getuid() + 12345, gids=frozenset())
  monkeypatch.setattr(api_files, "unix_account", lambda user_name: {"alice": me, "bob": stranger}.get(user_name, NOBODY))
  secret = str(home / "alice/private/secret.txt")
  with dummy_app.test_request_context("/"):
    assert status(api_files.check_read_access(str(home / "alice/shared/notes.txt"))) == 200
    assert status(api_files.check_read_access(secret)) == 401
    login(monkeypatch, api_files, "bob")
    assert status(api_files.check_read_access(secret)) == 403
    login(monkeypatch, api_files, "alice")
    assert status(api_files.check_read_access(secret)) == 200
  # symlinks into a private folder don't help
  (home.parent / "link").symlink_to(home / "alice/private")
  login(monkeypatch, api_files, "bob")
  with dummy_app.test_request_context("/"):
    assert status(api_files.check_read_access(str(home.parent / "link/secret.txt"))) == 403


def test_users_html_opened_in_a_tab_gets_the_file_page(api_files, dummy_app):
  """QABOARD_FRAME_HTML, for the files of projects' buckets (nginx decides for the storage's)"""
  def frames(content_type, dest='document', frame='on', download=False):
    headers = {"Sec-Fetch-Dest": dest} if dest else {}
    with dummy_app.test_request_context("/api/v1/files/object", headers=headers, environ_base={"QABOARD_FRAME_HTML": frame}):
      return api_files.frames_file(content_type, download=download)
  for content_type in ("text/html", "application/xhtml+xml", "image/svg+xml", "application/xml", "text/xml; charset=utf-8"):
    assert frames(content_type), content_type
  assert not frames("image/png") and not frames("application/pdf") and not frames("text/plain")
  # what pages fetch, frames, images, and clients that don't say
  for dest in ("iframe", "empty", "image", None):
    assert not frames("text/html", dest=dest), dest
  assert not frames("text/html", download=True)
  # nginx says whether it's on
  assert not frames("text/html", frame="off") and not frames("text/html", frame="")


# Users' files on hosts of their own (QABOARD_FILES_URL, backend/files_host.py)
FILES_URL = "https://files.example.net"


@pytest.fixture
def files_host(monkeypatch):
  from backend import files_host
  monkeypatch.setenv("QABOARD_FILES_URL", FILES_URL + "/")
  monkeypatch.setenv("QABOARD_FILES_SECRET", "s3cret")
  return files_host


@pytest.fixture
def two_projects(api_files, monkeypatch):
  """group/repo (private, bob reads it) and group/other (public)"""
  monkeypatch.setattr(api_files, "project_dirs", lambda: {"/algo/group/repo": {"group/repo"}, "/algo/group/other": {"group/other"}})
  return api_files


def test_files_hosts_per_project(two_projects, files_host, monkeypatch):
  """A host per project: the same for all its files, another for each project, folder of restricted paths, or no project"""
  label = files_host.label_of
  repo = label("/algo/group/repo/run/report.html")
  assert re.fullmatch(r"[a-z2-7]{16}", repo)
  assert repo == label("/algo/group/repo/other/run/plots/a.png") == label("/algo/group/repo/absent")
  others = {label("/algo/group/other/report.html"), label("/algo/public/report.html"), label("/algo/secret/report.html")}
  assert len(others) == 3 and repo not in others
  assert label("/algo/public/a.html") == label("/elsewhere/b.html")
  # a symlink to another project's file isn't served by the host of the project it's in
  monkeypatch.setattr(os.path, "realpath", lambda path: path.replace("/algo/group/other/link", "/algo/group/repo/run"))
  assert label("/algo/group/other/link/report.html") not in (repo, label("/algo/group/other/report.html"))
  # the label says nothing about the project: keyed with the secret
  monkeypatch.setenv("QABOARD_FILES_SECRET", "other")
  assert label("/algo/group/repo/run/report.html") != repo
  assert files_host.host_url(repo) == f"https://{repo}.files.example.net"


def test_files_host_tokens_and_cookies(files_host, monkeypatch):
  """Stateless, signed, for one user's app session and one host; the sign-in token isn't a cookie, nor the reverse"""
  token = files_host.mint_sign_in(7, 3, "abc", now=1000)
  assert files_host.read_sign_in(token, "abc") == (7, 3, 1000 + files_host.SIGN_IN_LIFETIME)
  assert files_host.read_sign_in(token, "abd") is None
  assert files_host.read_cookie(token, "abc") is None
  cookie = files_host.mint_cookie(7, 3, "abc", now=1000)
  assert files_host.read_cookie(cookie, "abc") == (7, 3, 1000 + files_host.COOKIE_LIFETIME)
  assert files_host.read_sign_in(cookie, "abc") is None
  # never past its app session
  assert files_host.read_cookie(files_host.mint_cookie(7, 3, "abc", now=1000, until=5000), "abc").expires == 5000
  version, when, user, session, label, signature = token.split(".")
  for broken in (".".join([version, when, "8", session, label, signature]), ".".join([version, str(int(when) + 3600), user, session, label, signature]),
                 ".".join([version, when, user, "4", label, signature]), ".".join([version, when, user, session, "abd", signature]),
                 "", "x", "1.2.3.4.5", token + ".x", "2" + token[1:]):
    assert files_host.read_sign_in(broken, "abc") is None, broken
  monkeypatch.setenv("QABOARD_FILES_SECRET", "other")
  assert files_host.read_sign_in(token, "abc") is None


def test_files_host_cookies_end_with_the_app_session(files_host, monkeypatch):
  """Signing out of QA-Board (the session revoked), or a session that ended, ends the files hosts' cookies"""
  import datetime
  from backend import database
  from types import SimpleNamespace
  from backend.sign_in import sessions
  monkeypatch.setattr(sessions, "setting", lambda key: {"sessions.idle_days": 30, "sessions.max_days": 90}[key])
  now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
  row = SimpleNamespace(id=3, user_id=7, revoked_at=None, last_seen_at=now, expires_at=now + datetime.timedelta(days=2))
  monkeypatch.setattr(database, "db_session", MagicMock(get=lambda model, session_id: row if session_id == 3 else None))
  assert files_host.app_session(7, 3) is row
  assert files_host.app_session(8, 3) is None and files_host.app_session(7, 4) is None
  # its cookie ends with it, not a week later
  cookie = files_host.set_cookie(7, row, "abc")
  expires = files_host.read_cookie(cookie.split(";")[0].split("=", 1)[1], "abc").expires
  assert abs(expires - (time.time() + 2 * 86400)) < 5
  row.revoked_at = now
  assert files_host.app_session(7, 3) is None
  row.revoked_at, row.expires_at = None, now - datetime.timedelta(seconds=1)
  assert files_host.app_session(7, 3) is None


def test_files_host_links(two_projects, files_host):
  assert files_host.files_url() == FILES_URL
  public = files_host.host_url(files_host.label_of("/algo/public/x"))
  assert files_host.link("/algo/public/a b/r?.html", None) == f"{public}/s/algo/public/a%20b/r%3F.html"
  url = urlsplit(files_host.link("/algo/group/repo/é.html", 7, 3, query="download"))
  label = files_host.label_of("/algo/group/repo/é.html")
  assert f"{url.scheme}://{url.netloc}" == files_host.host_url(label) and url.path == "/_auth"
  query = parse_qs(url.query)
  assert query["next"] == ["/s/algo/group/repo/%C3%A9.html?download"]
  assert files_host.read_sign_in(query["token"][0], label)[:2] == (7, 3)
  assert files_host.cookie_name() == "__Host-qaboard-files"
  # what admins could mistype
  for value in ("files.example.net", "ftp://files.example.net", "https://", "", "https://example.net/files"):
    os.environ["QABOARD_FILES_URL"] = value
    assert files_host.files_url() is None, value
  os.environ["QABOARD_FILES_URL"] = "http://files.test"
  assert files_host.cookie_name() == "qaboard-files"
  # an apex domain as the base: projects' hosts one level under it (one wildcard certificate covers them)
  os.environ["QABOARD_FILES_URL"] = "https://qaboard-files.example/"
  assert files_host.host_url("abc") == "https://abc.qaboard-files.example"
  assert not files_host.same_site("https://abc.qaboard-files.example", "https://qaboard.example.com")


def test_files_host_same_site(files_host):
  assert files_host.registrable_domain("files.qaboard.example.com") == "example.com"
  assert files_host.registrable_domain("a.example.co.uk") == "example.co.uk"
  assert files_host.same_site("https://files.qaboard.example.com", "https://qaboard.example.com")
  assert not files_host.same_site("https://files.example.net", "https://qaboard.example.com")


def test_who_reads_on_the_files_host(files_host, dummy_app, monkeypatch):
  """
  Only the host's own cookie says who reads there, while its app session is active: never the app's cookies nor
  Authorization; only nginx's checks answer
  """
  import datetime
  from types import SimpleNamespace
  from flask import g
  with dummy_app.test_request_context("/api/v1/user/me/", environ_base={"QABOARD_FILES_HOST": "abc"}, headers={"Authorization": "Bearer qab_pat_x"}):
    assert files_host.resolve_actor()[1] == 404
  monkeypatch.setattr(files_host, "ENDPOINTS", {None})
  user = MagicMock(is_active=True, status="active", id=7)
  session = SimpleNamespace(id=3, expires_at=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30))
  signed_in = {(7, 3)}
  monkeypatch.setattr(files_host, "app_session", lambda user_id, session_id: session if (user_id, session_id) in signed_in else None)
  from backend import database
  monkeypatch.setattr(database, "db_session", MagicMock(get=lambda model, user_id: user if user_id == 7 else None))
  def actor(cookie, label="abc"):
    headers = {"Authorization": "Bearer qab_pat_x", "Cookie": f"session=x; __Host-qaboard-files={cookie}"}
    with dummy_app.test_request_context("/", environ_base={"QABOARD_FILES_HOST": label}, headers=headers):
      assert files_host.resolve_actor() is None
      return g.actor.user, g.files_cookie
  assert actor(files_host.mint_cookie(7, 3, "abc")) == (user, None)
  # another host's, expired, someone else's, another session's
  assert actor(files_host.mint_cookie(7, 3, "abd")) == (None, None)
  assert actor(files_host.mint_cookie(7, 3, "abc", now=time.time() - files_host.COOKIE_LIFETIME - 1)) == (None, None)
  assert actor(files_host.mint_cookie(8, 3, "abc")) == (None, None)
  assert actor(files_host.mint_cookie(7, 4, "abc")) == (None, None)
  assert actor("") == (None, None)
  # renewed past half its life, while it's used
  old = actor(files_host.mint_cookie(7, 3, "abc", now=time.time() - files_host.COOKIE_LIFETIME * 0.6))
  assert old[0] == user and old[1].startswith("__Host-qaboard-files=")
  # signed out of QA-Board: its session is revoked, the cookie reads nothing (nginx sends them to the app)
  signed_in.clear()
  assert actor(files_host.mint_cookie(7, 3, "abc")) == (None, None)
  signed_in.add((7, 3))
  user.status, user.is_active = "disabled", False
  assert actor(files_host.mint_cookie(7, 3, "abc")) == (None, None)


def test_the_files_hosts_check(two_projects, files_host, dummy_app, monkeypatch):
  """
  authorize_files on a files host: the files of its project only; with a cookie, refusals are answered like missing
  files (never sent back to the app, which would send them here again); without, a 401: nginx sends them to the app
  """
  from types import SimpleNamespace
  from flask import g
  api_files = two_projects
  monkeypatch.setattr(api_files, "is_readable", lambda path: True)
  monkeypatch.setattr(api_files, "hides_projects", lambda: False)
  repo, other = files_host.label_of("/algo/group/repo/x"), files_host.label_of("/algo/group/other/x")
  public = files_host.label_of("/algo/public/x")
  def check(path, label, user=None, renew=None):
    with dummy_app.test_request_context("/api/v1/files/authorize", environ_base={"QABOARD_FILES_HOST": label, "QABOARD_ORIGINAL_PATH": path}):
      g.actor, g.files_cookie = SimpleNamespace(user=user), renew
      response = api_files.authorize_files()
      return response[1], (response[2] if len(response) > 2 else {})
  public_cache = {"Cache-Control": "no-cache"}
  private_cache = {"Cache-Control": "private, no-cache"}
  assert check("/s/algo/public/r.html", public) == (204, public_cache)
  assert check("/s/algo/group/other/r.html", other) == (204, public_cache)
  assert check("/s/algo/group/repo/r.html", repo)[0] == 401
  login(monkeypatch, api_files, "bob")
  bob = SimpleNamespace(id=7)
  # what's read with the cookie: only the browser keeps it
  assert check("/s/algo/group/repo/r.html", repo, bob) == (204, private_cache)
  assert check("/s/algo/group/repo/r.html", repo, bob, renew="c=1") == (204, {**private_cache, "Set-Cookie": "c=1"})
  # a page of group/other, opened by bob, reads nothing of group/repo on its host: back to the app, which sends it to group/repo's
  for path in ("/s/algo/group/repo/r.html", "/s/algo/public/r.html"):
    assert check(path, other, bob)[0] == 401
  assert check("/s/algo/group/repo/r.html", public)[0] == 401
  login(monkeypatch, api_files, "alice")
  assert check("/s/algo/group/repo/r.html", repo, SimpleNamespace(id=8)) == (403, {"X-QABoard-Hidden": "1"})
  # projects.hide_from_outsiders: without a cookie, missing files go to the app too, which answers like for hidden ones
  monkeypatch.setattr(api_files, "get_current_user", lambda to_jsonify: {"is_authenticated": False})
  monkeypatch.setattr(api_files, "hides_projects", lambda: True)
  monkeypatch.setattr(api_files.bucket_files, "find", lambda path: None)
  assert check("/s/algo/public/absent.html", public)[0] == 401


def test_opening_files_on_their_host(two_projects, files_host, dummy_app, monkeypatch):
  """The app's host sends who opens a file in a tab to its project's host: through /_auth for users, at once for others"""
  from types import SimpleNamespace
  api_files = two_projects
  monkeypatch.setattr(api_files, "is_readable", lambda path: True)
  monkeypatch.setattr(api_files, "hides_projects", lambda: False)
  def open_file(url=None, session_row=None, **environ):
    from flask import g
    with dummy_app.test_request_context(url or "/api/v1/files/open", environ_base=environ):
      if session_row is not None:
        g.session_row = SimpleNamespace(id=session_row)
      response = api_files.open_file()
      return response[1], (response[2] if len(response) > 2 else {}).get("Location")
  public = files_host.host_url(files_host.label_of("/algo/public/x"))
  # anyone, for public files: no sign-in. Like every WSGI variable, the bytes of UTF-8 names come as latin-1
  assert open_file(QABOARD_ORIGINAL_PATH="/s/algo/public/r é.html".encode().decode("latin-1"), QABOARD_ORIGINAL_URI="/s/algo/public/r%20%C3%A9.html?download") \
    == (302, f"{public}/s/algo/public/r%20%C3%A9.html?download")
  assert open_file("/api/v1/files/open?path=/algo/public/../public/r.html") == (302, f"{public}/s/algo/public/r.html")
  assert open_file("/api/v1/files/open")[0] == 400
  # private files: the user signs in first
  assert open_file(QABOARD_ORIGINAL_PATH="/s/algo/group/repo/run/r.html")[0] == 401
  login(monkeypatch, api_files, "alice")
  assert open_file(QABOARD_ORIGINAL_PATH="/s/algo/group/repo/run/r.html")[0] == 403
  login(monkeypatch, api_files, "bob")
  monkeypatch.setattr(api_files, "current_actor", lambda: SimpleNamespace(user=SimpleNamespace(id=7), token=None))
  # signed in without a browser session (the files hosts' cookies need one to end with): sign in again
  assert open_file(QABOARD_ORIGINAL_PATH="/s/algo/group/repo/run/plots/r.html")[0] == 401
  # however it got here (a page of group/other that opened it), the file goes to its own project's host
  repo = files_host.label_of("/algo/group/repo/x")
  for path in ("/s/algo/group/repo/run/plots/r.html", "/s/algo/group/other/../repo/r.html"):
    status, location = open_file(QABOARD_ORIGINAL_PATH=path, session_row=3)
    url = urlsplit(location)
    assert status == 302 and f"{url.scheme}://{url.netloc}{url.path}" == f"{files_host.host_url(repo)}/_auth", path
    assert files_host.read_sign_in(parse_qs(url.query)["token"][0], repo)[:2] == (7, 3)
  # projects.hide_from_outsiders: files that don't exist are answered like hidden ones, before any link
  monkeypatch.setattr(api_files, "hides_projects", lambda: True)
  monkeypatch.setattr(api_files.bucket_files, "find", lambda path: None)
  assert open_file(QABOARD_ORIGINAL_PATH="/s/algo/group/repo/run/absent.html")[0] == 404
  # without files hosts: nothing to open there
  monkeypatch.delenv("QABOARD_FILES_URL")
  assert open_file(QABOARD_ORIGINAL_PATH="/s/algo/public/r.html")[0] == 404


def test_signing_in_on_a_files_host(api_files, files_host, dummy_app, monkeypatch):
  """/_auth: the token from the app's host sets the host's cookie, then the file, without the token in the address"""
  import datetime
  from types import SimpleNamespace
  user = MagicMock(is_active=True, status="active", id=7)
  session = SimpleNamespace(id=3, expires_at=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(days=30))
  signed_in = {(7, 3)}
  monkeypatch.setattr(files_host, "app_session", lambda user_id, session_id: session if (user_id, session_id) in signed_in else None)
  monkeypatch.setattr(api_files, "db_session", MagicMock(get=lambda model, user_id: user if user_id == 7 else None))
  monkeypatch.setenv("QABOARD_URL", "https://qaboard.example.com")
  def sign_in(token, next_="/s/algo/a%20b.html?x=1", label="abc"):
    url = "/api/v1/files/host-auth?" + urlencode({"token": token, "next": next_})
    with dummy_app.test_request_context(url, environ_base={"QABOARD_FILES_HOST": label} if label else {}):
      response = api_files.files_host_sign_in()
      return response[1], (response[2] if len(response) > 2 else {})
  status, headers = sign_in(files_host.mint_sign_in(7, 3, "abc"))
  assert (status, headers["Location"], headers["Cache-Control"]) == (302, "/s/algo/a%20b.html?x=1", "no-store")
  cookie = headers["Set-Cookie"]
  assert cookie.startswith("__Host-qaboard-files=") and all(a in cookie for a in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"))
  assert files_host.read_cookie(cookie.split(";")[0].split("=", 1)[1], "abc")[:2] == (7, 3)
  # only there, for that host, to a file
  assert sign_in(files_host.mint_sign_in(7, 3, "abc"), label="")[0] == 404
  assert sign_in(files_host.mint_sign_in(7, 3, "abd"))[0] == 403
  assert sign_in(files_host.mint_cookie(7, 3, "abc"))[0] == 403
  for target in ("https://evil.example/s/x", "//evil.example/s/x", "/api/v1/user/me", "/s/\\evil", ""):
    assert sign_in(files_host.mint_sign_in(7, 3, "abc"), next_=target)[0] == 400, target
  # an expired link (from the history): the file on the app's host, which makes a new one
  status, headers = sign_in(files_host.mint_sign_in(7, 3, "abc", now=time.time() - 120))
  assert (status, headers["Location"]) == (302, "https://qaboard.example.com/s/algo/a%20b.html?x=1") and "Set-Cookie" not in headers
  # signed out of QA-Board since: no cookie
  signed_in.clear()
  assert sign_in(files_host.mint_sign_in(7, 3, "abc"))[0] == 403
  signed_in.add((7, 3))
  user.is_active = False
  assert sign_in(files_host.mint_sign_in(7, 3, "abc"))[0] == 403


def test_who_caches_files(api_files, dummy_app, monkeypatch):
  """On the app's host too: what's read with credentials is the browser's only (private, no-cache), the rest no-cache"""
  from types import SimpleNamespace
  monkeypatch.setattr(api_files, "is_readable", lambda path: True)
  def check(path):
    with dummy_app.test_request_context("/api/v1/files/authorize", environ_base={"QABOARD_ORIGINAL_PATH": path}):
      response = api_files.authorize_files()
      return response[1], (response[2] if len(response) > 2 else {}).get("Cache-Control")
  assert check("/s/algo/public/r.html") == (204, "no-cache")
  login(monkeypatch, api_files, "bob")
  monkeypatch.setattr(api_files, "current_actor", lambda: SimpleNamespace(user=SimpleNamespace(id=7), token=None))
  assert check("/s/algo/group/repo/r.html") == (204, "private, no-cache")
  assert check("/s/algo/public/r.html") == (204, "private, no-cache")
  monkeypatch.setattr(api_files, "current_actor", lambda: SimpleNamespace(user=None, token=SimpleNamespace(id=1)))
  monkeypatch.setattr(api_files.tokens_lib, "is_images_token", lambda token: False)
  assert check("/s/algo/group/repo/r.html") == (204, "private, no-cache")
