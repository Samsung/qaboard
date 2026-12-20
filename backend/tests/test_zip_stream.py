"""backend/zip_stream.py: zips sent while they're written, valid whatever fails midway"""
import io
import zipfile

import pytest

from backend.zip_stream import ZipStream


def test_zips_are_sent_while_they_are_written():
  archive = ZipStream()
  sent = list(archive.write_chunks('big.bin', (b'x' * 1024 * 1024 for _ in range(3)), size=3 * 1024 * 1024))
  # chunk after chunk, not all at the end
  assert len(sent) >= 3 and sum(map(len, sent)) > 3 * 1024 * 1024
  # unknown size: ZIP64
  sent += list(archive.write_chunks('unknown.txt', [b'a,b\n' * 100]))
  sent.append(archive.close())
  read = zipfile.ZipFile(io.BytesIO(b''.join(sent)))
  assert read.testzip() is None and read.namelist() == ['big.bin', 'unknown.txt']
  assert read.read('unknown.txt') == b'a,b\n' * 100 and read.getinfo('unknown.txt').compress_type == zipfile.ZIP_DEFLATED
  assert read.getinfo('big.bin').compress_type == zipfile.ZIP_STORED


@pytest.mark.parametrize('size', [100, None])
def test_entries_that_fail_midway_arent_listed(size):
  """A storage that stops answering, a deadline: the entry isn't in the zip, not even truncated, and the zip goes on"""
  archive = ZipStream()
  sent = list(archive.write_bytes('first.txt', b'first'))
  def failing():
    yield b'partial'
    raise OSError('the disk went away')
  with pytest.raises(OSError):
    for chunk in archive.write_chunks('failed.bin', failing(), size=size):
      sent.append(chunk)
  sent += list(archive.write_bytes('after.txt', b'after'))
  sent.append(archive.close())
  read = zipfile.ZipFile(io.BytesIO(b''.join(sent)))
  assert read.testzip() is None and read.namelist() == ['first.txt', 'after.txt']
  assert read.read('after.txt') == b'after'


def test_an_entry_can_fail_last():
  """The zip's end comes right after the failed entry: valid too"""
  archive = ZipStream()
  sent = []
  def failing():
    yield b'x' * 1000
    raise TimeoutError()
  with pytest.raises(TimeoutError):
    for chunk in archive.write_chunks('failed.bin', failing(), size=5000):
      sent.append(chunk)
  sent.append(archive.close())
  read = zipfile.ZipFile(io.BytesIO(b''.join(sent)))
  assert read.testzip() is None and read.namelist() == []
