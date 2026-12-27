"""`qa api`: QA-Board's HTTP API from the shell, with the sign-in (qaboard/api_command.py)"""
import json
import os
import unittest
from importlib import import_module
from unittest import mock
from urllib.parse import urlsplit

from click.testing import CliRunner

from tests.test_auth import AuthTestCase, SERVER, response

SPEC = {
  "openapi": "3.1.0",
  "paths": {
    "/admin/settings": {
      "get": {"tags": ["Administration"], "operationId": "listSettings", "summary": "List the settings",
              "responses": {"200": {"$ref": "#/components/responses/Settings"}}},
      "post": {"tags": ["Administration"], "operationId": "changeSettings", "summary": "Change settings"},
    },
    "/project/storage": {
      "get": {"tags": ["Project settings"], "operationId": "listBuckets", "summary": "List a project's buckets"},
    },
  },
  "components": {"responses": {"Settings": {"description": "The settings", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Setting"}}}}},
                 "schemas": {"Setting": {"type": "object", "properties": {"parent": {"$ref": "#/components/schemas/Setting"}}}}},
}


class Server:
  """Replaces requests.Session.request: `answers` maps (method, path) to a response"""
  def __init__(self, answers):
    self.answers, self.calls = answers, []

  def __call__(self, method, url, headers=None, params=None, json=None, **kwargs):
    self.calls.append({"method": method, "path": urlsplit(url).path, "headers": headers or {}, "params": params, "json": json})
    # not `or`: responses with an error status are falsy
    key = (method, urlsplit(url).path)
    return self.answers[key] if key in self.answers else response(404, {"error": "Not found"})


class TestApi(AuthTestCase):
  def qa_api(self, *args, answers=None, input=None):
    from qaboard.api_command import api
    server = Server(answers or {})
    with mock.patch('requests.Session.request', server):
      result = CliRunner().invoke(api, ['--server', SERVER, *args], input=input, catch_exceptions=False)
    result.server = server
    return result

  def test_get(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12})
    result = self.qa_api('admin/settings', answers={('GET', '/api/v1/admin/settings'): response(200, {"settings": []})})
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(json.loads(result.stdout), {"settings": []})
    [call] = result.server.calls
    self.assertEqual(call["headers"]["Authorization"], "Bearer qab_pat_saved")

  def test_paths(self):
    from qaboard.api_command import api_path
    for path in ('admin/settings', '/admin/settings', '/api/v1/admin/settings', f'{SERVER}/api/v1/admin/settings'):
      self.assertEqual(api_path(path, SERVER), 'admin/settings')
    self.assertEqual(api_path('/project/storage?project=a/b', SERVER), 'project/storage?project=a/b')

  def test_fields(self):
    answers = {('POST', '/api/v1/admin/settings'): response(200, {}), ('GET', '/api/v1/project/storage'): response(200, {}),
               ('DELETE', '/api/v1/admin/data-folders'): response(200, {})}
    # a JSON body: -f is text, -F is JSON
    result = self.qa_api('admin/settings', '-f', 'name=42', '-F', 'values={"tokens.cli_idle_expiry_days": 90}', '-F', 'n=3', '-F', 'flag=true', answers=answers)
    self.assertEqual(result.exit_code, 0, result.output)
    call = result.server.calls[0]
    self.assertEqual((call["method"], call["params"]), ('POST', None))
    self.assertEqual(call["json"], {"name": "42", "values": {"tokens.cli_idle_expiry_days": 90}, "n": 3, "flag": True})
    # in the query string
    result = self.qa_api('project/storage', '-X', 'GET', '-f', 'project=a/b', answers=answers)
    self.assertEqual(result.server.calls[0]["params"], {"project": "a/b"})
    result = self.qa_api('-X', 'delete', 'admin/data-folders', '-f', 'path=/mnt/x', answers=answers)
    self.assertEqual((result.server.calls[0]["method"], result.server.calls[0]["params"]), ('DELETE', {"path": "/mnt/x"}))

  def test_input(self):
    answers = {('POST', '/api/v1/project/storage'): response(200, {"saved": True})}
    result = self.qa_api('project/storage', '--input', '-', '-f', 'scope=a/b', input='{"bucket": "results", "dry_run": true}', answers=answers)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(result.server.calls[0]["json"], {"bucket": "results", "dry_run": True, "scope": "a/b"})

  def test_errors(self):
    answers = {('GET', '/api/v1/admin/settings'): response(403, {"error": "This token can't use the admin API: it needs the \"admin\" scope.", "reason": "missing_scope", "required": "admin"})}
    result = self.qa_api('admin/settings', answers=answers)
    self.assertEqual(result.exit_code, 1)
    # the answer, on stdout, for scripts
    self.assertEqual(json.loads(result.stdout)["reason"], "missing_scope")
    self.assertIn('qa auth login --scope admin', result.output)

  def test_the_admin_sign_in_is_used(self):
    self.save({'user': 'alice', 'token': 'qab_pat_saved', 'token_id': 12,
               'admin': {'user': 'alice', 'token': 'qab_pat_admin', 'token_id': 40, 'expires_at': '2099-01-01T00:00:00Z'}})
    result = self.qa_api('admin/settings', answers={('GET', '/api/v1/admin/settings'): response(200, {})})
    self.assertEqual(result.server.calls[0]["headers"]["Authorization"], "Bearer qab_pat_admin")
    with mock.patch.dict(os.environ, {'QABOARD_TOKEN': 'qab_pat_env'}):
      result = self.qa_api('admin/settings', answers={('GET', '/api/v1/admin/settings'): response(200, {})})
    self.assertEqual(result.server.calls[0]["headers"]["Authorization"], "Bearer qab_pat_env")

  def test_list_and_describe(self):
    answers = {('GET', '/api/v1/openapi.json'): response(200, SPEC)}
    result = self.qa_api('--list', answers=answers)
    self.assertEqual(result.exit_code, 0, result.output)
    self.assertEqual(len(result.stdout.splitlines()), 3)
    result = self.qa_api('--list', 'project', 'bucket', answers=answers)
    self.assertEqual(result.stdout.split(), ['GET', '/project/storage', 'List', "a", "project's", 'buckets'])
    result = self.qa_api('--describe', 'admin/settings', answers=answers)
    described = json.loads(result.stdout)
    self.assertEqual([(d["method"], d["path"]) for d in described], [('GET', '/admin/settings'), ('POST', '/admin/settings')])
    # $refs are resolved, and recursive schemas stop
    schema = described[0]["responses"]["200"]["content"]["application/json"]["schema"]
    self.assertEqual(schema["properties"]["parent"], {"$ref": "#/components/schemas/Setting"})
    result = self.qa_api('--describe', 'nothing', 'here', answers=answers)
    self.assertNotEqual(result.exit_code, 0)

  def test_needs_no_project(self):
    COMMANDS_WITHOUT_PROJECT = import_module('qaboard.qa').COMMANDS_WITHOUT_PROJECT
    self.assertIn('api', COMMANDS_WITHOUT_PROJECT)


if __name__ == '__main__':
  unittest.main()
