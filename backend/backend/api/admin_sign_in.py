"""
The admin panel's Sign-in section: providers (OIDC ones can be added here), their tests, access requests and sessions.
"""
from flask import request, jsonify, g

from backend.flask_app import app
from backend.database import db_session
from ..audit import audit, diff
from ..tokens import utcnow
from ..sign_in import providers as providers_lib, doctor, sessions, presets
from ..sign_in.crypto import can_encrypt, encrypt, NoEncryptionKey, KeyMismatch
from ..sign_in.access import serialize as serialize_request, with_users
from .auth import admin_required
from .sign_in import callback_url
from .tokens import public_url
from ..public_ids import resolves
from ..models import User


MATCH_USERS = ('none', 'username', 'email')
CLAIMS = tuple(providers_lib.DEFAULT_CLAIMS)


@app.route('/api/v1/admin/sign-in', methods=['GET'])
@app.route('/api/v1/admin/sign-in/', methods=['GET'])
@admin_required
def admin_sign_in():
  return sign_in_answer()


def sign_in_answer():
  return jsonify({
    "providers": [{**p.describe(), **({"redirect_uri": callback_url(p)} if p.type == 'oidc' else {})} for p in providers_lib.all_providers()],
    "can_encrypt": can_encrypt(),
    "public_url": public_url(),
  })


@app.route('/api/v1/admin/sign-in/order', methods=['POST'])
@app.route('/api/v1/admin/sign-in/order/', methods=['POST'])
@admin_required
def admin_sign_in_order():
  """{order: [provider ids]}: the sign-in page's order, the environment's providers too (setting auth.provider_order)"""
  from .. import settings as settings_lib
  body = request.get_json(silent=True) or {}
  order = body.get('order')
  known = [p.id for p in providers_lib.all_providers()]
  if not isinstance(order, list) or not all(isinstance(i, str) for i in order) or len(set(order)) != len(order):
    return jsonify({"error": "order is the list of the providers' ids, e.g. [\"sso\", \"ldap\", \"local\"]"}), 400
  unknown = [i for i in order if i not in known]
  if unknown:
    return jsonify({"error": f"Unknown sign-in methods: {', '.join(unknown)}"}), 400
  if settings_lib.source('auth.provider_order') == 'env':
    return jsonify({"error": "The order is set by $QABOARD_SIGN_IN_ORDER: change it in the server's environment."}), 400
  before = settings_lib.setting('auth.provider_order')
  # the ones not listed keep their place at the end
  order = order + [i for i in known if i not in order]
  after = settings_lib.save('auth.provider_order', order, by=g.actor.user)
  if before != after:
    audit('setting.update', 'setting', 'auth.provider_order', 'auth.provider_order', changes={"value": {"from": before, "to": after}})
  db_session.commit()
  settings_lib.invalidate_cache()
  return sign_in_answer()


def preset_fields(body: dict, config: dict, preset: str):
  """(config, error): a preset's own settings (presets.py), and its defaults"""
  for key in ('tenant', 'hosted_domain', 'base_url'):
    if key in body:
      config[key] = (body[key].strip() or None) if isinstance(body[key], str) else None
  if config.get('base_url') and (preset not in ('github', 'gitlab') or not config['base_url'].startswith('https://')):
    return None, "The URL of a self-hosted GitHub or GitLab, e.g. https://github.example.com"
  if config.get('tenant') and (preset != 'microsoft' or not set(config['tenant'].lower()) <= set('abcdefghijklmnopqrstuvwxyz0123456789-.')):
    return None, "The tenant is Microsoft Entra ID's tenant id or domain, or organizations, common, consumers"
  if config.get('hosted_domain') and preset != 'google':
    return None, "Only Google has a hosted domain"
  if 'allowed_organizations' in body:
    value = body['allowed_organizations'] or []
    value = value if isinstance(value, list) else str(value).replace(',', ' ').split()
    if preset != presets.GITHUB and value:
      return None, "Only GitHub has allowed organizations"
    config['allowed_organizations'] = [str(o).strip() for o in value if str(o).strip()] or None
  return presets.apply(preset, {k: v for k, v in config.items() if v is not None}), None


def provider_fields(body: dict, existing=None):
  """(fields, error) from the admin panel's form"""
  config = dict(existing.config) if existing else {}
  # Google, Microsoft, GitHub, GitLab: chosen when it's added
  preset = config.get('preset') if existing else body.get('preset') or None
  if preset is not None and preset not in presets.NAMES:
    return None, f"preset is one of {', '.join(presets.NAMES)}"
  for key in ('client_id',) if preset else ('issuer', 'client_id'):
    if key in body:
      if not isinstance(body[key], str) or not body[key].strip():
        return None, f"{key} can't be empty"
      config[key] = body[key].strip()
  if 'scopes' in body:
    scopes = body['scopes'] if isinstance(body['scopes'], list) else str(body['scopes']).replace(',', ' ').split()
    if 'openid' not in scopes and preset != presets.GITHUB:
      return None, "The scopes must include openid."
    config['scopes'] = scopes
  if not preset and not config.get('issuer', '').startswith(('https://', 'http://')):
    return None, "The issuer is a URL, e.g. https://keycloak.example.com/realms/company"
  if not config.get('client_id'):
    return None, "Set the client id the IdP gave you."
  if 'claims' in body:
    if not isinstance(body['claims'], dict) or any(k not in CLAIMS or not isinstance(v, str) for k, v in body['claims'].items()):
      return None, f"claims maps {', '.join(CLAIMS)} to claim names"
    config['claims'] = {k: v.strip() for k, v in body['claims'].items() if v.strip()}
  if 'match_users' in body:
    if body['match_users'] not in MATCH_USERS:
      return None, f"match_users is one of {', '.join(MATCH_USERS)}"
    config['match_users'] = body['match_users']
  for key in ('client_secret_env', 'redirect_uri', 'picture_url'):
    if key in body:
      config[key] = (body[key] or '').strip() or None
  if config.get('picture_url') and not config['picture_url'].startswith(('https://', 'http://')):
    return None, "The picture URL is an URL, e.g. https://graph.microsoft.com/v1.0/me/photo/$value"
  if 'recommended' in body:
    config['recommended'] = bool(body['recommended'])
  if 'refresh_groups' in body:
    if body['refresh_groups'] and preset == presets.GITHUB:
      return None, "GitHub sends no refresh tokens: its groups are read at each sign-in."
    if body['refresh_groups'] and not can_encrypt():
      return None, "Refreshing groups daily stores refresh tokens: set $QABOARD_ENCRYPTION_KEY on the server first."
    config['refresh_groups'] = bool(body['refresh_groups']) or None
  if preset:
    # last: the preset's defaults fill what the form left empty
    config, error = preset_fields(body, config, preset)
    if error:
      return None, error
  if config.get('match_users') == 'username' and presets.public_service(config):
    return None, "Anyone can choose their user name there: match accounts by verified email, or not at all."
  fields = {"config": {k: v for k, v in config.items() if v is not None}}
  if 'name' in body:
    fields['name'] = str(body['name']).strip()[:100]
  if 'enabled' in body:
    fields['enabled'] = bool(body['enabled'])
  if 'position' in body:
    try:
      fields['position'] = int(body['position'])
    except (TypeError, ValueError):
      return None, "position is a number"
  if body.get('client_secret'):
    try:
      fields['secret_encrypted'] = encrypt(body['client_secret'])
    except (NoEncryptionKey, KeyMismatch) as e:
      return None, str(e)
  return fields, None


def describe_row(row):
  provider = providers_lib.get(row.id)
  assert provider is not None  # its row was just saved
  return {**provider.describe(), "redirect_uri": callback_url(provider)}


@app.route('/api/v1/admin/sign-in/providers', methods=['POST'])
@app.route('/api/v1/admin/sign-in/providers/', methods=['POST'])
@admin_required
def admin_create_provider():
  from ..models import AuthProvider
  body = request.get_json(silent=True) or {}
  provider_id = body.get('id')
  if not providers_lib.valid_id(provider_id):
    return jsonify({"error": "The id goes in URLs: lowercase letters, digits, - and _, e.g. keycloak. Not local, ldap, saml or sso."}), 400
  if providers_lib.get(provider_id) is not None:
    return jsonify({"error": f"There is already a provider {provider_id}, set up in the server's environment."}), 409
  if AuthProvider.query.filter(AuthProvider.id == provider_id).one_or_none():
    return jsonify({"error": f"There is already a provider {provider_id}."}), 409
  fields, error = provider_fields(body)
  if error:
    return jsonify({"error": error}), 400
  default_name = presets.NAMES.get(fields['config'].get('preset'), provider_id)
  row = AuthProvider(id=provider_id, type='oidc', name=fields.pop('name', default_name) or default_name, created_at=utcnow(), updated_at=utcnow(), **fields)
  db_session.add(row)
  audit('provider.create', 'provider', row.id, row.name, meta={"config": row.config})
  db_session.commit()
  return jsonify(describe_row(row)), 201


@app.route('/api/v1/admin/sign-in/providers/<provider_id>', methods=['POST', 'DELETE'])
@app.route('/api/v1/admin/sign-in/providers/<provider_id>/', methods=['POST', 'DELETE'])
@admin_required
def admin_update_provider(provider_id):
  from ..models import AuthProvider, UserIdentity
  row = AuthProvider.query.filter(AuthProvider.id == provider_id).one_or_none()
  if row is None:
    env = providers_lib.get(provider_id)
    if env is not None:
      return jsonify({"error": f"{env.name} is set up in the server's environment: change it there."}), 400
    return jsonify({"error": "This provider doesn't exist."}), 404
  if request.method == 'DELETE':
    db_session.delete(row)
    audit('provider.delete', 'provider', row.id, row.name)
    db_session.commit()
    return jsonify({"status": "OK"})
  body = request.get_json(silent=True) or {}
  fields, error = provider_fields(body, existing=row)
  if error:
    return jsonify({"error": error}), 400
  # GitHub's and GitLab's subjects are numbers: on another server, user 42 is someone else
  moved = [key for key in ('base_url', 'tenant') if (row.config or {}).get(key) != fields['config'].get(key)]
  if moved and UserIdentity.query.filter(UserIdentity.provider_id == row.id).count():
    return jsonify({"error": f"Users already signed in with {row.name}: its {' and '.join(moved)} can't change, their accounts would be someone else's there. Add another provider instead."}), 400
  before = {"name": row.name, "enabled": row.enabled, "position": row.position, "config": row.config}
  for key, value in fields.items():
    setattr(row, key, value)
  row.updated_at = utcnow()
  after = {"name": row.name, "enabled": row.enabled, "position": row.position, "config": row.config}
  audit('provider.update', 'provider', row.id, row.name, changes=diff(before, after), meta={"secret_changed": 'secret_encrypted' in fields})
  db_session.commit()
  return jsonify(describe_row(row))


@app.route('/api/v1/admin/sign-in/providers/<provider_id>/test', methods=['POST'])
@app.route('/api/v1/admin/sign-in/providers/<provider_id>/test/', methods=['POST'])
@admin_required
def admin_test_provider(provider_id):
  provider = providers_lib.get(provider_id)
  if provider is None:
    return jsonify({"error": "This provider doesn't exist."}), 404
  body = request.get_json(silent=True) or {}
  if provider.type == 'oidc':
    checks = doctor.check_oidc(provider, callback_url(provider))
  elif provider.type == 'ldap':
    checks = doctor.check_ldap(body.get('user_name'))
  else:
    checks = [doctor.check("configuration", True, f"{provider.name} has no automatic checks: try signing in")]
  return jsonify({"checks": checks, "ok": all(c["ok"] for c in checks)})


# AccessRequest.status, or every request
REQUEST_STATUSES = ('pending', 'approved', 'denied', 'all')


@app.route('/api/v1/admin/access-requests', methods=['GET'])
@app.route('/api/v1/admin/access-requests/', methods=['GET'])
@admin_required
def admin_access_requests():
  from ..models import AccessRequest, QuotaRequest
  status = request.args.get('status', 'pending')
  if status not in REQUEST_STATUSES:
    return jsonify({"error": f"status must be one of {', '.join(REQUEST_STATUSES)}"}), 400
  query = with_users(AccessRequest.query)
  if status != 'all':
    query = query.filter(AccessRequest.status == status)
  rows = query.order_by(AccessRequest.created_at.desc()).limit(200).all()
  # what else waits for an admin, for the web app's count: storage requests, but members' (their project's owners decide)
  storage_requests = QuotaRequest.query.filter(QuotaRequest.status == 'pending', QuotaRequest.subject != 'member').count()
  return jsonify({"requests": [serialize_request(r) for r in rows], "storage_requests": storage_requests})


@app.route('/api/v1/admin/users/<ref:user_id>/revoke-sessions', methods=['POST'])
@app.route('/api/v1/admin/users/<ref:user_id>/revoke-sessions/', methods=['POST'])
@admin_required
@resolves(User, 'user_id')
def admin_revoke_user_sessions(user_id):
  from ..models import User
  user = User.query.filter(User.id == user_id).one_or_none()
  if user is None:
    return jsonify({"error": "This user doesn't exist."}), 404
  current = g.get('session_row')
  count = sessions.revoke_all(user.id, except_id=current.id if current is not None and user.id == g.actor.user.id else None)
  audit('session.revoke_all', 'user', user.id, user.user_name, meta={"revoked": count})
  db_session.commit()
  return jsonify({"revoked": count})
