"""
What changed between two binary files, in a sentence: most differences have a simple cause. A header with a timestamp, bytes
in the other order, an image flipped, numbers rounded another way, a constant added, a field of a struct... And arrays of C
structs. The same answers as the web app's viewer (diff.js, explain.js and struct.js in webapp/src/viewers/binary/), tested
on tests/fixtures/binary/. See qaboard/binary.py.
"""
import math
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .binary import DTYPES, YUV, Layout, LayoutError, as_bytes, dtype_of, read_frame, read_numbers, round_half_up, sensible_share


# ---------------------------------------------------------------------------- what goes with what

@dataclass
class Part:
  """both: compared byte by byte, some may differ. added: only in the new file. removed: only in the reference"""
  kind: str
  first: int
  second: int
  length: int


def in_place(size_a: int, size_b: int) -> List[Part]:
  common = min(size_a, size_b)
  parts = [Part('both', 0, 0, common), Part('added', common, common, size_a - common), Part('removed', common, common, size_b - common)]
  return [part for part in parts if part.length > 0]


FACTOR = 0x9E3779B97F4A7C15  # odd: it has an inverse modulo 2^64
CHUNK = 1 << 21
MOST_RUNS = 20_000


def powers_of(factor: int, count: int) -> np.ndarray:
  """1, factor, factor^2... modulo 2^64"""
  return np.cumprod(np.concatenate([np.ones(1, np.uint64), np.full(count - 1, factor, np.uint64)]))


def rolling_hashes(content: np.ndarray, size: int) -> np.ndarray:
  """The hash of each `size` bytes in a row: sum(byte * FACTOR^position), brought back to position 0"""
  n = len(content)
  powers, inverses = powers_of(FACTOR, n), powers_of(pow(FACTOR, -1, 1 << 64), n - size + 1)
  sums = np.concatenate([np.zeros(1, np.uint64), np.cumsum((content.astype(np.uint64) + np.uint64(1)) * powers)])
  return (sums[size:] - sums[:n - size + 1]) * inverses


def same_length(a: np.ndarray, b: np.ndarray, backwards: bool = False) -> int:
  """How many bytes are the same from the start (or from the end)"""
  n = min(len(a), len(b))
  if backwards:
    a, b = a[len(a) - n:][::-1], b[len(b) - n:][::-1]
  done, step = 0, 256
  while done < n:
    differ = np.flatnonzero(a[done:min(n, done + step)] != b[done:min(n, done + step)])
    if len(differ):
      return done + int(differ[0])
    done += step
    step = min(step * 4, 1 << 20)
  return n


def matching_runs(a: np.ndarray, b: np.ndarray) -> List[Part]:
  """Runs of the same bytes in both. Blocks that come back (zeros, padding) say nothing about what goes with what: left out"""
  size = max(32, 2 ** math.ceil(math.log2(max(len(a), len(b)) / 2 ** 18)))
  if len(a) < size or len(b) < size:
    return []
  blocks = b[:len(b) // size * size].reshape(-1, size)
  hashes = ((blocks.astype(np.uint64) + np.uint64(1)) * powers_of(FACTOR, size)).sum(axis=1, dtype=np.uint64)
  varied = np.flatnonzero((blocks != blocks[:, :1]).any(axis=1))
  known, index, counts = np.unique(hashes[varied], return_index=True, return_counts=True)
  known, where = known[counts == 1], varied[index[counts == 1]] * size
  if not len(known):
    return []
  runs: List[Part] = []
  done = 0  # where the last run ends
  for start in range(0, len(a) - size + 1, CHUNK):
    found = rolling_hashes(a[start:start + CHUNK + size - 1], size)
    at = np.minimum(np.searchsorted(known, found), len(known) - 1)
    candidates = np.flatnonzero(known[at] == found)
    k = 0
    while k < len(candidates) and len(runs) < MOST_RUNS:
      here = start + int(candidates[k])
      if here < done:
        k = int(np.searchsorted(candidates, done - start))
        continue
      there = int(where[at[candidates[k]]])
      k += 1
      if not np.array_equal(a[here:here + size], b[there:there + size]):
        continue
      before = same_length(a[done:here], b[:there], backwards=True)
      after = same_length(a[here + size:], b[there + size:])
      runs.append(Part('both', here - before, there - before, before + size + after))
      done = here + size + after
  return runs


def longest_chain(runs: List[Part]) -> List[Part]:
  """The runs in the same order in both files that have the most bytes"""
  if len(runs) < 2:
    return runs
  best, before, last = [run.length for run in runs], [-1] * len(runs), 0
  for i, run in enumerate(runs):
    for j in range(i - 1, max(-1, i - 201), -1):
      if runs[j].second + runs[j].length <= run.second and best[j] + run.length > best[i]:
        best[i], before[i] = best[j] + run.length, j
    if best[i] > best[last]:
      last = i
  chain = []
  while last >= 0:
    chain.append(runs[last])
    last = before[last]
  return chain[::-1]


@dataclass
class Alignment:
  parts: List[Part]
  same: int       # bytes that are the same
  moved: int = 0  # bytes found, but not in the same order


def same_bytes(a: np.ndarray, b: np.ndarray, parts: Sequence[Part]) -> int:
  return sum(int(np.count_nonzero(a[p.first:p.first + p.length] == b[p.second:p.second + p.length])) for p in parts if p.kind == 'both')


def align(a: np.ndarray, b: np.ndarray) -> Alignment:
  plain = in_place(len(a), len(b))
  same, shortest = same_bytes(a, b, plain), min(len(a), len(b))
  # mostly the same, or arrays of numbers that all changed a little: nothing moved
  if not shortest or same == shortest or (len(a) == len(b) and same > 0.9 * shortest):
    return Alignment(plain, same)
  runs = matching_runs(a, b)
  chain = longest_chain(runs)
  chained, found = sum(run.length for run in chain), sum(run.length for run in runs)
  if chained < same + 0.02 * shortest:
    return Alignment(plain, same, found - chained if len(a) == len(b) else 0)
  parts: List[Part] = []
  i = j = 0
  for run in [*chain, Part('end', len(a), len(b), 0)]:
    # what's between two runs changed; the longest has more
    in_a, in_b = run.first - i, run.second - j
    common = min(in_a, in_b)
    parts += [Part('both', i, j, common), Part('added', i + common, j + common, in_a - common), Part('removed', i + common, j + common, in_b - common)]
    parts = [part for part in parts if part.length > 0]
    if run.kind == 'end':
      break
    last = parts[-1] if parts else None
    if last and last.kind == 'both' and last.first + last.length == run.first and last.second + last.length == run.second:
      last.length += run.length
    else:
      parts.append(Part('both', run.first, run.second, run.length))
    i, j = run.first + run.length, run.second + run.length
  return Alignment(parts, same_bytes(a, b, parts), found - chained)


@dataclass
class Region:
  kind: str       # changed, added, removed
  first: int
  second: int
  length: int
  differing: int


@dataclass
class Found:
  regions: List[Region] = field(default_factory=list)
  count: int = 0
  bytes: int = 0


def regions_of(a: np.ndarray, b: np.ndarray, parts: Sequence[Part], gap: int = 16, most: int = 5000) -> Found:
  """Where the files differ. Changes less than `gap` bytes apart are one: numbers whose low bytes changed"""
  found = Found()
  for part in parts:
    if part.kind != 'both':
      found.regions.append(Region(part.kind, part.first, part.second, part.length, part.length))
      found.count += 1
      found.bytes += part.length
      continue
    at = np.flatnonzero(a[part.first:part.first + part.length] != b[part.second:part.second + part.length])
    if not len(at):
      continue
    cuts = np.flatnonzero(np.diff(at) > gap + 1) + 1
    starts, ends = np.concatenate([[0], cuts]), np.concatenate([cuts, [len(at)]])
    found.count += len(starts)
    found.bytes += len(at)
    for start, end in zip(starts[:most], ends[:most]):
      first, last = int(at[start]), int(at[end - 1])
      found.regions.append(Region('changed', part.first + first, part.second + first, last + 1 - first, int(end - start)))
  found.regions = found.regions[:most]
  return found


# ---------------------------------------------------------------------------- how values are written, like the web app

def plural(n: int, word: str) -> str:
  return f"{n:,} {word}{'' if n == 1 else 's'}"


def precise(value: float) -> str:
  """A number like JavaScript writes it: 1e-7, and 3 rather than 3.0"""
  if value == int(value) and abs(value) < 1e21:
    return str(int(value))
  text = repr(float(value))
  mantissa, _, exponent = text.partition('e')
  if exponent and -6 <= int(exponent) < 0:
    return f"{value:.{len(mantissa.replace('.', '').replace('-', '')) - 1 - int(exponent)}f}"
  return f"{mantissa}e{int(exponent):+d}" if exponent else text


def short_number(value: float) -> str:
  value = float(value)
  if math.isnan(value):
    return 'NaN'
  if math.isinf(value):
    return 'Infinity' if value > 0 else '-Infinity'
  if value == int(value) and abs(value) < 1e9:
    return f"{int(value):,}"
  return precise(float(f"{value:.5g}"))


def short_size(size: float) -> str:
  if size < 10_000:
    return plural(int(size), 'byte')
  value, unit = (size / 1e3, 'KB') if size < 1e6 else (size / 1e6, 'MB') if size < 1e9 else (size / 1e9, 'GB')
  return f"{f'{value:.1f}' if value < 10 else round_half_up(value)} {unit}"


def percent(share: float) -> str:
  return '>99%' if 0.995 <= share < 1 else '<1%' if 0 < share < 0.01 else f"{round_half_up(100 * share)}%"


def address(at: int) -> str:
  return f"0x{at:X}"


# ---------------------------------------------------------------------------- numbers

@dataclass
class Numbers:
  count: int
  differing: int
  missing: int                  # NaN, or infinite, on one side only
  largest: float
  at: int                       # where the largest difference is
  steps: Optional[int]          # the most representable floats between two values
  mean: float                   # by how much the values that changed did
  psnr: Optional[float]
  constant: Optional[float]     # what was added to all
  gain: Optional[float]
  left_after_gain: Optional[float]
  correlation: Optional[float]


def compare_numbers(a: np.ndarray, b: np.ndarray, dtype: str, big: bool = False) -> Numbers:
  n = min(len(a), len(b))
  x, y = a[:n].astype(np.float64), b[:n].astype(np.float64)
  finite = np.isfinite(x) & np.isfinite(y)
  missing = int((~finite & ~((x == y) | (np.isnan(x) & np.isnan(y)))).sum())
  count, everything = int(finite.sum()), bool(finite.all())
  xs, ys = (x, y) if everything else (x[finite], y[finite])
  if not count:
    return Numbers(0, missing, missing, 0, -1, None, 0, None, None, None, None, None)
  delta = xs - ys
  sizes = np.abs(delta)
  at = int(np.argmax(sizes))
  largest = float(sizes[at])
  constant = float(delta[0]) if delta[0] and bool((np.abs(delta - delta[0]) <= 1e-6 * (abs(delta[0]) + np.abs(xs) * 1e-1)).all()) else None
  steps = None
  info = DTYPES[dtype]
  if dtype in ('float32', 'float16') and not big:
    top = 0x7fffffff if dtype == 'float32' else 0x7fff
    ia, ib = (v[:n].view(np.int32 if dtype == 'float32' else np.int16).astype(np.int64) for v in (a, b))
    ia, ib = (np.where(i < 0, -(i & top), i) for i in (ia, ib))
    steps = int(np.where(finite, np.abs(ia - ib), 0).max())
  mse = float(np.mean(delta ** 2))
  sa, sb, saa, sab, sbb = (float(v) for v in (xs.sum(), ys.sum(), (xs * xs).sum(), (xs * ys).sum(), (ys * ys).sum()))
  high, low = float(np.max(ys)), float(np.min(ys))
  if info.range and info.size <= 2:
    span = (1023 if high < 1024 else 4095) if info.range[1] == 65535 and high < 4096 else info.range[1] - info.range[0]
  else:
    span = high - low
  deviation = math.sqrt(max(0.0, (sbb / count - (sb / count) ** 2) * (saa / count - (sa / count) ** 2)))
  return Numbers(
    count, int((delta != 0).sum()) + missing, missing, largest, (at if everything else int(np.flatnonzero(finite)[at])) if largest else -1, steps,
    float(sizes.sum()) / max(1, int((delta != 0).sum())), 20 * math.log10(span / math.sqrt(mse)) if mse > 0 and span > 0 else None, constant,
    sab / sbb if sbb > 0 else None,
    math.sqrt(max(0.0, saa - sab * sab / sbb) / saa) if sbb > 0 and saa > 0 else None,
    (sab / count - sa * sb / count ** 2) / deviation if deviation > 0 else None)


# ---- the same numbers in another order
def is_swapped(a: np.ndarray, b: np.ndarray, size: int) -> bool:
  n = len(a) // size * size
  return n > 0 and np.array_equal(a[:n].reshape(-1, size), b[:n].reshape(-1, size)[:, ::-1])


def order_of(a: np.ndarray, b: np.ndarray, height: int, width: int, channels: int) -> Optional[str]:
  """How an image was turned. a, b: the pixels' values, one after the other"""
  # their bits: NaN is equal to itself
  bits = {1: np.uint8, 2: np.uint16, 4: np.uint32, 8: np.uint64}[a.dtype.itemsize]
  a, b = (np.ascontiguousarray(v).view(bits).reshape(height, width, channels) for v in (a, b))
  other = b.reshape(width, height, channels)  # the image is w x h, and it was h x w
  turned = np.swapaxes(other, 0, 1)
  for name, image in (('flipped top to bottom', b[::-1]), ('flipped left to right', b[:, ::-1]), ('turned by 180°', b[::-1, ::-1]),
                      ('transposed: rows are columns', turned), ('turned by 90°', turned[::-1]), ('turned by 90°', turned[:, ::-1]),
                      ('transposed, on the other diagonal', turned[::-1, ::-1])):
    if np.array_equal(a, image):
      return name
  if channels >= 3 and np.array_equal(a[:, :, :3], b[:, :, 2::-1]):
    return 'with red and blue swapped'
  return None


def shift_of(a: np.ndarray, b: np.ndarray, height: int, width: int) -> Optional[Tuple[int, int]]:
  """The whole image moved by a few pixels: where both have pixels, they are the same"""
  if width < 16 or height < 16:
    return None
  inside = a[4:-4, 4:-4]
  if (inside == inside[0, 0]).all():
    return None
  for dy in range(-4, 5):
    for dx in range(-4, 5):
      if (dx or dy) and np.array_equal(inside, b[4 - dy:height - 4 - dy, 4 - dx:width - 4 - dx]):
        return dx, dy
  return None


# ---- small changes
DATES = (datetime(2001, 1, 1, tzinfo=timezone.utc).timestamp(), datetime(2050, 1, 1, tzinfo=timezone.utc).timestamp())


def date_at(content: np.ndarray, at: int) -> Optional[str]:
  # the change may be in the low bytes of the number only
  for start in range(at, max(-1, at - 8), -1):
    if start % 4 or start + 4 > len(content):
      continue
    if start % 8 == 0 and start + 8 <= len(content):
      value = int.from_bytes(content[start:start + 8].tobytes(), 'little')
      for per_second in (1e3, 1e6, 1e9):
        if DATES[0] <= value / per_second <= DATES[1]:
          return when(value / per_second)
    seconds = int.from_bytes(content[start:start + 4].tobytes(), 'little')
    if DATES[0] <= seconds <= DATES[1]:
      return when(seconds)
  return None


def when(seconds: float) -> str:
  return datetime.fromtimestamp(math.floor(seconds), timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def text_at(content: np.ndarray, at: int) -> Optional[str]:
  start, around = max(0, at - 64), content[max(0, at - 64):at + 64].tobytes()
  before = re.search(rb'[\x20-\x7e]*\Z', around[:at - start])
  after = re.match(rb'[\x20-\x7e]*', around[at - start:])
  text = (before[0] if before else b'') + (after[0] if after else b'')
  return text.decode('ascii') if len(text) >= 6 else None


def small_change(a: np.ndarray, b: np.ndarray, region: Region) -> Optional[Tuple[str, str, str]]:
  """What a small change is about: ('date' or 'text', before, after), or None"""
  if region.kind != 'changed':
    return None
  after, before = text_at(a, region.first), text_at(b, region.second)
  if before and after:
    return 'text', before, after
  after, before = date_at(a, region.first), date_at(b, region.second)
  # the same date for both is a number that didn't change, next to one that did
  return ('date', before, after) if before and after and before != after else None


# ---------------------------------------------------------------------------- C structs

C_TYPES: Dict[str, Optional[str]] = {
  'uint8_t': 'uint8', 'int8_t': 'int8', 'uint16_t': 'uint16', 'int16_t': 'int16', 'uint32_t': 'uint32', 'int32_t': 'int32', 'uint64_t': 'uint64', 'int64_t': 'int64',
  'bool': 'uint8', '_bool': 'uint8', 'char': 'char', 'unsigned char': 'uint8', 'signed char': 'int8', 'unsigned short': 'uint16', 'unsigned int': 'uint32', 'unsigned': 'uint32',
  'long long': 'int64', 'unsigned long long': 'uint64', 'long': 'int64', 'unsigned long': 'uint64', 'size_t': 'uint64', 'long double': None, '_float16': 'float16',
}


@dataclass
class Field:
  name: str
  type: str
  offset: int
  count: int = 1

  @property
  def item(self) -> int:
    return 1 if self.type == 'char' else int(DTYPES[self.type].size)

  @property
  def size(self) -> int:
    return self.item * self.count


@dataclass
class Struct:
  fields: List[Field]
  size: int
  packed: bool = False

  def __str__(self) -> str:
    names = {'float32': 'float', 'float64': 'double', 'char': 'char'}
    lines = [f"  {names.get(f.type) or (f.type if 'float' in f.type else f'{f.type}_t')} {f.name}{f'[{f.count}]' if f.count > 1 else ''};" for f in self.fields]
    return '\n'.join([f"{'packed ' if self.packed else ''}struct {{", *lines, '}'])


def c_type(words: List[str]) -> Optional[str]:
  name = ' '.join(words).lower()
  if name in C_TYPES:
    return C_TYPES[name]
  kind = dtype_of(name) if len(words) == 1 else None
  return kind[0] if kind and not DTYPES[kind[0]].packed else None


def parse_struct(text: str) -> Struct:
  """`struct Point { float x, y; uint8_t id[4]; };`, or only its fields. Aligned like compilers do, unless it says packed. Raises a LayoutError"""
  code = re.sub(r'/\*.*?\*/', ' ', str(text), flags=re.DOTALL)
  code = re.sub(r'#pragma\s+pack.*$', ' packed ', re.sub(r'//.*$', ' ', code, flags=re.MULTILINE), flags=re.MULTILINE)
  packed = bool(re.search(r'\bpacked\b|__packed', code))
  inside = re.search(r'\{(.*)\}', code, re.DOTALL)
  body = inside[1] if inside else re.sub(r'\bpacked\b', ' ', code)
  if re.search(r'[{}]', body):
    raise LayoutError('Structs inside structs aren’t read: write their fields in the outer one')
  fields: List[Field] = []
  offset, alignment = 0, 1
  for statement in (s.strip() for s in body.split(';') if s.strip()):
    if ':' in statement:
      raise LayoutError(f"“{statement}”: bit fields aren't read. Use the whole number they are in")
    if '*' in statement:
      raise LayoutError(f"“{statement}”: a pointer saved to a file means nothing. Use uint64_t to skip it")
    match = re.fullmatch(r'((?:[A-Za-z_]\w*\s+)*?[A-Za-z_]\w*)\s+([A-Za-z_]\w*\s*(?:\[[^\]]*\]\s*)*(?:,.*)?)', re.sub(r'\b(?:const|volatile|struct|std::)\s*', '', statement), re.DOTALL)
    if not match:
      raise LayoutError(f"“{statement}” isn't a type and a name, like float x")
    kind = c_type(match[1].split())
    if not kind:
      raise LayoutError(f"“{match[1]}” isn't a type we know. For enums use int32_t")
    for declared in match[2].split(','):
      name = re.fullmatch(r'\s*([A-Za-z_]\w*)\s*((?:\[[^\]]*\]\s*)*)', declared)
      if not name:
        raise LayoutError(f"“{declared.strip()}” isn't a name")
      sizes = [size.strip() for size in re.findall(r'\[([^\]]*)\]', name[2])]
      if not all(re.fullmatch(r'[1-9][0-9]{0,8}', size) for size in sizes):
        raise LayoutError(f"“{declared.strip()}”: its size must be a number")
      item = Field(name[1], kind, offset, math.prod(int(size) for size in sizes))
      if not packed:
        item.offset = -(-offset // item.item) * item.item
        alignment = max(alignment, item.item)
      fields.append(item)
      offset = item.offset + item.size
  if not fields:
    raise LayoutError('Write the struct’s fields, like float x, y; uint32_t id;')
  size = -(-offset // alignment) * alignment
  if size > 65536:
    raise LayoutError('Structs of at most 64 KB')
  return Struct(fields, size, packed)


def column(content: np.ndarray, struct: int, at: int, dtype: str, count: int = 1, rows: Optional[int] = 2000) -> np.ndarray:
  """The numbers at `at` in each struct: rows x count"""
  size = int(DTYPES[dtype].size) * count
  found = max(0, (len(content) - at - size) // struct + 1)
  rows = found if rows is None else min(rows, found)
  if not rows:
    return np.zeros((0, count))
  picked = np.lib.stride_tricks.as_strided(content[at:], (rows, size), (struct, 1))
  return read_numbers(picked.reshape(-1), dtype).reshape(rows, count)


def infer_struct(content: np.ndarray, stride: int) -> Struct:
  """A struct of `stride` bytes that makes sense of an array of them. content: from the start of a struct"""
  fields: List[Tuple[str, str, int]] = []
  col = lambda at, dtype: column(content, stride, at, dtype)[:, 0]
  varies = lambda values: len(values) > 0 and bool((values != values[0]).any())
  at = 0
  while at < stride:
    left = stride - at
    if at % 8 == 0 and left >= 8:
      doubles, halves = col(at, 'float64'), [col(at + k, 'float32') for k in (0, 4)]
      # two floats also make a double that isn't absurd. The low half of a double isn't a float that makes sense
      are_floats = varies(halves[0]) and all(sensible_share(half, 'float32') > 0.98 for half in halves)
      # nor does it count: its last digits are noise, or zeros
      are_ints = varies(col(at, 'uint8')) and not varies(col(at + 3, 'uint8'))
      if varies(doubles) and not are_floats and not are_ints and sensible_share(doubles, 'float64') > 0.98:
        fields.append(('float64', 'd', at))
        at += 8
        continue
      longs = col(at, 'uint64').astype(np.float64)
      # times: large, growing
      if bool(((longs > 2.0 ** 33) & (longs < 2.0 ** 62)).all()) and bool((np.diff(longs) >= 0).all()):
        fields.append(('uint64', 'time', at))
        at += 8
        continue
    if at % 4 == 0 and left >= 4:
      floats = col(at, 'float32')
      if varies(floats) and sensible_share(floats, 'float32') > 0.98:
        fields.append(('float32', 'f', at))
        at += 4
        continue
      ints, small = col(at, 'int32'), [col(at + k, 'uint8') for k in range(4)]
      # two 16-bit numbers also make a 32-bit one: but its low half would take all the values
      halves_apart = varies(small[2]) and bool((col(at, 'uint16') < 32768).all())
      if len(ints) and not varies(small[3]) and small[3][0] in (0, 255) and not halves_apart and (not varies(small[2]) or abs(int(ints[0])) > 65535):
        fields.append(('int32', 'i', at))
        at += 4
        continue
    if at % 2 == 0 and left >= 2 and len(np.unique(col(at, 'uint8'))) > 2 * len(np.unique(col(at + 1, 'uint8'))):
      fields.append(('uint16', 'n', at))
      at += 2
      continue
    fields.append(('uint8', 'b', at))
    at += 1
  # bytes in a row: an array of them, or a text
  merged: List[Field] = []
  for kind, name, offset in fields:
    if kind == 'uint8' and merged and merged[-1].type == 'uint8':
      merged[-1].count += 1
    else:
      merged.append(Field(name, kind, offset))
  seen: Dict[str, int] = {}
  for item in merged:
    if item.type == 'uint8' and item.count >= 4:
      texts = column(content, stride, item.offset, 'uint8', item.count, 200)
      if bool(((texts == 0) | ((texts >= 32) & (texts < 127))).all()) and bool((texts[:, 0] != 0).any()):
        item.type, item.name = 'char', 'text'
    seen[item.name] = seen.get(item.name, 0) + 1
    item.name = f"{item.name}{seen[item.name]}"
  struct = Struct(merged, stride)
  try:
    if parse_struct(str(struct)).size == stride:
      return struct
  except LayoutError:
    pass
  struct.packed = True
  return struct


def read_records(content: Any, struct: Struct, count: int) -> List[List[Any]]:
  """The first structs: a row each, of numbers, lists of them, and texts"""
  content = as_bytes(content)
  columns = []
  for item in struct.fields:
    if item.type == 'char':
      values = column(content, struct.size, item.offset, 'uint8', item.count, count)
      columns.append([row.astype(np.uint8).tobytes().split(b'\0')[0].decode('latin1') for row in values])
    else:
      values = column(content, struct.size, item.offset, item.type, item.count, count)
      columns.append([row[0] if item.count == 1 else row for row in values.tolist()])
  return [list(row) for row in zip(*columns)]


@dataclass
class FieldChange:
  name: str
  count: int   # in how many records
  first: int   # from which one


def changed_fields(a: np.ndarray, b: np.ndarray, struct: Struct, skip: int) -> Tuple[int, List[FieldChange]]:
  """(how many records, the fields that changed, the most often first). Not the padding between fields"""
  count = (len(a) - skip) // struct.size
  differ = (a[skip:skip + count * struct.size] != b[skip:skip + count * struct.size]).reshape(count, struct.size)
  changes = []
  for item in struct.fields:
    records = np.flatnonzero(differ[:, item.offset:item.offset + item.size].any(axis=1))
    if len(records):
      changes.append(FieldChange(item.name, len(records), int(records[0])))
  return count, sorted(changes, key=lambda change: -change.count)


# ---------------------------------------------------------------------------- the verdict

@dataclass
class Explained:
  """
  kind: identical, header, metadata, cut, longer, inserted, byteswapped, reordered, moved, offset, gain, rounding, numbers,
  fields, different; unknown when the files weren't read whole
  """
  kind: str
  text: str
  details: List[str] = field(default_factory=list)


MOST_NUMBERS = 32 * 1024 * 1024


def explain(a: Any, b: Any, alignment: Alignment, found: Found, layout: Optional[Layout] = None, records: Optional[Tuple[Struct, int]] = None) -> Explained:
  """What changed, from whole files. layout: how the new file is read, when we know or guess. records: or (the struct it has, bytes to skip)"""
  a, b = as_bytes(a), as_bytes(b)
  if len(a) == len(b) and not found.bytes:
    return Explained('identical', 'The files are identical')
  if not len(a) or not len(b):
    return Explained('different', f"The {'reference' if len(a) else 'new file'} is empty")
  longer, longest, shortest = len(a) - len(b), max(len(a), len(b)), min(len(a), len(b))
  details = [f"{short_size(abs(longer))} {'more' if longer > 0 else 'fewer'} than the reference ({short_size(len(b))})"] if longer else []

  def answer(kind: str, text: str, *more: Any) -> Explained:
    return Explained(kind, text, [*(line for line in more if line), *details])

  # one is the start, or the end, of the other
  if longer and alignment.same == shortest and len(alignment.parts) <= 3:
    extra = next(part for part in alignment.parts if part.kind != 'both')
    at = extra.first if extra.kind == 'added' else extra.second
    where = 'at the start' if at == 0 else 'at the end' if at + extra.length == longest else f"at {address(at)}"
    if longer > 0:
      return answer('longer' if where == 'at the end' else 'inserted', f"{short_size(longer)} were added {where}, the rest is the same")
    return answer('cut', f"{short_size(-longer)} are missing {where}, the rest is the same")

  # few bytes: what are they?
  if found.count <= 12 and found.bytes <= max(64, 0.002 * longest):
    known = [(region, change) for region, change in ((region, small_change(a, b, region)) for region in found.regions) if change]
    said = [f"At {address(region.first)}: “{before}” is now “{after}”" for region, (_, before, after) in known[:4]]
    if known and len(known) == len(found.regions):
      dates = sum(change[0] == 'date' for _, change in known)
      what = plural(dates, 'date') if dates == len(known) else f"{plural(dates, 'date')} and {plural(len(known) - dates, 'text')}" if dates else plural(len(known), 'text')
      return answer('metadata', f"Only {what} changed", *said)
    details += said
  last = found.regions[-1] if found.regions else None
  header = (layout.offset if layout else 0) or min(4096, 0.02 * longest)
  if last and not longer and found.count <= len(found.regions) and last.first + last.length <= header:
    return answer('header', f"Only the header changed: {plural(found.bytes, 'byte')}, before {address(-(-(last.first + last.length) // 16) * 16)}")

  if not longer:
    for size in (2, 4, 8):
      if is_swapped(a, b, size):
        return answer('byteswapped', f"The same {8 * size}-bit numbers in the other byte order", 'One was written big endian, the other little endian')

  if records and not longer:
    struct, skip = records
    total, changes = changed_fields(a, b, struct, skip)
    if changes and len(changes) < len(struct.fields):
      names = [change.name for change in changes]
      what = f"the field {names[0]}" if len(names) == 1 else f"the fields {', '.join(names[:5])}{'…' if len(names) > 5 else ''}"
      return answer('fields', f"Only {what} changed, of {len(struct.fields)}",
                    *(f"{change.name}: in {change.count:,} of {total:,} records, from number {change.first}" for change in changes[:5]))

  if layout and not DTYPES[layout.dtype].packed and not longer:
    explained = explain_numbers(a, b, layout)
    if explained:
      return answer(explained.kind, explained.text, *explained.details)
  if alignment.moved > 0.02 * longest and alignment.same + alignment.moved > 0.95 * longest:
    return answer('moved', 'The same parts, in another order')
  share = alignment.same / longest
  if longer and share > 0.5:
    said = []
    for kind in ('added', 'removed'):
      parts = [part.length for part in alignment.parts if part.kind == kind]
      if parts:
        said.append(f"{short_size(sum(parts))} were {kind} in {plural(len(parts), 'place')}")
    return answer('inserted', f"{percent(share)} of the bytes are the same, {' and '.join(said)}")
  return answer('different', 'Nothing in common' if share < 0.02 else f"{plural(found.count, 'place')} changed: {percent(share)} of the bytes are the same")


def explain_numbers(a: np.ndarray, b: np.ndarray, layout: Layout) -> Optional[Explained]:
  """What changed, read as numbers. None when they aren't related: maybe not the right type"""
  info = DTYPES[layout.dtype]
  size = int(info.size)
  bytes_a, bytes_b = (content[layout.offset:layout.offset + MOST_NUMBERS * size] for content in (a, b))
  is_image = bool(layout.width and layout.height and layout.frames(len(a)) >= 1) and layout.colors not in YUV
  height, width = layout.height or 0, layout.width or 0
  if is_image and np.array_equal(np.bincount(bytes_a, minlength=256), np.bincount(bytes_b, minlength=256)):
    plain = replace(layout, transpose=False, flip=False)
    frames = [read_frame(content[layout.offset:layout.offset + layout.frame_bytes], plain) for content in (a, b)]
    order = order_of(frames[0], frames[1], height, width, layout.channels)
    if order:
      return Explained('reordered', f"The same image, {order}")
  x, y = (read_numbers(content, layout.dtype, layout.big) for content in (bytes_a, bytes_b))
  if is_image and not layout.planar and not layout.stride:
    shift = shift_of(*(v[:height * width * layout.channels].reshape(height, width, -1)[:, :, 0] for v in (x, y)), height, width)
    if shift:
      return Explained('reordered', f"The same image, moved by {shift[0]}, {shift[1]} pixels")
  stats = compare_numbers(x, y, layout.dtype, layout.big)
  share = f"{plural(stats.differing, 'value')} changed ({percent(stats.differing / max(1, len(x)))})"
  where = missing = None
  if stats.at >= 0:
    before, after = (item(v[stats.at]) for v in (y, x))
    said = [short_number(before), short_number(after)]
    if said[0] == said[1]:
      said = [precise(before), precise(after)]
    where = f"The largest difference is {short_number(stats.largest)}: {' is now '.join(said)}, at {address(layout.offset + stats.at * size)}"
  if stats.missing:
    missing = f"{plural(stats.missing, 'value')} {'is' if stats.missing == 1 else 'are'} missing (NaN) or infinite on one side only"
  else:
    if stats.constant is not None and stats.differing > 0.9 * stats.count:
      return Explained('offset', f"Every value has {short_number(abs(stats.constant))} {'more' if stats.constant > 0 else 'less'}", [where] if where else [])
    if info.is_float and stats.steps is not None and stats.steps <= 64:
      return Explained('rounding', f"Rounding only: values are at most {plural(stats.steps, 'float')} apart (ULP)", [share, *([where] if where else [])])
    if not info.is_float and stats.largest == 1:
      return Explained('rounding', f"Off by one: {share}", [where] if where else [])
    if (stats.differing > 0.5 * stats.count and stats.left_after_gain is not None and stats.gain is not None
        and stats.left_after_gain < (1e-5 if info.is_float else 0.004) and abs(stats.gain - 1) > 0.002):
      return Explained('gain', f"Every value is multiplied by {short_number(stats.gain)}", [share, *([where] if where else [])])
  if info.is_float or (stats.correlation or 0) > 0.5:
    psnr = f", {stats.psnr:.1f} dB PSNR" if stats.psnr is not None else ''
    return Explained('numbers', f"{share}, by {short_number(stats.mean)} on average{psnr}", [line for line in (where, missing) if line])
  return None


def item(value: Any) -> float:
  return float(value)
