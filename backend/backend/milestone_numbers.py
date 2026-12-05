"""
Milestones' numbers: links and `#12` references name a milestone by its number in its project, 1, 2, 3... like
issues (docs/design/public-ids.md, "Milestone numbers"). Unique in a project (ix_milestones_project_number); shared
and personal milestones share the numbering.

Milestones from before took their integer id as number (migration d5a7c9e1f3b4): their links, /<project>/milestone/<id>,
and `#<id>` references keep pointing to them. Public ids, and integer ids, still find milestones.
"""
import zlib
from typing import Optional, Union

from sqlalchemy import text

from .public_ids import parse_ref, ref_of

# the first key of the advisory locks that number a project's milestones (the second is the project's)
LOCK_SPACE = 0x4d534e4f  # "MSNO"


def lock_key(project_id: str) -> int:
  """A signed 32-bit key for the project (pg_advisory_xact_lock(int, int))"""
  key = zlib.crc32(project_id.encode('utf-8'))
  return key - 2**32 if key >= 2**31 else key


def next_number(session, project_id: str) -> int:
  """
  The number of a milestone about to be saved in the project: max + 1. Waits for any other transaction numbering the
  project's milestones until it commits, so that two milestones saved at once don't get the same number; call it
  right before the insert, in the transaction that commits it. Numbers first the project's milestones an older
  server saved without one: their id if no other milestone of the project has it as number, else the next number.
  """
  session.execute(text("SELECT pg_advisory_xact_lock(:space, :key)"), {"space": LOCK_SPACE, "key": lock_key(project_id)})
  top = session.execute(text("SELECT coalesce(max(number), 0) FROM milestones WHERE project_id = :project"), {"project": project_id}).scalar()
  missing = session.execute(text("SELECT id FROM milestones WHERE project_id = :project AND number IS NULL ORDER BY id"), {"project": project_id}).all()
  for (id,) in missing:
    taken = session.execute(text("SELECT 1 FROM milestones WHERE project_id = :project AND number = :id"), {"project": project_id, "id": id}).first()
    number = top + 1 if taken else id
    session.execute(text("UPDATE milestones SET number = :number WHERE id = :id"), {"number": number, "id": id})
    top = max(top, number)
  return top + 1


def find(ref, project_id: Optional[str] = None, query=None):
  """
  The milestone `ref` names, or None: with a project (links, `#12` references), the milestone of that project with
  this number, else with this integer id; a public id anywhere; without a project, an integer id anywhere (older
  clients, scripts).
  """
  from .models import Milestone
  parsed = parse_ref(ref)
  if parsed is None:
    return None
  kind, value = parsed
  query = query if query is not None else Milestone.query
  if kind == 'public_id':
    return query.filter(Milestone.public_id == value).one_or_none()
  if project_id:
    return (query.filter(Milestone.project_id == project_id, Milestone.number == value).one_or_none()
            or query.filter(Milestone.project_id == project_id, Milestone.id == value).one_or_none())
  return query.filter(Milestone.id == value).one_or_none()


def link_ref(milestone) -> Union[int, str, None]:
  """How links and `#` references name a milestone in its project: its number, else its public id, else its id"""
  number = milestone.get('number') if isinstance(milestone, dict) else getattr(milestone, 'number', None)
  return number if number is not None else ref_of(milestone)
