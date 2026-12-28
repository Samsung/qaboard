"""
GET /api/v1/commit/<sha>/compare?project=&reference=&batch=

A commit's runs against a reference, with the numbers of the commit page's Summary and Metrics diff views:
the average of each metric (or its `aggregation`) and its change, each run next to its reference run, and how many runs failed.
What the numbers can't say is there too: the reference's tests that didn't run (`reference_only`), and the values its runs have
and the commit's don't (`tests[].lost_metrics`), or that ended NaN (`tests[].not_finite`).
`qa gate` uses it, and so can scripts and agents. See backend/backend/compare.py for the numbers.

Query parameters:
- `project` (required)
- `batch`: the batch label, default `default` (the CI batch, shown as "CI": `ci` also names it)
- `reference`: a shared milestone (its label, or `#<number>` for any milestone of the project, from its link; its public id too), a commit sha or a branch (its latest commit with runs in the batch).
   Default: the commit's `gate.reference` in qaboard.yaml, else `project.reference_branch`.
- `reference_batch`: the reference's batch label, default `batch` (for a milestone: its batch)
- `metrics`: a comma-separated list of metrics, default all those with numbers in the commit's runs (in the reference's runs, for
   `reference_only` and `lost_metrics`). Names only: `commit.metrics` and `reference.metrics` list the names there are,
   whatever is asked, for `qa gate`'s rules on patterns.
- `bit_accuracy`: `true` to compare the runs' output files, like `qa check-bit-accuracy`
"""
import re
import json
from typing import Optional

from flask import request, jsonify
from qaboard.targets import missed_targets

from backend.flask_app import app
from backend.database import db_session
from .auth import is_authorized_user, forbidden_project
from ..commit_ids import id_filter
from ..git_refs import on_branch, is_on_branch
from ..models import CiCommit, Batch, Milestone, Output, outputs_of_batches
from ..reference_branch import reference_branch_of
from ..compare import compare_outputs, metrics_info, run_counts, compare_manifests, is_number, one_sided_files, pass_fail_target, target_changes
from ..missed import definitions_of
from ..storage import is_storage_path
from ..milestone_numbers import find as find_by_ref
from ..attempts import reruns_of, rerun_counts
from ..project_settings import gate_settings, metrics_settings


def is_ci_alias(label: str) -> bool:
  """The CI batch's label is `default`, and the web app shows it as "CI" """
  return label.lower() == 'ci'


def find_batch(commit, label: str):
  """The commit's batch with this label. `ci` names the CI batch, unless a batch is labelled `ci`."""
  batches = {b.label: b for b in commit.batches}
  if label in batches:
    return batches[label]
  if is_ci_alias(label):
    return batches.get('default')
  return None


def find_commit(project_id: str, hexsha: str):
  """The commit with this sha (or the start of its sha) in the project, or None"""
  return (db_session
          .query(CiCommit)
          .filter(CiCommit.project_id == project_id, id_filter(CiCommit.hexsha, hexsha))
          .order_by(CiCommit.authored_datetime.desc())
          .first())


def has_results(batch) -> bool:
  """Runs that finished without failing, or still running"""
  from sqlalchemy import or_
  return db_session.query(
    db_session.query(Output.id)
    .filter(Output.batch_id == batch.id, or_(Output.is_pending.is_(True), Output.is_failed.isnot(True)))
    .exists()
  ).scalar()


def runs_of(batches) -> dict:
  """{batch.id: its runs, as the API sends them}, read together"""
  return {batch_id: list(outputs.values()) for batch_id, outputs in outputs_of_batches(db_session, batches).items()}


def find_branch_commit(project_id: str, branch: str, label: str, commit):
  """
  The latest commit on the branch with runs in the batch, other than `commit`.
  When `commit` is itself on that branch, the latest one before it.
  """
  labels = [label, 'default'] if is_ci_alias(label) else [label]
  query = (db_session
           .query(CiCommit)
           .join(Batch, Batch.ci_commit_id == CiCommit.id)
           .filter(
             CiCommit.project_id == project_id,
             on_branch(db_session, branch, project_id),
             Batch.label.in_(labels),
             CiCommit.id != commit.id,
           ))
  if commit.authored_datetime and is_on_branch(db_session, commit, branch):
    query = query.filter(CiCommit.authored_datetime <= commit.authored_datetime)
  for candidate in query.order_by(CiCommit.authored_datetime.desc()).limit(50):
    batch = find_batch(candidate, label)
    if batch and has_results(batch):
      return candidate
  return None


def milestones_of(project_id: str):
  """The project's shared milestones, the most recently saved first"""
  # not updated_at: editing an older milestone's notes must not change which one a label means
  return Milestone.query.filter(Milestone.project_id == project_id, Milestone.shared == True).order_by(Milestone.created_at.desc()).all()


def find_milestone(project_id: str, reference: str):
  """
  The shared milestone with this label (the latest if there are several), or the milestone `#12` (its number in the
  project, from its link), `#<public id>`, or `#<integer id>` of a milestone of the project.
  Keys of milestones from before October 2026 ("project/commit/batch") still work.
  """
  by_id = re.fullmatch(r'#([0-9]{1,18}|[a-z2-7]{16})', reference)
  if by_id:
    return find_by_ref(by_id.group(1), project_id, query=Milestone.query.filter(Milestone.project_id == project_id))
  milestones = milestones_of(project_id)
  return (next((m for m in milestones if m.label == reference), None)
          or next((m for m in milestones if (m.data or {}).get('legacy_key') == reference), None))


def commit_config(commit) -> dict:
  return (commit.data or {}).get('qatools_config') or (commit.project.data or {}).get('qatools_config') or {}


def own_gate_config(commit) -> Optional[dict]:
  """The `gate:` section of the qaboard.yaml the commit's results were sent with, None if we don't have it."""
  config = (commit.data or {}).get('qatools_config') if commit is not None else None
  if not isinstance(config, dict):
    return None
  gate = config.get('gate')
  return gate if isinstance(gate, dict) else {}


def reference_branches(commit, ref_commit) -> dict:
  """
  What tells `qa gate` that the commit changes `project.reference_branch`: a commit chooses what it's compared with.
  - `reference_branch`: the one in the qaboard.yaml of the reference's results. None if it sets none, if we don't have its
    configuration (`gate` is then None too), or if the reference is another project's commit.
  - `default_branch`: the repository's, None if we don't know it. It's what applies without `reference_branch`.
  - `project_reference_branch`: the one the server uses for the project, whatever the reference is: when the commit is compared
    with a branch of its own, that branch's qaboard.yaml says the same as the commit's. None if nobody told the server.
  """
  def configured(config) -> Optional[str]:
    project = config.get('project') if isinstance(config, dict) else None
    branch = project.get('reference_branch') if isinstance(project, dict) else None
    return str(branch) if branch else None
  same_project = ref_commit is not None and ref_commit.project_id == commit.project_id
  project_data = commit.project.data or {}
  git = project_data.get('git')
  default_branch = git.get('default_branch') if isinstance(git, dict) else None
  default_branch = default_branch if isinstance(default_branch, str) and default_branch else None
  return {
    'reference_branch': configured((ref_commit.data or {}).get('qatools_config')) if same_project else None,
    'default_branch': default_branch,
    'project_reference_branch': configured(project_data.get('qatools_config')) or default_branch,
  }


def default_reference(commit) -> str:
  config = commit_config(commit)
  reference = (config.get('gate') or {}).get('reference') or (config.get('project') or {}).get('reference_branch')
  return str(reference) if reference else reference_branch_of(commit.project.data)


def resolve_reference(commit, reference: str, label: str):
  """The reference commit (or None), and how we found it"""
  info = {'requested': reference, 'type': 'branch', 'milestone': None}
  milestone = find_milestone(commit.project_id, reference)
  if milestone:
    info.update(type='milestone', milestone=milestone.label or reference, milestone_batch=milestone.batch or 'default', milestone_filter=milestone.filter or '')
    sha = str(milestone.commit_hexsha or '')
    milestone_project = milestone.commit_project_id or commit.project_id
    # a milestone can point to another project's commit: only if we can see it
    if milestone_project != commit.project_id and not is_authorized_user(None, milestone_project):
      info['forbidden'] = milestone_project
      return None, info
    found = find_commit(milestone_project, sha) if re.fullmatch(r'[0-9a-fA-F]{4,64}', sha) else None
    return found, info
  if re.fullmatch(r'[0-9a-fA-F]{7,64}', reference):
    found = find_commit(commit.project_id, reference)
    if found:
      info['type'] = 'commit'
      return found, info
  return find_branch_commit(commit.project_id, reference, label, commit), info


def describe_commit(commit) -> dict:
  return {
    'id': commit.hexsha,
    'branch': re.sub('^origin/', '', commit.branch) if commit.branch else '',
    'message': commit.message,
    'committer_name': commit.committer_name,
    'authored_datetime': commit.authored_datetime.isoformat() if commit.authored_datetime else None,
  }


def read_manifest(output):
  """The output's manifest.outputs.json, None if it is missing or outside the storage"""
  try:
    output_dir = output.output_dir
    if not is_storage_path(output_dir):
      return None
    with (output_dir / 'manifest.outputs.json').open() as f:
      manifest = json.load(f)
    return manifest if isinstance(manifest, dict) else None
  except Exception:
    return None


def compare_bit_accuracy(tests, new_outputs, ref_outputs, config) -> dict:
  """
  Fills each test's bit_accurate: whether its output files are the same as its reference run's, None if we can't tell
  (no manifest, or files without a hash).
  Files that only one of them has are listed, `bit_accuracy_missing` (the reference's) and `bit_accuracy_added`, and don't count,
  like for `qa check-bit-accuracy` without --strict. But when no checked file of the reference is left, it isn't the same.
  """
  by_id = {o.id: o for o in [*new_outputs, *ref_outputs]}
  counts = {'checked': 0, 'mismatched': 0, 'unavailable': 0, 'missing_files': 0, 'added_files': 0}
  for test in tests:
    if test['reference_id'] is None:
      continue
    # (.get: a run can be deleted while we compare)
    manifest_new = read_manifest(by_id.get(test['id']))
    manifest_ref = read_manifest(by_id.get(test['reference_id']))
    if manifest_new is None or manifest_ref is None:
      counts['unavailable'] += 1
      continue
    mismatch, unknown = compare_manifests(manifest_new, manifest_ref, config.get('bit_accuracy'))
    missing, added, nothing_left = one_sided_files(manifest_new, manifest_ref, config.get('bit_accuracy'))
    if missing:
      test['bit_accuracy_missing'] = missing[:20]
      counts['missing_files'] += 1
    if added:
      test['bit_accuracy_added'] = added[:20]
      counts['added_files'] += 1
    if unknown:
      test['bit_accuracy_unknown'] = unknown[:20]
    if unknown and not mismatch:
      counts['unavailable'] += 1
      continue
    differs = bool(mismatch) or nothing_left
    test['bit_accurate'] = not differs
    test['bit_accuracy_mismatch'] = mismatch[:20]
    counts['checked'] += 1
    counts['mismatched'] += differs
  return counts


@app.route("/api/v1/commit/<commit_id>/compare", methods=['GET'])
@app.route("/api/v1/commit/<commit_id>/compare/", methods=['GET'])
def compare_commit(commit_id):
  project_id = request.args.get('project')
  if not project_id:
    return jsonify({'error': 'Missing the ?project= parameter'}), 400
  if not is_authorized_user(None, project_id):
    return forbidden_project(project_id)
  if not re.fullmatch(r'[0-9a-fA-F]{4,64}', commit_id):
    return jsonify({'error': f'Not a commit sha: {commit_id}'}), 400
  commit = find_commit(project_id, commit_id)
  if not commit:
    return jsonify({'error': f'No results for commit {commit_id} in project {project_id}'}), 404

  label = request.args.get('batch') or 'default'
  explicit_ref_label = request.args.get('reference_batch')
  ref_label = explicit_ref_label or label
  reference = request.args.get('reference') or default_reference(commit)
  metrics = [m.strip() for m in request.args['metrics'].split(',') if m.strip()] if request.args.get('metrics') else None

  messages = []
  batch = find_batch(commit, label)
  ref_commit, ref_info = resolve_reference(commit, reference, ref_label)
  # warnings that don't make the comparison incomplete
  notes = []
  if ref_info['type'] == 'milestone':
    # a milestone is a batch: unless asked otherwise, we compare with it
    ref_label = explicit_ref_label or ref_info['milestone_batch']
    if ref_info['milestone_filter']:
      notes.append(f'The filter of the milestone "{reference}" ({ref_info["milestone_filter"]}) is not applied: all the runs of its batch are compared.')
  ref_batch = find_batch(ref_commit, ref_label) if ref_commit else None
  runs = runs_of([b for b in (batch, ref_batch) if b])
  new_dicts = runs[batch.id] if batch else []
  ref_dicts = runs[ref_batch.id] if ref_batch else []
  if not new_dicts:
    messages.append(f'No runs in the batch "{label}" of this commit.')
  if not ref_commit:
    if ref_info['type'] == 'milestone':
      messages.append(f'The commit of the milestone "{reference}" has no results.')
    else:
      messages.append(f'No reference: "{reference}" is no milestone or commit, and no commit on the branch "{reference}" has runs in the batch "{ref_label}".')
  elif not ref_dicts:
    messages.append(f'No runs in the batch "{ref_label}" of the reference.')
  elif not any(o['is_pending'] or not o['is_failed'] for o in ref_dicts):
    messages.append(f'All the runs failed in the batch "{ref_label}" of the reference.')

  # Tuning iterations aren't runs of the batch, in the reference neither: one still running made the comparison,
  # and `qa gate`, wait for it
  new_counts = run_counts([o for o in new_dicts if o.get('output_type') != 'optim_iteration'])
  ref_counts = run_counts([o for o in ref_dicts if o.get('output_type') != 'optim_iteration'])
  if messages:
    status = 'missing'
  elif new_counts['pending'] or ref_counts['pending']:
    status = 'running'
    messages.append('Some runs are still running: the numbers may change.')
  else:
    status = 'complete'
  messages += notes

  definitions = definitions_of(batch, commit)
  ref_definitions = definitions_of(ref_batch, ref_commit) if ref_commit else {}
  # Failed runs are left out of the numbers, unless the project's owners count them, or the request says
  asked = request.args.get('count_failed_runs', '').lower()
  count_failed_runs = asked in ('1', 'true', 'yes') if asked else (metrics_settings(db_session, project_id) or {}).get('count_failed_runs') is True
  comparison = compare_outputs(new_dicts, ref_dicts, definitions, metrics, count_failed_runs)
  # Which way was better at the reference: a commit that says otherwise doesn't change how `qa gate` checks the
  # project's rules. null when the reference doesn't declare the metric: a guess wouldn't win over what the commit declares.
  ref_info_of = metrics_info(ref_definitions, comparison['metrics'])
  for key, metric in comparison['metrics'].items():
    metric['reference_smaller_is_better'] = None if ref_info_of[key]['direction_guessed'] else ref_info_of[key]['smaller_is_better']
    # ...and its unit: with a `scale` 1000 times smaller, a limit of `1 dB` is 1000 times higher
    metric['reference_unit'] = {field: ref_info_of[key][field] for field in ('suffix', 'scale')} if ref_info_of[key]['declared'] else None
  # ...and which of its targets the runs miss: `missed` was saved with the commit's own, which it can lower
  # A run that doesn't return a metric can't miss its target: those that its reference run returns (`targets_not_returned`)
  metrics_by_id, ref_metrics_by_id = [{o['id']: o.get('metrics') or {} for o in dicts} for dicts in (new_dicts, ref_dicts)]
  targets = [key for key, definition in ref_definitions.items() if pass_fail_target(definition)]
  for test in comparison['tests']:
    values, ref_values = metrics_by_id[test['id']], ref_metrics_by_id.get(test['reference_id'], {})
    test['missed_by_reference'] = missed_targets(values, ref_definitions) or None
    if gone := [key for key in targets if not test['is_failed'] and is_number(ref_values.get(key)) and not is_number(values.get(key))]:
      test['targets_not_returned'] = gone

  bit_accuracy = None
  if request.args.get('bit_accuracy', '').lower() in ('1', 'true', 'yes'):
    bit_accuracy = compare_bit_accuracy(comparison['tests'], batch.outputs if batch else [], ref_batch.outputs if ref_batch else [], commit_config(commit))
    # Which files count is in the commit's qaboard.yaml: `qa gate` says when it's not what the reference's says
    ref_config = (ref_commit.data or {}).get('qatools_config') if ref_commit else None
    if isinstance(ref_config, dict):
      bit_accuracy['checked_files'] = {'commit': commit_config(commit).get('bit_accuracy') or {}, 'reference': ref_config.get('bit_accuracy') or {}}

  # Runs that were done again: reviewers want to know when a result took several attempts (backend/attempts.py)
  compared_dicts = [o for o in new_dicts if o.get('output_type') != 'optim_iteration']
  reruns_by_id = {o['id']: reruns_of(o) for o in compared_dicts}
  for test in comparison['tests']:
    if reruns_by_id.get(test['id']):
      test['attempts'] = reruns_by_id[test['id']]

  return jsonify({
    'project': project_id,
    'status': status,
    'messages': messages,
    'commit': {**describe_commit(commit), 'batch': batch.label if batch else label, 'runs': new_counts, 'reruns': rerun_counts(compared_dicts),
               'metrics': comparison['new_metrics']},
    'reference': {
      **ref_info,
      **(describe_commit(ref_commit) if ref_commit else {'id': None}),
      'batch': ref_batch.label if ref_batch else ref_label,
      'runs': ref_counts,
      # `metrics` below may only have the commit's, or those asked: `qa gate` must know what the reference has and it doesn't
      'metrics': comparison['ref_metrics'],
      # The gate's rules at the reference, as its qaboard.yaml had them: `qa gate` says when a change loosens them.
      # Only the commit's own configuration: the project's latest would be someone else's rules.
      'gate': own_gate_config(ref_commit),
      **reference_branches(commit, ref_commit),
    },
    'metrics': comparison['metrics'],
    # `qa gate` and `qa mcp` compute other numbers from `tests`: they count the same runs
    'count_failed_runs': count_failed_runs,
    'target_changes': target_changes([o for o in new_dicts if o.get('output_type') != 'optim_iteration'], definitions, ref_definitions),
    'tests': comparison['tests'],
    # The tests of the reference that didn't run. Servers from before it leave it out: `qa gate` can't check a limit on them
    'reference_only': comparison['reference_only'],
    'bit_accuracy': bit_accuracy,
    # The rules the project's owners set in the web app (docs/rfcs/project-admin.md): `qa gate` checks them on top of
    # the commit's own, and no commit can change them. None if they set none.
    'project_gate': gate_settings(db_session, project_id),
  })
