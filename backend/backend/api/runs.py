"""
A project's runs across commits, by experiment: the Runs page, `qaboard.runs(project=, experiment=)`.
The queries are in backend/runs_list.py; docs/rfcs/python-sdk-runs-follow-ups.md (part A) says why.
"""
import re
import logging
import datetime
import functools
import collections

import ujson
from flask import request, jsonify, make_response, g
from sqlalchemy.orm import selectinload

from qaboard.filters import searched_text_of

from backend import app, db_session
from ..models import CiCommit, Output, Batch
from ..mine import identity_of, parse_origins, BATCH_SCOPES
from ..runs_list import RunsFilter, STATUSES, count_older, experiments, parse_sort, run_ids, experiment_of
from ..run_filters import FilterError, match_query
from ..public_ids import parse_ref, ref_of
from ..run_folders import SharedFolderError, describe
from ..storage import UnsafePathError
from ..storage_usage import refresh_soon
from .auth import is_authorized_user, forbidden_project, login_required, require_project_access
from .outputs import delete_run, delete_empty_batches, run_label

logger = logging.getLogger(__name__)


DEFAULT_DAYS = 30
MAX_DAYS = 3650
# The CI's runs are many more: with them, a shorter window keeps the queries bounded
MAX_DAYS_WITH_CI = 90
# With a text filter, we read runs until a page is full, up to this many: the filter is the web app's, in Python
MAX_SCANNED = 5000
SCAN_CHUNK = 500
MAX_OFFSET = 100000
# A query that takes longer is a bug or a selection too wide: the client hears so, the server goes on
STATEMENT_TIMEOUT_MS = 30000


# Runs asked by their ids, e.g. those of a link
MAX_IDS = 200
# Deleting: what a preview answers, and what one request deletes. Deleting files is slow: clients send several requests
MAX_DELETED = 5000
MAX_DELETED_AT_ONCE = 100


def _int(name, default, low, high, args=None):
  value = (request.args if args is None else args).get(name)
  if value is None or value == '':
    return default
  value = int(value)
  if value < low or value > high:
    raise ValueError(f"{name} must be between {low} and {high}")
  return value


def date_arg(name, args, end=False):
  """
  ?from= or ?to=, as naive UTC like the database's dates: a day (its end for ?to=), or a date and time, in UTC unless it says.
  Browsers send the reader's midnight, with its offset.
  """
  value = (args.get(name) or '').strip()
  if not value:
    return None
  try:
    date = datetime.datetime.fromisoformat(value)
    if date.tzinfo is not None:
      date = date.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return date + datetime.timedelta(days=1) if end and len(value) == len('2026-12-05') else date
  except (ValueError, OverflowError) as e:
    raise ValueError(f"{name}={value!r} isn't a date: use 2026-12-05 or 2026-12-05T10:00:00Z") from e


def runs_filter(args=None):
  """
  The selection from the query string, shared by /runs and /experiments, or from `args`, the same keys in a body.
  Raises ValueError, PermissionError
  """
  args = request.args if args is None else {key: str(value) for key, value in args.items() if value is not None}
  project = args.get('project')
  if not project:
    raise ValueError("Which project? Add ?project=group/repo")
  scope = args.get('scope') or 'all'
  if scope not in BATCH_SCOPES:
    raise ValueError(f"Unknown scope {scope!r}: use {', '.join(BATCH_SCOPES)}")
  identity = None
  if scope != 'all':
    identity = identity_of(g.actor.user)
    if identity is None:
      raise PermissionError("Sign in to see your runs.")
  origins = parse_origins(args.get('origin'))
  with_ci = not origins or 'ci' in origins
  days = _int('since_days', DEFAULT_DAYS, 1, MAX_DAYS, args)
  now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
  start, until = date_arg('from', args), date_arg('to', args, end=True)
  since = start or (until or now) - datetime.timedelta(days=days)
  if until and until <= since:
    raise ValueError("`to` is before `from`")
  # (from the morning of the first day)
  if with_ci and (days > MAX_DAYS_WITH_CI if start is None else now - since > datetime.timedelta(days=MAX_DAYS_WITH_CI + 1)):
    raise ValueError(f"With the CI's runs, ask for at most {MAX_DAYS_WITH_CI} days (since_days, from), or leave them out with origin=webapp,local")
  statuses = [s.strip() for s in (args.get('status') or '').split(',') if s.strip()]
  unknown = [s for s in statuses if s not in STATUSES]
  if unknown:
    raise ValueError(f"Unknown status {', '.join(unknown)}: use {', '.join(STATUSES)}")
  return RunsFilter(
    project=project,
    since=since,
    until=until,
    exact=start is not None or until is not None,
    experiment=(args.get('experiment') or '').strip('/') or None,
    identity=identity,
    scope=scope,
    user=args.get('user') or None,
    origins=origins,
    statuses=statuses,
    from_code=str(args.get('from_code')).lower() in ('1', 'true'),
  )


def _refused(error):
  if isinstance(error, PermissionError):
    return jsonify({"error": f"{error}", "reason": "sign_in_required"}), 401
  return jsonify({"error": f"{error}"}), 400


def _bounded():
  """Queries of this request stop after STATEMENT_TIMEOUT_MS (for the transaction)"""
  from sqlalchemy import text
  db_session.execute(text(f"SET LOCAL statement_timeout = {int(STATEMENT_TIMEOUT_MS)}"))


def _too_long(error):
  """A query stopped by the statement timeout: say what to do. Other errors are raised again."""
  if 'statement timeout' not in str(error) and 'canceling statement' not in str(error):
    raise error
  db_session.rollback()
  return jsonify({"error": "This selection takes too long to list: shorten the time window, open an experiment, or leave out the CI's runs.", "reason": "too_long"}), 503


def _json(payload, has_more=None, **headers):
  """`headers`: X_Scanned=5000 is X-Scanned. None: not said"""
  response = make_response(ujson.dumps(payload))
  response.headers['Content-Type'] = 'application/json'
  said = {**({'X-Has-More': 'true' if has_more else 'false'} if has_more is not None else {}),
          **{name.replace('_', '-'): str(value) for name, value in headers.items() if value is not None}}
  for name, value in said.items():
    response.headers[name] = value
  if said:
    response.headers['Access-Control-Expose-Headers'] = ', '.join(said)
  return response


@app.route("/api/v1/experiments")
@app.route("/api/v1/experiments/")
def get_experiments():
  """
  A project's experiments: its batches' labels without the "@user| " prefix of runs made outside the CI, with
  how many runs each has, how many run or failed, and when it last got a run. The web app folds them by their slashes.
  ?project= (required), ?since_days= (default 30) or ?from= and ?to=, ?scope=mine|others|all, ?origin=webapp,local,ci, ?user=, ?status=,
  ?from_code=1 (only runs started with qaboard.start_run()). X-Has-More: more experiments than we list.
  """
  try:
    selection = runs_filter()
  except (ValueError, PermissionError) as e:
    return _refused(e)
  if not is_authorized_user(None, selection.project):
    return forbidden_project(selection.project)
  try:
    _bounded()
    rows, has_more = experiments(db_session, selection)
  except Exception as e:
    return _too_long(e)
  return _json(rows, has_more)


def serialize_run(output):
  batch = output.batch
  commit = batch.ci_commit
  return {
    **output.to_dict(),
    'batch': {
      'id': batch.id,
      # api.hide_integer_ids puts it in `id` (backend/integer_ids.py)
      'public_id': batch.public_id,
      'label': batch.label,
      'experiment': experiment_of(batch.label),
      'origin': batch.origin,
      'user_name': batch.user_name,
    },
    'commit': {
      'id': commit.hexsha,
      'branch': re.sub('^origin/', '', commit.branch) if commit.branch else '',
      'message': commit.message,
      'committer_name': commit.committer_name,
      'authored_datetime': commit.authored_datetime.isoformat() if commit.authored_datetime else None,
    },
  }


def _loaded(ids):
  """(id, run) of runs by id, in the order of the ids, with their batch and commit"""
  if not ids:
    return []
  outputs = (db_session.query(Output)
             .filter(Output.id.in_(ids))
             .options(selectinload(Output.batch).selectinload(Batch.ci_commit))
             .all())
  by_id = {o.id: o for o in outputs}
  return [(i, serialize_run(by_id[i])) for i in ids if i in by_id]


def _load(ids):
  return [run for _, run in _loaded(ids)]


def searched_text(run):
  """The web app's filter text of a run, with its experiment, who ran it and its commit: "bob" or "user:bob" """
  batch, commit = run['batch'], run['commit']
  return f"{searched_text_of(run)} experiment:{batch['experiment']} user:{batch['user_name'] or ''} commit:{commit['id']} branch:{commit['branch']}"


@app.route("/api/v1/runs")
@app.route("/api/v1/runs/")
def get_runs():
  """
  A project's runs across its commits, the running first, then the latest: with their batch (and experiment) and commit.
  Same selection as /api/v1/experiments, and:
  - ?experiment=a/b: the runs of the experiment "a/b" and of those under it ("a/b/c")
  - ?status=running,pending,failed,finished,missed (finished, and it misses its targets)
  - ?q=: the web app's filter (qaboard/filters.py), also matching the experiment, who ran it and the commit
    (experiment:, user:, commit:, branch:).
  - ?sort=metrics.val/loss, started or duration, with a - before for the largest first: over all the runs of the
    selection. Runs without the metric, or whose last value was NaN, are last.
  - Pages: ?limit= (default 100, at most 500) &offset= (at most 100000). X-Has-More says if there are more.
  - ?ids=a,b: those runs of the project, whatever the rest of the selection says (at most 200).
  - ?from=2026-12-01&to=2026-12-05, instead of ?since_days=: the runs that started then, the last day included.
  With the CI's runs (no ?origin=, or with ci), only the last 90 days. With ?since_days=, runs that run now are listed whenever they started.
  X-Older, on the first page: how many runs of the selection (but ?q=) are older than ?since_days= or ?from=. 1001: more than 1000.
  """
  try:
    selection = runs_filter()
    refs = [ref for ref in (request.args.get('ids') or '').split(',') if ref.strip()]
    if len(refs) > MAX_IDS:
      raise ValueError(f"Ask for at most {MAX_IDS} ids at once")
    sort = parse_sort(request.args.get('sort'))
    limit = _int('limit', 100, 1, 500)
    offset = _int('offset', 0, 0, MAX_OFFSET)
  except (ValueError, PermissionError) as e:
    return _refused(e)
  if not is_authorized_user(None, selection.project):
    return forbidden_project(selection.project)
  try:
    if refs:
      _bounded()
      return _json(_load(ids_of(selection.project, refs)), False)
    return _runs_page(selection, limit, offset, sort)
  except Exception as e:
    return _too_long(e)


def ids_of(project, refs):
  """The integer ids of the project's runs named by their public or integer ids, in their order. Others are left out."""
  parsed = [p for p in (parse_ref(ref) for ref in refs) if p is not None]
  found = {}
  for kind, column in (('public_id', Output.public_id), ('id', Output.id)):
    values = [value for k, value in parsed if k == kind]
    if values:
      rows = (db_session.query(column, Output.id).select_from(Output).join(Output.batch).join(Batch.ci_commit)
              .filter(column.in_(values), CiCommit.project_id == project))
      found.update({(kind, value): id for value, id in rows})
  return list(dict.fromkeys(found[p] for p in parsed if p in found))


def _older(selection, offset):
  """With the CI's runs, everything is older: not said"""
  if offset > 0 or not selection.origins or 'ci' in selection.origins:
    return None
  return count_older(db_session, selection)


def _runs_page(selection, limit, offset, sort=None):
  _bounded()
  q = (request.args.get('q') or '').strip()
  older = _older(selection, offset)
  if not q:
    ids = run_ids(db_session, selection, limit + 1, offset, sort)
    return _json(_load(ids[:limit]), len(ids) > limit, X_Older=older)

  # The filter is matched in Python, on the MAX_SCANNED first runs of the selection (one query), read in chunks until
  # we have the page. offset counts matching runs. X-Scanned says when the filter didn't see every run.
  matches = match_query(q)
  candidates = run_ids(db_session, selection, MAX_SCANNED + 1, 0, sort)
  truncated = len(candidates) > MAX_SCANNED
  candidates = candidates[:MAX_SCANNED]
  found, read = [], 0
  while len(found) < offset + limit + 1 and read < len(candidates):
    chunk = candidates[read:read + SCAN_CHUNK]
    read += len(chunk)
    found.extend(run for run in _load(chunk) if matches(searched_text(run)))
  page = found[offset:offset + limit]
  return _json(page, len(found) > offset + limit, X_Scanned=MAX_SCANNED if truncated else None, X_Older=older)


def _is_mine(user_id, user_name):
  """Like ?scope=mine: whoever signed in to send the runs, else who `qa` said ran them"""
  if user_id is not None:
    return user_id == g.user.get('user_id')
  return bool(user_name) and user_name == g.user.get('user_name')


def deletion_preview(ids, soft):
  """
  What deleting these runs would do: {total, ids (those that would be deleted), others: {count, users: {name: count}}, ci,
  running, milestones: {count, names}, bytes, oldest, newest}. Runs that didn't end, and those of milestones, are kept.
  """
  from sqlalchemy.orm import defer
  from .batch import milestone_names
  columns = (Output.id, Output.public_id, Output.batch_id, Output.is_pending, Output.is_failed, Output.deleted, Output.started_at,
             Output.queued_at, Output.created_date, Output.data['storage'].label('storage'))
  by_id = {row.id: row for start in range(0, len(ids), SCAN_CHUNK)
           for row in db_session.query(*columns).filter(Output.id.in_(ids[start:start + SCAN_CHUNK]))}
  rows = [by_id[id] for id in ids if id in by_id]
  batches = {b.id: b for b in (db_session.query(Batch).filter(Batch.id.in_({row.batch_id for row in rows}))
                               .options(selectinload(Batch.ci_commit), defer(Batch.data)))} if rows else {}
  names_of = functools.cache(lambda batch_id: milestone_names(batches[batch_id], g.user.get('user_id')))
  deleted, kept_for, running, in_milestones, already = [], {}, 0, 0, 0
  for row in rows:
    if row.is_pending:
      running += 1
    elif soft and row.deleted:
      already += 1
    elif not soft and not row.is_failed and names_of(row.batch_id):
      in_milestones += 1
      kept_for.update(dict.fromkeys(names_of(row.batch_id)))
    else:
      deleted.append(row)
  others = collections.Counter(batches[row.batch_id].user_name or 'unknown' for row in deleted
                               if batches[row.batch_id].origin != 'ci' and not _is_mine(batches[row.batch_id].user_id, batches[row.batch_id].user_name))
  dates = [date for row in deleted if (date := row.started_at or row.queued_at or row.created_date)]
  return {
    'total': len(rows),
    'ids': [ref_of(row) for row in deleted],
    'others': {'count': sum(others.values()), 'users': dict(others.most_common(10))},
    'ci': sum(batches[row.batch_id].origin == 'ci' for row in deleted),
    'running': running,
    'milestones': {'count': in_milestones, 'names': list(kept_for)[:10]},
    'files_already_deleted': already,
    'bytes': sum(row.storage for row in deleted if isinstance(row.storage, (int, float)) and not row.deleted),
    'oldest': f"{min(dates).isoformat()}Z" if dates else None,
    'newest': f"{max(dates).isoformat()}Z" if dates else None,
  }


def _selected_ids(body):
  """(the ids the body names, or that its selection matches, whether there were more than MAX_DELETED)"""
  if 'ids' in body:
    refs = body['ids']
    if not isinstance(refs, list) or len(refs) > MAX_DELETED:
      raise ValueError(f"`ids` is a list of at most {MAX_DELETED} runs")
    return ids_of(body['project'], refs), False
  selection = runs_filter(body)
  matches = match_query(q) if (q := str(body.get('q') or '').strip()) else None
  ids = run_ids(db_session, selection, MAX_DELETED + 1, 0)
  more, ids = len(ids) > MAX_DELETED, ids[:MAX_DELETED]
  if matches is not None:
    ids = [id for start in range(0, len(ids), SCAN_CHUNK) for id, run in _loaded(ids[start:start + SCAN_CHUNK]) if matches(searched_text(run))]
  return ids, more


@app.route("/api/v1/runs/delete", methods=['POST'])
@app.route("/api/v1/runs/delete/", methods=['POST'])
@login_required
def delete_runs():
  """
  Deletes several runs of a project, whoever ran them, and their files: {project, ids: [...]}, at most 100 per request.
  "soft": true deletes only their files. Runs that didn't end are kept, and those of milestones (but failed ones).
  Answers {deleted: [ids], kept: [{id, label, error}], files_kept: how many runs' files were kept: others' are in their folder}.

  With "dry_run": true, deletes nothing and says what would go (`deletion_preview`), for `ids` (at most 5000) or for a
  selection: the keys of GET /api/v1/runs, e.g. {project, experiment, since_days, origin, q, status}. People confirm
  what they read, so the deletion itself only takes the `ids` a dry run answered: not a run that started since.
  """
  body = request.get_json(silent=True)
  if not isinstance(body, dict) or not isinstance(body.get('project'), str) or not body['project']:
    return jsonify({"error": "Which project? Send {\"project\": \"group/repo\", \"ids\": [...]}"}), 400
  project = body['project']
  if forbidden := require_project_access(g.user, project):
    return forbidden
  soft = body.get('soft') is True
  if body.get('dry_run') is True:
    try:
      _bounded()
      ids, more = _selected_ids(body)
      return jsonify({**deletion_preview(ids, soft), 'more': more})
    except FilterError:
      raise
    except (ValueError, PermissionError) as e:
      return _refused(e)
    except Exception as e:
      return _too_long(e)

  refs = body.get('ids')
  if not isinstance(refs, list) or not refs or len(refs) > MAX_DELETED_AT_ONCE:
    return jsonify({"error": f"Say which runs: `ids`, a list of 1 to {MAX_DELETED_AT_ONCE} (a \"dry_run\" lists those of a selection)"}), 400
  ids = ids_of(project, refs)
  deleted, kept, files_kept, batch_ids = [], [], 0, set()
  for id in ids:
    output = db_session.get(Output, id)
    if output is None:
      # deleted meanwhile
      continue
    ref, label, batch_id = ref_of(output), run_label(output), output.batch_id
    try:
      if output.is_pending:
        raise KeptError("It didn't end: wait for it, or mark it as failed first")
      if not soft and not output.is_failed and (names := milestone_names_of(output)):
        raise KeptError(f"It is in a milestone ({', '.join(names)})")
      # one transaction per run: what was deleted stays so if the next one fails
      if delete_run(output, soft=soft, also=ids, together=len(ids)):
        files_kept += 1
      deleted.append(ref)
      batch_ids.add(batch_id)
    except SharedFolderError as e:
      db_session.rollback()
      kept.append({'id': ref, 'label': label, 'error': f"{describe(e.others)} saved their files in the same folder"})
    except (KeptError, UnsafePathError) as e:
      db_session.rollback()
      kept.append({'id': ref, 'label': label, 'error': f"{e}"})
    except OSError as e:
      db_session.rollback()
      logger.exception("Could not delete run %s", id)
      kept.append({'id': ref, 'label': label, 'error': f"Its files could not be deleted: {e.strerror or type(e).__name__}"})
  if not soft:
    delete_empty_batches(batch_ids)
  refresh_soon(sorted(batch_ids))
  return jsonify({'deleted': deleted, 'kept': kept, 'files_kept': files_kept})


class KeptError(Exception):
  """Why a run isn't deleted"""


def milestone_names_of(output):
  from .batch import milestone_names
  return milestone_names(output.batch, g.user.get('user_id'))
