"""
Zip archives written while they are sent, e.g. exports downloaded as a zip (backend/api/export_zip.py): nothing on
the server's disk, and in memory only what was written since the bytes were last taken (a chunk of a file).

The standard library's zipfile writes to streams it can't seek: each entry's sizes and CRC come after its data (a
"data descriptor"), and the central directory at the end. Entries are stored as they are, except text (the reports,
logs, CSV), which is compressed: images and videos already are, and compressing them again costs time for nothing.
Entries of unknown size, or near 4 GB, are ZIP64; archives above 4 GB or 65,535 entries too (allowZip64).
"""
import io
import time
import zipfile
from typing import Iterable, Iterator, Optional

# compressed with DEFLATE: what compresses well and is small next to the media
TEXT = ('.csv', '.json', '.jsonl', '.txt', '.log', '.html', '.htm', '.url', '.xml', '.yaml', '.yml', '.md', '.tsv', '.svg')
# entries above this size are ZIP64 from their start: an entry can't become one once its header is sent
ZIP64_FROM = 2 ** 31


class _Sink(io.RawIOBase):
  """What zipfile writes, until taken. Not seekable: zipfile then writes data descriptors"""
  def __init__(self):
    super().__init__()
    self._chunks = []

  def writable(self):
    return True

  def write(self, data):
    self._chunks.append(bytes(data))
    return len(data)

  def take(self) -> bytes:
    data = b''.join(self._chunks)
    self._chunks.clear()
    return data


class ZipStream:
  """
  A zip archive, written entry after entry: each `write_*` is a generator of the archive's bytes, to send as they come.
  `close()` returns the end of the archive. An entry whose bytes fail midway (an error from `chunks`, e.g. a storage
  that stops answering, or a deadline) isn't in the central directory: unzip tools don't list it. Its bytes sent so far
  stay in the archive, unreferenced.
  """
  def __init__(self, date_time: Optional[tuple] = None):
    self._sink = _Sink()
    self._zip = zipfile.ZipFile(self._sink, 'w', allowZip64=True)
    self.date_time = date_time or time.localtime()[:6]

  def _info(self, name: str, size: Optional[int]) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, self.date_time)
    # rw-r--r--, else some tools extract files nobody can read
    info.external_attr = 0o644 << 16
    info.compress_type = zipfile.ZIP_DEFLATED if name.lower().endswith(TEXT) else zipfile.ZIP_STORED
    if size is not None:
      info.file_size = size
    return info

  def write_chunks(self, name: str, chunks: Iterable[bytes], size: Optional[int] = None) -> Iterator[bytes]:
    """An entry with these bytes. `size`, if known, avoids ZIP64 for small files. What `chunks` raises drops the entry"""
    info = self._info(name, size)
    entry = self._zip.open(info, 'w', force_zip64=size is None or size >= ZIP64_FROM)
    try:
      for chunk in chunks:
        entry.write(chunk)
        if data := self._sink.take():
          yield data
    except BaseException:
      # closing writes the entry's data descriptor (the stream can't seek back), then lists it: we unlist it
      entry.close()
      self._zip.filelist.remove(info)
      self._zip.NameToInfo.pop(name, None)
      # its descriptor goes with the next bytes taken: no yield here, the generator may be closing (GeneratorExit)
      raise
    entry.close()
    if data := self._sink.take():
      yield data

  def write_bytes(self, name: str, data: bytes) -> Iterator[bytes]:
    return self.write_chunks(name, [data], size=len(data))

  def close(self) -> bytes:
    """The central directory: the archive's end"""
    self._zip.close()
    return self._sink.take()
