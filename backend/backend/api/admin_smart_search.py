"""
Admin → Settings → Smart search: how far the index_inputs job got (jobs/index_inputs.py `stats`), its latest runs, and
inputs it skipped tried again.
"""
from flask import request, jsonify

from backend.flask_app import app
from backend.database import db_session
from .. import embeddings
from ..audit import audit
from ..models import Job, JobSchedule
from ..jobs import index_inputs, queue
from .auth import admin_required

RECENT_JOBS = 5


@app.route('/api/v1/admin/smart-search', methods=['GET'])
@admin_required
def admin_smart_search():
  """The service, the inputs indexed, waiting and skipped (why, which files), per project, and the job's latest runs"""
  status = embeddings.status()
  enabled = embeddings.enabled()
  jobs = Job.query.filter(Job.kind == 'index_inputs').order_by(Job.id.desc()).limit(RECENT_JOBS).all()
  schedule = JobSchedule.query.filter(JobSchedule.kind == 'index_inputs').order_by(JobSchedule.id).first()
  # without a service that answers, the rows of the model it ran last
  model = status['model'] or next((job.progress.get('model') for job in jobs if (job.progress or {}).get('model')), None)
  return jsonify({
    "service": status,
    "enabled": enabled,
    "reasons": index_inputs.REASONS,
    "stats": index_inputs.stats(model) if status['configured'] else None,
    "jobs": [queue.serialize_job(job) for job in jobs],
    "schedule": queue.serialize_schedule(schedule) if schedule else None,
  })


@app.route('/api/v1/admin/smart-search/retry', methods=['POST'])
@admin_required
def admin_smart_search_retry():
  """
  The next runs of the job try again the inputs it skipped with the service's model: those of `reasons` (codes of
  index_inputs.REASONS), else all. E.g. after a decoder for their format was installed.
  """
  data = request.get_json(silent=True) or {}
  reasons = data.get('reasons')
  if reasons is not None and (not isinstance(reasons, list) or any(r not in index_inputs.REASONS for r in reasons)):
    return jsonify({"error": f"`reasons` is a list of: {', '.join(index_inputs.REASONS)}"}), 400
  try:
    model = embeddings.info()['model']
  except embeddings.Unavailable as e:
    return jsonify({"error": f"The embeddings service must answer, to know its model: {e}"}), 503
  forgotten = index_inputs.retry_skipped(model, reasons or None)
  audit('smart_search.retry', 'smart_search', model, model, meta={"inputs": forgotten, "reasons": reasons or 'all'})
  db_session.commit()
  return jsonify({"inputs": forgotten, "model": model})
