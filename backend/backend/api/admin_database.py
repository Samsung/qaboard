"""
Admin > Storage > Database: what QA-Board's own database takes on disk, and how much of it is old scans and jobs that
the clean_history job (backend/jobs/clean_history.py) deletes. Its size and tables: backend/database_size.py.
"""
from flask import jsonify

from backend.flask_app import app
from backend.database import db_session
from .. import database_size
from ..models import Job, JobSchedule
from ..jobs import queue
from .auth import admin_required


@app.route('/api/v1/admin/database', methods=['GET'])
@app.route('/api/v1/admin/database/', methods=['GET'])
@admin_required
def admin_database():
  schedule = JobSchedule.query.filter(JobSchedule.kind == 'clean_history').order_by(JobSchedule.enabled.desc(), JobSchedule.id).first()
  last_job = Job.query.filter(Job.kind == 'clean_history').order_by(Job.id.desc()).first()
  answer = {
    **database_size.overview(),
    # the automatic cleanup, if admins scheduled one
    "schedule": queue.serialize_schedule(schedule) if schedule else None,
    "last_job": queue.serialize_job(last_job) if last_job else None,
  }
  db_session.rollback()
  return jsonify(answer)
