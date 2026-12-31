"""
Exported files of runs, saved as a collection (docs/design/export-to-collection.md): the commit page's Export with
`collection: {name, description?, notes?, shared?}` (api/export_files.py).

After the export wrote its files, each exported file is registered as an input (database: the export's folder, path:
the file's path in it; input_catalog.add_inputs, so inputs.shared_by's scopes apply), with a lineage edge to the
run's input and the run (backend/inputs/lineage.py), then the collection is created, version 1, in the export's order.
One transaction, after the files are written and the export recorded: when it fails, the files stay, and the answer
says why (`collection: {error, reason}`).

Copies only: links are the runs' own files, which break or change when runs are cleaned up. Saving needs
collections.write (the inputs are added to the project's Inputs page, like POST /inputs), personal or shared.
Only into files that aren't there yet: a collection's versions keep pointing at their files, so an export never
replaces files that a collection may list (`files_exist`).
"""
import logging
import os
from typing import Optional

from sqlalchemy.exc import IntegrityError

from backend.database import db_session
from .inputs import catalog, files as input_files, lineage as input_lineage
from .access import can
from .audit import audit
from .inputs.collections import CollectionError, normalize_name, clean_text, ref_of, name_taken_message, MAX_DESCRIPTION, MAX_NOTES, MAX_INPUTS
from .public_ids import ref_of as public_ref

logger = logging.getLogger(__name__)

# what the refusals' reasons say, and their HTTP status when the export itself is refused
REFUSALS = {
  'invalid_collection': 400,
  'invalid_name': 400,
  'links_break': 400,
  'forbidden': 403,
  'name_taken': 409,
  'files_exist': 409,
  'too_many_files': 413,
}


class CollectionSpec:
  """What the request asks: {name, description?, notes?, shared?}. `name` None: the preview checks all but the name"""
  def __init__(self, name: Optional[str], description: str, notes: str, shared: bool):
    self.name, self.description, self.notes, self.shared = name, description, notes, shared


def parse(value, name_required: bool = True) -> Optional[CollectionSpec]:
  """
  The request's `collection`, None without one. Raises CollectionError (reason: invalid_collection, invalid_name).
  `name_required` False (the preview): without a name, all but the name is checked.
  """
  if value is None or value is False:
    return None
  if not isinstance(value, dict):
    raise CollectionError("`collection`: {name, description?, notes?, shared?}", reason='invalid_collection')
  shared = value.get('shared', False)
  if not isinstance(shared, bool):
    raise CollectionError("`collection.shared` must be true or false", reason='invalid_collection')
  try:
    name = normalize_name(value.get('name')) if name_required or value.get('name') not in (None, '') else None
  except CollectionError as e:
    raise CollectionError(str(e), reason='invalid_name') from None
  try:
    description = clean_text(value.get('description'), MAX_DESCRIPTION, 'description')
    notes = clean_text(value.get('notes'), MAX_NOTES, 'notes')
  except CollectionError as e:
    raise CollectionError(str(e), reason='invalid_collection') from None
  return CollectionSpec(name, description, notes, shared)


def name_taken_error(project_id: str, name: str, user_id: Optional[int]) -> Optional[str]:
  """Why the name can't be used, None if it can. Someone else's personal collection: not which (name_taken_message)"""
  taken_id = catalog.name_taken(project_id, name)
  if taken_id is None:
    return None
  return name_taken_message(project_id, name, catalog.collection_by_id(taken_id), user_id)[0]


def check(spec: CollectionSpec, project_id: str, export_type: str, nb_files: int, user_id: Optional[int], nb_existing: int = 0) -> dict:
  """
  Whether the export can be saved as this collection: {name, ref, error, reason} (error and reason None when it
  can). The preview shows it, the export refuses to start when there's an error. `nb_existing`: how many of the
  export's files are already in its folder.
  """
  error, reason = None, None
  if not user_id:
    error, reason = "Sign in to save collections: they record who made them.", 'forbidden'
  elif not can('collections.write', project_id):
    error, reason = f"Saving exported files as a collection adds them to {project_id}'s inputs: only its developers can.", 'forbidden'
  elif export_type != 'copy':
    error, reason = ("A collection needs copies: links are the runs' own files, and break when the runs are cleaned up. "
                     "Export copies."), 'links_break'
  elif nb_existing:
    # replaced, they would change what earlier collections' versions list; kept, they may not be copies of these runs
    error, reason = (f"{nb_existing:,} of these files are already in the folder: a collection's files are never replaced, "
                     "its versions keep pointing at them. Export into a new folder."), 'files_exist'
  elif nb_files > MAX_INPUTS:
    error, reason = f"A collection has at most {MAX_INPUTS:,} inputs, this export {nb_files:,} files: export fewer.", 'too_many_files'
  elif spec.name is not None and (taken := name_taken_error(project_id, spec.name, user_id)):
    error, reason = taken, 'name_taken'
  return {"name": spec.name, "ref": ref_of(spec.name, project_id, project_id) if spec.name is not None else None, "shared": spec.shared,
          "error": error, "reason": reason}


def not_a_copy(f: dict, export_dir) -> bool:
  """Whether an exported file is a link (symbolic, or hard: the same inode) to its run's file: never registered"""
  dest = os.path.join(str(export_dir), f['to'])
  if os.path.islink(dest):
    return True
  if f.get('bucket') or f.get('region'):
    return False
  try:
    return os.path.samefile(dest, str(f['source']))
  except OSError:
    return False


def provenance(details: dict, nb_files: int, export_dir) -> str:
  """The version's notes, when the request has none: where the files come from"""
  new = (details.get('sides') or {}).get('new') or {}
  parts = [f"Exported from {details.get('project')}"]
  if new.get('commit'):
    parts.append(f"commit {str(new['commit'])[:8]}")
  if new.get('batch'):
    parts.append(f"batch {new['batch']}")
  if new.get('filter'):
    parts.append(f'filter "{new["filter"]}"')
  text = ', '.join(parts) + f": {details.get('files_pattern')}"
  if details.get('nb_crops'):
    text += f" with crops of regions ({details['nb_crops']})"
  return f"{text}. {nb_files:,} file{'' if nb_files == 1 else 's'}, copied into {export_dir}."


def producer_of(f: dict, item, export_dir, export_public_id) -> dict:
  """What made an exported file: the run (as it was when exported), the file in it, the region of a crop"""
  output = item.output
  commit = output.batch.ci_commit
  region = f.get('region')
  return {
    "output": public_ref(output),
    "project": commit.project_id,
    "commit": commit.hexsha,
    "batch": output.batch.label,
    "platform": output.platform,
    "configurations": output.configurations,
    "file": f['file'],
    "side": item.side,
    # crops: the region, and where the crop is in the source's pixels
    "region": {"name": region['name'], "crop": f.get('crop') or None} if region else None,
    # the export's public id, never its integer id: `producer` is served as is (made_from), integer_ids.scrub doesn't
    # look into it. None when the export isn't tracked (a folder QA-Board didn't create)
    "export": {"public_id": export_public_id, "folder": str(export_dir), "name": f['to']},
  }


def save(spec: CollectionSpec, *, project_id: str, items, exported, export_dir, user_id: Optional[int], export_id, details: dict,
         export_public_id: Optional[str] = None) -> dict:
  """
  Registers the exported files as inputs, with their lineage, and saves the collection. The answer's `collection`:
  {id, public_id, name, ref, version, size, shared, nb_registered, nb_new, nb_edges}, or {error, reason} (rolled back:
  the files stay).
  """
  assert spec.name is not None  # only the preview does without one
  # links are the runs' own files (e.g. put there meanwhile): a collection lists copies only
  if links := [f['to'] for f in exported if not_a_copy(f, export_dir)]:
    return {"error": f"{len(links):,} exported files are links to the runs' files, not copies, e.g. {links[0]}: no collection was saved. "
                     "Export into a new folder.", "reason": "not_copies", "name": spec.name}
  try:
    database = str(export_dir)
    rows = catalog.add_inputs(project_id, [{"database": database, "path": f['to'], "metadata": None} for f in exported])
    ids = {row['path']: row['id'] for row in rows}
    input_ids = [ids[f['to']] for f in exported]
    # inputs of files that were there before, deleted since: their files are there again
    input_files.unmark(input_ids)
    edges = [{
      "child_input_id": ids[f['to']],
      "parent_input_id": items[f['item']].output.test_input_id,
      "output_id": items[f['item']].output.id,
      "producer": producer_of(f, items[f['item']], export_dir, export_public_id),
    } for f in exported]
    # the files are new: what made earlier files at the same paths no longer made them
    nb_edges = input_lineage.record_edges(edges, user_id, replace_exports=True)
    if catalog.name_taken(project_id, spec.name) is not None:
      raise IntegrityError("name taken", None, Exception())
    notes = spec.notes or provenance(details, len(exported), export_dir)
    collection_id = catalog.create_collection(project_id, spec.name, spec.description, input_ids, notes, user_id, shared=spec.shared)
    new = [row for row in rows if row['new']]
    audit('collection.from_export', 'collection', collection_id, spec.name, project_id=project_id, meta={
      "folder": database, "export_id": export_id, "size": len(input_ids), "new_inputs": len(new), "edges": nb_edges,
      "runs": len({items[f['item']].output.id for f in exported}), "shared": spec.shared,
      "files": details.get('files_pattern'), "crops": sum(1 for f in exported if f.get('region')),
    })
    db_session.commit()
  except IntegrityError:
    db_session.rollback()
    taken = name_taken_error(project_id, spec.name, user_id) or f"{project_id} already has a collection named {spec.name}."
    return {"error": f"{taken} It was saved meanwhile. The files are exported: add them with qa inputs add, or export again "
                     "with another name.", "reason": "name_taken", "name": spec.name}
  except Exception:
    db_session.rollback()
    # not in the answer: a database error says its SQL and values
    logger.exception("Could not save the export %s as the collection %s", export_dir, spec.name)
    return {"error": "The files are exported, but QA-Board could not save them as a collection: the server's logs say why. "
                     "Add them with qa inputs add, or export again into a new folder.", "reason": "registration_failed", "name": spec.name}
  # the Inputs page's cached facets: new inputs, and inputs made from runs
  catalog.metadata_changed(project_id)
  try:
    from .api.inputs import warm_thumbnails
    warm_thumbnails(new)
  except Exception as e:
    logger.warning("Could not queue the thumbnails of the exported files: %s", e)
  row = catalog.collection_by_id(collection_id) or {}
  return {
    "id": collection_id, "public_id": row.get('public_id'), "name": spec.name, "project": project_id,
    "ref": ref_of(spec.name, project_id, project_id), "version": 1, "size": len(input_ids), "shared": spec.shared,
    "nb_registered": len(input_ids), "nb_new": len(new), "nb_edges": nb_edges,
  }

