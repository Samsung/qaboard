"""
Exports made later (backend/export_jobs.py, backend/export_destinations/): asked for here, made by the `export` job
or an agent, followed by the web app's dialog, listed in Storage usage → Exports (api/storage.py) with the others.

- POST /api/v1/exports/<destination>/preview: what the export would be, like the preview of a zip, with what its
  destination says (`delivery`: the destination; its `describe`: an archive's `filename`, the bucket's `where`, an agent's
  `agent` and `where`), `refusal`: {message, reason} when it can't be made now (e.g. its agent isn't running), else
  null, and `archive`, `email` (export_jobs.later_info).
- POST /api/v1/exports/<destination>: checks the export like its preview (access, the plan, the names, the limit,
  what the destination refuses), then creates its row and its job (or leaves it for its agent to claim). 201 with
  the export (serialize). The body is the same as a zip's, with the destination's options, e.g. `agent`: {name, root}.
- GET /api/v1/exports/<id>: an export, its state and progress, for who asked and admins (others: 404). Deleted or
  expired: 410 export_gone, with `deleted_at` and `expired`.
- GET /api/v1/exports/<id>/download: an archive, once ready, to who asked and admins. Signed in: that's what lets the
  link go by email. Browsers that aren't signed in sign in first, and come back; browsers it refuses go to the export
  in the web app, which says why (/storage/exports?export=<id>&problem=<reason>), others get the JSON refusal.
"""
import os
import logging
from functools import wraps
from pathlib import Path
from urllib.parse import quote

from flask import request, jsonify, g, send_file, redirect

from qaboard.conventions import Reason
from qaboard.export_names import ExportNameError
from backend.flask_app import app
from backend.database import db_session
from ..audit import audit
from ..models import Export
from ..public_ids import resolves, MISSING
from .auth import login_required, hidden_refusal
from .export_files import ExportError, read_request, plan_request, check_names, describe

logger = logging.getLogger(__name__)


NOT_FOUND = ({"error": "This export doesn't exist, or isn't yours.", "reason": "not_found"}, 404)


@app.route("/api/v1/exports/<kind>/preview", methods=['POST'])
@app.route("/api/v1/exports/<kind>", methods=['POST'])
@login_required
def export_later(kind):
  """The preview of an export made later, or the export: its row and its job. `kind`: one of export_destinations.made_later()"""
  from .. import export_jobs
  from ..export_destinations import destination_class, made_later, refused_offer
  if kind not in made_later():
    return jsonify({"error": f"Exports go to: {', '.join(made_later())}, not {kind!r}.", "reason": "not_found"}), 404
  dry_run = request.path.rstrip('/').endswith('/preview')
  cls = destination_class(kind)
  # the project's bucket and team machines only when admins offer them (storage.export_destinations)
  if refused := refused_offer(cls.offer):
    return refused
  body = request.get_json(silent=True) or {}
  try:
    req, refused = read_request(body, kind)
    if refused:
      return refused
    destination = cls.of_request(req, body)
    plan = plan_request(req)
    why = destination.refusal()
    result: dict = {**describe(plan, req.items, destination), "type": "copy", "windows": req.windows, "delivery": kind,
              "refusal": {"message": why[0], "reason": why[1]} if why else None, **export_jobs.later_info(g.user.get('user_name'))}
    if dry_run:
      return jsonify(result)
    if why:
      return jsonify({"error": why[0], "reason": why[1]}), 400
    if result["limit"]["error"]:
      raise ExportError(result["limit"]["error"], 413)
    check_names(plan)
  except ExportNameError as e:
    return jsonify({"error": str(e)}), 400
  except ExportError as e:
    return jsonify(e.body()), e.status
  export = export_jobs.start(req, body, destination, g.actor.user)
  audit('storage.start_export', 'export', export.public_id or export.id, (export.data or {}).get('name') or Path(export.path).name, project_id=req.project_id,
        meta={"destination": kind, "nb_files": result["nb_files"], "nb_runs": result["nb_runs"], "bytes": result["limit"]["bytes"], "job_id": export.job_id})
  db_session.commit()
  logger.info("Export made later", extra={"project": req.project_id, "destination": kind, "nb_files": result["nb_files"], "zip_bytes": result["limit"]["bytes"]})
  return jsonify({**serialized(export), "preview": result}), 201


def gone(export) -> dict:
  """What a deleted export's refusal says: when, and whether it expired"""
  from ..exports import iso
  from ..export_jobs import link_days
  expired = export.deleted_by == 'retention'
  error = (f"This export was deleted on {export.deleted_at:%B %-d}: QA-Board keeps prepared zips and failed exports "
           f"{link_days()} days." if expired else f"This export was deleted on {export.deleted_at:%B %-d}.")
  return {"error": f"{error} Export again from its commit's page.", "reason": Reason.EXPORT_GONE, "deleted_at": iso(export.deleted_at),
          "expired": expired, "project_id": export.project_id, "hexsha": export.hexsha}


def found(export_id):
  """
  (the export, None), or (None, the refusal): only who asked and admins see an export, in a project they can read:
  404 for others. Deleted: 410 (gone)
  """
  from ..exports import is_theirs
  export = None if export_id is MISSING else db_session.get(Export, export_id)
  if export is None or not is_theirs(export, g.get('actor')):
    return None, (jsonify(NOT_FOUND[0]), NOT_FOUND[1])
  if export.project_id and (refused := hidden_refusal(export.project_id, (jsonify(NOT_FOUND[0]), NOT_FOUND[1]))):
    return None, refused
  if export.deleted_at is not None:
    return None, (jsonify(gone(export)), 410)
  return export, None


def serialized(export) -> dict:
  from ..exports import serialize
  return serialize(export)


@app.route("/api/v1/exports/<ref:export_id>", methods=['GET'])
@login_required
@resolves(Export, 'export_id')
def get_export(export_id):
  export, refused = found(export_id)
  if refused:
    return refused
  return jsonify(serialized(export))


def is_browser() -> bool:
  return 'text/html' in request.headers.get('Accept', '')


def for_browsers(view):
  """
  Links people open from an email. A browser that isn't signed in signs in first (the web app's /login), then comes
  back. A browser refused (it expired, failed, isn't ready...) goes to the export in the web app, which says why in
  words: /storage/exports?export=<id>&problem=<reason>. Programs get the JSON refusal
  """
  @wraps(view)
  def wrapper(*args, **kwargs):
    actor = g.get('actor')
    if not is_browser():
      return view(*args, **kwargs)
    if actor is None or actor.user is None:
      return redirect(f"/login?next={quote(request.full_path.rstrip('?'), safe='')}")
    answer = view(*args, **kwargs)
    response, status = answer if isinstance(answer, tuple) else (answer, getattr(answer, 'status_code', 200))
    if status < 400:
      return answer
    reason = (response.get_json(silent=True) or {}).get('reason') if hasattr(response, 'get_json') else None
    ref = request.path.rstrip('/').split('/')[-2]
    return redirect(f"/storage/exports?export={quote(ref, safe='')}&problem={quote(str(reason or 'not_found'), safe='')}")
  return wrapper


@app.route("/api/v1/exports/<ref:export_id>/download", methods=['GET'])
@for_browsers
@login_required
@resolves(Export, 'export_id')
def download_export(export_id):
  """An archive, once ready: a zip QA-Board wrote, in its archives' folder (Export.path)"""
  from .. import export_jobs
  from ..export_destinations import destination_class
  from ..storage import check_inside, UnsafePathError
  export, refused = found(export_id)
  if refused:
    return refused
  if not destination_class(export.destination).downloaded:
    return jsonify({"error": "This export isn't a zip to download: see where it went in Storage usage → Exports.", "reason": Reason.NOT_A_ZIP}), 409
  if export.state == 'failed':
    return jsonify({"error": f"This export failed: {export.message or 'see Storage usage → Exports'}", "reason": Reason.EXPORT_FAILED}), 409
  if export.state != 'done':
    return jsonify({"error": "This export isn't ready yet: you'll get a link when it is.", "reason": Reason.EXPORT_NOT_READY}), 409
  root = export_jobs.archives_root()
  path = Path(export.path)
  try:
    # only what QA-Board wrote there, also if admins moved the exports folder since
    if root is None:
      raise UnsafePathError("no archives' folder")
    check_inside(path, root)
  except UnsafePathError:
    return jsonify({"error": "This export's zip isn't where QA-Board keeps them anymore: ask your QA-Board admins.", "reason": Reason.EXPORT_GONE}), 410
  if not os.path.isfile(path):
    return jsonify({"error": "This export's zip is gone: export again.", "reason": Reason.EXPORT_GONE}), 410
  return send_file(path, mimetype='application/zip', as_attachment=True, download_name=(export.data or {}).get('filename') or path.name,
                   conditional=True, max_age=0)
