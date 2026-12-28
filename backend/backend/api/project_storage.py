"""
A project's Admin → Storage page, and Admin → Storage → Buckets: the buckets projects bring for the big files of
their uploaded runs, for their commits' artifacts, or both (`purposes`; backend/buckets.py,
docs/design/bring-your-own-bucket.md).

A bucket is for a scope: a project (its owners manage it: the `project.access` permission, like the project's other
admin pages, when $QABOARD_PROJECT_BUCKETS lets owners), a group ("team-a/") or everyone ("*"): the server's admins.
Secrets come in, and never go out.
"""
from flask import request, jsonify, g

from backend.flask_app import app
from backend.database import db_session
from .. import bucket_files, buckets, uploads
from ..access import authorize, can, denied
from ..buckets import BucketError
from .access import project_param
from .auth import login_required, reads_only
from ..public_ids import resolves
from ..models import Bucket


def refused(e: BucketError):
  return jsonify({"error": str(e), "reason": e.reason}), e.status


def is_admin() -> bool:
  actor = g.get('actor')
  return bool(actor is not None and actor.acts_as_admin)


def scope_param(value, write=True):
  """(the scope, None), or (None, the response that refuses): who may see or change the buckets of a scope"""
  try:
    scope = buckets.check_scope(value)
  except BucketError as e:
    return None, refused(e)
  if write and buckets.policy() == 'off':
    return None, (jsonify({"error": "Buckets are turned off on this server (QABOARD_PROJECT_BUCKETS).", "reason": "buckets_off"}), 403)
  if scope == '*' or scope.endswith('/'):
    if not is_admin():
      return None, (jsonify({"error": "Only QA-Board admins manage the buckets of groups and of all projects.", "reason": "not_admin"}), 403)
    return scope, None
  project_id, error = project_param(scope)
  if error:
    return None, error
  decision = authorize(g.actor, 'project.access', project_id)
  if not decision.allowed:
    return None, denied(decision)
  if write and buckets.policy() != 'owners' and not is_admin():
    return None, (jsonify({"error": "On this server, only its administrators connect buckets (QABOARD_PROJECT_BUCKETS).", "reason": "admins_only"}), 403)
  return project_id, None


def server_info() -> dict:
  """What the form needs to know about the server"""
  return {
    "policy": buckets.policy(),
    # S3-compatible storages admins allowed; Amazon S3 always is
    "endpoints": buckets.allowed_endpoints(),
    # what roles trust: None when the server has no AWS identity (roles can't be used)
    "identity": buckets.server_identity(),
    "inline_max": buckets.inline_max(),
    "max_object_size": buckets.MAX_OBJECT_SIZE,
    # a bucket's largest file when its owners don't choose: more is their choice
    "default_max_file_size": buckets.DEFAULT_MAX_FILE_SIZE,
    "index_files": sorted(buckets.INDEX_FILES),
    # from which size downloads come straight from buckets that allow it (storage.bucket_redirect_min_mb), 0: never
    "redirect_min_bytes": bucket_files.redirect_min_bytes(),
  }


def describe(row) -> dict:
  options = dict(row.options or {})
  return {
    **buckets.serialize(row, runs=buckets.runs_in(row), commits=buckets.commits_in(row), exports=buckets.exports_in(row)),
    "policy": buckets.iam_policy(options, buckets.purposes_of(row)),
    **({"trust_policy": buckets.trust_policy(options, buckets.server_identity())} if options.get('credentials') == 'role' else {}),
  }


def answer(scope: str) -> dict:
  is_project = scope != '*' and not scope.endswith('/')
  effective = buckets.for_project(scope) if is_project else None
  artifacts = buckets.for_project(scope, 'artifacts') if is_project else None
  exports = buckets.for_project(scope, 'exports') if is_project else None
  return {
    "scope": scope,
    "can_manage": buckets.policy() != 'off' and (is_admin() or (is_project and buckets.policy() == 'owners' and can('project.access', scope))),
    "buckets": [describe(row) for row in buckets.rows(scope)],
    # where the project's new runs send their big files: one of its buckets, one of a group it is in, or the server
    "effective": {"url": effective.url, "scope": effective.scope, "inherited": effective.scope != scope, "inline_max": effective.inline_max, "max_file_size": effective.max_file_size} if effective else None,
    # where its commits' new artifacts go (`qa save-artifacts`): a bucket for artifacts, or the server (None)
    "effective_artifacts": {"url": artifacts.url, "scope": artifacts.scope, "inherited": artifacts.scope != scope, "max_file_size": artifacts.max_file_size} if artifacts else None,
    # where the exports people ask for go, when they choose the project's bucket (export_destinations/bucket.py): None, they can't
    "effective_exports": {"url": exports.url, "scope": exports.scope, "inherited": exports.scope != scope} if exports else None,
    # the server keeps every run's index, whatever the bucket: without uploads, nothing is sent anywhere
    "uploads": {"enabled": uploads.enabled(scope) if is_project else uploads.enabled(), "off_reason": None if (uploads.enabled(scope) if is_project else uploads.enabled()) else uploads.off_reason()},
    "server": server_info(),
  }


def row_of(bucket_id, scope):
  """The bucket of the scope whose integer or public id (backend/public_ids.py) is `bucket_id`, or None"""
  from ..public_ids import find
  return find(Bucket, bucket_id, Bucket.query.filter(Bucket.scope == scope))


@app.route('/api/v1/project/storage', methods=['GET'])
@app.route('/api/v1/project/storage/', methods=['GET'])
@login_required
def project_storage():
  """The buckets of ?scope= (a project's id; for admins also `group/` or `*`), and what the form needs"""
  buckets.invalidate()
  scope, error = scope_param(request.args.get('scope') or request.args.get('project'), write=False)
  if error:
    return error
  return jsonify(answer(scope))


@app.route('/api/v1/project/storage/destination', methods=['GET'])
@app.route('/api/v1/project/storage/destination/', methods=['GET'])
def project_storage_destination():
  """
  Where the big files of ?project='s new uploaded runs go, for who sees the project (`qa doctor` checks that its
  machine reaches it): {"bucket": {"url", "endpoint", "min_size"}} or {"bucket": null} for the server's storage.
  `artifacts`: the same for its commits' artifacts (`qa save-artifacts`); `exports`: {"url"} of the bucket exports can go
  to (the export dialog offers it). Nothing about credentials.
  """
  project_id, error = project_param(request.args.get('project'))
  if error:
    return error
  decision = authorize(g.actor, 'project.read', project_id)
  if not decision.allowed:
    return denied(decision)
  bucket = buckets.for_project(project_id)
  artifacts = buckets.for_project(project_id, 'artifacts')
  exports = buckets.for_project(project_id, 'exports')
  return jsonify({
    "bucket": {"url": bucket.url, "endpoint": buckets.endpoint_of(bucket.options), "min_size": bucket.inline_max, "max_file_size": bucket.max_file_size} if bucket else None,
    "artifacts": {"url": artifacts.url, "endpoint": buckets.endpoint_of(artifacts.options), "max_file_size": artifacts.max_file_size} if artifacts else None,
    "exports": {"url": exports.url} if exports else None,
  })


@app.route('/api/v1/project/storage/preview', methods=['POST'])
@app.route('/api/v1/project/storage/preview/', methods=['POST'])
@login_required
@reads_only
def preview_project_bucket():
  """
  For the form, before anything is tested or saved: the settings as the server understands them, and the policies to
  copy into the cloud's console (what the credentials must be allowed, who the role must trust). No request leaves
  the server.
  """
  body = request.get_json(silent=True) or {}
  scope, error = scope_param(body.get('scope'))
  if error:
    return error
  row = row_of(body.get('id'), scope) if body.get('id') is not None else None
  try:
    options = buckets.clean_options(body, dict(row.options or {}) if row is not None else None, admin=is_admin(), scope=scope, preview=True)
    purposes = buckets.clean_purposes(body.get('purposes'), row)
  except BucketError as e:
    return refused(e)
  return jsonify({
    "url": buckets.url_of(options),
    "policy": buckets.iam_policy(options, purposes),
    **({"trust_policy": buckets.trust_policy(options, buckets.server_identity()), "external_id": options['external_id']} if options['credentials'] == 'role' else {}),
  })


@app.route('/api/v1/project/storage', methods=['POST'])
@app.route('/api/v1/project/storage/', methods=['POST'])
@login_required
def save_project_bucket():
  """
  Connects a bucket for `scope`, or with `id` changes one: {scope, purposes, provider, bucket, prefix, region,
  endpoint, credentials, access_key_id, secret_access_key, role_arn, checksums, delete, redirect_downloads, inline_max, max_file_size}.
  `purposes`: what it takes, some of "runs" (the default), "artifacts", "exports"; the scope's other buckets stop taking it.
  And "inputs": the project's inputs are there, QA-Board only reads it (alone: tested by listing and reading, nothing
  is written; the scope's other buckets of inputs stay).
  The server tests it first, step by step (write with a signed URL, read, list, delete): 422 with the steps when one
  fails, and nothing is saved. `dry_run: true` only tests. A secret that isn't sent stays.
  """
  body = request.get_json(silent=True) or {}
  scope, error = scope_param(body.get('scope'))
  if error:
    return error
  row = None
  if body.get('id') is not None:
    row = row_of(body['id'], scope)
    if row is None:
      return jsonify({"error": "This bucket isn't connected (anymore).", "reason": "not_found"}), 404
  try:
    if body.get('dry_run'):
      options, secret = draft(body, scope, row)
      return jsonify({"saved": False, "test": buckets.check(options, secret, buckets.clean_purposes(body.get('purposes'), row))})
    saved, result = buckets.save(scope, body, user=g.actor.user.user_name if g.actor.user is not None else None, admin=is_admin(), row=row)
  except BucketError as e:
    db_session.rollback()
    return refused(e)
  if saved is None:
    db_session.rollback()
    return jsonify({"error": "The connection test failed: nothing was saved.", "reason": "test_failed", "saved": False, "test": result}), 422
  db_session.commit()
  return jsonify({"saved": True, "test": result, "bucket": describe(saved), **answer(scope)})


def draft(body: dict, scope: str, row):
  """(options, secret) of what the form holds, to test without saving: a secret that isn't sent is the saved one"""
  from .. import encryption
  existing = dict(row.options or {}) if row is not None else None
  options = buckets.clean_options(body, existing, admin=is_admin(), scope=scope)
  secret = body.get('secret_access_key')
  if options['credentials'] != 'keys':
    return options, None
  if not secret:
    if row is None or not row.secret_encrypted or options.get('access_key_id') != (existing or {}).get('access_key_id') or options.get('endpoint') != (existing or {}).get('endpoint'):
      raise BucketError("The secret access key is missing.")
    secret = encryption.decrypt(row.secret_encrypted)
  return options, str(secret).strip()


@app.route('/api/v1/project/storage/<ref:bucket_id>', methods=['POST', 'DELETE'])
@app.route('/api/v1/project/storage/<ref:bucket_id>/', methods=['POST', 'DELETE'])
@login_required
@resolves(Bucket, 'bucket_id')
def change_project_bucket(bucket_id):
  """
  POST {scope, enabled}: whether the scope's new runs (or artifacts: its purposes) go there. POST {scope, test: true}:
  tests it again. DELETE ?scope=: forgets the bucket, never its files; refused while runs or commits have files
  there, unless ?force=1.
  """
  body = request.get_json(silent=True) or {}
  scope, error = scope_param(body.get('scope') or request.args.get('scope'))
  if error:
    return error
  row = row_of(bucket_id, scope)
  if row is None:
    return jsonify({"error": "This bucket isn't connected (anymore).", "reason": "not_found"}), 404
  try:
    if request.method == 'DELETE':
      runs = buckets.remove(row, force=request.args.get('force') in ('1', 'true'))
      db_session.commit()
      return jsonify({"status": "OK", "runs": runs, **answer(scope)})
    if body.get('test'):
      result = buckets.test(row)
      db_session.commit()
      return jsonify({"test": result, **answer(scope)})
    if not isinstance(body.get('enabled'), bool):
      return jsonify({"error": "`enabled` is true or false."}), 400
    buckets.set_enabled(row, body['enabled'])
  except BucketError as e:
    db_session.rollback()
    return refused(e)
  db_session.commit()
  return jsonify(answer(scope))


@app.route('/api/v1/admin/buckets', methods=['GET'])
@app.route('/api/v1/admin/buckets/', methods=['GET'])
@login_required
def admin_buckets():
  """Every bucket connected on the server, for Admin → Storage"""
  if not is_admin():
    return jsonify({"error": "Only QA-Board admins can do this.", "reason": "not_admin"}), 403
  return jsonify({"buckets": [buckets.serialize(row, runs=buckets.runs_in(row), commits=buckets.commits_in(row), exports=buckets.exports_in(row)) for row in buckets.rows()], "server": server_info()})
