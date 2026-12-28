"""
Gives a public id (backend/public_ids.py) to the rows created before their table had one: runs, batches, users...
(`public_ids.TABLES`), a page at a time, each page in its own short transaction: the tables stay writable, and a
stopped job continues where it was. Until then those rows keep using their integer id in URLs and answers. Optional,
started by admins: `qaboard-admin jobs start public_ids` (`tables` to do only some).
"""
from sqlalchemy import text, bindparam, BigInteger, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError

from ..database import db_session, rows_changed
from ..public_ids import new_public_id, TABLES
from . import params as p
from .report import Reporter


PARAMS = ('page', 'tables')
PAGE = 5000


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  page = params.get('page', PAGE)
  if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= 50_000:
    raise p.ParamsError("page is how many rows to update per transaction, from 1 to 50000")
  tables = params.get('tables', list(TABLES))
  if not isinstance(tables, list) or not tables or any(t not in TABLES for t in tables):
    raise p.ParamsError(f"tables is a list of: {', '.join(TABLES)}")
  return {"page": page, "tables": [t for t in TABLES if t in tables]}


def describe(params: dict) -> str:
  tables = list(params.get('tables') or TABLES)
  if tables == ['outputs']:
    which = "runs"
  elif len(tables) == len(TABLES):
    which = "runs, batches, users..."
  else:
    which = ", ".join(t.replace('_', ' ') for t in tables)
  return f"Give public ids to the {which} created before they had one"


def update(table: str):
  # `table` is one of TABLES, never the caller's text
  assert table in TABLES
  return text(f"""
    UPDATE {table} t SET public_id = v.public_id
    FROM unnest(:ids, :public_ids) AS v(id, public_id)
    WHERE t.id = v.id AND t.public_id IS NULL
  """).bindparams(bindparam('ids', type_=ARRAY(BigInteger)), bindparam('public_ids', type_=ARRAY(String)))


def give_ids(table: str, last_id: int, page: int, report: Reporter):
  """Public ids to a page of `table`'s rows after `last_id`: the page's last id, None when none is left"""
  assert table in TABLES
  ids = [i for (i,) in db_session.execute(
    text(f"SELECT id FROM {table} WHERE public_id IS NULL AND id > :last ORDER BY id LIMIT :page"),
    {"last": last_id, "page": page})]
  if not ids:
    return None
  for attempt in range(3):
    try:
      updated = rows_changed(db_session.execute(update(table), {"ids": ids, "public_ids": [new_public_id() for _ in ids]}))
      db_session.commit()
      break
    except IntegrityError:
      # two random ids met (2^-80 a pair): new ones
      db_session.rollback()
  else:
    raise RuntimeError(f"Could not give public ids to the rows of {table} after {last_id}")
  report.add(rows_updated=updated, **({"runs_updated": updated} if table == 'outputs' else {}))
  report.set(resume={"table": table, "id": ids[-1]})
  return ids[-1]


def run(params: dict, report: Reporter):
  tables = list(params.get('tables') or TABLES)
  resume: dict = report.progress.get('resume') or {}
  if 'output_id' in resume:
    # a job started by a server that gave public ids to runs only
    resume = {"table": 'outputs', "id": resume['output_id']}
  start = tables.index(resume['table']) if resume.get('table') in tables else 0
  for table in tables[start:]:
    last_id = resume.get('id', 0) if table == resume.get('table') else 0
    while last_id is not None and not report.should_stop():
      last_id = give_ids(table, last_id, params['page'], report)
    if report.should_stop():
      return
  left = {table: db_session.execute(text(f"SELECT count(*) FROM {table} WHERE public_id IS NULL")).scalar_one() for table in tables}
  report.set(left={table: n for table, n in left.items() if n})
  if 'outputs' in tables:
    report.set(runs_left=left['outputs'])
  db_session.commit()
  if any(left.values()):
    report.log(f"{sum(left.values())} rows still without a public id: older servers created them meanwhile, start the job again.")
