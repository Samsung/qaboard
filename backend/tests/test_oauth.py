"""
QA-Board's OAuth 2.1 authorization server (backend/oauth.py): what it checks, without a database.
The flow, on PostgreSQL: integration_tests/test_oauth.py.
"""
import re
import ast
import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from werkzeug.datastructures import MultiDict

from backend import oauth


REDIRECT_URI = "https://openwebui.example.com/oauth/clients/mcp:qaboard/callback"
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(b"v" * 43).digest()).rstrip(b'=').decode()


@pytest.fixture
def client(monkeypatch):
  registered = SimpleNamespace(id=1, client_id="qab_app_x", name="Open WebUI", redirect_uris=[REDIRECT_URI], kind="registered", secret_hash="x")
  monkeypatch.setattr(oauth, 'find_client', lambda client_id: registered if client_id == registered.client_id else None)
  return registered


def params(**changes):
  values = {"client_id": "qab_app_x", "redirect_uri": REDIRECT_URI, "response_type": "code", "code_challenge": CHALLENGE,
            "code_challenge_method": "S256", "state": "xyz", **changes}
  return MultiDict([(k, v) for k, v in values.items() if v is not None])


def test_metadata(monkeypatch):
  from backend import oauth_client_metadata
  monkeypatch.setattr(oauth_client_metadata, 'allowed_hosts', lambda: [])
  metadata = oauth.metadata("https://qa.example.com")
  assert metadata["issuer"] == "https://qa.example.com"
  assert metadata["token_endpoint"] == "https://qa.example.com/api/v1/oauth/token"
  assert metadata["code_challenge_methods_supported"] == ["S256"]
  assert metadata["authorization_response_iss_parameter_supported"] is True
  assert "client_id_metadata_document_supported" not in metadata and "none" not in metadata["token_endpoint_auth_methods_supported"]
  # Claude uses metadata documents only with both
  monkeypatch.setattr(oauth_client_metadata, 'allowed_hosts', lambda: ["claude.ai"])
  metadata = oauth.metadata("https://qa.example.com")
  assert metadata["client_id_metadata_document_supported"] is True and "none" in metadata["token_endpoint_auth_methods_supported"]


@pytest.mark.parametrize("uri, ok", [
  (REDIRECT_URI, True),
  ("https://openwebui.example.com/oauth/clients/mcp:qaboard/callback/", False),
  ("https://openwebui.example.com:8443/oauth/clients/mcp:qaboard/callback", False),
  # apps on the user's computer pick their port (RFC 8252 §7.3)
  ("http://localhost:53682/callback", True),
  ("http://localhost/callback", True),
  ("http://127.0.0.1:4000/callback", True),
  ("http://127.0.0.1:4000/other", False),
  ("http://localhost:4000/callback?x=1", False),
  ("http://127.0.0.2:4000/callback", False),
  ("https://localhost:4000/callback", False),
  ("http://localhost:99999/callback", False),
])
def test_redirect_uri_allowed(uri, ok):
  assert oauth.redirect_uri_allowed(uri, [REDIRECT_URI, "http://localhost/callback", "http://127.0.0.1/callback"]) == ok


def test_pkce():
  assert oauth.pkce_matches("v" * 43, CHALLENGE)
  assert not oauth.pkce_matches("w" * 43, CHALLENGE)
  # too short, or not a string
  assert not oauth.pkce_matches("v" * 42, CHALLENGE)
  assert not oauth.pkce_matches(None, CHALLENGE)


@pytest.mark.parametrize("uri, ok", [
  (REDIRECT_URI, True),
  # http only to the user's own computer (OAuth 2.1 §2.3.1)
  ("http://localhost:8080/oauth/callback", True),
  ("http://127.0.0.1:8080/oauth/callback", True),
  ("http://[::1]:8080/oauth/callback", True),
  ("http://openwebui.example.com/oauth/callback", False),
  ("http://localhost.example.com/cb", False),
  ("http://127.0.0.2/cb", False),
  ("javascript:alert(1)", False),
  ("https://a.example.com/cb#fragment", False),
  ("https://user:password@a.example.com/cb", False),
  ("/relative", False),
])
def test_redirect_uris(uri, ok):
  assert (oauth.redirect_uri_problem(uri) is None) == ok


def test_clean_redirect_uris():
  assert oauth.clean_redirect_uris([f" {REDIRECT_URI} ", REDIRECT_URI, ""]) == [REDIRECT_URI]
  with pytest.raises(ValueError, match="must use https"):
    oauth.clean_redirect_uris(["http://openwebui.example.com/cb"])
  for wrong in (None, [], [""], [f"https://a.example.com/{i}" for i in range(11)]):
    with pytest.raises(ValueError):
      oauth.clean_redirect_uris(wrong)


def test_redirect_url_keeps_the_registered_query():
  assert oauth.redirect_url("https://a.example.com/cb", code="c d", state=None) == "https://a.example.com/cb?code=c+d"
  assert oauth.redirect_url("https://a.example.com/cb?x=%20", code="c") == "https://a.example.com/cb?x=%20&code=c"


def test_scopes():
  assert oauth.parse_scope(None) == ["read"]
  # offline_access and the like are ignored
  assert oauth.parse_scope("read offline_access") == ["read"]
  with pytest.raises(oauth.OAuthError) as e:
    oauth.parse_scope("admin")
  assert e.value.error == "invalid_scope"


def test_resources():
  assert oauth.clean_resource([]) is None
  assert oauth.clean_resource(["https://qa.example.com/mcp"]) == "https://qa.example.com/mcp"
  for wrong in (["mcp"], ["https://qa.example.com/mcp#x"], ["https://a.example.com", "https://b.example.com"]):
    with pytest.raises(oauth.OAuthError) as e:
      oauth.clean_resource(wrong)
    assert e.value.error == "invalid_target"


def basic(client_id, secret):
  return "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()


def test_client_credentials():
  assert oauth.client_credentials(None, MultiDict({"client_id": "a", "client_secret": "b"})) == ("a", "b", False)
  assert oauth.client_credentials(basic("a%3Ab", "c"), MultiDict()) == ("a:b", "c", True)
  # with its id in the form too, the same
  assert oauth.client_credentials(basic("a", "c"), MultiDict({"client_id": "a"})) == ("a", "c", True)
  for authorization, form, error in [
    ("Basic not-base64!", {}, "invalid_client"),
    ("Basic " + base64.b64encode(b"no-secret").decode(), {}, "invalid_client"),
    (basic("a", "c"), {"client_id": "other"}, "invalid_client"),
    (basic("a", "c"), {"client_secret": "c"}, "invalid_request"),
  ]:
    with pytest.raises(oauth.OAuthError) as e:
      oauth.client_credentials(authorization, MultiDict(form))
    assert e.value.error == error, authorization
    assert e.value.basic == (error == "invalid_client")


def test_authorization_requests(client):
  req = oauth.authorization_request(params(scope="read", resource="https://qa.example.com/mcp"))
  assert (req.client, req.redirect_uri, req.scopes, req.state, req.resource) == (client, REDIRECT_URI, ["read"], "xyz", "https://qa.example.com/mcp")
  assert oauth.serialize_request(req)["redirect_host"] == "openwebui.example.com"


@pytest.mark.parametrize("changes", [{"client_id": "qab_app_nope"}, {"client_id": None}, {"redirect_uri": "https://evil.example.com/cb"}, {"redirect_uri": None}])
def test_unknown_apps_and_redirect_uris_are_not_redirected(client, changes):
  with pytest.raises(oauth.ClientError):
    oauth.authorization_request(params(**changes))


@pytest.mark.parametrize("changes, error", [
  ({"response_type": "token"}, "unsupported_response_type"),
  ({"code_challenge": None}, "invalid_request"),
  ({"code_challenge_method": "plain"}, "invalid_request"),
  ({"code_challenge_method": None}, "invalid_request"),
  ({"code_challenge": "short"}, "invalid_request"),
  ({"scope": "write"}, "invalid_scope"),
  ({"resource": "not-a-uri"}, "invalid_target"),
])
def test_other_errors_go_back_to_the_app(client, changes, error):
  with pytest.raises(oauth.RedirectError) as e:
    oauth.authorization_request(params(**changes))
  assert e.value.error == error
  url = e.value.url("https://qa.example.com")
  assert url.startswith(REDIRECT_URI + "?error=" + error) and "state=xyz" in url and "iss=https%3A%2F%2Fqa.example.com" in url


def test_parameters_are_sent_once(client):
  twice = params()
  twice.add("state", "abc")
  with pytest.raises(oauth.RedirectError) as e:
    oauth.authorization_request(twice)
  assert e.value.error == "invalid_request"
  twice = params()
  twice.add("redirect_uri", REDIRECT_URI)
  with pytest.raises(oauth.ClientError):
    oauth.authorization_request(twice)


@pytest.mark.parametrize("resource, audience", [
  ("https://qa.example.com/mcp", "mcp"),
  ("https://qa.example.com/mcp/", "mcp"),
  ("https://example.com/qaboard/mcp", "mcp"),
  # apps that don't say are MCP clients: what connected apps are for
  (None, "mcp"),
  # QA-Board's URL: the API
  ("https://qa.example.com", "api"),
  ("https://qa.example.com/", "api"),
  ("https://qa.example.com/api/v1", "api"),
  ("https://qa.example.com/mcp-other", "api"),
])
def test_audience(resource, audience):
  assert oauth.audience_of(resource) == audience


def test_mcp_tokens():
  assert oauth.is_mcp_token(SimpleNamespace(kind="oauth", data={"resource": "https://qa.example.com/mcp"}))
  assert oauth.is_mcp_token(SimpleNamespace(kind="oauth", data={"resource": None}))
  assert oauth.is_mcp_token(SimpleNamespace(kind="oauth", data=None))
  assert not oauth.is_mcp_token(SimpleNamespace(kind="oauth", data={"resource": "https://qa.example.com"}))
  # people's own tokens have no audience
  assert not oauth.is_mcp_token(SimpleNamespace(kind="personal", data=None))
  assert not oauth.is_mcp_token(None)


REPO = Path(__file__).resolve().parents[2]
API = Path(__file__).resolve().parents[1] / "backend" / "api"


def mcp_server_calls():
  """
  {(method, path)}: what the MCP server calls with its callers' tokens, with "x" for what's computed: api.get/post in
  qaboard/evidence*.py (self.get/post in evidence_base.py's Api), request_json in mcp_http.py
  """
  def texts(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
      return [node.value]
    if isinstance(node, ast.JoinedStr):
      return [''.join(v.value if isinstance(v, ast.Constant) else 'x' for v in node.values)]
    if isinstance(node, ast.IfExp):
      return texts(node.body) + texts(node.orelse)
    raise AssertionError(f"Can't read the path of a call: {ast.unparse(node)}")

  calls = set()
  for module in [*(REPO / "qaboard").glob("evidence*.py"), REPO / "qaboard" / "mcp_http.py"]:
    for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
      if not isinstance(node, ast.Call) or not node.args:
        continue
      func = node.func
      # (not in evidence_base.Api's get and post, of their callers' path)
      if isinstance(func, ast.Name) and func.id == "request_json" and len(node.args) > 1 and not isinstance(node.args[1], ast.Name):
        method = next((k.value.value for k in node.keywords if k.arg == "method"), "GET")
        calls |= {(method, path) for path in texts(node.args[1])}
      elif isinstance(func, ast.Attribute) and func.attr in ("get", "post") and isinstance(func.value, ast.Name) and (
          func.value.id == "api" or (func.value.id == "self" and module.name == "evidence_base.py")):
        calls |= {(func.attr.upper(), path) for path in texts(node.args[0])}
  return calls


def api_routes():
  """The API's routes, read from backend/api/ (the tests don't run Flask's app): a werkzeug Map to their functions"""
  from werkzeug.routing import Map, Rule
  rules = []
  for module in API.glob("*.py"):
    for node in ast.parse(module.read_text(encoding="utf-8")).body:
      if not isinstance(node, ast.FunctionDef):
        continue
      for decorator in node.decorator_list:
        if isinstance(decorator, ast.Call) and getattr(decorator.func, "attr", None) == "route":
          methods = next((ast.literal_eval(k.value) for k in decorator.keywords if k.arg == "methods"), ["GET"])
          # our own converters (e.g. <ref:...>) match like strings
          path = re.sub(r"<(?!path:|int:)[^:<>]+:([^<>]+)>", r"<\1>", decorator.args[0].value)
          rules.append(Rule(path, endpoint=node.name, methods=methods))
  return Map(rules, strict_slashes=False).bind("localhost")


def test_mcp_tokens_reach_what_the_mcp_server_calls():
  """
  An app's token for QA-Board's MCP server only calls actor.MCP_TOKEN_ENDPOINTS: what `qa mcp --http` calls with it.
  A tool's new call must be added there, else it fails for the apps' users
  """
  if not (REPO / "qaboard" / "evidence.py").exists():
    pytest.skip("Needs the qaboard package's source")
  from backend.actor import MCP_TOKEN_ENDPOINTS
  routes = api_routes()
  calls = mcp_server_calls()
  assert len(calls) > 10, calls
  called = {routes.match(f"/api/v1/{path.split('?')[0]}", method=method)[0] for method, path in calls}
  assert sorted(called - MCP_TOKEN_ENDPOINTS) == []
  # and nothing more but where nginx asks whether the token reads the runs' files and images the tools read
  assert sorted(MCP_TOKEN_ENDPOINTS - called) == ["authorize_files", "object_location"]
