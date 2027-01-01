"""The OpenAPI document (backend/openapi.yaml) is valid, and describes routes that exist"""
import re
from pathlib import Path

import pytest
import yaml

BACKEND = Path(__file__).resolve().parent.parent / 'backend'
HTTP_METHODS = {'get', 'post', 'put', 'patch', 'delete'}


def load():
  with (BACKEND / 'openapi.yaml').open(encoding='utf-8') as f:
    return yaml.safe_load(f)


def source_routes():
  """{(path with {} for parameters, method)} for the @app.route of the API's modules"""
  routes = set()
  decorator = re.compile(r"""@app\.route\(\s*["']([^"']+)["']\s*(?:,\s*methods\s*=\s*\[([^\]]*)\])?""")
  for module in (BACKEND / 'api').glob('*.py'):
    for path, methods in decorator.findall(module.read_text(encoding='utf-8')):
      methods = re.findall(r"""["'](\w+)["']""", methods) or ['GET']
      for method in methods:
        routes.add((re.sub(r'<(?:[^:<>]+:)?[^<>]+>', '{}', path), method.lower()))
  return routes


def test_no_key_is_written_twice():
  """PyYAML keeps the last one without a word, and hides the other's parameters. Other parsers refuse the document"""
  twice = []

  def visit(node):
    if isinstance(node, yaml.MappingNode):
      keys = [key.value for key, _ in node.value]
      twice.extend(f"{key.value}, line {key.start_mark.line + 1}" for i, (key, _) in enumerate(node.value) if key.value in keys[:i])
      for _, value in node.value:
        visit(value)
    elif isinstance(node, yaml.SequenceNode):
      for value in node.value:
        visit(value)

  visit(yaml.compose((BACKEND / 'openapi.yaml').read_text(encoding='utf-8')))
  assert not twice, f"Written twice in backend/openapi.yaml: {twice}"


def test_the_document_is_valid_openapi():
  validator = pytest.importorskip('openapi_spec_validator')
  validator.validate(load())


# What describes a value, in the document. Not: `{description: A path, relative to its folder}`, where the comma ends the
# description, and starts the key "relative to its folder"
KEYWORDS = set("""type format description properties items additionalProperties enum const allOf oneOf anyOf not $ref required default example
examples deprecated minimum maximum exclusiveMinimum minLength maxLength minItems maxItems uniqueItems minProperties maxProperties pattern title readOnly writeOnly""".split())


def schemas_in(node, where=''):
  """(where, schema): those of the parameters, bodies and answers, and what they are made of"""
  if isinstance(node, list):
    for i, child in enumerate(node):
      yield from schemas_in(child, f"{where}[{i}]")
  if not isinstance(node, dict):
    return
  for key, child in node.items():
    if key in ('schema', 'items', 'additionalProperties') and isinstance(child, dict):
      yield f"{where}.{key}", child
    if key in ('schemas', 'properties') and isinstance(child, dict):
      yield from ((f"{where}.{name}", schema) for name, schema in child.items())
    if key not in ('example', 'examples', 'default'):
      yield from schemas_in(child, f"{where}.{key}")


def test_descriptions_with_commas_are_quoted():
  unknown = [f"{where}: {key!r}" for where, schema in schemas_in(load()) for key in schema if key not in KEYWORDS]
  assert not unknown, f"Not keywords of schemas: quote the description before them: {unknown}"


def test_documented_paths_are_routes():
  spec = load()
  routes = source_routes()
  base = spec['servers'][0]['url']
  missing = []
  for path, operations in spec['paths'].items():
    for method in set(operations) & HTTP_METHODS:
      route = (re.sub(r'\{[^}]+\}', '{}', base + path), method)
      if route not in routes:
        missing.append(f"{method.upper()} {base}{path}")
  assert not missing, f"Documented, but not routes of backend/api/: {missing}"


# Every route of these is documented: settings people change in the web app, so that scripts and coding agents can
# set up a server and its projects with `qa api` (paths relative to /api/v1)
DOCUMENTED_PREFIXES = ('/admin/', '/project/', '/projects', '/storage/', '/service-accounts', '/user/', '/auth/device', '/setup', '/audit/', '/directory', '/milestones')
# ...except, with why
NOT_DOCUMENTED = {
  ('/admin/authorize', 'get'): "nginx asks it before serving the admin tools (auth_request), not for scripts",
  ('/admin/pgadmin/authorize', 'get'): "nginx asks it before serving pgAdmin (auth_request), not for scripts",
  ('/admin/oauth/clients/{}', 'patch'): "the same as POST, documented",
  ('/project/view', 'post'): "the web app counts the pages people open",
  ('/milestones/import/', 'post'): "the web app moves milestones browsers saved before October 2026, once",
  ('/milestones/import', 'post'): "the web app moves milestones browsers saved before October 2026, once",
  ('/user/token/', 'post'): "legacy, POST /user/tokens replaces it",
  ('/user/auth/', 'post'): "the web app's sign-in form; scripts use tokens",
  ('/user/logout/', 'post'): "the web app's sign-out; scripts revoke their token",
  ('/user/signup/', 'post'): "the web app's sign-up form",
  ('/user/signup/continue', 'post'): "the web app's sign-up form, after the email is confirmed",
  ('/user/verify-email', 'post'): "the link of the email that confirms a sign-up",
  ('/user/verify-email/', 'post'): "the link of the email that confirms a sign-up",
  ('/user/verify-email/resend', 'post'): "the web app's sign-up form",
  ('/user/verify-email/resend/', 'post'): "the web app's sign-up form",
  ('/user/auth/password-reset', 'post'): "the web app's Forgot password form",
  ('/user/auth/password-reset/check', 'post'): "the link of the password reset email",
  ('/user/auth/password-reset/confirm', 'post'): "the link of the password reset email",
}


def test_settings_routes_are_documented():
  spec = load()
  base = spec['servers'][0]['url']
  documented = {(re.sub(r'\{[^}]+\}', '{}', path), method) for path, operations in spec['paths'].items() for method in set(operations) & HTTP_METHODS}
  missing = []
  for route, method in sorted(source_routes()):
    path = route[len(base):]
    if not route.startswith(base) or not path.startswith(DOCUMENTED_PREFIXES) or (path, method) in NOT_DOCUMENTED:
      continue
    # the same route with a trailing slash
    if (path.rstrip('/'), method) in documented or (path, method) in documented or (path.rstrip('/') + '/', method) in documented:
      continue
    missing.append(f"{method.upper()} {route}")
  assert not missing, f"Document these in backend/openapi.yaml (or say why not in NOT_DOCUMENTED): {missing}"
  stale = [route for route in NOT_DOCUMENTED if (base + route[0], route[1]) not in source_routes()]
  assert not stale, f"Not routes anymore, remove them from NOT_DOCUMENTED: {stale}"


def test_operations_have_ids_summaries_and_tags():
  spec = load()
  tags = {t['name'] for t in spec['tags']}
  ids = []
  for path, operations in spec['paths'].items():
    for method in set(operations) & HTTP_METHODS:
      operation = operations[method]
      assert operation.get('summary'), f"{method} {path}"
      assert set(operation.get('tags', [])) <= tags and operation.get('tags'), f"{method} {path}"
      ids.append(operation['operationId'])
  assert len(ids) == len(set(ids))


def test_served_with_this_servers_address(dummy_app):
  from backend.api.openapi import openapi_json
  with dummy_app.test_request_context('/api/v1/openapi.json', headers={'X-Forwarded-Prefix': '/qaboard/'}):
    response = openapi_json()
  spec = response.get_json()
  assert spec['servers'][0]['url'] == '/qaboard/api/v1'
  assert spec['info']['title'] == 'QA-Board API'
  assert '/commit/{commit}/compare' in spec['paths']


def test_docs_page(dummy_app):
  from backend.api.openapi import api_docs, swagger_ui_dist
  with dummy_app.test_request_context('/api/v1/docs/'):
    response = api_docs()
  page = response.get_data(as_text=True)
  assert response.mimetype == 'text/html'
  # relative: works behind a path prefix
  assert 'url: "../openapi.json"' in page
  if swagger_ui_dist() is not None:
    assert 'src="./swagger-ui-bundle.js"' in page
    with dummy_app.test_request_context('/api/v1/docs/swagger-ui-bundle.js'):
      asset = api_docs('swagger-ui-bundle.js')
      asset.direct_passthrough = False
      assert asset.status_code == 200 and 'javascript' in asset.mimetype
      asset.close()
  else:
    assert 'cdn.jsdelivr.net' in page
