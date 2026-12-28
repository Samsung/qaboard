"""The inputs' dates (backend/input_dates.py): what's read from metadata, EXIF and files, and the filters' days"""
import datetime
import os

import pytest

from backend import input_dates as dates
from backend.input_collections import CollectionError


@pytest.mark.parametrize('value, expected', [
  ('2025-03-12', (2025, 3, 12)),
  ('2025:03:12 23:30:05', (2025, 3, 12, 23, 30, 5)),
  (b'2025:03:12 23:30:05\0', (2025, 3, 12, 23, 30, 5)),
  # the clock's time there: its time zone doesn't move it to another day
  ('2025-03-12T23:30:05.123+02:00', (2025, 3, 12, 23, 30, 5)),
  ('2025-03-12T23:30Z', (2025, 3, 12, 23, 30)),
  ('0000:00:00 00:00:00', None), ('2025-02-31', None), ('12/03/2025', None), ('night', None), ('', None), (20250312, None), (None, None),
])
def test_dates_are_read_as_the_clock_said(value, expected):
  assert dates.parse_date(value) == (datetime.datetime(*expected) if expected else None)


def test_the_metadata_says_when_an_input_was_recorded():
  day = datetime.datetime(2025, 3, 12)
  for key in ('recorded_at', 'Recorded At', 'recordedAt', 'capture-date', 'DateTimeOriginal', 'date'):
    assert dates.date_of_metadata({"iso": 100, key: "2025-03-12"}) == day
  # the most precise name first, and names that aren't dates are skipped
  assert dates.date_of_metadata({"date": "2024-01-01", "recorded_at": "2025-03-12"}) == day
  assert dates.date_of_metadata({"recorded_at": "unknown", "date": "2025-03-12"}) == day
  assert dates.date_of_metadata({"update": "2025-03-12"}) is None
  assert dates.date_of_metadata(None) is None


def photo(path, as_bytes=False, **tags):
  from PIL import Image
  exif = Image.Exif()
  exif[271] = 'A camera'  # Pillow's PNGs leave out EXIF that only has the dates' part
  if 'changed' in tags:
    exif[306] = tags['changed']
  ifd = exif.get_ifd(0x8769)
  if 'original' in tags:
    ifd[36867] = tags['original']
  if 'digitized' in tags:
    ifd[36868] = tags['digitized']
  Image.new('RGB', (8, 8)).save(path, exif=exif.tobytes() if as_bytes else exif)  # Pillow's TIFFs need bytes
  return str(path)


def test_exif_dates(tmp_path, monkeypatch):
  from PIL import Image
  taken = datetime.datetime(2024, 12, 20, 8, 30)
  for extension in ('jpg', 'png', 'tiff', 'webp'):
    assert dates.date_of_exif(photo(tmp_path / f'a.{extension}', as_bytes=extension == 'tiff', original='2024:12:20 08:30:00', digitized='2025:01:01 00:00:00')) == taken, extension
  assert dates.date_of_exif(photo(tmp_path / 'scan.jpg', digitized='2024:12:20 08:30:00')) == taken
  # without EXIF, a big PNG isn't decoded to look for some
  from PIL import PngImagePlugin
  monkeypatch.setattr(PngImagePlugin.PngImageFile, 'load', lambda self: pytest.fail("decoded"))
  assert dates.date_of_exif(photo(tmp_path / 'none.jpg')) is None
  Image.new('RGB', (8, 8)).save(tmp_path / 'none.png')
  assert dates.date_of_exif(str(tmp_path / 'none.png')) is None
  # edited then: not when it was taken
  assert dates.date_of_exif(photo(tmp_path / 'edited.jpg', changed='2025:01:01 00:00:00')) is None
  (tmp_path / 'a.raw').write_bytes(os.urandom(2000))
  (tmp_path / 'empty.jpg').write_bytes(b'')
  truncated = (tmp_path / 'a.jpg').read_bytes()[:60]
  (tmp_path / 'truncated.jpg').write_bytes(truncated)
  for name in ('a.raw', 'empty.jpg', 'truncated.jpg'):
    assert dates.date_of_exif(str(tmp_path / name)) is None
  # not the same as "no date": what we knew is kept
  with pytest.raises(OSError):
    dates.date_of_exif(str(tmp_path / 'gone.jpg'))


def test_when_a_file_was_created(tmp_path):
  import subprocess
  import sys
  import time
  path = tmp_path / 'é.raw'
  path.write_bytes(b'raw')
  born = dates.birth_time(str(path), os.stat(path))
  if born is None:
    pytest.skip("this file system doesn't say")
  assert abs(born - time.time()) < 60
  if sys.platform == 'linux':
    assert int(born) == int(subprocess.check_output(['stat', '-c', '%W', str(path)]))
  # not changed with the modification time
  os.utime(path, (1_700_000_000, 1_700_000_000))
  assert dates.birth_time(str(path), os.stat(path)) == born
  assert dates.birth_time(str(tmp_path / 'gone.raw'), os.stat(path)) is None or sys.platform != 'linux'


def test_a_folder_has_the_dates_of_its_first_image(tmp_path, monkeypatch):
  photo(tmp_path / '2.jpg'), photo(tmp_path / '1.jpg')
  os.utime(tmp_path / '1.jpg', (1_700_000_000, 1_700_000_000))
  located = dates.locate(str(tmp_path))
  assert (located.path, located.is_cover) == (str(tmp_path / '1.jpg'), True)
  assert located.modified == datetime.datetime(2023, 11, 14, 22, 13, 20)
  assert dates.locate(str(tmp_path / 'gone.jpg')) is None
  # copied here now, modified then: made then at the latest
  assert located.created == located.modified
  # the other way around: edited since
  now = datetime.datetime(2026, 1, 1)
  born = datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc).timestamp()
  monkeypatch.setattr(dates, 'birth_time', lambda path, stat: born)
  os.utime(tmp_path / '1.jpg', (now.timestamp(), now.timestamp()))
  assert dates.locate(str(tmp_path / '1.jpg')).created == datetime.datetime(2025, 1, 1)
  # a file system that doesn't say
  monkeypatch.setattr(dates, 'birth_time', lambda path, stat: None)
  located = dates.locate(str(tmp_path / '1.jpg'))
  assert located.created == located.modified
  # a lost modification time isn't 1970
  os.utime(tmp_path / '1.jpg', (0, 0))
  assert dates.locate(str(tmp_path / '1.jpg')).modified is None


def test_days():
  assert dates.clean_days('', 'recorded') is None and dates.clean_days('..', 'recorded') is None
  assert dates.clean_days('2025-03-01..2025-03-31', 'recorded') == ['2025-03-01', '2025-03-31']
  assert dates.clean_days('2025-03-31..2025-03-01', 'recorded') == ['2025-03-01', '2025-03-31']
  assert dates.clean_days('2025-03-01..', 'recorded') == ['2025-03-01', None]
  assert dates.clean_days('..2025-03-01', 'recorded') == [None, '2025-03-01']
  assert dates.clean_days('2025-03-01', 'recorded') == ['2025-03-01', '2025-03-01']
  for wrong in ('march', '2025-03', '2025-02-30', '20250301', '2025-03-01...2025-03-02', "2025-03-01'--", '0001-01-01'):
    with pytest.raises(CollectionError):
      dates.clean_days(wrong, 'recorded')


def test_the_days_of_modification_times_are_the_time_zones():
  days = ['2025-03-01', '2025-03-30']
  assert dates.bounds('recorded', days, 'Europe/Paris') == ('2025-03-01 00:00:00', '2025-03-31 00:00:00')
  # daylight saving time started on the 30th
  assert dates.bounds('modified', days, 'Europe/Paris') == ('2025-02-28 23:00:00', '2025-03-30 22:00:00')
  assert dates.bounds('modified', [None, '2025-03-30'], 'UTC') == (None, '2025-03-31 00:00:00')
  assert dates.clean_timezone(None) == 'UTC'
  assert dates.clean_timezone('America/Argentina/Buenos_Aires') == 'America/Argentina/Buenos_Aires'
  # what browsers say in India: an old name, which Debian's time zones don't have
  assert dates.clean_timezone('Asia/Calcutta') == 'Asia/Calcutta'
  for wrong in ('Mars/Olympus', '../etc/passwd', 'localtime', "UTC'"):
    with pytest.raises(CollectionError):
      dates.clean_timezone(wrong)
