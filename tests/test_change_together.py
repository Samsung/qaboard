"""
Pieces in different directories that must agree, and that no other test compares: the endpoints `qa` calls and the server's,
those the tests' fake servers answer, and nginx's configuration, written twice.
Names and constants: test_same_names.py. What several implementations answer: test_same_answers.py, and the shared fixtures.
"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = '/api/v1/'


def server_routes() -> list[str]:
  """The server's routes: /api/v1/output/{}, with {} for parameters"""
  routes = set()
  for module in (ROOT / 'backend' / 'backend').rglob('*.py'):
    for path in re.findall(r"""@app\.route\(\s*["']([^"']+)["']""", module.read_text(encoding='utf-8')):
      routes.add(re.sub(r'<path:[^<>]+>', '{*}', path) if '<path:' in path else path)
  return sorted(re.sub(r'<[^<>]+>', '{}', path) for path in routes)


def is_route(path: str, routes: list[str]) -> bool:
  """
  Whether the server has it. `path` has {} for what's only known when it runs: a parameter of the route, else a fixed part
  of it, f"input-buckets/{what}"
  """
  segments = path.split('?')[0].rstrip('/').split('/')
  for route in routes:
    parts = route.rstrip('/').split('/')
    if '{*}' in parts:
      # <path:name>: any number of segments, at the end
      parts, compared = parts[:parts.index('{*}')], segments[:parts.index('{*}')]
    else:
      compared = segments
    if len(parts) != len(compared):
      continue
    pairs = list(zip(parts, compared))
    if all('{' in part or part == segment for part, segment in pairs) or all('{' in segment or part == segment for part, segment in pairs):
      return True
  return False


def text_of(node: ast.AST) -> str | None:
  """A string in the code, with {} for the values of an f-string"""
  if isinstance(node, ast.Constant):
    return node.value if isinstance(node.value, str) else None
  if isinstance(node, ast.JoinedStr):
    return ''.join(str(part.value) if isinstance(part, ast.Constant) else '{}' for part in node.values)
  return None


def called_endpoints(source: str) -> list[tuple[int, str]]:
  """
  The endpoints a module of qaboard/ calls: f"{api_prefix}/commit/{commit}", request_json(server, 'config'),
  api.get('commits'). Not those whose name is a variable.
  """
  found = []
  for node in ast.walk(ast.parse(source)):
    if isinstance(node, ast.JoinedStr) and isinstance(node.values[0], ast.FormattedValue) and len(node.values) > 1:
      base = node.values[0].value
      name = base.attr if isinstance(base, ast.Attribute) else getattr(base, 'id', '')
      rest = (text_of(node) or '')[len('{}'):]
      if name == 'api_prefix' and re.fullmatch(r'/[a-z]\S*', rest):  # not a message with a URL
        found.append((node.lineno, rest))
    elif isinstance(node, ast.Call):
      name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', '')
      owner = getattr(node.func.value, 'id', '') if isinstance(node.func, ast.Attribute) else ''
      place = 1 if name == 'request_json' else 0 if owner == 'api' and name in ('get', 'post') or owner == 'self' and name == '_post' else None
      if place is not None and len(node.args) > place:
        # a condition: both
        argument = node.args[place]
        for option in (argument.body, argument.orelse) if isinstance(argument, ast.IfExp) else (argument,):
          if (path := text_of(option)) and re.match(r'/?[a-z]', path):
            found.append((node.lineno, path))
  return [(line, path.removeprefix(API)) for line, path in found]


class TestEndpoints(unittest.TestCase):
  routes: list[str]

  @classmethod
  def setUpClass(cls):
    cls.routes = server_routes()

  def test_qa_calls_endpoints_the_server_has(self):
    calls = {f"{file.relative_to(ROOT)}:{line}": path for file in (ROOT / 'qaboard').rglob('*.py') for line, path in called_endpoints(file.read_text(encoding='utf-8'))}
    self.assertGreater(len(calls), 35, "this test doesn't find the calls anymore: see called_endpoints")
    unknown = {where: path for where, path in calls.items() if not is_route(API + path.lstrip('/'), self.routes)}
    self.assertEqual(unknown, {}, "`qa` calls endpoints that no @app.route of backend/backend/ has")

  def test_the_fake_servers_answer_like_the_server(self):
    for name in ('fake_qaboard.py', 'test_active_run.py'):
      source = (ROOT / 'tests' / name).read_text(encoding='utf-8')
      paths = {path for node in ast.walk(ast.parse(source)) if (path := text_of(node)) and re.fullmatch(r'/api/v1/[^\s\\]+', path)}
      self.assertTrue(paths, name)
      # "/api/v1/output/": the start of routes
      starts = [path for path in paths if not is_route(path, self.routes) and not any(route.startswith(path) for route in self.routes)]
      self.assertEqual(starts, [], f"tests/{name} answers endpoints the server doesn't have")


def nginx_locations(text: str, snippets: Path) -> dict[str, list[str]]:
  """{location: its directives}, without comments, nor the {{ }} of Helm. "" for the server's own"""
  text = re.sub(r'\{\{-?.*?\}\}', '{{}}', text)
  text = re.sub(r'(?m)^\s*#.*$|\s#\s.*$|^\{\{\}\}$', '', text)
  # the chart has the text of this one
  text = text.replace('include snippets/qaboard-app-headers.conf;', re.sub(r'(?m)^\s*#.*$', '', (snippets / 'qaboard-app-headers.conf').read_text()))
  found: dict[str, list[str]] = {'': []}
  location = ''
  for line in (line.strip() for line in text.splitlines()):
    if match := re.match(r'location (.*?)\s*\{$', line):
      location = match[1]
      found[location] = []
    elif line == '}':
      location = ''
    elif line and not line.startswith('server {'):
      found[location].append(re.sub(r'\s+', ' ', line))
  return {name: sorted(lines) for name, lines in found.items()}


class TestNginxTwice(unittest.TestCase):
  # what each deployment has of its own: where the services are, and its names
  OWN = re.compile(r'(proxy_pass|resolver|listen|server_name|set \$qaboard_mcp|proxy_set_header Host) ')

  def test_the_charts_server_is_docker_composes(self):
    snippets = ROOT / 'services' / 'nginx' / 'snippets'
    compose, chart = (nginx_locations((ROOT / file).read_text(), snippets) for file in ('services/nginx/conf.d/qaboard.conf', 'charts/qaboard/files/qaboard.conf'))
    self.assertGreater(len(compose), 8)
    both = "services/nginx/conf.d/qaboard.conf (compose) and charts/qaboard/files/qaboard.conf (Helm) differ: change both"
    self.assertEqual(sorted(compose), sorted(chart), both)
    for location, directives in compose.items():
      with self.subTest(location=location or 'server'):
        self.assertEqual([d for d in directives if not self.OWN.match(d)], [d for d in chart[location] if not self.OWN.match(d)], both)


if __name__ == '__main__':
  unittest.main()
