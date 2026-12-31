"""
Exported files of runs saved as a collection (backend/export_collections.py, docs/design/export-to-collection.md):
the files become inputs, with an edge to their run, and a collection lists them.
"""
import os

import pytest

from .test_jobs import World, storage, admin  # noqa: F401 (fixtures)


@pytest.fixture
def world(storage):
  return World(storage)


@pytest.fixture
def copies_as_the_server(monkeypatch):
  """Copies are made as the user (fs_utils.as_user): here, by the tests' own account"""
  from backend.api import export_files
  monkeypatch.setattr(export_files, 'as_user', lambda user, f, *args, **kwargs: f(*args, **kwargs))
  monkeypatch.setattr(export_files, 'unix_identity', lambda user: (os.getuid(), os.getgid(), []))
  monkeypatch.setattr(export_files, 'groups_known', lambda user: True)


@pytest.fixture
def setup(world, admin, logged_in, storage, copies_as_the_server):
  """Two runs, whose inputs the project knows. Exports go to storage.exports_root"""
  from backend.inputs import catalog as input_catalog
  from backend.database import db_session
  from backend.models import Output
  assert admin.post('/api/v1/admin/settings', json={"storage.exports_root": str(storage / 'exports')}).status_code == 200
  batch = world.batch('proj', label='simulator')
  runs = [world.run(batch, deleted=False, files=True, size=10) for _ in range(2)]
  for run in runs:
    output = db_session.get(Output, run.id)
    (run.output_dir / 'scene_gt.raw').write_bytes(b'gt')
    input_catalog.record_run(output.test_input_id, 'proj', True)
  world.commit()
  return logged_in('alice'), runs


def body(runs, **changes):
  return {
    "project": "proj", "runs": [{"id": r.id, "side": "new", "fields": {"input": f"scene-{i}"}} for i, r in enumerate(runs)],
    "files": "*", "template": "{input}__{file}", "separator": "_", "type": "copy",
    "folder": {"name": "training", "id": "0123abcd"},
    "sides": {"new": {"project": "proj", "commit": "a" * 40, "batch": "simulator", "filter": "scene"}},
    "collection": {"name": "sim/training", "description": "flat maps and ground truth"},
    **changes,
  }


def test_export_saved_as_a_collection(setup):
  from backend.database import db_session
  from backend.models import Output, AuditEvent
  alice, runs = setup
  preview = alice.post('/api/v1/exports/preview?project=proj', json=body(runs)).get_json()
  assert preview["collection_check"] == {"name": "sim/training", "ref": "sim/training", "shared": False, "error": None, "reason": None}
  # links break when runs are cleaned up
  links = alice.post('/api/v1/exports/preview?project=proj', json=body(runs, type="link")).get_json()
  assert links["collection_check"]["reason"] == "links_break"
  assert alice.post('/api/v1/exports?project=proj', json=body(runs, type="link")).status_code == 400

  result = alice.post('/api/v1/exports?project=proj', json=body(runs))
  assert result.status_code == 200, result.get_json()
  result = result.get_json()
  assert result["nb_files_exported"] == 6 and result["nb_failed"] == 0
  collection = result["collection"]
  assert collection["name"] == "sim/training" and collection["size"] == 6 and collection["nb_new"] == 6 and collection["nb_edges"] == 6
  assert not collection["shared"]

  saved = alice.get(f"/api/v1/collections/{collection['public_id']}").get_json()
  assert saved["description"] == "flat maps and ground truth"
  assert saved["version"]["notes"].startswith("Exported from proj, commit aaaaaaaa, batch simulator, filter \"scene\": *. 6 files, copied into ")
  members = alice.get(f"/api/v1/collections/{collection['public_id']}/inputs").get_json()["inputs"]
  # in the export's order, at their path in the export's folder
  assert [m["path"] for m in members][:3] == ["scene-0__image.png", "scene-0__manifest.outputs.json", "scene-0__scene_gt.raw"]
  assert {m["database"] for m in members} == {result["folder"]}
  assert all(os.path.isfile(m["full_path"]) for m in members)

  # where it comes from
  gt = next(m for m in members if m["path"] == "scene-1__scene_gt.raw")
  details = alice.get(f"/api/v1/inputs/{gt['id']}?project=proj").get_json()
  made_from = details["made_from"]
  output = db_session.get(Output, runs[1].id)
  assert len(made_from) == 1 and made_from[0]["run"]["id"] == runs[1].id and made_from[0]["run"]["batch"] == "simulator"
  assert made_from[0]["input"]["id"] == output.test_input_id and made_from[0]["input"]["path"] == output.test_input.path
  producer = made_from[0]["producer"]
  assert producer["file"] == "scene_gt.raw" and producer["commit"] == "a" * 40 and producer["configurations"] == ["base"] and producer["region"] is None
  # and what was made from the run's input
  source = alice.get(f"/api/v1/inputs/{output.test_input_id}?project=proj").get_json()
  assert source["used_to_make"]["count"] == 3 and gt["id"] in [i["id"] for i in source["used_to_make"]["inputs"]]
  assert source["made_from"] == []

  # the Inputs page: from runs
  listed = alice.get('/api/v1/inputs?project=proj&origin=runs&unreachable=show').get_json()
  assert listed["total"] == 6 and listed["from_runs"] == 6
  everything = alice.get('/api/v1/inputs?project=proj').get_json()
  assert everything["total"] == 8 and everything["from_runs"] == 6
  assert alice.get('/api/v1/inputs?project=proj&origin=nope').status_code == 400

  event = AuditEvent.query.filter(AuditEvent.action == 'collection.from_export').one()
  assert event.meta["size"] == 6 and event.meta["edges"] == 6 and event.project_id == 'proj'

  # the name is taken now: the preview says so, the export refuses before writing anything
  again = body(runs, folder={"name": "again", "id": "4444dddd"})
  assert alice.post('/api/v1/exports/preview?project=proj', json=again).get_json()["collection_check"]["reason"] == "name_taken"
  assert alice.post('/api/v1/exports?project=proj', json=again).status_code == 409
  # the preview without a name checks all but the name: the web app checks it apart, as people type it
  unnamed = alice.post('/api/v1/exports/preview?project=proj', json=body(runs, folder={"name": "again", "id": "4444dddd"}, collection={}))
  assert unnamed.get_json()["collection_check"] == {"name": None, "ref": None, "shared": False, "error": None, "reason": None}
  assert alice.post('/api/v1/exports?project=proj', json=body(runs, folder={"name": "again", "id": "4444dddd"}, collection={})).get_json()["reason"] == "invalid_name"
  check = lambda name: alice.get('/api/v1/collections/name-check', query_string={"project": "proj", "name": name}).get_json()
  assert check(" sim / training ") == {"name": "sim/training", "ref": "sim/training", "available": False, "reason": "name_taken",
                                       "error": "proj already has a collection named sim/training."}
  assert check("sim/other")["available"] is True and check("sim/other")["error"] is None


def test_names_of_others_personal_collections_are_not_told(setup, logged_in):
  """A name taken by someone else's personal collection: taken, not by what (api/collections.py name_taken_response)"""
  alice, runs = setup
  bob = logged_in('bob')
  inputs = alice.get('/api/v1/inputs?project=proj').get_json()["inputs"]
  assert bob.post('/api/v1/collections', json={"project": "proj", "name": "bob/secret", "inputs": [inputs[0]["id"]], "shared": False}).status_code == 201
  hidden = "The name bob/secret is taken in proj, by a collection you don't see (someone's personal one): pick another."
  preview = alice.post('/api/v1/exports/preview?project=proj', json=body(runs, collection={"name": "bob/secret"})).get_json()
  assert preview["collection_check"]["error"] == hidden
  assert alice.get('/api/v1/collections/name-check?project=proj&name=bob/secret').get_json()["error"] == hidden


def test_files_already_in_the_folder_are_never_replaced_for_a_collection(setup):
  """A collection's versions point at its files: an export as a collection only writes files that aren't there"""
  alice, runs = setup
  first = alice.post('/api/v1/exports?project=proj', json=body(runs)).get_json()
  assert first["collection"]["size"] == 6
  again = body(runs, folder={"path": first["folder"], "id": "5555eeee"}, collection={"name": "sim/training-2"})
  preview = alice.post('/api/v1/exports/preview?project=proj', json=again).get_json()
  assert preview["collection_check"]["reason"] == "files_exist" and "Export into a new folder" in preview["collection_check"]["error"]
  refused = alice.post('/api/v1/exports?project=proj', json=again)
  assert refused.status_code == 409 and "already in the folder" in refused.get_json()["error"]
  # without a collection, the export replaces them as before (the folder is one of QA-Board's exports)
  assert alice.post('/api/v1/exports?project=proj', json={**again, "collection": None}).get_json()["nb_files_exported"] == 6


def test_copies_never_reuse_links_to_the_runs_files(setup, storage, monkeypatch):
  """
  Links exported into a folder, then copies into the same folder: in QA-Board's exports' folders, the links are
  replaced by copies; elsewhere they're errors, never "already exported" (export_files.FolderWriter.place)
  """
  alice, runs = setup
  links = alice.post('/api/v1/exports?project=proj', json=body(runs, type="link", collection=None)).get_json()
  gt = os.path.join(links["folder"], "scene-0__scene_gt.raw")
  source = runs[0].output_dir / 'scene_gt.raw'
  assert os.path.samefile(gt, source)
  copies = alice.post('/api/v1/exports?project=proj', json=body(runs, folder={"path": links["folder"], "id": "6666ffff"}, collection=None)).get_json()
  assert copies["nb_files_exported"] == 6 and copies["nb_failed"] == 0
  assert not os.path.islink(gt) and not os.path.samefile(gt, source) and open(gt, 'rb').read() == b'gt'

  # a folder QA-Board didn't create: it doesn't replace files there
  chosen = storage / 'chosen'
  chosen.mkdir()
  os.chmod(chosen, 0o777)
  assert alice.post('/api/v1/exports?project=proj', json=body(runs, type="link", folder={"path": str(chosen), "id": "7777aaaa"}, collection=None)).get_json()["nb_files_exported"] == 6
  copies = alice.post('/api/v1/exports?project=proj', json=body(runs, folder={"path": str(chosen), "id": "8888bbbb"}, collection=None)).get_json()
  assert copies["nb_files_exported"] == 0 and copies["nb_failed"] == 6
  assert copies["problems"][0]["code"] == "NotACopyError" and copies["problems"][0]["hint"] == "Export into a new folder."
  assert os.path.samefile(chosen / "scene-0__scene_gt.raw", source)

  # and a collection never registers a link, e.g. one made while exporting
  from backend.api import export_files
  monkeypatch.setattr(export_files.FolderWriter, 'write_file', lambda self, f: os.link(f['source'], self.export_dir / f['to']) or ())
  result = alice.post('/api/v1/exports?project=proj', json=body(runs, folder={"name": "raced", "id": "9999cccc"})).get_json()
  assert result["nb_files_exported"] == 6 and result["collection"]["reason"] == "not_copies"
  assert alice.get('/api/v1/collections?project=proj').get_json()["collections"] == []


def test_crops_and_edges_are_not_duplicated(setup, storage):
  from PIL import Image
  alice, runs = setup
  for run in runs:
    Image.new('RGB', (40, 20), 'red').save(run.output_dir / 'image.png')
  request = body(runs, files="*.png", collection={"name": "crops", "shared": True})
  for run in request["runs"]:
    run["regions"] = [{"name": "face", "x": 10, "y": 5, "w": 8, "h": 4}]
  result = alice.post('/api/v1/exports?project=proj', json=request).get_json()
  assert result["nb_crops"] == 2 and result["collection"]["size"] == 4 and result["collection"]["shared"]
  members = alice.get(f"/api/v1/collections/{result['collection']['public_id']}/inputs").get_json()["inputs"]
  crop = next(m for m in members if 'face' in m["path"])
  producer = alice.get(f"/api/v1/inputs/{crop['id']}?project=proj").get_json()["made_from"][0]["producer"]
  assert producer["region"] == {"name": "face", "crop": "10,5,8,4"}

  # the files deleted, then exported again into the same folder, as another collection: the same inputs, no new edges
  # (another export: the edges are the same run's file and region)
  folder = result["folder"]
  for m in members:
    os.remove(m["full_path"])
  again = alice.post('/api/v1/exports?project=proj', json={**request, "folder": {"path": folder, "id": "5555eeee"}, "collection": {"name": "crops-again"}}).get_json()
  assert again["collection"]["nb_new"] == 0 and again["collection"]["nb_edges"] == 0 and again["collection"]["size"] == 4
  assert len(alice.get(f"/api/v1/inputs/{crop['id']}?project=proj").get_json()["made_from"]) == 1

  # once more, the runs swapped: each path is now another run's file, whose edge replaces the earlier one
  for m in members:
    os.remove(m["full_path"])
  swapped = {**request, "runs": [{**r, "fields": {"input": f"scene-{1 - i}"}} for i, r in enumerate(request["runs"])],
             "folder": {"path": folder, "id": "6666ffff"}, "collection": {"name": "crops-swapped"}}
  third = alice.post('/api/v1/exports?project=proj', json=swapped).get_json()
  assert third["collection"]["nb_new"] == 0 and third["collection"]["nb_edges"] == 4
  made_from = alice.get(f"/api/v1/inputs/{crop['id']}?project=proj").get_json()["made_from"]
  scene = int(crop["path"].split('__')[0][-1])
  assert len(made_from) == 1 and made_from[0]["run"]["id"] == runs[1 - scene].id


def test_registration_failures_keep_the_files(setup, monkeypatch):
  from backend import export_collections
  alice, runs = setup
  def broken(*args, **kwargs):
    raise RuntimeError("the database is gone")
  monkeypatch.setattr(export_collections.input_lineage, 'record_edges', broken)
  result = alice.post('/api/v1/exports?project=proj', json=body(runs)).get_json()
  assert result["nb_files_exported"] == 6 and os.path.isfile(os.path.join(result["folder"], "scene-0__scene_gt.raw"))
  assert result["collection"]["reason"] == "registration_failed" and "the database is gone" not in result["collection"]["error"]
  # rolled back: no inputs, no collection
  assert alice.get('/api/v1/inputs?project=proj').get_json()["total"] == 2
  assert alice.get('/api/v1/collections?project=proj').get_json()["collections"] == []


def test_no_integer_ids_in_lineage(setup, monkeypatch):
  """`producer` is served as written: it names the export by its public id (api.hide_integer_ids)"""
  from backend.models import Export
  alice, runs = setup
  result = alice.post('/api/v1/exports?project=proj', json=body(runs)).get_json()
  export = Export.query.filter(Export.path == result["folder"]).one()
  members = alice.get(f"/api/v1/collections/{result['collection']['public_id']}/inputs").get_json()["inputs"]
  monkeypatch.setenv('QABOARD_HIDE_INTEGER_IDS', '1')
  details = alice.get(f"/api/v1/inputs/{members[0]['public_id']}?project=proj").get_json()
  made_from = details["made_from"][0]
  assert made_from["producer"]["export"] == {"public_id": export.public_id, "folder": result["folder"], "name": members[0]["path"]}
  assert made_from["run"]["id"] == made_from["run"]["public_id"] and made_from["input"]["id"] == made_from["input"]["public_id"]
  assert isinstance(made_from["producer"]["output"], str)


def test_inputs_from_deleted_runs_are_still_from_runs(setup):
  """Made from still shows a deleted run (from what the edge kept): the Origin filter counts it too"""
  from backend.database import db_session
  from backend.models import Output
  alice, runs = setup
  alice.post('/api/v1/exports?project=proj', json=body(runs))
  db_session.delete(db_session.get(Output, runs[0].id))
  db_session.commit()
  listed = alice.get('/api/v1/inputs?project=proj&origin=runs&unreachable=show').get_json()
  assert listed["total"] == 6 and listed["from_runs"] == 6


def test_runs_of_projects_people_dont_read_are_hidden(setup, make_user, make_client, admin):
  """Lineage says nothing of a run its reader can't see"""
  from backend.inputs import lineage as input_lineage
  alice, runs = setup
  result = alice.post('/api/v1/exports?project=proj', json=body(runs)).get_json()
  members = alice.get(f"/api/v1/collections/{result['collection']['public_id']}/inputs").get_json()["inputs"]
  child = members[0]["id"]
  shown = input_lineage.made_from(child, lambda project: True, lambda parent: True)
  assert shown[0]["run"] and shown[0]["input"]
  hidden = input_lineage.made_from(child, lambda project: project != 'proj', lambda parent: True)
  assert hidden == [{"hidden": True, "created_at": shown[0]["created_at"]}]


def test_bad_collections(setup):
  alice, runs = setup
  def answer(collection):
    response = alice.post('/api/v1/exports/preview?project=proj', json=body(runs, collection=collection))
    return response.status_code, response.get_json().get("reason")
  assert answer("night") == (400, "invalid_collection")
  assert answer({"name": "a:b"}) == (400, "invalid_name")
  assert answer({"name": "ok", "shared": "yes"}) == (400, "invalid_collection")


def test_only_folders_save_collections(setup, monkeypatch):
  """Zips, buckets and team machines have no files in the server's folders to register: they refuse a collection"""
  monkeypatch.setenv('QABOARD_EXPORT_DESTINATIONS', 'folder,zip,bucket,agent')
  alice, runs = setup
  for url in ('/api/v1/exports/zip/preview', '/api/v1/exports/zip', '/api/v1/exports/archive/preview', '/api/v1/exports/bucket/preview', '/api/v1/exports/agent'):
    response = alice.post(f'{url}?project=proj', json=body(runs))
    assert (response.status_code, response.get_json().get("reason")) == (400, "collection_needs_folder"), url
  # and offered nowhere when the server doesn't export to folders
  monkeypatch.setenv('QABOARD_EXPORT_DESTINATIONS', 'zip')
  response = alice.post('/api/v1/exports/preview?project=proj', json=body(runs))
  assert (response.status_code, response.get_json().get("reason")) == (400, "export_destination_off")
