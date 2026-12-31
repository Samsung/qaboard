"""
Thumbnails of folder inputs (backend/inputs/folders.py, api/inputs.py): what is served, what is kept, and what isn't
read. The rule that says what a folder is: tests/test_input_folders.py, at the root of the repository.
"""
import io
import json
import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from .test_collections_api import apis, call, image  # noqa: F401 (fixtures)


def picture(path: Path, color=(200, 40, 40), size=(80, 60)):
  path.parent.mkdir(parents=True, exist_ok=True)
  image = Image.new('RGB', size, color)
  # something to see
  ImageDraw.Draw(image).rectangle((0, 0, size[0] // 2, size[1]), fill=(250, 250, 250))
  image.save(path)


@pytest.fixture
def folder(apis, image, dummy_app, monkeypatch, tmp_path_factory):  # noqa: F811
  """`folder.at('name')`: the project's input 7 is this folder of the storage. `folder.thumbnail(...)`: its thumbnail"""
  from backend.inputs import folders as input_folders
  from backend import thumbnails
  monkeypatch.setenv('QABOARD_THUMBNAILS_DIR', str(tmp_path_factory.mktemp('thumbnails')))
  thumbnails.disk_cache.cache_clear()
  input_folders.reset_caches()
  decoded = []
  decode_thumbnail = thumbnails.decode_thumbnail
  monkeypatch.setattr(thumbnails, 'decode_thumbnail', lambda path, size, *args: decoded.append(os.path.relpath(path, image)) or decode_thumbnail(path, size, *args))

  class Folder:
    root = image

    def at(self, path):
      row = {'id': 7, 'database': str(image), 'path': path, 'data': {}, 'runs': 1}
      apis.sql.input_in_scope.side_effect = lambda input_id, scope: row
      (image / path).mkdir(parents=True, exist_ok=True)
      return image / path

    def thumbnail(self, query='', headers=None):
      url = f'/api/v1/inputs/7/thumbnail?project=a{query}'
      if headers is None:
        return call(dummy_app, apis.inputs.input_thumbnail, 7, url=url)
      with dummy_app.test_request_context(url, headers=headers):
        return dummy_app.make_response(apis.inputs.input_thumbnail(7))
  folder = Folder()
  folder.decoded = decoded
  yield folder
  thumbnails.disk_cache.cache_clear()
  input_folders.reset_caches()


def about(response):
  return json.loads(response.headers['X-QABoard-Folder'])


def test_a_sequence_and_its_frames(folder):
  root = folder.at('drive')
  for i in range(30):
    picture(root / 'rgb' / f'frame_{i}.png', color=(200, 40, 8 * i))
  picture(root / 'masks' / 'frame_0.png')
  response = folder.thumbnail()
  assert response.status_code == 200 and response.mimetype == 'image/jpeg'
  found = about(response)
  assert (found['kind'], found['count'], len(found['frames'])) == ('sequence', 30, 9)
  assert found['frames'][0] == 'frame_0.png' and found['frames'][-1] == 'frame_29.png'
  # two pictures were looked at, not 30
  assert len(folder.decoded) == 2 and not any('masks' in path for path in folder.decoded)
  first, last = (Image.open(io.BytesIO(folder.thumbnail(f'&frame={i}').get_data())).convert('RGB').getpixel((70, 30))[2] for i in (0, 8))
  assert first < 40 and last > 190
  assert len(folder.decoded) == 4
  # the browser has it
  etag = response.headers['ETag']
  again = folder.thumbnail(headers={'If-None-Match': etag})
  assert again.status_code == 304 and about(again) == found


@pytest.mark.parametrize('frame', ['9', '100', '-1', '1.5', 'x', '../../etc/passwd', '%2Fetc%2Fpasswd', 'frame_1.png', '٣', '99999999999999999999'])
def test_a_frame_is_a_place_never_a_path(folder, frame):
  root = folder.at('drive')
  for i in range(20):
    picture(root / f'frame_{i}.png')
  response = folder.thumbnail(f'&frame={frame}')
  assert (response.status_code, response.get_json()['reason']) == (404, 'no_thumbnail')


def test_links_out_of_the_storage_are_not_read(folder, tmp_path_factory, monkeypatch):
  from backend import files
  # not all of /tmp, as in the other tests
  monkeypatch.setattr(files, 'storage_roots', [folder.root])
  elsewhere = tmp_path_factory.mktemp('elsewhere')
  for i in range(20):
    picture(elsewhere / f'{i}.png')
  # each frame is a link to a private file
  root = folder.at('linked')
  for i in range(20):
    os.symlink(elsewhere / f'{i}.png', root / f'{i}.png')
  for query in ('', '&frame=0', '&frame=5'):
    response = folder.thumbnail(query)
    assert (response.status_code, response.get_json()['reason']) == (404, 'no_thumbnail'), query
  assert folder.decoded == []
  # a link to a private folder: not even listed
  root = folder.at('linked-folder')
  os.symlink(elsewhere, root / 'images')
  response = folder.thumbnail()
  assert response.status_code == 404 and response.get_json()['folder']['count'] == 0
  # links inside the storage are fine
  target = folder.root / 'originals'
  picture(target / 'a.png')
  root = folder.at('selection')
  os.symlink(target / 'a.png', root / 'a.png')
  assert folder.thumbnail().status_code == 200


def test_the_user_must_read_each_file(folder, monkeypatch):
  """The file rules of a frame, not only of its folder (projects' storage, groups...)"""
  from backend.api import files as files_api
  from flask import jsonify
  root = folder.at('drive')
  for i in range(20):
    picture(root / f'{i}.png')
  assert folder.thumbnail('&frame=0').status_code == 200
  monkeypatch.setattr(files_api, 'check_read_access', lambda path: (jsonify({"error": "no"}), 403) if str(path).endswith('/0.png') else None)
  assert folder.thumbnail('&frame=0').status_code == 404
  assert folder.thumbnail('&frame=1').status_code == 200


def test_cameras_are_side_by_side(folder):
  root = folder.at('rig')
  for cam, color in (('cam0', (200, 30, 30)), ('cam1', (30, 30, 200))):
    for i in range(5):
      picture(root / cam / 'data' / f'{i:04d}.png', color=color, size=(320, 240))
  response = folder.thumbnail()
  assert about(response) == {"kind": "cameras", "count": 2, "each": 5, "format": ".png", "frames": ["cam0", "cam1"]}
  shown = Image.open(io.BytesIO(response.get_data()))
  # 4:3, twice the size asked: each camera stays sharp
  assert shown.size == (512, 384)
  one = Image.open(io.BytesIO(folder.thumbnail('&frame=1').get_data())).convert('RGB')
  assert one.getpixel((200, 90))[2] > 150
  # kept: nothing is decoded again
  made = len(folder.decoded)
  from backend.inputs import folders as input_folders
  input_folders.reset_caches()
  assert folder.thumbnail().get_data() == response.get_data() and len(folder.decoded) == made


def test_what_was_found_is_kept_until_the_folder_changes(folder, monkeypatch):
  from backend.inputs import folders as input_folders
  from qaboard import input_folders as rules
  root = folder.at('drive')
  for i in range(10):
    picture(root / 'images' / f'{i}.png')
  listed = []
  list_folder = rules.list_folder

  def counted(path, allowed=None):
    listed.append(path)
    return list_folder(path, allowed)
  monkeypatch.setattr(rules, 'list_folder', counted)
  assert about(folder.thumbnail())['count'] == 10
  first = len(listed)
  input_folders.reset_caches()
  assert about(folder.thumbnail())['count'] == 10 and len(listed) == first
  # a file added in a folder of the folder: its own modification time doesn't change, the subfolder's does
  picture(root / 'images' / '10.png')
  os.utime(root / 'images', ns=(1, 10 ** 18))
  input_folders.reset_caches()
  assert about(folder.thumbnail())['count'] == 11 and len(listed) > first


def test_folders_without_a_picture_say_what_they_are(folder):
  folder.at('empty')
  response = folder.thumbnail()
  assert (response.status_code, response.get_json()['is_folder'], response.get_json()['folder']['kind']) == (404, True, 'empty')
  root = folder.at('prompts')
  for i in range(12):
    (root / f'{i}.json').write_text('{}')
  found = folder.thumbnail().get_json()['folder']
  assert (found['kind'], found['count'], found['frames']) == ('files', 12, [])
  root = folder.at('burst')
  for i in range(8):
    (root / f'{i}.raw').write_bytes(b'\0' * 64)
  found = folder.thumbnail().get_json()['folder']
  # no decoder: nothing to go through
  assert (found['kind'], found['count'], found['format'], found['frames']) == ('sequence', 8, '.raw', [])


def test_a_decoder_that_fails_is_not_no_image(folder, monkeypatch):
  from backend import thumbnails
  root = folder.at('drive')
  for i in range(5):
    picture(root / f'{i}.png')

  def fails(path, size, **kwargs):
    raise thumbnails.DecodeFailed('raw', 'out of memory')
  monkeypatch.setattr(thumbnails, 'make_thumbnail', fails)
  response = folder.thumbnail()
  assert (response.status_code, response.get_json()['reason'], response.get_json()['folder']['count']) == (422, 'thumbnail_failed', 5)


def test_the_viewers_files_are_spread_over_the_folder(tmp_path, monkeypatch):
  from backend import files as backend_files
  from backend.inputs import folders as input_folders
  monkeypatch.setattr(backend_files, 'is_readable', lambda path: True)
  for camera in ('cam0', 'cam1'):
    (tmp_path / camera).mkdir()
    for i in range(300):
      (tmp_path / camera / f'{i}.png').write_bytes(b'')
  (tmp_path / 'notes.txt').write_text('hello')
  names, truncated = input_folders.files(input_folders.Disk(str(tmp_path)), 1000)
  assert len(names) == 601 and not truncated and names[:4] == [('notes.txt', 5), ('cam0/0.png', None), ('cam0/1.png', None), ('cam0/2.png', None)]
  names, truncated = input_folders.files(input_folders.Disk(str(tmp_path)), 101)
  names = [name for name, _ in names]
  assert truncated and len(names) == 101
  assert sum(name.startswith('cam0/') for name in names) == sum(name.startswith('cam1/') for name in names) == 50
  assert {'cam0/0.png', 'cam0/299.png', 'cam1/299.png'} <= set(names)


def test_what_runs_say_of_a_folder_is_cleaned():
  from backend.inputs.previews import clean_folder
  assert clean_folder(json.dumps({"kind": "sequence", "count": 240, "each": 0, "format": ".png", "evil": "<script>"})) == {
    "kind": "sequence", "count": 240, "format": ".png", "frames": []}
  assert clean_folder(json.dumps({"kind": "cameras", "count": 4, "each": 10 ** 12, "truncated": True}))["each"] == 10 ** 7
  for wrong in (None, '', 'x', '[]', '{}', '{"kind": "sequence"}', '{"kind": "bomb", "count": 1}', '{"kind": "sequence", "count": "1"}',
                '{"kind": "sequence", "count": true}', '{"kind": ["sequence"], "count": 1}', json.dumps({"kind": "sequence", "count": 1, "x": "y" * 2000})):
    assert clean_folder(wrong) is None, wrong


def test_warming_makes_what_the_tile_asks(folder):
  from backend.inputs import folders as input_folders
  root = folder.at('rig')
  for cam in ('left', 'right'):
    for i in range(3):
      picture(root / cam / f'{i}.png')
  input_folders.warm(str(root))
  made = len(folder.decoded)
  assert made and folder.thumbnail().status_code == 200 and len(folder.decoded) == made
