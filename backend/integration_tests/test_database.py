"""backend/database.py's settings"""
import importlib.util
from pathlib import Path

import pytest


def load_database_module():
  path = Path(__file__).parent.parent / "backend" / "database.py"
  spec = importlib.util.spec_from_file_location("backend._database_under_test", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  module.engine.dispose()
  return module


@pytest.mark.parametrize("value, echo", [("", False), ("0", False), ("false", False), ("true", True), ("1", True)])
def test_db_echo(monkeypatch, value, echo):
  monkeypatch.setenv('QABOARD_DB_ECHO', value)
  assert load_database_module().engine.echo is echo


def holding_a_connection_read_settings(threads: int, timeout: float = 20) -> float:
  """`threads` sessions each hold a connection of the pool, then read the settings: how long they all took"""
  import threading
  import time
  from sqlalchemy import text
  from backend import settings
  from backend.database import Session
  errors = []

  def request():
    session = Session()
    try:
      session.execute(text("SELECT 1"))
      time.sleep(0.2)  # every thread holds its connection at once
      settings._database_rows()
    except Exception as e:
      errors.append(e)
    finally:
      session.close()

  started = time.monotonic()
  workers = [threading.Thread(target=request) for _ in range(threads)]
  for worker in workers:
    worker.start()
  for worker in workers:
    worker.join(timeout)
  assert not errors
  return time.monotonic() - started


@pytest.mark.parametrize("expired", [False, True], ids=["never read", "expired"])
def test_reading_settings_never_waits_for_the_sessions_pool(app, caplog, expired):
  # More threads than the pool has connections (werkzeug's, or uwsgi's raised): from the sessions' pool, every
  # connection was held by a session waiting for a second one, until pool_timeout (30 s), for each settings read
  from backend import settings
  from backend.database import engine
  settings.invalidate_cache()
  if expired:
    settings._database_rows()
    settings._cache["loaded_at"] = 0.0
  threads = engine.pool.size() + engine.pool._max_overflow + 3
  assert holding_a_connection_read_settings(threads) < 10
  assert "Could not read the settings" not in caplog.text
  assert settings._fresh_rows() is not None


def test_settings_read_last_are_kept_when_a_read_fails(app, monkeypatch):
  # The defaults would undo what admins set (e.g. actions they turned off) until the next read
  from backend import settings
  from backend import database
  from backend.models import Setting
  from backend.database import db_session
  db_session.add(Setting(key='web.footer', value={"value": "ours"}))
  db_session.commit()
  settings.invalidate_cache()
  assert settings._database_rows()['web.footer']['value'] == 'ours'
  version = settings.version()
  side_engine = database.side_engine

  class Down:
    def connect(self):
      raise TimeoutError()
  monkeypatch.setattr(database, 'side_engine', Down())
  settings._cache["loaded_at"] = 0.0
  assert settings._database_rows()['web.footer']['value'] == 'ours'
  assert settings.version() == version
  # tried again once they expire
  settings._cache["loaded_at"] = 0.0
  monkeypatch.setattr(database, 'side_engine', side_engine)
  assert settings._database_rows()['web.footer']['value'] == 'ours'


def test_settings_are_the_defaults_when_never_read(app, monkeypatch):
  from backend import settings
  from backend import database

  class Down:
    def connect(self):
      raise TimeoutError()
  monkeypatch.setattr(database, 'side_engine', Down())
  settings.invalidate_cache()
  assert settings._database_rows() == {}
