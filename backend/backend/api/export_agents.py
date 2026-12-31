"""
Exports written by agents on a team's machine (backend/export_agents.py): what the agent calls once it claimed one.

With the claim's token (kind "export", of who asked: only these endpoints, actor.EXPORT_TOKEN_ENDPOINTS), for the
export it was made for, while the agent writes it:
POST /api/v1/agents/exports/<id>/plan            plans the export again, as who asked: its files, [{i, to, item, file,
                                                 region, size, bucket}], and a digest of their names
GET  /api/v1/agents/exports/<id>/file?item=&file=&region=   one of its files: a run's file (its bytes, or for files
                                                 runs keep in their project's bucket, {url} signed for it, with the
                                                 header X-QABoard-Bucket), or a crop of an image (X-QABoard-Crop: x,y,w,h)
POST /api/v1/agents/exports/<id>/report-files    {digest, failed: [{to, file, step, code, error}], crops: {to: box}}: the
                                                 report's files to write next to them, {files: {name: text}}
With the agent's own token, like the batches it runs (api/agents.py):
POST /api/v1/agents/exports/<id>/report          {claim_id, status: running|done|failed, done, failed, files, bytes,
                                                 path, message} => {state, stop}
"""
import errno
import hashlib
import logging
import os

from flask import request, jsonify, g, send_file

from backend.flask_app import app
from backend.database import db_session
from qaboard.conventions import ExportFailure, Reason
from .. import export_agents, export_jobs
from ..models import Export, Output
from ..public_ids import resolves, MISSING, id_of
from ..storage import check_inside, UnsafePathError
from ..export_problems import Problems, DownloadError, RefusedFile
from .agents import agent_token
from .auth import get_current_user, require_project_access
from .export_files import ExportError, check_regions, check_sendable, crop_image, bucket_copy, plan_bytes, report_of

logger = logging.getLogger(__name__)

NOT_YOURS = ({"error": "This token isn't for this export, or the export ended.", "reason": Reason.EXPORT_TOKEN}, 403)


def claimed(export_id):
  """(the export, None) when the request's token is the claim's of this export, still running, else (None, the refusal)"""
  from .. import tokens as tokens_lib
  token = g.actor.token if g.get('actor') is not None else None
  if token is None or not tokens_lib.is_export_token(token):
    return None, (jsonify({"error": "Only the token an agent got with the export it claimed does this.", "reason": Reason.EXPORT_TOKEN}), 403)
  export = None if export_id is MISSING else db_session.get(Export, export_id)
  data = (token.data or {})
  if export is None or data.get('export_id') != export.id or export_agents.claim_of(export).get('id') != data.get('claim_id') or export_agents.stopped(export):
    return None, (jsonify(NOT_YOURS[0]), NOT_YOURS[1])
  # what read_request reads of who calls: who asked for the export, their access checked again
  g.user = get_current_user(to_jsonify=False)
  return export, None


def digest_of(plan) -> str:
  """What the plan's files are called, in order: the report's files are made from the same plan, or say it changed"""
  return hashlib.sha256('\0'.join(f['to'] for f in plan['files']).encode()).hexdigest()[:32]


def entry(index, f, items):
  item = items[f['item']]
  return {"i": index, "to": f['to'], "item": f['item'], "file": f['file'],
          # crops: the index of their region in their run's
          "region": item.regions.index(f['region']) if f['region'] else None,
          **({"bucket": True, "size": f['bucket'].size} if f.get('bucket') else {})}


@app.route('/api/v1/agents/exports/<ref:export_id>/plan', methods=['POST'])
@resolves(Export, 'export_id')
def agent_export_plan(export_id):
  """The export's files, planned again as who asked (the same names, crops and checks as every export)"""
  export, refused = claimed(export_id)
  if refused:
    return refused
  try:
    req, _, plan = export_jobs.plan_again(export)
  except export_jobs.ExportFailed as e:
    return jsonify({"error": str(e)}), e.status
  logger.info("An agent plans an export", extra={"project": export.project_id, "export": export.id, "nb_files": len(plan['files'])})
  return jsonify({
    "id": str(export.public_id or export.id), "description": export_jobs.describe(export), "digest": digest_of(plan), "bytes": plan_bytes(plan),
    "nb_files": len(plan['files']), "files": [entry(index, f, req.items) for index, f in enumerate(plan['files'])],
  })


def run_of(export, item):
  """(the run of the request's `item`-th entry, its regions) or raises ExportError"""
  runs = (export.request or {}).get('runs') or []
  if not isinstance(item, int) or not 0 <= item < len(runs) or not isinstance(runs[item], dict):
    raise ExportError("`item`: one of the export's runs", 404)
  run_id = id_of(Output, runs[item].get('id'))
  output = db_session.get(Output, run_id) if run_id is not None else None
  if output is None:
    raise ExportError("This run doesn't exist anymore.", 404)
  return output, check_regions(runs[item].get('regions'), item)


@app.route('/api/v1/agents/exports/<ref:export_id>/file', methods=['GET'])
@resolves(Export, 'export_id')
def agent_export_file(export_id):
  """
  One of the export's files, for its agent: a run's file, or a crop of one of its images. Only runs of the export,
  that who asked can read, and files the file server would give them (export_files.check_sendable).
  """
  export, refused = claimed(export_id)
  if refused:
    return refused
  try:
    item = int(request.args.get('item', ''))
  except ValueError:
    item = None
  relative = str(request.args.get('file') or '').replace('\\', '/')
  try:
    output, regions = run_of(export, item)
    if forbidden := require_project_access(None, output.batch.ci_commit.project_id, 'project.read'):
      return forbidden
    if not relative or relative.startswith('/') or any(part in ('', '.', '..') for part in relative.split('/')):
      raise ExportError("`file`: the file's path in its run's folder")
    region = None
    if request.args.get('region') not in (None, ''):
      try:
        region = regions[int(request.args['region'])]
      except (ValueError, IndexError):
        raise ExportError("`region`: one of the run's regions", 404)
    output_dir = output.output_dir
    path = output_dir / relative
    check_inside(path, output_dir)
    on_server = os.path.lexists(path)
    if region is not None:
      read_from = path
      if on_server:
        check_sendable(path)
      else:
        read_from = bucket_copy(path)
      data, box = crop_image(read_from, region, os.path.splitext(relative)[1])
      response = app.response_class(data, mimetype='application/octet-stream')
      response.headers['X-QABoard-Crop'] = box
      response.headers['Cache-Control'] = 'no-store'
      return response
    if on_server:
      check_sendable(path)
      if not os.path.isfile(path):
        raise ExportError("Not a file.", 404)
      return send_file(path, mimetype='application/octet-stream', as_attachment=True, download_name=path.name, conditional=False, max_age=0)
    from .. import buckets
    from .export_files import signed_url, InBucket
    bucket = buckets.of_url(output.storage_url, output.batch.ci_commit.project_id) if output.storage_url else None
    if bucket is None:
      raise ExportError("This file isn't in the run's folder.", 404)
    response = jsonify({"url": signed_url(InBucket(bucket, buckets.key_of(output.storage_url, relative), 0))})
    response.headers['X-QABoard-Bucket'] = '1'
    return response
  except RefusedFile as e:
    return jsonify({"error": str(e), "reason": ExportFailure.REFUSED_FILE}), 403
  except UnsafePathError:
    return jsonify({"error": "This file isn't in its run's folder."}), 400
  except DownloadError as e:
    return jsonify({"error": str(e), "code": e.code}), 502
  except ExportError as e:
    return jsonify(e.body()), e.status
  except (OSError, ValueError) as e:
    # e.g. a crop outside the image, an image the server can't read
    return jsonify({"error": str(e) or type(e).__name__, "code": type(e).__name__}), 422


class AgentFileError(Exception):
  """A file the agent didn't write, as it says"""


def error_of(failure: dict, f: dict):
  """What the agent said of a file, as an error export_problems groups and explains like the others"""
  code, text = str(failure.get('code') or ''), str(failure.get('error') or 'failed')[:500]
  if code in errno.errorcode.values():
    # on its disk: about the exported file
    return OSError(getattr(errno, code), text, f['to'])
  if code == ExportFailure.REFUSED_FILE:
    return RefusedFile(text)
  if code == ExportFailure.GONE:
    return OSError(errno.ENOENT, text, str(f['source']))
  if failure.get('step') == 'download' and code:
    return DownloadError(text, code)
  return AgentFileError(text)


def add_problem(problems: Problems, failure: dict, f: dict, agent: str, side=None):
  """A file the agent says failed: the step it says (the server's files it downloads are the server's), by the agent"""
  step = str(failure['step']) if failure.get('step') in ExportFailure.STEPS else 'copy'
  problems.add(error_of(failure, f), step=step, actor='server' if step == 'download' else agent, source=f['source'], f=f, side=side)


@app.route('/api/v1/agents/exports/<ref:export_id>/report-files', methods=['POST'])
@resolves(Export, 'export_id')
def agent_export_report_files(export_id):
  """The report's files (0.export.csv, 0.export.json, 0.qa.html...: report_files), with what the agent says failed"""
  export, refused = claimed(export_id)
  if refused:
    return refused
  body = request.get_json(silent=True)
  body = body if isinstance(body, dict) else {}
  failed = body.get('failed') or []
  if not isinstance(failed, list) or len(failed) > export_agents.MAX_FAILED or not all(isinstance(f, dict) for f in failed):
    return jsonify({"error": f"`failed`: at most {export_agents.MAX_FAILED} files, [{{to, step, code, error}}]"}), 400
  crops = value if isinstance(value := body.get('crops'), dict) else {}
  try:
    req, _, plan = export_jobs.plan_again(export, record=False)
  except export_jobs.ExportFailed as e:
    return jsonify({"error": str(e)}), e.status
  details = export_jobs.serialize(export)
  agent = (details.get('agent') or {}).get('name') or 'agent'
  by_name = {str(failure.get('to')): failure for failure in failed}
  exported, problems = [], Problems()
  for f in plan['files']:
    failure = by_name.get(f['to'])
    if failure is None:
      if f['region'] and isinstance(crops.get(f['to']), str):
        f['crop'] = crops[f['to']][:100]
      exported.append(f)
      continue
    add_problem(problems, failure, f, agent, side=req.items[f['item']].side)
  # files that failed and aren't planned anymore, e.g. deleted while the agent wrote the export
  planned_names = {f['to'] for f in plan['files']}
  for to, failure in by_name.items():
    if to not in planned_names:
      f = {"to": to[:1000], "file": str(failure.get('file') or to)[:1000]}
      f['source'] = f['file']
      add_problem(problems, failure, f, agent)
  files, _ = report_of(req, plan, exported, problems, destination=export_agents.KIND, where=details.get('where') or agent, context={"agent": agent})
  if body.get('digest') and body['digest'] != digest_of(plan):
    # the runs' files changed while the agent wrote them: what it wrote is what it was told then
    note = "The runs' files changed while the export was written: 0.export.csv lists them as they are now, which may not be what's here.\n"
    files['0.export-errors.txt'] = note + files.get('0.export-errors.txt', '')
  return jsonify({"files": files, "nb_exported": len(exported), "nb_failed": problems.count})


@app.route('/api/v1/agents/exports/<ref:export_id>/report', methods=['POST'])
@resolves(Export, 'export_id')
def agent_export_report(export_id):
  """{claim_id, status: running|done|failed, done, failed, files, bytes, path, message} => {state, stop}"""
  token, refused = agent_token()
  if refused:
    return refused
  body = request.get_json(silent=True)
  try:
    return jsonify(export_agents.report(token, None if export_id is MISSING else export_id, body if isinstance(body, dict) else {}))
  except export_agents.ReportError as e:
    db_session.rollback()
    return jsonify({"error": str(e), **({"reason": e.reason} if e.reason else {})}), e.status
