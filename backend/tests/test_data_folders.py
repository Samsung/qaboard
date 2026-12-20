"""
Tests for backend/data_folders.py: folders QA-Board reads (thumbnails, the file viewer) but never changes.
The split that matters: files.is_readable includes them, storage.check_storage_path (writes, deletes, cleanups) never.
"""
from pathlib import Path

import pytest

from backend import config, data_folders, files, storage, settings
from backend.data_folders import DataFolderError, check_path


@pytest.fixture
def folders(tmp_path, monkeypatch):
  """A storage root, a datasets folder outside it, the server's own folders, all under tmp_path"""
  for d in ["storage/project", "datasets/a", "server/data", "server/home", "elsewhere", "system/etc"]:
    (tmp_path / d).mkdir(parents=True)
  (tmp_path / "datasets/a/0001.png").write_bytes(b"png")
  private = [tmp_path / "server/data", tmp_path / "server/home", tmp_path / "datasets/a/.server"]
  monkeypatch.setattr(files, "storage_roots", [tmp_path / "storage"])
  monkeypatch.setattr(files, "private_dirs", lambda: private)
  monkeypatch.setattr(files.locations, "paths", lambda: [])
  monkeypatch.setattr(storage, "storage_roots", [tmp_path / "storage"])
  monkeypatch.setattr(storage, "private_dirs", lambda: private)
  monkeypatch.setattr(data_folders, "SYSTEM_DIRS", (tmp_path / "system/etc",))
  current = []
  monkeypatch.setattr(data_folders, "paths", lambda: list(current))
  current.append(str(tmp_path / "datasets"))
  return tmp_path, current


def test_data_folders_are_readable(folders):
  tmp_path, _ = folders
  assert files.is_readable(str(tmp_path / "datasets"))
  assert files.is_readable(str(tmp_path / "datasets/a/0001.png"))
  assert files.is_readable(str(tmp_path / "storage/project"))
  assert not files.is_readable(str(tmp_path / "elsewhere"))
  assert not files.is_readable(str(tmp_path / "datasets-other"))
  # the previous name reads the same
  assert files.is_listable(str(tmp_path / "datasets/a"))


def test_data_folders_are_never_managed(folders):
  """What writes, deletes, cleans, scans or counts storage checks storage.check_storage_path: never the data folders"""
  tmp_path, _ = folders
  for path in ("datasets", "datasets/a", "datasets/a/0001.png"):
    assert not storage.is_storage_path(tmp_path / path), path
    with pytest.raises(storage.UnsafePathError):
      storage.check_storage_path(tmp_path / path)
  # what jobs.common.storage_root, uploads and scans start from
  assert tmp_path / "datasets" not in storage.all_storage_roots()
  assert storage.is_storage_path(tmp_path / "storage/project")


def test_the_servers_folders_stay_unreadable_in_a_data_folder(folders):
  tmp_path, current = folders
  (tmp_path / "datasets/a/.server").mkdir()
  assert not files.is_readable(str(tmp_path / "datasets/a/.server"))
  # a data folder that contains them (e.g. /home): they stay unreadable
  current.append(str(tmp_path / "server"))
  assert files.is_readable(str(tmp_path / "server"))
  assert not files.is_readable(str(tmp_path / "server/home/.ssh/id_rsa"))


def test_symlinks_out_of_a_data_folder_are_not_followed(folders):
  tmp_path, current = folders
  (tmp_path / "datasets/escape").symlink_to(tmp_path / "elsewhere")
  (tmp_path / "datasets/system").symlink_to(tmp_path / "system/etc")
  assert not files.is_readable(str(tmp_path / "datasets/escape"))
  assert not files.is_readable(str(tmp_path / "datasets/system/passwd"))
  # a data folder replaced by a symlink to a system folder reads nothing
  (tmp_path / "swapped").symlink_to(tmp_path / "system/etc")
  current.append(str(tmp_path / "swapped"))
  assert not files.is_readable(str(tmp_path / "swapped/passwd"))


@pytest.mark.parametrize("path, expected", [
  ("/mnt/nas/datasets/", "/mnt/nas/datasets"),
  ("/mnt/nas//datasets/x/..", "/mnt/nas/datasets"),
  ("//mnt/nas", "/mnt/nas"),
  ("  /mnt/nas ", "/mnt/nas"),
])
def test_paths_are_normalized(path, expected):
  assert check_path(path, check=False) == expected


@pytest.mark.parametrize("path", [
  "", None, 3, "relative/datasets", "~/datasets", "/", "//", "/mnt/..", "/tmp", "/var",
  "/etc", "/etc/ssl", "/proc/self", "/proc", "/sys", "/dev", "/run/secrets", "/usr", "/var/lib/postgresql",
])
def test_invalid_or_forbidden_paths(path):
  with pytest.raises(DataFolderError):
    check_path(path, check=False)


def test_the_servers_own_folders_are_refused(folders):
  tmp_path, _ = folders
  for path in ("server/data", "server/data/cache", "server/home/.ssh", "datasets/a/.server/x"):
    with pytest.raises(DataFolderError) as e:
      check_path(str(tmp_path / path), check=False)
    assert e.value.reason == 'forbidden'
  for path in ("system", "system/etc", "system/etc/x"):
    with pytest.raises(DataFolderError):
      check_path(str(tmp_path / path), check=False)
  # one that contains them is fine: they stay unreadable
  assert check_path(str(tmp_path / "server"), check=False) == str(tmp_path / "server")


def test_the_servers_code_is_refused():
  with pytest.raises(DataFolderError):
    check_path(str(data_folders.CODE_DIR / "backend"), check=False)


def test_the_folder_must_exist_unless_asked(folders):
  tmp_path, _ = folders
  with pytest.raises(DataFolderError) as e:
    check_path(str(tmp_path / "missing"))
  assert e.value.reason == 'not_a_folder'
  assert check_path(str(tmp_path / "missing"), check=False) == str(tmp_path / "missing")


def test_the_setting_checks_its_folders(folders):
  tmp_path, _ = folders
  assert settings.validate(data_folders.KEY, [str(tmp_path / "datasets"), " /mnt/nas "]) == [str(tmp_path / "datasets"), "/mnt/nas"]
  for value in ([str(tmp_path / "system/etc")], ["/"], ["relative"], "/mnt/nas"):
    with pytest.raises(ValueError):
      settings.validate(data_folders.KEY, value)


def test_the_setting_is_edited_in_the_storage_page(monkeypatch):
  """Not in Admin → Settings: each change is a data_folder.* audit event. No environment variable either"""
  definition = settings.DEFINITIONS[data_folders.KEY]
  assert definition.edited_in and definition.env is None
  monkeypatch.setattr(settings, "_database_rows", lambda: {})
  monkeypatch.setattr(settings, "_user_names", lambda: {})
  keys = {s["key"] for s in settings.describe_all()}
  assert data_folders.KEY not in keys and 'storage.exports_root' in keys


def test_add_and_remove_record_audit_events(folders, monkeypatch):
  tmp_path, current = folders
  current.clear()
  saved, events = [], []
  def save(key, value, by=None):
    saved.append((key, value))
    current[:] = value or []
  monkeypatch.setattr(settings, "save", save)
  record = lambda action, **kwargs: events.append((action, kwargs["target_label"]))
  datasets = str(tmp_path / "datasets")
  assert data_folders.add(datasets + "/", record=record) == datasets
  assert saved == [(data_folders.KEY, [datasets])]
  with pytest.raises(DataFolderError) as e:
    data_folders.add(datasets, record=record)
  assert e.value.reason == 'exists'
  with pytest.raises(DataFolderError) as e:
    data_folders.add(str(tmp_path / "system/etc"), record=record)
  assert data_folders.remove(datasets + "/", record=record) == datasets
  assert saved[-1] == (data_folders.KEY, None)
  with pytest.raises(DataFolderError) as e:
    data_folders.remove(datasets, record=record)
  assert e.value.reason == 'not_found'
  assert events == [('data_folder.add', datasets), ('data_folder.remove', datasets)]


def test_serialize(folders, monkeypatch):
  tmp_path, _ = folders
  monkeypatch.setattr(storage, "all_storage_roots", lambda: [tmp_path / "storage"])
  assert data_folders.serialize(str(tmp_path / "datasets")) == {"path": str(tmp_path / "datasets"), "reachable": True, "in_storage": False, "outside_roots": False}
  assert data_folders.serialize(str(tmp_path / "storage/project"))["in_storage"] is True
  assert data_folders.serialize(str(tmp_path / "missing"))["reachable"] is False


def test_data_roots_limit_where_data_folders_can_be(folders, monkeypatch):
  """$QABOARD_DATA_ROOTS: new data folders must be inside, and those added before read nothing outside"""
  tmp_path, current = folders
  (tmp_path / "nas/datasets").mkdir(parents=True)
  (tmp_path / "nas/datasets/0001.png").write_bytes(b"png")
  (tmp_path / "nas/escape").symlink_to(tmp_path / "elsewhere")
  current.append(str(tmp_path / "nas/datasets"))
  monkeypatch.setattr(config, "data_roots", [tmp_path / "nas"])
  assert files.is_readable(str(tmp_path / "nas/datasets/0001.png"))
  # added before the roots were set: ignored, but still listed so that admins can remove it
  assert not files.is_readable(str(tmp_path / "datasets/a/0001.png"))
  assert data_folders.serialize(str(tmp_path / "datasets"))["outside_roots"] is True
  assert data_folders.serialize(str(tmp_path / "nas/datasets"))["outside_roots"] is False
  # the stored setting stays valid, with folders outside the roots
  assert settings.validate(data_folders.KEY, list(current)) == list(current)
  monkeypatch.setattr(settings, "save", lambda key, value, by=None: current.__setitem__(slice(None), value or []))
  record = lambda action, **kwargs: None
  for path in ("elsewhere", "nas/escape", "nas-other"):
    with pytest.raises(DataFolderError) as e:
      data_folders.add(str(tmp_path / path), check=False, record=record)
    assert e.value.reason == 'forbidden'
  current.remove(str(tmp_path / "nas/datasets"))
  assert data_folders.add(str(tmp_path / "nas/datasets"), record=record) == str(tmp_path / "nas/datasets")
  # a folder of a root that's a symlink, the roots resolved too
  (tmp_path / "nas-link").symlink_to(tmp_path / "nas")
  monkeypatch.setattr(config, "data_roots", [tmp_path / "nas-link"])
  assert files.is_readable(str(tmp_path / "nas/datasets/0001.png"))


def test_without_data_roots_admins_are_warned(folders, monkeypatch):
  tmp_path, current = folders
  variable = next(v for v in settings.SERVER_VARIABLES if v.name == 'QABOARD_DATA_ROOTS')
  monkeypatch.setattr(config, "data_roots", [])
  assert "Not set" in variable.warning()
  current.clear()
  assert variable.warning() is None
  current.append(str(tmp_path / "datasets"))
  monkeypatch.setattr(config, "data_roots", [tmp_path / "nas"])
  assert str(tmp_path / "datasets") in variable.warning()
  monkeypatch.setattr(config, "data_roots", [tmp_path])
  assert variable.warning() is None


def test_new_servers_require_data_roots(folders, monkeypatch):
  """storage.data_roots_required (saved by the setup of new servers): without $QABOARD_DATA_ROOTS, nothing is added or read"""
  tmp_path, current = folders
  monkeypatch.setattr(config, "data_roots", [])
  assert files.is_readable(str(tmp_path / "datasets/a/0001.png"))
  monkeypatch.setenv("QABOARD_DATA_ROOTS_REQUIRED", "true")
  assert data_folders.roots_required()
  assert not files.is_readable(str(tmp_path / "datasets/a/0001.png"))
  assert data_folders.serialize(str(tmp_path / "datasets"))["outside_roots"] is True
  with pytest.raises(DataFolderError) as e:
    data_folders.add(str(tmp_path / "elsewhere"), record=lambda action, **kwargs: None)
  assert e.value.reason == 'forbidden' and "QABOARD_DATA_ROOTS" in str(e.value)
  variable = next(v for v in settings.SERVER_VARIABLES if v.name == 'QABOARD_DATA_ROOTS')
  assert "required on this server" in variable.warning()
  # with the roots, as on any server
  monkeypatch.setattr(config, "data_roots", [tmp_path])
  assert files.is_readable(str(tmp_path / "datasets/a/0001.png"))
  # only the environment changes it: not an admin's session in Admin → Settings
  assert settings.DEFINITIONS['storage.data_roots_required'].edited_in


def test_why_a_file_is_not_read(folders, monkeypatch):
  """The 403 of a file the server doesn't read says what admins change (files.not_readable), without naming their folders"""
  tmp_path, _ = folders
  monkeypatch.setattr(config, "data_roots", [])
  monkeypatch.setenv("QABOARD_DATA_ROOTS_REQUIRED", "false")
  body = files.not_readable(str(tmp_path / "elsewhere/x.png"))
  assert (body['reason'], body['detail']) == ('not-listable', 'no_data_folder') and "Data folders" in body['error']
  assert files.not_readable(str(tmp_path / "server/data/x"))['detail'] == 'server_folder'
  # required and not set: the first thing to fix, even for files in a data folder
  monkeypatch.setenv("QABOARD_DATA_ROOTS_REQUIRED", "true")
  for path in ("elsewhere/x.png", "datasets/a/0001.png"):
    body = files.not_readable(str(tmp_path / path))
    assert body['detail'] == 'data_roots_unset' and "QABOARD_DATA_ROOTS" in body['error']
  # set, but the data folder is outside
  monkeypatch.setattr(config, "data_roots", [tmp_path / "storage"])
  body = files.not_readable(str(tmp_path / "datasets/a/0001.png"))
  assert body['detail'] == 'outside_data_roots' and str(tmp_path) not in body['error']
