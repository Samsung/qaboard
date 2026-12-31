"""
Who shares an input (test_inputs.scope), decided by the server from who sends: never read from clients.
Design: docs/design/input-identity.md.

- '': every project of the server (`inputs.shared_by: server`, the default: one storage, one catalog of inputs).
- 'ns/<namespace>': the projects of a namespace (`inputs.shared_by: namespace`), for servers whose namespaces
  belong to different organizations: an input, its metadata and its runs are a namespace's own.
- 'repo/<root project>': inputs in the repository (a relative database), with `inputs.shared_by: namespace`.
  Subprojects share their root project's: their paths are relative to the repository's root.
  On servers that share inputs, relative databases are still shared too (docs/todo/inputs.md): splitting their rows per
  repository is the design's second release.

Inputs are unique per (scope, database, path). Databases migrated from before scopes also have the unique constraint
on (database, path) that code of earlier versions needs (its ON CONFLICT): `ensure_scoped_uniqueness` drops it the
first time a scope other than '' is used.
"""
import logging
import re
import threading

logger = logging.getLogger(__name__)

SERVER = ''
UNIQUE_INDEX = 'uq_test_inputs_scope_database_path'


def shared_by() -> str:
  from ..settings import setting
  return setting('inputs.shared_by')


def per_namespace() -> bool:
  return shared_by() == 'namespace'


def is_relative(database) -> bool:
  """Whether inputs of this database are files of the repository: not an absolute path (POSIX, Windows, UNC) or a URL"""
  database = str(database or '').replace('\\', '/')
  return not (database.startswith('/') or '://' in database or re.match(r'[a-zA-Z]:(/|$)', database))


def root_project(project_id: str) -> str:
  """
  The project at the root of the project's repository: itself, or the project it is a subproject of.
  Always the project or one of its parents (a/b for a/b/c): a project can't choose to share another's inputs by
  linking itself to its repository.
  """
  from ..models import Project
  from ..models.Namespace import ProjectRepo
  project_id = (project_id or '').strip('/')

  def or_itself(candidate):
    candidate = (candidate or '').strip('/')
    return candidate if candidate and (project_id == candidate or project_id.startswith(candidate + '/')) else None

  link = ProjectRepo.query.filter(ProjectRepo.project_id == project_id).order_by(ProjectRepo.id).first()
  if link is not None:
    if not link.subdir:
      return project_id
    root = ProjectRepo.query.filter(
      ProjectRepo.git_host == link.git_host, ProjectRepo.repo_path == link.repo_path, ProjectRepo.subdir == '',
    ).order_by(ProjectRepo.id).all()
    for candidate in root:
      if or_itself(candidate.project_id):
        return candidate.project_id
    subdir = link.subdir.strip('/')
    if project_id.endswith('/' + subdir):
      return project_id[:-len(subdir) - 1]
    return project_id
  # not linked: the repository whose pushes or results made the project
  project = Project.query.filter(Project.id == project_id).one_or_none()
  git = ((project.data or {}).get('git') or {}) if project is not None else {}
  return or_itself(git.get('path_with_namespace')) or project_id


def scope_of(project_id: str, database) -> str:
  """The scope of an input that a project names (results, `qa inputs add`, imports)"""
  if not per_namespace():
    return SERVER
  from ..projects import namespace_path
  if is_relative(database):
    return f"repo/{root_project(project_id)}"
  return f"ns/{namespace_path(project_id)}"


_checked = threading.Event()


def ensure_scoped_uniqueness(session):
  """
  Before an input with a scope is written: inputs are unique per (scope, database, path) only. Drops the unique
  constraints on (database, path) alone, once (checked once per process). Commits nothing: the caller's transaction.
  """
  if _checked.is_set():
    return
  from sqlalchemy import text
  legacy = session.execute(text("""
    SELECT c.conname FROM pg_constraint c
    WHERE c.conrelid = 'test_inputs'::regclass AND c.contype = 'u'
      AND (SELECT array_agg(a.attname::text ORDER BY a.attname) FROM pg_attribute a WHERE a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey))
          = ARRAY['database', 'path']
  """)).scalars().all()
  for name in legacy:
    logger.warning("Inputs are now unique per scope (inputs.shared_by): dropping the constraint %s of test_inputs", name)
    session.execute(text(f'ALTER TABLE test_inputs DROP CONSTRAINT IF EXISTS "{name}"'))
  _checked.set()


def change_refusal(value) -> str | None:
  """Why `inputs.shared_by` can't be changed to `value` now, or None"""
  from sqlalchemy import text
  from ..database import db_session
  from ..settings import setting
  if value is None:
    value = 'server'
  if value == shared_by():
    return None
  if value == 'namespace' and setting('ingest.auth') != 'token':
    return "Inputs can be shared per namespace only when results need a token: set \"Authenticate results sent by qa\" (ingest.auth) to token first."
  if db_session.execute(text("SELECT 1 FROM test_inputs LIMIT 1")).first():
    return ("This server already has inputs, shared the other way: QA-Board can't split or merge them yet. "
            "Choose how inputs are shared when you set up a server.")
  return None
