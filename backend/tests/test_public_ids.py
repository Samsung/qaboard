"""Public ids of runs (backend/public_ids.py)"""
from flask import Flask

from backend.public_ids import new_public_id, is_public_id, parse_ref, RefConverter, MAX_ID


def test_new_public_ids_are_random_base32():
  ids = {new_public_id() for _ in range(1000)}
  assert len(ids) == 1000
  assert all(is_public_id(i) and not i.isdigit() for i in ids)


def test_parse_ref():
  assert parse_ref(12) == ('id', 12)
  assert parse_ref('12') == ('id', 12)
  assert parse_ref('abcdefghijklmnop') == ('public_id', 'abcdefghijklmnop')
  # neither kind: not found, never a database error
  for value in [None, True, -1, MAX_ID + 1, str(MAX_ID + 1), '', 'abc', 'ABCDEFGHIJKLMNOP', 'abcdefghijklmno1', '1e3', 1.5, ['1']]:
    assert parse_ref(value) is None, value


def test_routes_take_both_kinds_of_ids():
  app = Flask(__name__)
  app.url_map.converters['ref'] = RefConverter

  @app.route('/runs/<ref:output_id>')
  def run(output_id):
    return {'type': type(output_id).__name__, 'value': output_id}

  client = app.test_client()
  assert client.get('/runs/12').get_json() == {'type': 'int', 'value': 12}
  assert client.get('/runs/abcdefghijklmnop').get_json() == {'type': 'str', 'value': 'abcdefghijklmnop'}
  assert client.get('/runs/abc').status_code == 404
  assert client.get('/runs/-1').status_code == 404


def test_the_same_definition_as_qa():
  # qa chooses the public ids of the runs it creates (POST /api/v1/output/): one definition for both
  import qaboard.public_ids
  import backend.public_ids
  assert backend.public_ids.new_public_id is qaboard.public_ids.new_public_id
  assert backend.public_ids.is_public_id is qaboard.public_ids.is_public_id
  assert is_public_id(qaboard.public_ids.new_public_id())
  # only digits would read as integer ids: never taken from a client
  assert not is_public_id('2222222222222222')
