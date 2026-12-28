"""
What the commit page says of its results at a glance, by rules (qaboard/point_of_view/), for `qa gate` and scripts: the page computes
it itself (webapp/src/pointOfView/).

GET /api/v1/commit/<sha>/point-of-view?project=&batch=&reference=&reference_batch=
     {status, tone, failures, text, start: {run_id, name, what} | null, details: [text]}
- `failures`: of the runs that crashed, which are new. `text`: the rest. Each can be empty.
- `start`: the run to open first.
Without key metrics (qaboard/key_metrics.py) they're all empty: we don't know what matters.

The parameters are those of GET /api/v1/commit/<sha>/compare. For who reads the project; computed for each request, from what
the server answers them.
"""
import re

from flask import jsonify, request

from backend.flask_app import app
from backend.database import db_session
from qaboard.evidence import answers as evidence
from qaboard.point_of_view.facts import facts_of
from qaboard.point_of_view.rules import view_of
from qaboard.key_metrics import with_key_metrics
from ..missed import definitions_of
from ..project_settings import metrics_settings
from ..caller_api import CallerApi, in_thread
from .auth import require_project_access
from .compare import find_batch, find_commit


@app.route("/api/v1/commit/<commit_id>/point-of-view", methods=['GET'])
def get_point_of_view(commit_id):
  project_id = request.args.get('project')
  if not project_id:
    return jsonify({"error": "Missing the ?project= parameter"}), 400
  if refused := require_project_access(None, project_id, 'project.read'):
    return refused
  if not re.fullmatch(r'[0-9a-fA-F]{4,64}', commit_id):
    return jsonify({"error": f"Not a commit sha: {commit_id}"}), 400
  commit = find_commit(project_id, commit_id)
  if commit is None:
    return jsonify({"error": f"No results for commit {commit_id} in project {project_id}"}), 404
  selection = evidence.Selection(project=project_id, commit=commit.hexsha, label=request.args.get('batch') or 'default',
                                 reference=request.args.get('reference') or None, reference_label=request.args.get('reference_batch') or None)
  # the project's key metrics, as these results were sent with them: the batch's metrics file, else the commit's, else the
  # project's; what its owners chose wins
  batch = find_batch(commit, selection.label)
  file = next((data['qatools_metrics'] for data in (batch and batch.data, commit.data, commit.project.data) if isinstance((data or {}).get('qatools_metrics'), dict)), {})
  metrics = with_key_metrics({**file, 'available_metrics': definitions_of(batch, commit)}, metrics_settings(db_session, project_id))
  api = CallerApi()
  # the facts are read by requests of their own: this one holds no connection meanwhile
  db_session.remove()
  try:
    facts = in_thread(lambda: facts_of(api, selection, metrics))
  except evidence.EvidenceError as e:
    return jsonify({"error": str(e), "reason": "no_comparison"}), 404
  view = view_of(facts)
  start = facts.run(view.start) if view.start else None
  return jsonify({
    'status': facts.status, 'tone': view.tone, 'failures': view.failures, 'text': view.text, 'details': view.details,
    'start': {'run_id': start.run_id, 'name': start.name, 'what': start.what} if start else None,
  })
