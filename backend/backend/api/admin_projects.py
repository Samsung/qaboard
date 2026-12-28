"""Admin > Projects: every project's runs, deleted runs, storage, inputs... (backend/projects_overview.py)"""
from flask import jsonify

from backend.flask_app import app
from .. import clock, projects_overview
from ..hybrid_cache import hybrid_cache
from .auth import admin_required
from .usage import csv_response, wants_csv


# counting big servers' commits and inputs takes a second or so. Short: admins look at it again after they clean
@hybrid_cache(ttl=10, maxsize=1)
def cached_overview() -> dict:
  return projects_overview.overview()


@app.route('/api/v1/admin/projects', methods=['GET'])
@app.route('/api/v1/admin/projects/', methods=['GET'])
@admin_required
def admin_projects():
  overview = cached_overview()
  if wants_csv():
    return csv_response(overview['projects'], projects_overview.COLUMNS, f"qaboard-projects-{clock.utcnow():%Y-%m-%d}.csv")
  return jsonify(overview)
