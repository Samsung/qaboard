"""
Milestones' numbers: links and `#12` references name a milestone by its number in its project, 1, 2, 3... like
issues (docs/design/public-ids.md, "Milestone numbers"). Unique in a project (ix_milestones_project_number); shared
and personal milestones share the numbering.

Milestones from before took their integer id as number (migration d5a7c9e1f3b4): their links, /<project>/milestone/<id>,
and `#<id>` references keep pointing to them. Public ids, and integer ids, still find milestones. A number is never
given twice in a project, even once its milestone is deleted: links to it then find nothing rather than another one.
"""
from typing import Optional, Union

from sqlalchemy import text

from .public_ids import parse_ref, ref_of


def next_number(session, project_id: str) -> int:
  """
  The number of a milestone about to be saved in the project. Numbers are never given twice, even after a deletion:
  `projects.last_milestone_number` is the highest number the project gave, and only grows. Bumping it locks the
  project's row until the transaction commits: milestones saved at once wait for each other and get different
  numbers. Call it right before the insert, in the transaction that commits it.

  Numbers first the project's milestones an older server saved without one (rolling deploys, rollbacks): their id
  when it's above the counter (never given in the project), else the next number.
  """
  # max(number): milestones the migration numbered before it filled the counter, or while the new server ran
  last = session.execute(text("""
    UPDATE projects SET last_milestone_number = greatest(
      coalesce(last_milestone_number, 0),
      (SELECT coalesce(max(number), 0) FROM milestones WHERE project_id = :project)
    )
    WHERE id = :project RETURNING last_milestone_number
  """), {"project": project_id}).scalar()
  if last is None:
    raise LookupError(f"No project {project_id}")
  missing = session.execute(text("SELECT id FROM milestones WHERE project_id = :project AND number IS NULL ORDER BY id"), {"project": project_id}).all()
  for (id,) in missing:
    last = id if id > last else last + 1
    session.execute(text("UPDATE milestones SET number = :number WHERE id = :id"), {"number": last, "id": id})
  last += 1
  session.execute(text("UPDATE projects SET last_milestone_number = :last WHERE id = :project"), {"last": last, "project": project_id})
  return last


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
