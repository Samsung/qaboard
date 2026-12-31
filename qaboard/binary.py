"""
Binary files that say nothing of themselves: dumps of C matrices, arrays of structs, buffers. What they may be, and what
changed between two of them, for `look_at_output` and `compare_files` of `qa mcp` (qaboard/evidence/binaries.py).
Comparisons are in qaboard/binary_diff.py.

The web app's viewer computes the same in browsers (webapp/src/viewers/binary/): layouts are the same texts, guesses and
verdicts the same answers, both tested on tests/fixtures/binary/. guess.js explains how guesses are made. Change both.

A layout says how bytes are read as numbers, and numbers as an image:
  <type>[be] [<width>x<height>[x<channels>]] [+<bytes to skip>] [stride=<bytes per row>] [<colors>] [planar] [transpose] [flip]
e.g. `uint16 640x480 +32`, `raw10 4000x3000 rggb`, `float32be 512x512x3 planar`, `uint8 1920x1080 nv12`.
"""
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np


# ---------------------------------------------------------------------------- layouts

@dataclass(frozen=True)
class DType:
  size: float
  kind: str                                 # numpy's, in little endian
  packed: Optional[Tuple[int, int]] = None  # (pixels, bytes) of a group
  range: Optional[Tuple[float, float]] = None

  @property
  def is_float(self) -> bool:
    return self.kind.startswith('f')


DTYPES: Dict[str, DType] = {
  'uint8': DType(1, 'u1', range=(0, 255)), 'int8': DType(1, 'i1', range=(-128, 127)),
  'uint16': DType(2, 'u2', range=(0, 65535)), 'int16': DType(2, 'i2', range=(-32768, 32767)),
  'uint32': DType(4, 'u4'), 'int32': DType(4, 'i4'), 'uint64': DType(8, 'u8'), 'int64': DType(8, 'i8'),
  'float16': DType(2, 'f2'), 'bfloat16': DType(2, 'f2b'), 'float32': DType(4, 'f4'), 'float64': DType(8, 'f8'),
  'raw10': DType(1.25, 'u2', (4, 5), (0, 1023)), 'raw12': DType(1.5, 'u2', (2, 3), (0, 4095)),
}
ALIASES = {
  'u8': 'uint8', 'byte': 'uint8', 'uchar': 'uint8', 'i8': 'int8', 's8': 'int8', 'char': 'int8',
  'u16': 'uint16', 'ushort': 'uint16', 'i16': 'int16', 's16': 'int16', 'short': 'int16',
  'u32': 'uint32', 'uint': 'uint32', 'i32': 'int32', 's32': 'int32', 'int': 'int32',
  'u64': 'uint64', 'i64': 'int64', 's64': 'int64',
  'f16': 'float16', 'half': 'float16', 'bf16': 'bfloat16', 'f32': 'float32', 'float': 'float32', 'f64': 'float64', 'double': 'float64',
  'mipi10': 'raw10', 'mipi12': 'raw12',
}
CHANNELS = {'rgb': 3, 'bgr': 3, 'rgba': 4, 'bgra': 4}
MOSAICS = ('rggb', 'bggr', 'grbg', 'gbrg')
YUV = {'nv12': 1.5, 'nv21': 1.5, 'i420': 1.5, 'yuyv': 2.0, 'uyvy': 2.0}
COLORS = (*CHANNELS, *MOSAICS, *YUV)


class LayoutError(ValueError):
  """A layout, or a struct, that isn't understood: says which word"""


@dataclass(frozen=True)
class Layout:
  dtype: str
  big: bool = False
  offset: int = 0
  width: Optional[int] = None
  height: Optional[int] = None
  channels: int = 1
  stride: Optional[int] = None
  colors: Optional[str] = None
  planar: bool = False
  transpose: bool = False
  flip: bool = False

  @property
  def natural_stride(self) -> int:
    dtype, width = DTYPES[self.dtype], self.width or 0
    if dtype.packed:
      return -(-width // dtype.packed[0]) * dtype.packed[1]
    if YUV.get(self.colors or '') == 2:
      return 4 * -(-width // 2)
    return int(width * dtype.size * (1 if self.planar else self.channels))

  @property
  def row_bytes(self) -> int:
    return self.stride or self.natural_stride

  @property
  def frame_bytes(self) -> int:
    height = self.height or 0
    rows = self.row_bytes * height
    if YUV.get(self.colors or '') == 1.5:
      return rows + 2 * -(-self.row_bytes // 2) * -(-height // 2)
    return rows * (self.channels if self.planar else 1)

  def frames(self, size: int) -> int:
    """How many whole images the file has after its header"""
    return max(0, size - self.offset) // self.frame_bytes if self.frame_bytes else 0

  def __str__(self) -> str:
    size = f"{self.width}x{self.height}" + (f"x{self.channels}" if self.channels > 1 and self.colors not in CHANNELS else '') if self.width and self.height else ''
    return ' '.join(word for word in (
      f"{self.dtype}{'be' if self.big else ''}", size, f"+{self.offset}" if self.offset > 0 else '', f"stride={self.stride}" if self.stride else '',
      self.colors, 'planar' if self.planar else '', 'transpose' if self.transpose else '', 'flip' if self.flip else '') if word)


NUMBER = r'(0x[0-9a-f]+|[0-9]+)'


def dtype_of(word: str) -> Optional[Tuple[str, bool]]:
  if word in DTYPES or word in ALIASES:  # double ends with "le"
    return ALIASES.get(word, word), False
  match = re.fullmatch(r'(.*?)[-_]?(le|be)?', word)
  assert match
  name = match[1] if match[1] in DTYPES else ALIASES.get(match[1])
  return (name, match[2] == 'be') if name else None


def parse_layout(text: str) -> Layout:
  """A layout from its text. Raises a LayoutError"""
  values: Dict[str, Any] = {}
  channels: Optional[int] = None
  for word in (word for word in re.split(r'[\s,]+', str(text or '').strip().lower()) if word):
    number = lambda digits: int(digits, 16 if digits.startswith('0x') else 10)
    kind = dtype_of(word)
    if kind:
      values.update(dtype=kind[0], big=kind[1] or values.get('big', False))
    elif word in ('be', 'big', 'le', 'little'):
      values['big'] = word in ('be', 'big')
    elif match := re.fullmatch(r'([0-9]+)[x×]([0-9]+)(?:[x×]([0-9]+))?', word):
      values.update(width=int(match[1]), height=int(match[2]))
      if match[3]:
        channels = int(match[3])
    elif match := re.fullmatch(rf'(?:\+|offset=|skip=){NUMBER}', word):
      values['offset'] = number(match[1])
    elif match := re.fullmatch(rf'stride={NUMBER}', word):
      values['stride'] = number(match[1])
    elif word in COLORS:
      values['colors'] = word
    elif word in ('planar', 'transpose', 'flip'):
      values[word] = True
    else:
      raise LayoutError(f"“{word}” isn't a type, a size like 640x480, a number of bytes to skip like +32, or a color order")
  if 'dtype' not in values:
    raise LayoutError('Which type are the numbers? For example uint16 or float32')
  if 0 in (values.get('width'), values.get('height'), channels):
    raise LayoutError('The image is empty')
  colors = values.get('colors')
  wanted = CHANNELS.get(colors or '')
  if wanted and channels and channels != wanted:
    raise LayoutError(f"{colors} has {wanted} channels, not {channels}")
  if (colors in MOSAICS or colors in YUV) and (channels or 1) > 1:
    raise LayoutError(f"{colors} has one value per pixel, not {channels}")
  channels = wanted or channels or 1
  if channels > 64:
    raise LayoutError('At most 64 channels')
  dtype = DTYPES[values['dtype']]
  if colors in YUV and values['dtype'] != 'uint8':
    raise LayoutError(f"{colors} is read as uint8")
  if dtype.packed and (channels > 1 or values.get('planar')):
    raise LayoutError(f"{values['dtype']} has one value per pixel")
  if channels == 1:
    values['planar'] = False
  if dtype.size == 1 or dtype.packed:
    values['big'] = False
  layout = Layout(**values, channels=channels)
  if layout.stride is not None and layout.width and layout.stride < layout.natural_stride:
    raise LayoutError(f"A row has {layout.natural_stride} bytes: the stride can't be less")
  return layout


def as_bytes(content: Any) -> np.ndarray:
  return content if isinstance(content, np.ndarray) else np.frombuffer(content, np.uint8)


def unpack(content: np.ndarray, dtype: str) -> np.ndarray:
  """MIPI CSI-2's packing: the high bits of each pixel of the group, then a byte with their low bits"""
  pixels, size = DTYPES[dtype].packed or (1, 1)
  groups = content[:len(content) // size * size].reshape(-1, size).astype(np.uint16)
  bits = 8 // pixels
  low = groups[:, -1:] >> (bits * np.arange(pixels, dtype=np.uint16))
  return ((groups[:, :-1] << bits) | (low & ((1 << bits) - 1))).reshape(-1)


def read_numbers(content: Any, dtype: str, big: bool = False) -> np.ndarray:
  """The numbers in bytes, in their own type"""
  content, info = as_bytes(content), DTYPES[dtype]
  if info.packed:
    return unpack(content, dtype)
  size = int(info.size)
  content = np.ascontiguousarray(content[:len(content) // size * size])
  if dtype == 'bfloat16':
    return (content.view('>u2' if big else '<u2').astype(np.uint32) << 16).view(np.float32)
  return content.view(('>' if big else '<') + info.kind)


def read_frame(content: Any, layout: Layout) -> np.ndarray:
  """An image, h x w x channels, from its bytes. YUV images: 3 channels, each pixel with its block's chroma. Missing bytes are zeros"""
  content = as_bytes(content)[:layout.frame_bytes]
  if len(content) < layout.frame_bytes:
    content = np.concatenate([content, np.zeros(layout.frame_bytes - len(content), np.uint8)])
  width, height, stride = layout.width or 0, layout.height or 0, layout.row_bytes
  if YUV.get(layout.colors or '') == 2:
    groups = content.reshape(height, stride)[:, :layout.natural_stride].reshape(height, -1, 4)
    y, u, v = ((0, 2), 1, 3) if layout.colors == 'yuyv' else ((1, 3), 0, 2)
    image = np.stack([groups[:, :, list(y)].reshape(height, -1), np.repeat(groups[:, :, u], 2, 1), np.repeat(groups[:, :, v], 2, 1)], 2)[:, :width]
  elif layout.colors in YUV:
    luma, chroma = content[:stride * height].reshape(height, stride)[:, :width], content[stride * height:]
    rows, half = -(-height // 2), -(-stride // 2)
    if layout.colors == 'i420':
      planes = chroma.reshape(2, rows, half)
      u, v = planes[0], planes[1]
    else:
      pairs = chroma.reshape(rows, half, 2)
      u, v = (pairs[:, :, 0], pairs[:, :, 1]) if layout.colors == 'nv12' else (pairs[:, :, 1], pairs[:, :, 0])
    image = np.stack([luma, *(np.repeat(np.repeat(plane, 2, 0), 2, 1)[:height, :width] for plane in (u, v))], 2)
  else:
    planes = layout.channels if layout.planar else 1
    rows = np.ascontiguousarray(content.reshape(height * planes, stride)[:, :layout.natural_stride])
    values = read_numbers(rows.reshape(-1), layout.dtype, layout.big).reshape(height * planes, -1)
    if layout.planar:
      image = np.moveaxis(values.reshape(planes, height, width), 0, 2)
    else:
      image = values[:, :width * layout.channels].reshape(height, width, layout.channels)
  if layout.flip:
    image = image[::-1]
  return np.swapaxes(image, 0, 1) if layout.transpose else image


def pixels_of(content: Any, layout: Layout) -> np.ndarray:
  """The frame as people look at it: 1, 3 or 4 channels, in the usual order. Mosaics as colors, without interpolation"""
  image = read_frame(content, layout)
  if layout.colors in YUV:
    y, u, v = (image[:, :, i].astype(np.float32) for i in range(3))
    u, v = u - 128, v - 128
    return np.clip(np.stack([y + 1.402 * v, y - 0.344136 * u - 0.714136 * v, y + 1.772 * u], 2) + 0.5, 0, 255).astype(np.uint8)
  if layout.colors in MOSAICS and min(image.shape[:2]) >= 2 and not (layout.transpose or layout.flip):
    height, width = (n // 2 * 2 for n in image.shape[:2])
    sites = {'r': [], 'g': [], 'b': []}  # type: Dict[str, List[np.ndarray]]
    for i, color in enumerate(layout.colors):
      sites[color].append(image[i // 2:height:2, i % 2:width:2, 0])
    greens = (sites['g'][0].astype(np.float64) + sites['g'][1]) / 2
    small = np.stack([sites['r'][0], greens.astype(image.dtype), sites['b'][0]], 2)
    return np.repeat(np.repeat(small, 2, 0), 2, 1)
  if layout.colors in ('bgr', 'bgra'):
    return image[:, :, [2, 1, 0, *range(3, layout.channels)]]
  return image if layout.channels in (1, 3, 4) else image[:, :, :1]


# ---------------------------------------------------------------------------- what bytes look like

# (offset, first bytes, name, kind): the table of webapp/src/viewers/binary/signatures.js
SIGNATURES: Tuple[Tuple[int, str, str, str], ...] = (
  (0, '7f454c46', 'ELF', 'program'),
  (0, '4d5a', 'Windows program (PE)', 'program'),
  (0, 'cffaedfe', 'Mach-O program', 'program'),
  (0, 'cefaedfe', 'Mach-O program', 'program'),
  (0, 'cafebabe000000', 'Mach-O universal program', 'program'),
  (0, 'cafebabe', 'Java class', 'program'),
  (0, '0061736d01000000', 'WebAssembly', 'program'),
  (0, '213c617263683e0a', 'Static library (ar)', 'program'),
  (0, '504b0304', 'ZIP', 'archive'),
  (0, '504b0506', 'ZIP (empty)', 'archive'),
  (0, '1f8b08', 'gzip', 'compressed'),
  (0, '28b52ffd', 'Zstandard', 'compressed'),
  (0, 'fd377a585a00', 'xz', 'compressed'),
  (0, '425a68??314159265359', 'bzip2', 'compressed'),
  (0, '04224d18', 'LZ4', 'compressed'),
  (0, '377abcaf271c', '7-Zip', 'archive'),
  (0, '526172211a07', 'RAR', 'archive'),
  (257, '7573746172', 'tar', 'archive'),
  (0, '89504e470d0a1a0a', 'PNG', 'image'),
  (0, 'ffd8ff', 'JPEG', 'image'),
  (0, '474946383961', 'GIF', 'image'),
  (0, '474946383761', 'GIF', 'image'),
  (0, '424d????????00000000', 'BMP', 'image'),
  (0, '49492a00', 'TIFF', 'image'),
  (0, '4d4d002a', 'TIFF', 'image'),
  (0, '49492b00', 'BigTIFF', 'image'),
  (0, '52494646????????57454250', 'WebP', 'image'),
  (0, '762f3101', 'OpenEXR', 'image'),
  (0, '0000000c4a584c200d0a870a', 'JPEG XL', 'image'),
  (0, '0000000c6a5020200d0a870a', 'JPEG 2000', 'image'),
  (0, '38425053', 'Photoshop', 'image'),
  (0, '52494646????????57415645', 'WAV', 'audio'),
  (0, '664c6143', 'FLAC', 'audio'),
  (0, '4f676753', 'Ogg', 'audio'),
  (0, '494433', 'MP3', 'audio'),
  (0, '52494646????????41564920', 'AVI', 'video'),
  (4, '66747970', 'MP4', 'video'),
  (0, '1a45dfa3', 'Matroska or WebM', 'video'),
  (0, '0000000167', 'H.264 stream', 'video'),
  (0, '000000014001', 'H.265 stream', 'video'),
  (0, '444b4946', 'IVF video', 'video'),
  (0, '59555634', 'YUV4MPEG video', 'video'),
  (0, '47475546', 'GGUF model', 'model'),
  (4, '54464c33', 'TensorFlow Lite model', 'model'),
  (0, '894844460d0a1a0a', 'HDF5', 'data'),
  (0, '934e554d5059', 'NumPy array', 'data'),
  (0, '43444601', 'NetCDF', 'data'),
  (0, '43444602', 'NetCDF', 'data'),
  (0, '43444605', 'NetCDF', 'data'),
  (0, '50415231', 'Parquet', 'data'),
  (0, '4152524f5731', 'Arrow', 'data'),
  (0, '53514c69746520666f726d6174203300', 'SQLite database', 'data'),
  (0, '53494d504c4520203d', 'FITS', 'data'),
  (0, '4d41544c414220352e30', 'MATLAB file', 'data'),
  (0, '894d434150300d0a', 'MCAP recording', 'data'),
  (0, 'd4c3b2a1', 'pcap capture', 'data'),
  (0, 'a1b2c3d4', 'pcap capture', 'data'),
  (0, '0a0d0d0a', 'pcapng capture', 'data'),
  (0, '80049500000000', 'Python pickle', 'data'),
  (0, '255044462d', 'PDF', 'document'),
  (0, '27051956', 'U-Boot image', 'firmware'),
  (0, 'd00dfeed', 'Device tree', 'firmware'),
  (0, '68737173', 'SquashFS', 'firmware'),
  (0, '414e44524f494421', 'Android boot image', 'firmware'),
  (0, '3aff26ed', 'Android sparse image', 'firmware'),
  (0, '44445320', 'DDS texture', 'image'),
  (0, 'ab4b5458', 'KTX texture', 'image'),
  (0, '676c5446', 'glTF scene', 'data'),
  (0, '774f4632', 'WOFF2 font', 'document'),
  (0, '4f54544f', 'OpenType font', 'document'),
)
PATTERNS = [(offset, re.compile(b''.join(b'.' if byte == '??' else re.escape(bytes.fromhex(byte)) for byte in re.findall('..', text)), re.DOTALL), name, kind)
            for offset, text, name, kind in SIGNATURES]


def identify(head: bytes, size: Optional[int] = None) -> Optional[Tuple[str, str]]:
  """(name, kind) from a file's first bytes, or None"""
  size = len(head) if size is None else size
  word = lambda at: int.from_bytes(head[at:at + 4], 'little')
  if len(head) > 9 and head[8:10] == b'{"' and word(4) == 0 and 1 < word(0) <= size - 8:
    return 'safetensors model', 'model'
  for offset, pattern, name, kind in PATTERNS:
    if not pattern.match(head, offset):
      continue
    if head[:2] == b'MZ' and not (len(head) >= 64 and word(60) >= 64 and head[word(60):word(60) + 4] == b'PE\0\0'):
      continue
    return name, kind
  return None


def is_text(head: bytes) -> bool:
  if not head:
    return False
  if head[:2] in (b'\xff\xfe', b'\xfe\xff'):
    return True
  head = head[:64 * 1024]
  if 0 in head:
    return False
  odd = sum(head.count(byte) for byte in range(1, 32) if byte not in (9, 10, 12, 13, 27))
  return odd / len(head) <= 0.01 and head.decode('utf-8', 'replace')[:-1].count('\ufffd') / len(head) < 0.02


def entropy_of(content: Any) -> float:
  """In bits per byte: 0 when all are the same, 8 for noise, compressed and encrypted data"""
  counts = np.bincount(as_bytes(content), minlength=256)
  shares = counts[counts > 0] / max(1, counts.sum())
  return max(0.0, float(-(shares * np.log2(shares)).sum()))


# ---------------------------------------------------------------------------- guesses

HEAD, TAIL, WINDOW = 256 * 1024, 64 * 1024, 512 * 1024
# Floats first: at the same cost, bytes that make sense as floats are floats. Signs are decided after
TYPES = (('float32', False), ('float32', True), ('float64', False), ('float64', True), ('uint8', False), ('uint16', False), ('uint16', True), ('uint32', False), ('uint32', True))
SAMPLED, RANKED, HEADER = 8192, 64 * 1024, 4096


def window_of(size: int) -> Tuple[int, int]:
  """The part of the middle that guesses are made on"""
  if size <= WINDOW:
    return 0, size
  start = max(0, int((size / 2 - WINDOW / 2) // 4096) * 4096)
  return start, start + WINDOW


def round_half_up(value: float) -> int:
  return math.floor(value + 0.5)


def sampled(values: np.ndarray, most: int) -> np.ndarray:
  count = min(len(values), most)
  return values[np.arange(count) * len(values) // max(1, count)]


@dataclass
class Bits:
  mean: float
  lanes: List[float]


def bits_between(values: np.ndarray, lag: int, span: float = math.inf) -> Optional[Bits]:
  """The bits that differences take, between numbers `lag` apart, and for each of the `lag` numbers of a group"""
  pairs = len(values) - lag
  if pairs < 8:
    return None
  count = min(pairs, SAMPLED)
  at = lag + np.arange(count) * pairs // count
  with np.errstate(invalid='ignore', over='ignore'):
    steps = np.abs(values[at].astype(np.float64) - values[at - lag].astype(np.float64))
  used = (steps != 0) & ~np.isnan(steps)
  at, steps = at[used], steps[used]
  if len(at) < 8:
    return None
  bits = np.log2(1 + (np.minimum(steps, span - steps) if span < math.inf else steps))
  counts, sums = np.bincount(at % lag, minlength=lag), np.bincount(at % lag, bits, minlength=lag)
  return Bits(float(bits.mean()), [float(total / n) if n > 4 else 0.0 for total, n in zip(sums, counts)])


RANGES = {'float16': (2.0 ** -14, 4096.0), 'float32': (1e-12, 1e12), 'float64': (1e-30, 1e30)}


def sensible_share(values: np.ndarray, dtype: str) -> float:
  """The share of floats that make sense: neither 1e-37 nor 1e35. NaN and 0 do"""
  low, high = RANGES.get(dtype, RANGES['float32'])
  with np.errstate(invalid='ignore', over='ignore'):
    values = sampled(values, SAMPLED).astype(np.float64)
    values = values[values != 0]
    sizes = np.abs(values)
    sensible, missing = int(((sizes >= low) & (sizes <= high)).sum()), int(np.isnan(values).sum())
  return 0.0 if len(values) < 8 or missing > len(values) * 0.6 else (sensible + missing) / len(values)


@dataclass
class TypeRank:
  dtype: str
  big: bool
  lag: int
  bits: Dict[int, float]
  cost: float

  @property
  def is_float(self) -> bool:
    return DTYPES[self.dtype].is_float


def steps_of(content: np.ndarray, dtype: str, big: bool) -> np.ndarray:
  """Numbers whose differences count the steps between floats"""
  if not DTYPES[dtype].is_float:
    return read_numbers(content, dtype, big)
  wide = dtype == 'float64'
  top = 2.0 ** (63 if wide else 31)
  values = read_numbers(content, 'uint64' if wide else 'uint32', big).astype(np.float64)
  return np.where(values >= top, top - values, values)


def rank_types(content: np.ndarray) -> List[TypeRank]:
  """How well bytes read as each type, the best first. cost: bits per byte to say the next number"""
  ranked: List[TypeRank] = []
  for dtype, big in TYPES:
    info = DTYPES[dtype]
    size = int(info.size)
    if len(content) < 16 * size:
      continue
    part = content[:len(content) // size * size]
    if info.is_float and sensible_share(read_numbers(part, dtype, big), dtype) < 0.97:
      continue
    steps, bits = steps_of(part, dtype, big), {}
    for lag in (1, 2, 3, 4):
      found = bits_between(steps, lag, math.inf if info.is_float else 2.0 ** (8 * size))
      if not found:
        continue
      # one of the numbers of the group is noise and another isn't: they are the low and high halves of a larger number
      used = [lane for lane in found.lanes if lane > 0]
      if not used:
        continue
      halves = 2.2 if max(used) > 8 * size - 2.6 or (dtype == 'uint8' and lag % 2 == 0) else math.inf
      if max(used) - min(used) < halves:
        bits[lag] = found.mean
    best: Optional[int] = None
    for lag in bits:
      if best is None or bits[lag] < bits[best] - (0.5 if best == 1 else 0.3):
        best = lag
    if best is None:
      continue
    ranked.append(TypeRank(dtype if info.is_float else signed_type(part, dtype, big), big, best, bits, (bits[best] + 1) / size))

  def better(a: TypeRank, b: TypeRank) -> bool:
    if b.is_float and not a.is_float:
      return a.cost < 0.8 * b.cost
    if a.is_float and not b.is_float:
      return 0.8 * a.cost <= b.cost
    return a.cost < 0.98 * b.cost
  kept: List[TypeRank] = []
  for candidate in ranked:
    kept.insert(next((i for i, other in enumerate(kept) if better(candidate, other)), len(kept)), candidate)
  return kept


def spread_of(values: np.ndarray) -> float:
  sample = np.sort(sampled(values, 4096).astype(np.float64))
  return float(sample[int(0.995 * (len(sample) - 1))] - sample[int(0.005 * (len(sample) - 1))])


def signed_type(content: np.ndarray, dtype: str, big: bool) -> str:
  """uint16, int16 or float16? The one whose values stay close together"""
  signed = dtype.replace('uint', 'int')
  values = read_numbers(content, signed, big)
  if dtype == 'uint16':
    plain, n = values.astype(np.int64), len(values)
    negative, sizes = int((plain < 0).sum()), plain & 0x7fff
    # half floats of both signs: as integers, there would be large ones, negative and positive, and none in between
    if (0.05 * n < negative < 0.95 * n and int(((sizes > 0) & (sizes < 0x1000)).sum()) < 0.05 * n and int((sizes > 0x4c00).sum()) < 0.01 * n
        and sensible_share(read_numbers(content, 'float16', big), 'float16') > 0.97):
      return 'float16'
    # from 0 to 1, few under 1/64: as integers they'd stop at 15360, and leave out the dark half
    nonzero = plain[plain != 0]
    if len(nonzero) and not negative and 0x3800 < int(nonzero.max()) <= 0x3c00 and int((nonzero >= 0x2400).sum()) > 0.97 * len(nonzero):
      return 'float16'
  return signed if spread_of(values) < 0.7 * spread_of(read_numbers(content, dtype, big)) else dtype


def packed_type(content: np.ndarray) -> Optional[str]:
  """The last byte of each group has the low bits of its pixels: noise, next to bytes that aren't"""
  one = bits_between(content, 1, 256)
  def is_packed(period: int) -> bool:
    found = bits_between(content, period, 256)
    if not found or not one or one.mean < found.mean - 0.5:
      return False
    *others, last = found.lanes
    return last > max(others) + 1.2 and last > 4.4 and max(others) - min(others) < 0.8
  return 'raw10' if is_packed(5) else 'raw12' if is_packed(3) else None


LONGEST_ROW, POSITIONS = 26000, 320


@dataclass
class Rows:
  row: int
  strength: float
  near: Callable[[int], float]
  usually: float


def find_rows(numbers: np.ndarray, lag: int = 1) -> Optional[Rows]:
  """The number of values from a pixel to the one under it. strength: how much closer they are than any two pixels, from 0 to 1"""
  values = numbers.astype(np.float64)
  n = len(values)
  longest = min(LONGEST_ROW, n // 2)
  if longest < 24:
    return None
  def places(many: int) -> np.ndarray:
    count = min(many, n - longest)
    return longest + np.arange(count) * (n - longest) // count
  at = places(POSITIONS)
  with np.errstate(invalid='ignore', over='ignore'):
    steps = np.abs(values[at] - values[at - lag])
  steps = np.sort(steps[np.isfinite(steps)])
  if len(steps) < len(at) / 4:
    return None
  # differences are cut at a few times the usual one between neighbours: how far apart two objects are says nothing
  usual = steps[len(steps) // 2]
  if not usual > 0:
    usual = next((step for step in steps if step > 0), 0)
  if not usual > 0:
    return None
  most = 4 * usual

  def near_at(positions: np.ndarray, distances: np.ndarray) -> np.ndarray:
    here, there = values[positions][None, :], values[positions[None, :] - distances[:, None]]
    with np.errstate(invalid='ignore', over='ignore'):
      gaps = np.abs(here - there)
      # missing values: on both sides they are the same
      gaps = np.where(gaps < most, gaps, np.where(np.isnan(here) & np.isnan(there), 0, most))
    return gaps.sum(axis=1) / len(positions) / most

  count = longest // lag  # whole pixels only
  near = np.ones(count + 1)
  for start in range(1, count + 1, 2048):
    distances = np.arange(start, min(count + 1, start + 2048))
    near[distances] = near_at(at, distances * lag)
  usually = float(np.sort(near[1:])[count // 2])
  if not usually > 0.05:
    return None
  # pixels of the same row are close too: we look past them
  far = np.flatnonzero(near[1:count] >= 0.8 * usually)
  first = max(-(-8 // lag), int(far[0]) + 1 if len(far) else max(1, count))
  if first > count:
    return None
  more, measured = places(16384), {}  # type: Tuple[np.ndarray, Dict[int, float]]
  def measure(distance: int) -> float:
    if distance not in measured:
      measured[distance] = float(near_at(more, np.array([distance]))[0])
    return measured[distance]
  closely = lambda k: measure(k * lag) if first <= k <= count else 1.0
  def refined(around: int) -> int:
    best = around
    for k in range(around - 3, around + 4):
      if closely(k) < closely(best):
        best = k
    return best
  # few pixels told which distances are worth a better look
  closest = first + np.argsort(near[first:], kind='stable')[:24]
  row = int(closest[0])
  for k in closest:
    if closely(int(k)) < closely(row):
      row = int(k)
  row = refined(row)
  lowest = closely(row)
  # two rows below is close as well: the shortest distance that is
  for k in range(row // first, 1, -1):
    shorter = refined(round_half_up(row / k))
    if shorter >= first and abs(shorter * k - row) <= k / 2 and closely(shorter) <= lowest + 0.3 * (usually - lowest):
      row = shorter
      break
  return Rows(row * lag, 1 - closely(row) / usually, lambda distance: measure(distance) if 0 < distance <= longest else 1.0, usually)


USUAL_SHAPES = (4 / 3, 16 / 9, 1, 3 / 2, 3 / 4, 2, 9 / 16, 16 / 10, 5 / 4, 2 / 3, 1 / 2)
USUAL_WIDTHS = {64, 96, 128, 160, 176, 224, 240, 256, 299, 320, 352, 384, 400, 416, 448, 480, 512, 576, 600, 608, 640, 720, 752, 768, 800, 848, 864, 960, 1024, 1080,
                1152, 1200, 1216, 1224, 1280, 1344, 1366, 1392, 1440, 1456, 1536, 1600, 1632, 1680, 1920, 1936, 2000, 2016, 2028, 2040, 2048, 2160, 2304, 2448, 2560, 2592, 2688, 3000, 3024, 3072,
                3264, 3280, 3840, 4000, 4032, 4056, 4096, 4208, 4608, 5120, 5184, 5472, 6000, 6016, 7680, 8000, 8064, 8192, 9216, 12000, 12288, 16320}


def is_usual_shape(width: float, height: float) -> bool:
  return any(abs(width / height - shape) <= 0.012 * shape for shape in USUAL_SHAPES)


@dataclass
class Hints:
  width: Optional[int] = None
  height: Optional[int] = None
  channels: Optional[int] = None
  dtype: Optional[str] = None
  big: bool = False
  colors: Optional[str] = None


def hints_of(path: Optional[str]) -> Hints:
  """What a file's name says: depth_640x480_u16.bin, frame.1920x1080.rggb.raw10"""
  name = str(path or '').split('/')[-1].lower()
  size = re.search(r'(?:^|[^\d.])(\d{2,5})[x×](\d{2,5})(?:[x×](\d{1,2}))?(?![\d.]*\d)', name, re.ASCII)
  hints = Hints(int(size[1]), int(size[2]), int(size[3]) if size[3] else None) if size else Hints()
  for word in re.split(r'[^a-z0-9]+', name):
    if not hints.dtype and re.fullmatch(r'(?:u?int(?:8|16|32|64)|[uif](?:8|16|32|64)|b?float(?:16|32|64)|float|double|raw1[02]|mipi1[02])(?:le|be)?', word):
      kind = dtype_of(word)
      if kind:
        hints.dtype, hints.big = kind
    if word == 'be':
      hints.big = True
    if word in COLORS:
      hints.colors = word
    if word in ('yuv420', 'yuv420p', 'yuv'):
      hints.colors = 'i420'
  return hints


@dataclass
class Guess:
  kind: str                         # image, numbers, records, compressed, constant, empty
  confidence: float
  why: List[str]
  layout: Optional[Layout] = None
  frames: int = 1
  stride: Optional[int] = None

  @property
  def sure(self) -> str:
    return 'likely' if self.confidence >= 0.65 else 'maybe'

  @property
  def text(self) -> str:
    return f"every {self.stride} bytes" if self.stride else str(self.layout or '')


def guessed(kind: str, layout: Layout, confidence: float, why: List[str], **more: Any) -> Guess:
  return Guess(kind, min(0.99, round_half_up(confidence * 100) / 100), why, layout, **more)


def jump_of(values: np.ndarray, first_index: int, row: int, lag: int) -> Tuple[Optional[int], float]:
  """Where a row starts: where values jump from the end of a row to the start of the next, None when nothing jumps. And how much"""
  with np.errstate(invalid='ignore', over='ignore'):
    steps = np.abs(values[lag:].astype(np.float64) - values[:-lag].astype(np.float64))
  columns = (first_index + lag + np.arange(len(steps))) % row
  finite = np.isfinite(steps)
  counts, sums = np.bincount(columns[finite], minlength=row), np.bincount(columns[finite], steps[finite], minlength=row)
  means = np.divide(sums, counts, out=np.zeros(row), where=counts > 0)
  usual = float(np.sort(means)[row // 2]) or 1e-300
  best = int(np.argmax(means))
  sharp = float(means[best]) / usual
  best -= best % lag
  return (best if means[best] > 0 and means[best] >= 1.6 * usual else None), sharp


def mean_step(values: np.ndarray, distance: int) -> float:
  return float(np.abs(values[distance:].astype(np.int64) - values[:-distance]).mean()) if len(values) > distance else math.nan


MOSAIC = 'Every second value of every second row goes together: the mosaic of a sensor (which color is first is a guess)'
GROUPS = {3: ('rgb', 'Every third value goes together: red, green, blue'), 4: ('rgba', 'Every fourth value goes together: red, green, blue, alpha')}


@dataclass
class Parts:
  """What is read of a file to say what it is: its first bytes, a part of its middle that starts at `at`, its last bytes"""
  head: np.ndarray
  window: np.ndarray
  at: int
  tail: np.ndarray
  size: int


def image_guess(parts: Parts, hints: Hints, kind: TypeRank) -> Optional[Guess]:
  dtype, big, lag, bits, size = kind.dtype, kind.big, kind.lag, kind.bits, parts.size
  packed = DTYPES[dtype].packed
  values = parts.window if packed else read_numbers(parts.window, dtype, big)
  value_size = 1 if packed else int(DTYPES[dtype].size)
  group = packed[1] if packed else lag
  rows = find_rows(values, group)
  if not rows or rows.strength < 0.25:
    return None
  row, near, usually = rows.row, rows.near, rows.usually
  # rows about as long fit the file better: neighbours in the row below are nearly as close
  leftover = lambda length: size % (length * value_size)
  if leftover(row) > 0:
    others = [length for length in (row + k * group for k in (1, -1, 2, -2)) if length > 8 and leftover(length) == 0 and near(length) < near(row) + 0.12 * usually]
    if others:
      row = others[0]
    elif parts.at % value_size == 0:
      # there is a header: with the right length, all rows start at the same place, and values jump there
      sharpest = 0.0
      for length in (rows.row + k * group for k in (0, 1, -1, 2, -2)):
        sharp = jump_of(values, parts.at // value_size, length, group)[1] if length > 8 and near(length) < near(rows.row) + 0.2 * usually else 0
        if sharp > 1.15 * sharpest:
          sharpest, row = sharp, length
  why = [f"Values are close to the ones {row} further, as with the pixel below"]
  channels, colors, width = 1, None, row
  # half as far would be the next row, of other colors: diagonal neighbours have the same green
  is_mosaic = lambda: row % 2 == 0 and row > 32 and min(near(row // 2 + k) for k in (-1, 0, 1)) < 0.85 * usually
  if packed:
    width = row // packed[1] * packed[0]
  elif (lag == 2 or (lag == 4 and near(2) < 1.2 * near(4)) or (lag == 1 and 2 in bits and bits[2] < bits[1] - 0.2)) and is_mosaic():
    row //= 2
    width, colors = row, 'rggb'
    why.append(MOSAIC)
  elif lag > 1:
    if row % lag:
      return None
    channels, width = lag, row // lag
    if lag in GROUPS:
      colors = GROUPS[lag][0]
      why.append(GROUPS[lag][1])
  if width < 16:
    return None
  row_size = row * value_size
  if size / row_size < 8:
    return None

  # the header, or what's after the image
  height, offset = size // row_size, 0
  left = size - height * row_size
  starts = jump_of(values, parts.at // value_size, row, group)[0] if parts.at % value_size == 0 else None
  if left > 0:
    jump = None if starts is None else starts * value_size
    offset = jump if jump is not None and jump <= left else (left if left <= HEADER else 0)
    height = (size - offset) // row_size
  confidence = 0.4 * min(1, rows.strength / 0.6) + (0.3 if left == 0 else 0.18 if left <= 1024 else 0)
  why.append(f"Rows of {width} pixels fill the file" + ('' if left == 0 else f" but {left} bytes{', a header' if offset else ' at its end'}"))
  if left > 0:
    confidence += -0.12 if starts is None else 0.08 if offset == left else 0
  if width in USUAL_WIDTHS:
    confidence += 0.1

  # several images one after the other, or chroma after the luma
  frames = 1
  if dtype == 'uint8' and channels == 1 and not colors and height % 3 == 0 and width % 4 == 0 and len(parts.tail) >= 4 * width:
    # U and V in turn, or one after the other in rows half as long
    chroma = parts.tail[-(size // 3):]  # small files' tail has some luma
    one, two = bits_between(chroma, 1, 256), bits_between(chroma, 2, 256)
    half, between = mean_step(chroma, width // 2), mean_step(chroma, width // 2 + width // 4)
    colors = 'nv12' if one and two and two.mean < one.mean - 0.3 else 'i420' if half < 0.6 * between else None
    if colors:
      height = height * 2 // 3
      confidence += 0.1
      why.append(f"After {height} rows, its colors at half the resolution")
  if not is_usual_shape(width, height) and height > width and colors not in YUV:
    for shape in USUAL_SHAPES:
      one_height = round_half_up(width / shape)
      if one_height > 1 and height % one_height == 0 and abs(width / one_height - shape) <= 0.004 * shape:
        frames, height = height // one_height, one_height
        why.append(f"{frames} images, if they are {width}x{one_height}")
        break
  if is_usual_shape(width, height):
    confidence += 0.05 if frames > 1 else 0.12
  if height > 6 * width or width > 12 * height:
    confidence -= 0.2
  # what's next to a pixel is close too. In an array of structs, only what's under is
  if not packed and near(2 if colors in MOSAICS else group) > 0.75 * usually:
    confidence -= 0.35
  # images of two channels of bytes are rare, 16-bit ones aren't
  if channels == 2 and value_size == 1:
    confidence -= 0.15
  if (hints.width, hints.height) == (width, height):
    confidence += 0.3
  if hints.colors and CHANNELS.get(hints.colors, channels) == channels and not (hints.colors in YUV and dtype != 'uint8'):
    colors = hints.colors
  layout = Layout(dtype, big, offset, width, height, channels, None, colors)
  return guessed('image', layout, confidence, why, frames=frames) if confidence >= 0.4 else None


def named_guess(size: int, hints: Hints, types: Sequence[TypeRank]) -> Optional[Guess]:
  """The size is in the file's name: which type makes it fit?"""
  if not hints.width or not hints.height:
    return None
  of_hint = CHANNELS.get(hints.colors or '')
  channels = [hints.channels] if hints.channels else [of_hint] if of_hint else [1, 3, 4, 2]
  dtypes = [(hints.dtype, hints.big)] if hints.dtype else [*((t.dtype, t.big) for t in types), *TYPES, ('raw10', False), ('raw12', False)]
  candidates = []
  for dtype, big in dtypes:
    for c in channels:
      for colors in [hints.colors] if hints.colors else ({3: [None, 'rgb'], 4: [None, 'rgba']}.get(c) or [None, None, 'nv12']):
        if (colors in YUV and (dtype != 'uint8' or c > 1)) or CHANNELS.get(colors or '', c) != c or (colors in MOSAICS and c > 1) or (DTYPES[dtype].packed and c > 1):
          continue
        layout = Layout(dtype, big, 0, hints.width, hints.height, c, None, colors)
        frames, left = divmod(size, layout.frame_bytes)
        if frames >= 1 and left <= HEADER:
          candidates.append((replace(layout, offset=left), frames, left))
  if not candidates:
    return None
  layout, frames, left = min(candidates, key=lambda c: (2 if c[2] else 0) + (1 if c[1] > 1 else 0))
  why = [f"Its name says {hints.width}x{hints.height}" + (f" and {hints.dtype}" if hints.dtype else ''),
         f"That leaves a header of {left} bytes" if left else f"That makes {frames} images" if frames > 1 else 'That is exactly its size']
  return guessed('image', layout, 0.75 if left else 0.8 if frames > 1 else 0.95, why, frames=frames)


def find_stride(content: np.ndarray) -> Optional[Tuple[int, float]]:
  """(the length of a struct, how sure), when the file is an array of them"""
  longest = min(1024, len(content) // 4)
  if longest < 12:
    return None
  count = min(4096, len(content) - longest)
  at = longest + np.arange(count) * (len(content) - longest) // count
  here = content[at]
  same = np.array([0.0] + [float((here == content[at - distance]).mean()) for distance in range(1, longest + 1)])
  usually, most = float(np.sort(same[1:])[longest // 2]), float(same.max())
  if most < usually + 0.12:
    return None
  stride = 1 + int(np.argmax(same[1:] >= most - 0.12 * (most - usually)))
  return stride, (most - usually) / (1 - usually)


@dataclass
class Contents:
  """What a file may be: the format it says it has, whether it's text, else guesses, the most likely first"""
  format: Optional[Tuple[str, str]] = None
  text: bool = False
  entropy: float = 0.0
  guesses: List[Guess] = field(default_factory=list)


def guess_contents(parts: Parts, path: Optional[str] = None) -> Contents:
  size, window = parts.size, parts.window
  if not size:
    return Contents(guesses=[Guess('empty', 1, ['It has no bytes'])])
  head = parts.head.tobytes()
  format, entropy = identify(head, size), entropy_of(window)
  if not format and is_text(head) and is_text(window[:65536].tobytes()):
    return Contents(text=True, entropy=entropy)
  if (window == window[0]).all():
    return Contents(format, entropy=entropy, guesses=[Guess('constant', 0.99, [f"Every byte read is {window[0]:02X}"])])
  if format:
    return Contents(format, entropy=entropy)
  hints = hints_of(path)
  # from a multiple of the largest type's size
  start = max(0, int((len(window) - RANKED) / 2 // 240) * 240)
  middle = window[start:start + RANKED]
  types = rank_types(middle)
  guesses = [guess for guess in [named_guess(size, hints, types)] if guess]
  packed = packed_type(middle)
  packed_image = image_guess(parts, hints, TypeRank(packed, False, 1, {}, 0)) if packed else None
  images = [packed_image] if packed_image else [image for image in (image_guess(parts, hints, kind) for kind in types[:2] if kind.cost < 1.35 * types[0].cost) if image]
  layouts = [image.layout for image in images if image.layout]
  # the bits of floats, as integers, look about the same
  if len(layouts) > 1 and DTYPES[layouts[0].dtype].is_float and not DTYPES[layouts[1].dtype].is_float and layouts[0].width == layouts[1].width:
    images.pop()
  for i, image in enumerate(images):
    image.confidence = round_half_up((image.confidence - 0.12 * i) * 100) / 100
    known = [(g.layout.width, g.layout.height, g.layout.dtype) for g in guesses if g.layout]
    if image.layout and (image.layout.width, image.layout.height, image.layout.dtype) not in known and len(guesses) < 3:
      guesses.append(image)
  best = types[0] if types else None
  is_float = bool(best and best.is_float)
  noise = entropy > 7.9 or (entropy > 7.5 and size < 4096)
  records = find_stride(middle)
  likely_image = any(guess.confidence >= 0.65 for guess in guesses)
  if (records and records[1] > 0.3 and records[0] > 8 and records[0] % (int(DTYPES[best.dtype].size) if best and is_float else 1) == 0
      and not likely_image and not (best and is_float and best.cost < 5 and records[1] < 0.5)):
    stride, strength = records
    count, left = divmod(size, stride)
    guesses.append(guessed('records', Layout('uint8', offset=left), 0.35 + 0.45 * strength + (0.15 if left == 0 else 0),
                           [f"Bytes come back every {stride}", f"{count} of them, after {left} bytes" if left else f"{count} of them fill the file"], stride=stride))
  if best and (is_float or best.cost < 5.5) and not (noise and not is_float):
    left = size % int(DTYPES[best.dtype].size)
    why = ['Read as such, all its values make sense' if is_float else f"Read as such, neighbours are close: {best.cost:.1f} bits per byte to say the next one"]
    if best.lag > 1:
      why.append(f"Every {({2: 'second', 3: 'third'}).get(best.lag, 'fourth')} value goes together")
    guesses.append(guessed('numbers', Layout(best.dtype, best.big), min(0.6 if likely_image else 1, 0.85 if is_float else 0.9 - best.cost / 12) - (0.1 if left else 0), why))
  if noise and not likely_image and not (best and is_float and best.cost < 7):
    guesses.append(Guess('compressed', 0.8, [f"{entropy:.2f} bits of entropy per byte, of 8: nothing to predict"]))
  guesses.sort(key=lambda guess: -guess.confidence)
  return Contents(None, entropy=entropy, guesses=guesses[:5])
