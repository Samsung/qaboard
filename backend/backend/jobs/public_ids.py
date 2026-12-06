"""
Gives a public id (backend/public_ids.py) to the runs created before runs had one, a page at a time, each page in
its own short transaction: the table stays writable, and a stopped job continues where it was. Until then those runs
keep using their integer id in URLs and answers. Started by admins: `qaboard-admin jobs start public_ids`.
"""
from sqlalchemy import text, bindparam, Integer, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import IntegrityError

from ..database import db_session
from ..public_ids import new_public_id
from . import params as p
from .report import Reporter


PARAMS = ('page',)
PAGE = 5000


def validate(params: dict) -> dict:
  p.known_keys(params, PARAMS)
  page = params.get('page', PAGE)
  if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= 50_000:
    raise p.ParamsError("page is how many runs to update per transaction, from 1 to 50000")
  return {"page": page}


def describe(params: dict) -> str:
  return "Give public ids to the runs created before runs had one"


UPDATE = text("""
  UPDATE outputs o SET public_id = v.public_id
  FROM unnest(:ids, :public_ids) AS v(id, public_id)
  WHERE o.id = v.id AND o.public_id IS NULL
""").bindparams(bindparam('ids', type_=ARRAY(Integer)), bindparam('public_ids', type_=ARRAY(String)))


def run(params: dict, report: Reporter):
  last_id = (report.progress.get('resume') or {}).get('output_id', 0)
  while not report.should_stop():
    ids = [i for (i,) in db_session.execute(
      text("SELECT id FROM outputs WHERE public_id IS NULL AND id > :last ORDER BY id LIMIT :page"),
      {"last": last_id, "page": params['page']})]
    if not ids:
      break
    for attempt in range(3):
      try:
        updated = db_session.execute(UPDATE, {"ids": ids, "public_ids": [new_public_id() for _ in ids]}).rowcount
        db_session.commit()
        break
      except IntegrityError:
        # two random ids met (2^-80 a pair): new ones
        db_session.rollback()
    else:
      raise RuntimeError(f"Could not give public ids to the runs after {last_id}")
    last_id = ids[-1]
    report.add(runs_updated=updated)
    report.set(resume={"output_id": last_id})
  left = db_session.execute(text("SELECT count(*) FROM outputs WHERE public_id IS NULL")).scalar()
  report.set(runs_left=left)
  db_session.commit()
  if left:
    report.log(f"{left} run{'s' if left != 1 else ''} still without a public id: older servers created them meanwhile, start the job again.")
