"""
What `qa` and the web app ask about the inputs a project keeps in buckets (backend/bucket_inputs.py,
docs/design/bucket-inputs.md). The project's owners connect the buckets in Admin → Storage (api/project_storage.py).

GET /api/v1/input-buckets?project=                        the buckets of inputs the project reads: {buckets: [{url, scope}]}
GET /api/v1/input-buckets/files?project=&database=&prefix=   the files of a database (s3://bucket/folder) whose path
                                                          starts with `prefix`: {files: [{path, size}], truncated}.
                                                          `qa batch` matches its batches' globs on it
GET /api/v1/input-buckets/input?project=&database=&path=  what `qa run` downloads to run on an input: its file and the
                                                          files that go with it, or all of a folder input, each with
                                                          a URL signed for it: {files: [{path, size, url}], is_folder, truncated}

All for who reads the project (and the tokens of its batches): what they'd see in the viewers. Reads only.
"""
from flask import request, jsonify

from backend.flask_app import app
from .. import bucket_inputs, buckets
from ..inputs.collections import CollectionError, clean_project
from .auth import require_project_access


def _project():
  try:
    project_id = clean_project(request.args.get('project'))
  except CollectionError as e:
    return None, (jsonify({"error": str(e), **({"reason": e.reason} if e.reason else {})}), e.status)
  return project_id, None


def _database():
  database = request.args.get('database') or ''
  if bucket_inputs.parse(database) is None:
    return None, (jsonify({"error": "`database` is where the inputs are in a bucket, like s3://my-bucket/datasets.", "reason": "invalid"}), 400)
  return database, None


def _refused(e: buckets.BucketError):
  return jsonify({"error": str(e), "reason": e.reason}), e.status


@app.route('/api/v1/input-buckets', methods=['GET'])
@app.route('/api/v1/input-buckets/', methods=['GET'])
def list_input_buckets():
  project_id, error = _project()
  if error:
    return error
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  return jsonify({"buckets": bucket_inputs.connected(project_id)})


@app.route('/api/v1/input-buckets/files', methods=['GET'])
def list_input_bucket_files():
  project_id, error = _project()
  if error:
    return error
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  database, error = _database()
  if error:
    return error
  prefix = request.args.get('prefix') or ''
  if '\0' in prefix or '..' in prefix.split('/'):
    return jsonify({"error": "`prefix` is the start of the paths to list, in the database.", "reason": "invalid"}), 400
  try:
    return jsonify(bucket_inputs.listing(project_id, database, prefix))
  except buckets.BucketError as e:
    return _refused(e)


@app.route('/api/v1/input-buckets/input', methods=['GET'])
def sign_input_bucket_files():
  project_id, error = _project()
  if error:
    return error
  if forbidden := require_project_access(None, project_id, 'project.read'):
    return forbidden
  database, error = _database()
  if error:
    return error
  path = (request.args.get('path') or '').strip('/')
  if not path or bucket_inputs.parse(bucket_inputs.join(database, path)) is None:
    return jsonify({"error": "`path` is the input's path in the database.", "reason": "invalid"}), 400
  try:
    answer = bucket_inputs.signed(project_id, database, path)
  except buckets.BucketError as e:
    return _refused(e)
  response = jsonify(answer)
  # signed URLs: never kept by a cache
  response.headers['Cache-Control'] = 'no-store'
  return response
