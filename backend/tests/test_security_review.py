"""
Admin → Security (backend/security_review.py, GET /api/v1/admin/security): what the server has, where it comes from,
what is recommended for exposed servers, and that checks of unknown settings are skipped.
"""
import ast
import re
from pathlib import Path

import pytest

from backend import settings
from backend import security_review
from backend import proxy_limits
from backend.security_review import Check, CHECKS, SEVERITIES

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def no_database(monkeypatch):
  """Settings from the environment, then this dict, then their defaults"""
  values = {}
  monkeypatch.setattr(settings, "_database_rows", lambda: {k: {"value": v, "updated_by_id": None, "updated_at": None} for k, v in values.items()})
  for definition in settings.DEFINITIONS.values():
    if definition.env:
      monkeypatch.delenv(definition.env, raising=False)
  for name in ('QABOARD_LOGIN_TYPE', 'QABOARD_TUNING_RUNNER', 'QABOARD_SANDBOX_HTML', 'QABOARD_YAML_VARIABLES', 'SENTRY_DSN',
               'SENTRY_TRACES_SAMPLE_RATE', 'SENTRY_SAMPLE_RATE', 'SENTRY_CA_CERTS', 'QABOARD_METRICS',
               'QABOARD_TRUSTED_PROXY_HOPS', *proxy_limits.VARIABLES):
    monkeypatch.delenv(name, raising=False)
  return values


def by_id(review):
  return {check["id"]: check for check in review["checks"]}


def test_the_checks_are_well_formed():
  ids = [check.id for check in CHECKS]
  assert len(ids) == len(set(ids))
  for check in CHECKS:
    assert check.severity in SEVERITIES, check.id
    assert check.why and check.docs.startswith('/docs/'), check.id
    # a setting, or a check of the environment
    assert (check.setting is None) != (check.probe is None), check.id
    if check.setting is None:
      assert check.env and check.label, check.id
    # either a value to apply, or what to choose
    assert check.recommended is not None or check.recommended_text, check.id


def test_the_checks_name_settings_that_exist():
  # they may name settings this server doesn't have (they're skipped), but today's should all be there
  missing = [check.setting for check in CHECKS if check.setting and check.setting not in settings.DEFINITIONS]
  assert not missing


def test_recommended_values_are_valid():
  for check in CHECKS:
    if check.setting and check.recommended is not None:
      definition = settings.DEFINITIONS[check.setting]
      if definition.choices:
        assert check.recommended in definition.choices, check.id
      assert isinstance(check.recommended, definition.type if definition.type is not settings.Records else list), check.id


def doc_pages():
  """{id with its folder: the page's text}"""
  pages = {}
  docs = REPO / 'website' / 'docs'
  for path in docs.rglob('*.md*'):
    text = path.read_text()
    match = re.search(r'^id:\s*(\S+)\s*$', text, re.M)
    page_id = match.group(1) if match else path.stem
    folder = path.parent.relative_to(docs).as_posix()
    pages[f"{folder}/{page_id}" if folder != '.' else page_id] = text
  return pages


def anchors(text):
  found = set(re.findall(r'\{/\*\s*#([\w-]+)\s*\*/\}', text))
  found |= set(re.findall(r'<Anchor id="([\w-]+)"', text))
  for heading in re.findall(r'^#{2,4}\s+(.+?)\s*(?:\{/\*.*\*/\})?$', text, re.M):
    slug = re.sub(r'[^\w\s-]', '', heading.replace('`', '').lower()).strip()
    found.add(re.sub(r'\s', '-', slug))
  return found


def test_docs_links_exist():
  if not (REPO / 'website' / 'docs').is_dir():
    pytest.skip("no website/ in this checkout")
  pages = doc_pages()
  for check in CHECKS:
    path, _, anchor = check.docs[len('/docs/'):].partition('#')
    assert path in pages, check.docs
    if anchor:
      assert anchor in anchors(pages[path]), check.docs


def test_defaults_are_for_trusted_teams(no_database):
  review = security_review.review()
  checks = by_id(review)
  require = checks["require_sign_in"]
  assert require["kind"] == "setting" and require["key"] == "auth.require_sign_in"
  assert require["current"] is False and require["default"] is False and require["recommended"] is True
  assert require["source"] == "default" and require["env"] == "QABOARD_LOGIN_REQUIRED"
  assert require["ok"] is False and require["can_apply"] is True and require["error"] is None
  assert checks["default_visibility"]["current"] == "public" and checks["default_visibility"]["recommended"] == "private"
  assert checks["signed_in_role"]["ok"] is False
  # results need a token by default
  assert checks["ingest_auth"]["ok"] is True and checks["ingest_auth"]["can_apply"] is False
  assert review["summary"]["to_review"] == sum(1 for c in review["checks"] if c["ok"] is False) > 0
  assert sum(review["summary"]["by_severity"].values()) == review["summary"]["to_review"]


def test_values_and_where_they_come_from(no_database, monkeypatch):
  no_database['projects.default_visibility'] = 'private'
  no_database['projects.signed_in_role'] = 'viewer'
  monkeypatch.setenv('QABOARD_LOGIN_REQUIRED', 'false')
  checks = by_id(security_review.review())
  assert checks["default_visibility"]["source"] == "database" and checks["default_visibility"]["ok"] is True
  assert checks["default_visibility"]["can_apply"] is False
  # the environment wins: it can't be changed from the web app
  require = checks["require_sign_in"]
  assert require["source"] == "env" and require["ok"] is False and require["can_apply"] is False
  monkeypatch.setenv('QABOARD_LOGIN_REQUIRED', 'true')
  assert by_id(security_review.review())["require_sign_in"]["ok"] is True


def test_settings_with_no_one_value_are_not_applied(no_database):
  checks = by_id(security_review.review())
  # limits: "set a value", not a number of ours
  for id in ('requests_per_minute', 'runs_per_day', 'projects_per_namespace'):
    assert checks[id]["ok"] is False and checks[id]["can_apply"] is False and checks[id]["recommended"] is None, id
    assert checks[id]["recommended_text"]
  no_database['limits.runs_per_day'] = 5000
  assert by_id(security_review.review())["runs_per_day"]["ok"] is True
  # only the environment changes it
  assert checks["data_roots_required"]["can_apply"] is False and checks["data_roots_required"]["edited_in"]
  # a secret
  assert checks["webhook_secret"]["can_apply"] is False


def test_open_sign_up_needs_a_captcha_and_confirmed_emails(no_database, monkeypatch):
  # LOCAL sign-in: anyone can sign up, with any email
  checks = by_id(security_review.review())
  assert checks["access_policy"]["ok"] is False and "captcha" in checks["access_policy"]["note"]
  assert checks["captcha"]["ok"] is False and checks["captcha"]["not_needed"] is None
  no_database['auth.access_policy'] = 'approval'
  assert by_id(security_review.review())["access_policy"]["ok"] is True
  # without local sign-up, there's no form to protect
  no_database['auth.access_policy'] = 'open'
  no_database['auth.local_signup'] = False
  checks = by_id(security_review.review())
  assert checks["access_policy"]["ok"] is True
  assert checks["captcha"]["ok"] is True and checks["captcha"]["not_needed"] == "Local sign-up is off."
  assert checks["signup_verify_email"]["ok"] is True and checks["signup_verify_email"]["can_apply"] is False


def test_sign_up_limits_when_anyone_can_get_an_account(no_database, monkeypatch):
  from backend.sign_in import providers
  from backend.sign_in.providers import Provider
  monkeypatch.setattr(providers, "all_providers", lambda: [Provider(id='local', type='local', name="Local")])
  # LOCAL sign-in, "open": anyone signs up
  checks = by_id(security_review.review())
  for id in ('signups_per_day', 'signups_per_address_per_day', 'blocked_email_domains'):
    check = checks[id]
    assert check["ok"] is False and check["not_needed"] is None, id
    # limits and lists: no one value to apply
    assert check["recommended"] is None and check["recommended_text"] and check["can_apply"] is False, id
  assert checks["signups_per_address_per_day"]["severity"] == 'low' and checks["blocked_email_domains"]["severity"] == 'low'
  assert "QABOARD_TRUSTED_PROXY_HOPS" in checks["signups_per_address_per_day"]["why"]
  # unconfirmed sign-ups type any email
  assert "confirm" in checks["blocked_email_domains"]["note"]
  no_database['auth.signups_per_day'] = 50
  no_database['auth.signups_per_address_per_day'] = 3
  no_database['auth.blocked_email_domains'] = ['example.net']
  checks = by_id(security_review.review())
  assert all(checks[id]["ok"] is True for id in ('signups_per_day', 'signups_per_address_per_day', 'blocked_email_domains'))
  # every new account waits for an admin
  no_database.clear()
  no_database['auth.access_policy'] = 'approval'
  checks = by_id(security_review.review())
  for id in ('signups_per_day', 'signups_per_address_per_day', 'blocked_email_domains'):
    assert checks[id]["ok"] is True and "approval" in checks[id]["not_needed"], id
  # no local sign-up, nor a sign-in method anyone can join
  no_database.clear()
  no_database['auth.local_signup'] = False
  checks = by_id(security_review.review())
  for id in ('signups_per_day', 'signups_per_address_per_day', 'blocked_email_domains'):
    assert checks[id]["ok"] is True and checks[id]["not_needed"], id
  # GitHub sign-in: anyone gets an account, but not with the sign-up form
  github = Provider(id='github', type='oidc', name="GitHub", source='database', config={"preset": "github"})
  monkeypatch.setattr(providers, "all_providers", lambda: [github])
  checks = by_id(security_review.review())
  assert checks["signups_per_day"]["ok"] is False and checks["blocked_email_domains"]["ok"] is False
  assert checks["blocked_email_domains"]["note"] is None
  assert checks["signups_per_address_per_day"]["not_needed"] == "Local sign-up is off."
  # a company's own single sign-on isn't open to anyone, nor a disabled method
  monkeypatch.setattr(providers, "all_providers", lambda: [
    Provider(id='sso', type='oidc', name="SSO", config={"issuer": "https://sso.example.com"}),
    Provider(id='github', type='oidc', name="GitHub", enabled=False, config={"preset": "github"}),
  ])
  assert by_id(security_review.review())["signups_per_day"]["not_needed"]


def test_the_servers_environment(no_database, monkeypatch):
  checks = by_id(security_review.review())
  assert checks["tuning_runner"]["kind"] == "environment" and checks["tuning_runner"]["ok"] is True
  assert checks["tuning_runner"]["current"] is None and checks["tuning_runner"]["source"] == "default"
  assert checks["sandbox_html"]["ok"] is True and checks["sentry"]["ok"] is True and checks["yaml_variables"]["ok"] is True
  monkeypatch.setenv('QABOARD_TUNING_RUNNER', 'local')
  monkeypatch.setenv('QABOARD_SANDBOX_HTML', 'false')
  monkeypatch.setenv('QABOARD_YAML_VARIABLES', 'HOME, DATASETS')
  monkeypatch.setenv('SENTRY_DSN', 'https://key@sentry.example/1')
  checks = by_id(security_review.review())
  runner = checks["tuning_runner"]
  assert runner["current"] == "local" and runner["source"] == "env" and runner["ok"] is False and runner["can_apply"] is False
  assert checks["sandbox_html"]["current"] == "off" and checks["sandbox_html"]["ok"] is False
  assert checks["yaml_variables"]["current"] == "HOME, DATASETS" and checks["yaml_variables"]["ok"] is False
  assert checks["sentry"]["ok"] is False and "the default" in checks["sentry"]["current"]
  monkeypatch.setenv('SENTRY_TRACES_SAMPLE_RATE', '0')
  assert by_id(security_review.review())["sentry"]["ok"] is True
  monkeypatch.setenv('SENTRY_CA_CERTS', 'false')
  sentry = by_id(security_review.review())["sentry"]
  assert sentry["ok"] is False and "SENTRY_CA_CERTS" in sentry["note"]


def test_users_files_on_a_host_of_their_own(no_database, monkeypatch):
  """Recommended where people you don't know upload files, else not needed"""
  monkeypatch.delenv('QABOARD_FILES_URL', raising=False)
  # LOCAL sign-in, "open": anyone signs up and sends results
  check = by_id(security_review.review())["files_host"]
  assert check["kind"] == "environment" and check["severity"] == "medium" and check["ok"] is False
  assert check["not_needed"] is None and check["can_apply"] is False and check["source"] == "default"
  assert "QABOARD_FRAME_HTML" in check["note"]
  assert check["docs"] == "/docs/backend-admin/security#users-files"
  # every new account waits for an admin
  no_database['auth.access_policy'] = 'approval'
  check = by_id(security_review.review())["files_host"]
  assert check["ok"] is True and "approval" in check["not_needed"] and check["note"] is None
  # unless anyone sends results without an account
  no_database['ingest.auth'] = 'warn'
  assert by_id(security_review.review())["files_host"]["ok"] is False


def test_users_files_host_on_another_domain(no_database, monkeypatch):
  """QABOARD_FILES_URL: as recommended on another domain than QA-Board's, not on a subdomain of it"""
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.com')
  monkeypatch.setenv('QABOARD_FILES_URL', 'https://qaboard-files.example.net/')
  check = by_id(security_review.review())["files_host"]
  assert check["ok"] is True and check["current"] == "https://qaboard-files.example.net" and check["source"] == "env"
  monkeypatch.setenv('QABOARD_FILES_URL', 'https://files.qaboard.example.com')
  check = by_id(security_review.review())["files_host"]
  assert check["ok"] is False and "example.com" in check["note"] and "another domain" in check["note"]
  # an apex domain of its own as the base (projects' hosts one level under it), but not QA-Board's own
  monkeypatch.setenv('QABOARD_FILES_URL', 'https://qaboard-files.example')
  assert by_id(security_review.review())["files_host"]["ok"] is True
  monkeypatch.setenv('QABOARD_FILES_URL', 'https://example.com')
  assert by_id(security_review.review())["files_host"]["ok"] is False
  # under a public suffix of two labels
  monkeypatch.setenv('QABOARD_URL', 'https://qaboard.example.co.uk')
  monkeypatch.setenv('QABOARD_FILES_URL', 'https://files.other.co.uk')
  assert by_id(security_review.review())["files_host"]["ok"] is True
  monkeypatch.setenv('QABOARD_FILES_URL', 'qaboard-files.example.net')
  check = by_id(security_review.review())["files_host"]
  assert check["ok"] is False and "Not a URL" in check["note"]


def test_the_proxys_limits_per_client(no_database, monkeypatch):
  """The backend gets the variables nginx reads (services/nginx/limits.sh), to show them: off by default"""
  limits = by_id(security_review.review())["files_limits"]
  assert limits["kind"] == "environment" and limits["key"] == "QABOARD_FILES_*"
  assert limits["ok"] is False and limits["current"] is None and limits["source"] == "default" and limits["note"] is None
  assert limits["docs"] == "/docs/backend-admin/deployment#limits-per-client"
  # some: what's missing, and without trusted proxies, who they count
  monkeypatch.setenv('QABOARD_FILES_REQUESTS_PER_SECOND', '20')
  limits = by_id(security_review.review())["files_limits"]
  assert limits["ok"] is False and limits["source"] == "env" and limits["current"] == "20 requests/s (bursts of 200)"
  assert "QABOARD_FILES_CONNECTIONS, QABOARD_FILES_BYTES_PER_SECOND" in limits["note"]
  assert "QABOARD_TRUSTED_PROXY_HOPS" in limits["note"]
  # all of them
  monkeypatch.setenv('QABOARD_FILES_REQUESTS_BURST', '100')
  monkeypatch.setenv('QABOARD_FILES_CONNECTIONS', '8')
  monkeypatch.setenv('QABOARD_FILES_BYTES_PER_SECOND', '2m')
  monkeypatch.setenv('QABOARD_FILES_THROTTLE_AFTER', '20m')
  monkeypatch.setenv('QABOARD_TRUSTED_PROXY_HOPS', '1')
  limits = by_id(security_review.review())["files_limits"]
  assert limits["ok"] is True and limits["note"] is None
  assert limits["current"] == "20 requests/s (bursts of 100), 8 downloads at once, 2m/s per download after 20m"
  # values nginx refuses (it doesn't start) or that mean no limit
  monkeypatch.setenv('QABOARD_FILES_BYTES_PER_SECOND', '2 MB/s')
  monkeypatch.setenv('QABOARD_FILES_CONNECTIONS', '0')
  assert proxy_limits.missing() == ['QABOARD_FILES_CONNECTIONS', 'QABOARD_FILES_BYTES_PER_SECOND']
  assert proxy_limits.files_limits().throttle_after is None
  # Admin → Settings shows them too
  [variable] = [v for v in settings.SERVER_VARIABLES if v.name == 'QABOARD_FILES_*']
  assert variable.value() == "20 requests/s (bursts of 100)"


def test_unknown_settings_are_skipped_and_broken_checks_dont_hide_the_others(no_database):
  def broken():
    raise RuntimeError("oops")
  review = security_review.review([
    Check('later', 'low', why="A setting of a later version.", setting='auth.not_yet_there', recommended=True),
    Check('broken', 'low', why="Fails.", env='QABOARD_X', label="X", probe=broken, recommended_text="on"),
    Check('fine', 'high', why="Works.", setting='ingest.auth', recommended='token'),
  ])
  assert [check["id"] for check in review["checks"]] == ["broken", "fine"]
  broken_check, fine = review["checks"]
  assert broken_check["ok"] is None and broken_check["error"] == "RuntimeError" and broken_check["can_apply"] is False
  assert fine["ok"] is True
  assert review["summary"] == {"total": 2, "to_review": 0, "by_severity": {"high": 0, "medium": 0, "low": 0}}


def test_the_endpoint_is_for_admins_and_reads_only():
  tree = ast.parse((REPO / 'backend' / 'backend' / 'api' / 'admin.py').read_text())
  function = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'admin_security_review')
  decorators = [ast.unparse(d) for d in function.decorator_list]
  assert 'admin_required' in decorators
  assert all("methods=['GET']" in d for d in decorators if d.startswith('app.route'))


def test_the_endpoint_answers_the_review(dummy_app, no_database):
  from backend.api.admin import admin_security_review
  with dummy_app.test_request_context('/api/v1/admin/security', method='GET'):
    response = admin_security_review()
    data = response.get_json()
  assert {check["id"] for check in data["checks"]} == {check.id for check in CHECKS}
  assert data["summary"]["total"] == len(CHECKS)
  # who to ask for help: the overview's contact (backend/maintainers.py)
  assert data["maintainers"]["email"]
