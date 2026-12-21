"""
Signing in with Google, Microsoft, GitHub and GitLab (backend/sign_in/presets.py, github.py): GitHub's OAuth flow
against a fake github.com served with `responses`, the presets' configuration, and what public services can't do.
"""
import json
from urllib.parse import urlparse, parse_qs, urlencode

import pytest
import responses

from .conftest import login
from .test_oidc import FakeIdP, error_of, idp  # noqa: F401 (a fixture)


GITHUB = 'https://github.com'
API = 'https://api.github.com'


class FakeGitHub:
  def __init__(self, mocked):
    self.mocked = mocked
    self.user = {"id": 4242, "login": "octocat", "name": "Mona Octocat", "avatar_url": "https://avatars.example.com/u/4242", "company": "GitHub", "email": "public@example.com"}
    self.emails = [{"email": "mona@example.com", "primary": True, "verified": True}, {"email": "old@example.com", "primary": False, "verified": False}]
    self.orgs = [{"login": "acme"}]
    self.teams = [{"slug": "camera", "organization": {"login": "acme"}}]
    self.token_answer = None
    self.last_token_request = None
    mocked.add_callback(responses.POST, f'{GITHUB}/login/oauth/access_token', callback=self.token_endpoint)
    for path, attribute in (('/user', 'user'), ('/user/emails', 'emails'), ('/user/orgs', 'orgs'), ('/user/teams', 'teams')):
      mocked.add_callback(responses.GET, f'{API}{path}', callback=self.api(attribute))

  def api(self, attribute):
    def answer(request):
      if request.headers.get('Authorization') != 'Bearer gho_token':
        return (401, {}, json.dumps({"message": "Bad credentials"}))
      return (200, {}, json.dumps(getattr(self, attribute)))
    return answer

  def token_endpoint(self, request):
    body = parse_qs(request.body)
    self.last_token_request = body
    if self.token_answer:
      return (200, {}, json.dumps(self.token_answer))
    if body['code'] != ['the-code'] or body['client_secret'] != ['gh-secret']:
      # GitHub refuses with a 200
      return (200, {}, json.dumps({"error": "bad_verification_code", "error_description": "The code passed is incorrect or expired."}))
    return (200, {}, json.dumps({"access_token": "gho_token", "token_type": "bearer", "scope": "read:user,user:email"}))

  def sign_in(self, client, provider_id='github', choose=True, **extra):
    """`choose`: a first sign-in takes the user name the choose-name page suggests (choose_name)"""
    response = client.get(f'/api/v1/auth/oidc/{provider_id}/start')
    assert response.status_code == 302, response.get_data(as_text=True)
    location = urlparse(response.headers['Location'])
    assert f'{location.scheme}://{location.netloc}{location.path}' == f'{GITHUB}/login/oauth/authorize'
    params = {k: v[0] for k, v in parse_qs(location.query).items()}
    self.last_start = params
    query = {"code": "the-code", "state": params['state'], **extra}
    response = client.get(f'{urlparse(params["redirect_uri"]).path}?{urlencode(query)}')
    return choose_name(client, response) if choose else response


def choose_name(client, response, user_name=None):
  """
  On the choose-name page a first sign-in with a public provider goes to, takes `user_name`, else the suggestion.
  => like the callback's answer: a redirect to the next page, or the sign-in page and the reason.
  """
  from flask import Response
  if response.status_code != 302 or response.headers['Location'] != '/signup/choose-name':
    return response
  info = client.get('/api/v1/auth/oidc/signup').get_json()
  answer = client.post('/api/v1/auth/oidc/signup', json={"user_name": user_name or info["suggestion"]})
  if answer.status_code != 200:
    return Response(status=302, headers={"Location": f"/login?{urlencode({'error': answer.get_json()['reason']})}"})
  return Response(status=302, headers={"Location": answer.get_json()["next"]})


@pytest.fixture
def github(monkeypatch):
  monkeypatch.setenv('QABOARD_GITHUB_CLIENT_ID', 'gh-client')
  monkeypatch.setenv('QABOARD_GITHUB_CLIENT_SECRET', 'gh-secret')
  monkeypatch.setenv('QABOARD_URL', 'http://localhost')
  with responses.RequestsMock(assert_all_requests_are_fired=False) as mocked:
    mocked.add_passthru('http://localhost')
    yield FakeGitHub(mocked)


def test_github_sign_in(github, make_client):
  from backend.models import User, UserIdentity
  client = make_client()
  providers = client.get('/api/v1/auth/providers').get_json()["providers"]
  assert {"id": "github", "name": "GitHub", "preset": "github"}.items() <= next(p for p in providers if p["id"] == "github").items()
  response = github.sign_in(client)
  assert response.status_code == 302 and response.headers['Location'] == '/', response.headers['Location']
  assert github.last_start["scope"] == "read:user user:email"
  assert github.last_start["redirect_uri"] == "http://localhost/api/v1/auth/oidc/github/callback"
  # the secret goes server-to-server, with PKCE's verifier
  assert github.last_token_request["client_secret"] == ["gh-secret"] and github.last_token_request["code_verifier"]
  me = client.get('/api/v1/user/me/').get_json()
  assert me["user_name"] == "octocat" and me["full_name"] == "Mona Octocat"
  # the verified email, not the public one
  assert me["email"] == "mona@example.com"
  user = User.query.one()
  identity = UserIdentity.query.filter_by(provider_id='github').one()
  # by id: logins can change
  assert identity.subject == '4242' and identity.claims["email_verified"] is True
  assert user.profile["organization"] == "GitHub"
  # without read:org, no groups
  assert "groups" not in identity.claims
  # again: the same account, even after a rename
  github.user = {**github.user, "login": "mona"}
  assert github.sign_in(make_client()).status_code == 302
  assert User.query.count() == 1


def test_github_refuses_the_code(github, make_client):
  github.token_answer = {"error": "bad_verification_code", "error_description": "expired"}
  assert error_of(github.sign_in(make_client())) == 'sso_failed'
  github.token_answer = {"error": "incorrect_client_credentials"}
  assert error_of(github.sign_in(make_client())) == 'sso_misconfigured'


def test_github_unverified_emails_dont_match_accounts(github, make_user, make_client, monkeypatch):
  monkeypatch.setenv('QABOARD_GITHUB_MATCH_USERS', 'email')
  make_user('mona', email='mona@example.com')
  make_user('public', email='public@example.com')
  github.emails = [{"email": "mona@example.com", "primary": True, "verified": False}]
  client = make_client()
  # not matched: a new account... named octocat
  assert github.sign_in(client).status_code == 302
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "octocat"


def test_github_verified_emails_match_accounts(github, make_user, make_client, monkeypatch):
  monkeypatch.setenv('QABOARD_GITHUB_MATCH_USERS', 'email')
  # a directory account: its email is verified
  make_user('mona', email='mona@example.com', login_type='LDAP')
  client = make_client()
  assert github.sign_in(client).status_code == 302
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "mona"


def test_emails_nobody_verified_dont_take_accounts(github, make_user, make_client, monkeypatch):
  """Anyone can sign up with someone else's email: the verified owner's sign-in must not land in that account"""
  monkeypatch.setenv('QABOARD_GITHUB_MATCH_USERS', 'email')
  make_user('planted', email='mona@example.com')
  client = make_client()
  assert github.sign_in(client).status_code == 302
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "octocat"


def test_github_never_matches_by_user_name(github, make_user, make_client, monkeypatch):
  """Anyone can register a GitHub login: it says nothing of who they are. They choose another name."""
  monkeypatch.setenv('QABOARD_GITHUB_MATCH_USERS', 'username')
  make_user('octocat')
  client = make_client()
  assert github.sign_in(client).status_code == 302
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "octocat-2"


def test_github_organizations(github, make_client, monkeypatch):
  from backend.models import UserIdentity
  monkeypatch.setenv('QABOARD_GITHUB_ALLOWED_ORGANIZATIONS', 'acme')
  client = make_client()
  assert github.sign_in(client).status_code == 302
  # read:org is asked for them
  assert github.last_start["scope"] == "read:user user:email read:org"
  assert UserIdentity.query.one().claims["groups"] == ["acme", "acme/camera"]
  # members of other organizations only are refused
  github.user = {**github.user, "id": 1, "login": "intruder"}
  github.orgs, github.teams = [{"login": "other"}], [{"slug": "acme", "organization": {"login": "other"}}]
  assert error_of(github.sign_in(make_client())) == 'not_allowed'


def test_github_enterprise_server(monkeypatch):
  monkeypatch.setenv('QABOARD_GITHUB_CLIENT_ID', 'x')
  monkeypatch.setenv('QABOARD_GITHUB_URL', 'https://github.example.com/')
  from backend.sign_in import providers, github
  provider = providers.get('github')
  assert github.metadata(provider)["authorization_endpoint"] == 'https://github.example.com/login/oauth/authorize'
  assert github.api_url(provider) == 'https://github.example.com/api/v3'


def test_environment_presets(monkeypatch):
  for name in ('GOOGLE', 'MICROSOFT', 'GITLAB'):
    monkeypatch.setenv(f'QABOARD_{name}_CLIENT_ID', f'{name.lower()}-client')
  monkeypatch.setenv('QABOARD_MICROSOFT_TENANT', 'contoso.onmicrosoft.com')
  monkeypatch.setenv('QABOARD_GITLAB_URL', 'https://gitlab.example.com')
  monkeypatch.setenv('QABOARD_GOOGLE_HOSTED_DOMAIN', 'example.com')
  from backend.sign_in import providers, presets
  google, microsoft, gitlab = providers.get('google'), providers.get('microsoft'), providers.get('gitlab')
  assert google.config["issuer"] == 'https://accounts.google.com' and google.claim('username') == 'preferred_username' and google.config["hosted_domain"] == "example.com"
  assert microsoft.config["issuer"] == 'https://login.microsoftonline.com/contoso.onmicrosoft.com/v2.0'
  assert gitlab.config["issuer"] == 'https://gitlab.example.com' and gitlab.claim('groups') == 'groups_direct'
  assert presets.public_service(google.config) and not presets.public_service(microsoft.config) and not presets.public_service(gitlab.config)
  assert presets.public_service({"preset": "microsoft"}) and presets.public_service({"preset": "github"})
  assert google.client_secret() is None and google.config["client_secret_env"] == 'QABOARD_GOOGLE_CLIENT_SECRET'
  # GitHub, Google...: a verified email signs in to the account that has it; others don't match unless told to
  assert google.config["match_users"] == 'email' and microsoft.config["match_users"] == 'none' and gitlab.config["match_users"] == 'none'


# Google and Microsoft are OIDC: their checks are those of test_oidc.py, with the fake IdP as the issuer

def test_google_hosted_domain(make_client, monkeypatch):
  from backend.sign_in import oidc, providers
  from .test_oidc import ISSUER, CLIENT_ID, SECRET
  monkeypatch.setenv('QABOARD_URL', 'http://localhost')
  monkeypatch.setenv('QABOARD_GOOGLE_CLIENT_ID', CLIENT_ID)
  monkeypatch.setenv('QABOARD_GOOGLE_CLIENT_SECRET', SECRET)
  monkeypatch.setenv('QABOARD_GOOGLE_HOSTED_DOMAIN', 'example.com')
  # the fake IdP stands for accounts.google.com
  monkeypatch.setattr('backend.sign_in.presets.issuer', lambda preset, config: ISSUER)
  oidc.clear_cache()
  assert providers.get('google').config["issuer"] == ISSUER
  with responses.RequestsMock(assert_all_requests_are_fired=False) as mocked:
    idp = FakeIdP(mocked)
    params = idp.start(make_client(), '/api/v1/auth/oidc/google/start')
    assert params["hd"] == "example.com"
    # without hd (a personal account, or the parameter removed), refused
    idp.claims = {"email": "alice@gmail.com", "email_verified": True}
    client = make_client()
    params = idp.start(client, '/api/v1/auth/oidc/google/start')
    assert error_of(client.get(f'/api/v1/auth/oidc/google/callback?code=the-code&state={params["state"]}')) == 'not_allowed'
    idp.claims = {"email": "alice@example.com", "email_verified": True, "hd": "example.com"}
    client = make_client()
    params = idp.start(client, '/api/v1/auth/oidc/google/start')
    response = choose_name(client, client.get(f'/api/v1/auth/oidc/google/callback?code=the-code&state={params["state"]}'))
    assert response.status_code == 302 and response.headers['Location'] == '/'
    # never the email: they choose, the local part is suggested
    assert client.get('/api/v1/user/me/').get_json()["user_name"] == "alice"
  oidc.clear_cache()


def test_microsoft_multi_tenant_issuer(idp, make_client):
  """Microsoft's common and organizations endpoints: the discovery document's issuer has {tenantid}"""
  from .test_oidc import ISSUER
  from backend.sign_in import oidc
  templated = ISSUER.replace('/realms/company', '/{tenantid}/v2.0')
  idp.mocked.replace(responses.GET, f'{ISSUER}/.well-known/openid-configuration', json={
    "issuer": templated,
    "authorization_endpoint": f'{ISSUER}/protocol/openid-connect/auth',
    "token_endpoint": f'{ISSUER}/protocol/openid-connect/token',
    "jwks_uri": f'{ISSUER}/protocol/openid-connect/certs',
  })
  oidc.clear_cache()
  # the token's issuer is its tenant's
  idp.claims = {"iss": templated.replace('{tenantid}', 'tenant-1'), "tid": "tenant-1"}
  client = make_client()
  # anyone gets an account there: they choose their name
  assert choose_name(client, idp.sign_in(client)).status_code == 302
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "alice"
  # another tenant's issuer than its tid
  idp.claims = {"iss": templated.replace('{tenantid}', 'tenant-2'), "tid": "tenant-1", "sub": "other"}
  assert error_of(idp.sign_in(make_client())) == 'sso_misconfigured'


def test_admins_add_presets(logged_in, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  monkeypatch.setenv('QABOARD_ENCRYPTION_KEY', 'a-key-for-tests')
  monkeypatch.setenv('QABOARD_URL', 'http://localhost')
  root = logged_in('root')
  response = root.post('/api/v1/admin/sign-in/providers', json={"id": "github", "preset": "github", "client_id": "c", "client_secret": "s", "allowed_organizations": "acme, other"})
  assert response.status_code == 201, response.get_json()
  provider = response.get_json()
  assert provider["name"] == "GitHub" and provider["preset"] == "github" and "issuer" not in provider["config"]
  assert provider["config"]["scopes"] == ["read:user", "user:email", "read:org"] and provider["config"]["allowed_organizations"] == ["acme", "other"]
  assert provider["redirect_uri"] == "http://localhost/api/v1/auth/oidc/github/callback"
  # what public services can't do
  assert "user name" in root.post('/api/v1/admin/sign-in/providers/github', json={"match_users": "username"}).get_json()["error"]
  assert "refresh tokens" in root.post('/api/v1/admin/sign-in/providers/github', json={"refresh_groups": True}).get_json()["error"]
  # but GitHub Enterprise Server shares the directory's names
  response = root.post('/api/v1/admin/sign-in/providers', json={"id": "ghe", "preset": "github", "client_id": "c", "client_secret": "s", "base_url": "https://github.example.com", "match_users": "username"})
  assert response.status_code == 201, response.get_json()
  response = root.post('/api/v1/admin/sign-in/providers', json={"id": "entra", "preset": "microsoft", "client_id": "c", "client_secret": "s", "tenant": "contoso.onmicrosoft.com"})
  assert response.get_json()["config"]["issuer"] == "https://login.microsoftonline.com/contoso.onmicrosoft.com/v2.0"
  assert root.post('/api/v1/admin/sign-in/providers', json={"id": "x", "preset": "facebook", "client_id": "c"}).status_code == 400
  assert root.post('/api/v1/admin/sign-in/providers', json={"id": "y", "preset": "google", "client_id": "c", "tenant": "t"}).status_code == 400
  # the preset can't change: it's the protocol
  root.post('/api/v1/admin/sign-in/providers/entra', json={"preset": "github", "tenant": "other.onmicrosoft.com"})
  config = root.get('/api/v1/admin/sign-in').get_json()["providers"]
  entra = next(p for p in config if p["id"] == "entra")
  assert entra["preset"] == "microsoft" and entra["config"]["issuer"] == "https://login.microsoftonline.com/other.onmicrosoft.com/v2.0"


def test_public_groups_only_count_for_rules_on_them(github, logged_in, make_client, monkeypatch):
  """Anyone can create a GitHub organization named like the company's group"""
  from .test_groups_sync import new_group, members
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  monkeypatch.setenv('QABOARD_GITHUB_ALLOWED_ORGANIZATIONS', 'qa-admins')
  github.orgs, github.teams = [{"login": "qa-admins"}], []
  root = logged_in('root')
  any_method = new_group(root, 'admins', claim='groups', values=['qa-admins'])
  on_github = new_group(root, 'github-qa-admins', claim='groups', values=['qa-admins'], provider_id='github')
  domain = new_group(root, 'example', claim='email_domain', values=['example.com'])
  assert github.sign_in(make_client()).status_code == 302
  assert members(root, any_method) == []
  assert members(root, on_github) == [('octocat', 'rule')]
  # verified emails still count
  assert members(root, domain) == [('octocat', 'rule')]


def test_public_accounts_arent_matched_by_user_name(idp, make_client, monkeypatch):
  """alice chose that name on GitHub: the company's alice signing in with SSO isn't them"""
  monkeypatch.setenv('QABOARD_OIDC_MATCH_USERS', 'username')
  monkeypatch.setenv('QABOARD_GITHUB_CLIENT_ID', 'gh-client')
  monkeypatch.setenv('QABOARD_GITHUB_CLIENT_SECRET', 'gh-secret')
  github = FakeGitHub(idp.mocked)
  github.user = {**github.user, "login": "alice"}
  assert github.sign_in(make_client()).status_code == 302
  assert error_of(idp.sign_in(make_client())) == 'account_exists'


def test_directory_names_cant_be_taken(github, make_client, monkeypatch):
  from backend.api import auth
  monkeypatch.setattr('backend.settings.login_type', lambda: 'LDAP')
  monkeypatch.setattr(auth, 'ldap_lookup', lambda name: {"user_name": name} if name == 'octocat' else None)
  client = make_client()
  response = github.sign_in(client, choose=False)
  assert client.get('/api/v1/auth/oidc/signup/check?user_name=octocat').get_json()["reason"] == "user_name_taken"
  assert choose_name(client, response).status_code == 302
  assert client.get('/api/v1/user/me/').get_json()["user_name"] == "octocat-2"


def test_reserved_and_look_alike_names(github, make_user, make_client, monkeypatch):
  """Public providers let people choose their name: not `admin`, nor one an admin reserved, nor `ALICE` next to `alice`"""
  from backend import settings
  from backend.models import User
  make_user('alice')
  monkeypatch.setenv('QABOARD_RESERVED_NAMES', 'acme')
  settings.invalidate_cache()
  for n, (login, reason) in enumerate((('Admin', 'user_name_reserved'), ('ACME', 'user_name_reserved'), ('ALICE', 'user_name_taken'))):
    github.user = {**github.user, "id": 100 + n, "login": login}
    client = make_client()
    response = github.sign_in(client, choose=False)
    answer = client.post('/api/v1/auth/oidc/signup', json={"user_name": login})
    assert answer.status_code == 409 and answer.get_json()["reason"] == reason and answer.get_json()["field"] == "user_name", login
    # suggested: another
    assert client.get('/api/v1/auth/oidc/signup').get_json()["suggestion"] == f"{login.lower()}-2"
  assert User.query.count() == 1
  github.user = {**github.user, "login": "acme-fan"}
  assert github.sign_in(make_client()).status_code == 302
  settings.invalidate_cache()


def test_tenants_and_hosts_arent_case_sensitive():
  from backend.sign_in import presets
  assert presets.public_service(presets.apply('microsoft', {"tenant": "Common"}))
  assert presets.public_service(presets.apply('github', {"base_url": "https://GitHub.com/"}))
  assert presets.public_service({"issuer": "https://login.microsoftonline.com/Organizations/v2.0"})
  assert not presets.public_service({"issuer": "https://login.microsoftonline.com/0b1c-tenant/v2.0"})


def test_servers_cant_change_under_their_users(github, logged_in, make_client, monkeypatch):
  monkeypatch.setenv('QABOARD_ADMINS', 'root')
  monkeypatch.setenv('QABOARD_ENCRYPTION_KEY', 'a-key-for-tests')
  monkeypatch.delenv('QABOARD_GITHUB_CLIENT_ID')
  root = logged_in('root')
  response = root.post('/api/v1/admin/sign-in/providers', json={"id": "github", "preset": "github", "client_id": "gh-client", "client_secret": "gh-secret"})
  assert response.status_code == 201, response.get_json()
  assert root.post('/api/v1/admin/sign-in/providers/github', json={"base_url": "https://github.example.com"}).status_code == 200
  root.post('/api/v1/admin/sign-in/providers/github', json={"base_url": ""})
  assert github.sign_in(make_client()).status_code == 302
  response = root.post('/api/v1/admin/sign-in/providers/github', json={"base_url": "https://github.example.com"})
  assert response.status_code == 400 and "can't change" in response.get_json()["error"]


def test_the_member_picker_only_finds_verified_emails(github, make_user, make_client, monkeypatch):
  """users.directory shared: people add who they know by their email, which must be theirs"""
  from backend.database import db_session
  from backend.models import User
  monkeypatch.setenv('QABOARD_USERS_DIRECTORY', 'shared')
  # signs up with someone else's email, that nobody confirmed
  typed = make_user('typed')
  typed.email = 'carol@example.com'
  db_session.commit()
  make_user('alice')
  alice = login(make_client(), 'alice')
  found = lambda q: [u["user_name"] for u in alice.get('/api/v1/directory', query_string={"q": q}).get_json()["users"]]
  assert found('carol@example.com') == [] and found('typed') == ['typed']
  # confirmed
  User.query.filter_by(user_name='typed').one().verified_email = 'carol@example.com'
  db_session.commit()
  assert found('Carol@example.com') == ['typed']
  # verified by the sign-in provider, also when the account shows another email
  github.sign_in(make_client())
  assert found('mona@example.com') == ['octocat']
  User.query.filter_by(user_name='octocat').one().email = 'other@example.com'
  db_session.commit()
  assert found('mona@example.com') == ['octocat'] and found('other@example.com') == []


def test_unverified_emails_of_public_providers_arent_saved(github, make_client):
  from backend.models import User
  github.emails = []
  github.sign_in(make_client())
  assert User.query.filter_by(user_name='octocat').one().email is None
