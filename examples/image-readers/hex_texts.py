"""
Images as texts: a line per pixel, row after row, with the hexadecimal values of its channels separated by spaces, then a
footer that says what they are:
  3f2 1a 0x3FF
  ...
  # width=4096 height=3072 channels=3 dtype=uint16 pattern=GRBG bit_depth=10
Values can have any number of digits, in any case, with or without 0x. Change read_footer() for yours.

There's a line per pixel, so 200 megapixels are 1 GB of text. It's read once, by chunks cut at the ends of lines, parsed
with numpy in a few threads: little memory, and about ten times faster than a loop over the lines.
"""
import os
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EXTENSIONS = {'.hex'}
# Each thread needs about 20 times this in memory
CHUNK_BYTES = 4 * 1024 ** 2
FOOTER_BYTES = 64 * 1024
THREADS = min(4, os.cpu_count() or 1)


def open_image(path):
  image = HexImage(path)
  return image, image.info


def read_footer(tail):
  """(what the footer says, its size in bytes), from the end of the file"""
  start = tail.find(b'#')
  if start < 0:
    raise ValueError("The file has no footer: is it complete?")
  info = dict(item.split('=', 1) for item in tail[start + 1:].decode().split())
  return {key: int(value) if value.isdigit() else value for key, value in info.items()}, len(tail) - start


class HexImage:
  """What `open_image` returns: a shape, a dtype, and the values by bands of rows (qaboard/images.py)"""
  def __init__(self, path):
    import numpy as np
    self.path = Path(path)
    with open(path, 'rb') as file:
      size = file.seek(0, os.SEEK_END)
      file.seek(max(0, size - FOOTER_BYTES))
      self.info, footer_bytes = read_footer(file.read())
    self.text_bytes = size - footer_bytes
    self.channels = self.info.get('channels', 1)
    self.dtype = np.dtype(self.info['dtype'])
    self.shape = (self.info['height'], self.info['width'], *([self.channels] if self.channels > 1 else []))

  def bands(self):
    import numpy as np
    width = self.shape[1]
    kept, kept_pixels = [], 0
    for pixels in self._parsed():
      kept.append(pixels)
      kept_pixels += len(pixels)
      if kept_pixels >= width:
        pixels = np.concatenate(kept)
        rows = len(pixels) // width
        yield pixels[:rows * width].reshape(rows, *self.shape[1:])
        kept, kept_pixels = [pixels[rows * width:]], len(pixels) - rows * width
    if kept_pixels:
      raise ValueError(f"{self.path.name} ends in the middle of a row: it has fewer or more pixels than its footer says")

  def _parsed(self):
    """The pixels of each chunk, in order"""
    with ThreadPoolExecutor(THREADS) as pool:
      waiting = deque()
      try:
        for chunk in self._chunks():
          waiting.append(pool.submit(parse, chunk, self.channels, self.dtype))
          if len(waiting) > THREADS:
            yield waiting.popleft().result()
        while waiting:
          yield waiting.popleft().result()
      finally:
        for future in waiting:
          future.cancel()

  def _chunks(self):
    """The text, cut at the ends of lines"""
    rest, left = b'', self.text_bytes
    with open(self.path, 'rb', buffering=0) as file:
      while left:
        data = file.read(min(CHUNK_BYTES, left))
        if not data:
          raise ValueError(f"{self.path.name} was cut while we read it")
        left -= len(data)
        data = rest + data
        end = data.rfind(b'\n') + 1
        if end:
          yield data[:end]
        rest = data[end:]
    if rest.strip():
      yield rest + b'\n'


def _digits_table():
  """What each byte is: the value of a digit, or a separator, the end of a line, the x of 0x, or something else"""
  import numpy as np
  table = np.full(256, OTHER, dtype=np.uint8)
  for digit in range(16):
    table[[ord(f'{digit:x}'), ord(f'{digit:X}')]] = digit
  table[list(b' \t\r')], table[ord('\n')], table[list(b'xX')] = SPACE, END, PREFIX
  return table

SPACE, END, PREFIX, OTHER = 16, 17, 18, 19


def parse(text, channels, dtype):
  """The pixels of complete lines: an array of (pixels,) or (pixels, channels). Raises if a line doesn't have `channels` values"""
  import numpy as np
  codes = _digits_table().take(np.frombuffer(text, dtype=np.uint8))
  values = _parse_same_lines(codes, channels, dtype)
  if values is None:
    values = _parse_any_lines(codes, channels, dtype)
  return values if channels == 1 else values.reshape(-1, channels)


def _parse_same_lines(codes, channels, dtype):
  """A shortcut, several times faster, for when all these lines have their values at the same places. Else None"""
  import numpy as np
  length = int((codes[:4096] == END).argmax()) + 1
  if length == 1 or len(codes) % length:
    return None
  lines = codes.reshape(-1, length)
  # a digit, or not, in each column: the same in all lines
  is_digit = lines[0] < 16
  if (lines[0] >= PREFIX).any() or (lines[:, ~is_digit] != lines[0, ~is_digit]).any() or (lines[:, is_digit] >= 16).any():
    return None
  starts = np.flatnonzero(is_digit & ~np.r_[False, is_digit[:-1]])
  ends = np.flatnonzero(is_digit & ~np.r_[is_digit[1:], False]) + 1
  if len(starts) != channels or (ends - starts > 2 * dtype.itemsize).any():
    return None
  values = np.zeros((len(lines), channels), dtype=dtype)
  for channel, (start, end) in enumerate(zip(starts, ends)):
    for column in range(start, end):
      values[:, channel] = (values[:, channel] << 4) | lines[:, column]
  return values.reshape(-1)


def _parse_any_lines(codes, channels, dtype):
  import numpy as np
  if (codes == PREFIX).any():
    # 0x: neither the 0 nor the x are digits of the value
    x = np.flatnonzero(codes == PREFIX)
    if x[0] == 0 or x[-1] == len(codes) - 1 or (codes[x - 1] != 0).any() or (codes[x + 1] >= 16).any() or (codes[x[x > 1] - 2] < 16).any():
      raise ValueError("An x that isn't in the 0x before a value")
    codes[x] = codes[x - 1] = SPACE
  if (codes == OTHER).any():
    raise ValueError("Something in the lines isn't an hexadecimal value")
  is_digit = codes < 16
  # where values start and end: the changes between digits and the rest. The text ends with an end of line
  changes = np.flatnonzero(is_digit[1:] != is_digit[:-1]) + 1
  if is_digit[0]:
    changes = np.r_[0, changes]
  starts, ends = changes[::2], changes[1::2]
  if not len(starts):
    return np.empty(0, dtype=dtype) # empty lines at the end
  # Each line has its values, so that a missing one is an error, not pixels shifted after it
  lines = np.flatnonzero(codes == END)
  lines = lines[:np.searchsorted(lines, ends[-1]) + 1] # without the empty lines at the end
  if len(starts) != len(lines) * channels or (ends[channels - 1::channels] > lines).any() or (starts[channels::channels] < lines[:-1]).any():
    raise ValueError(f"A line doesn't have {channels} value{'s' if channels > 1 else ''}")
  lengths = ends - starts
  longest = int(lengths.max(initial=0))
  values = np.zeros(len(starts), dtype=dtype)
  for i in range(longest):
    # the i-th digit from the right, of the values that have as many
    at = ends - 1 - i
    digits = codes.take(at, mode='clip')
    if i:
      digits *= lengths > i
    if i < 2 * dtype.itemsize:
      values |= digits.astype(dtype) << dtype.type(4 * i)
    elif digits.any():
      raise ValueError(f"A value doesn't fit in {dtype}")
  return values
