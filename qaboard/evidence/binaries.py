"""
Binary files for `look_at_output` and `compare_files` of `qa mcp`: what a file without a format may be (a matrix, an array of
structs...), what changed in a sentence, and the matrix as an image. The model gets the same answers as people in the web app's
viewer (qaboard/binary.py, qaboard/binary_diff.py), and can say how to read the file with `layout`.

Files can have gigabytes: those larger than WHOLE are read in parts (their start, a part of the middle, their end), and an
image in them only for its own bytes.
"""
import io
import re
import struct
import tarfile
import zipfile
import zlib
from dataclasses import replace
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from . import images
from .base import Answer, EvidenceError, code, files_line, one_line
from ..binary import DTYPES, HEAD, TAIL, YUV, Contents, Layout, LayoutError, Parts, guess_contents, parse_layout, pixels_of, read_numbers, window_of
from ..binary_diff import (
  Alignment, Explained, Found, Struct, address, align, explain, in_place, infer_struct, parse_struct, percent, plural, read_records, regions_of, same_bytes, short_number, short_size
)

# Compared in full up to this size. Aligning two of them takes a second or two, and 400 MB of memory
WHOLE = 16_000_000
# An image we show: 48 megapixels of 16 bits
FRAME_BYTES = 100_000_000
FRAME_PIXELS = 50_000_000
SAMPLES = 16
RECORDS = 5
ENTRIES = 5000


class Source:
  """A file read by parts. read_part(from, to) => (the bytes from `from` to `to`, excluded, the file's size)"""

  def __init__(self, read_part: Callable[[int, int], Tuple[bytes, int]]):
    self.read_part = read_part
    self.head, self.size = read_part(0, HEAD)
    self.whole: Optional[np.ndarray] = np.frombuffer(self.head, np.uint8) if self.size <= len(self.head) else None

  def read(self, start: int, end: int) -> np.ndarray:
    start, end = max(0, start), min(self.size, end)
    if self.whole is not None:
      return self.whole[start:end]
    if end <= len(self.head):
      return np.frombuffer(self.head, np.uint8)[start:end]
    content = self.read_part(start, end)[0]
    if len(content) < end - start:
      raise EvidenceError(f"The file ended {plural(end - start - len(content), 'byte')} early: did it change while it was read?")
    return np.frombuffer(content, np.uint8)

  def read_whole(self) -> Optional[np.ndarray]:
    if self.whole is None and self.size <= WHOLE:
      self.whole = self.read(0, self.size)
    return self.whole

  def parts(self) -> Parts:
    self.read_whole()
    start, end = window_of(self.size)
    return Parts(self.read(0, HEAD), self.read(start, end), start, self.read(self.size - TAIL, self.size), self.size)


# ---------------------------------------------------------------------------- how to read it

def reading_of(text: Optional[str]) -> Union[Layout, Struct, None]:
  """`layout` as people and models give it: a layout, or a C struct"""
  if not text or not text.strip():
    return None
  try:
    return parse_struct(text) if re.search(r'[;{]', text) else parse_layout(text)
  except LayoutError as e:
    raise EvidenceError(f"`layout` isn't understood: {e}. Examples: `uint16 640x480`, `float32 512x512x3 +64`, `raw10 4000x3000 rggb`, `uint8 1920x1080 nv12`, "
                        "or a C struct like `uint32_t id; float x, y;`.") from e


def layout_of_npy(head: bytes, size: int) -> Optional[Layout]:
  """NumPy's files say how to read them"""
  if head[:6] != b'\x93NUMPY':
    return None
  try:
    file = io.BytesIO(head)
    version = np.lib.format.read_magic(file)
    shape, fortran, dtype = (np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0)(file)
  except (ValueError, SyntaxError, EOFError):
    return None
  name = 'uint8' if dtype.kind == 'b' else dtype.name
  if name not in DTYPES or dtype.names or dtype.subdtype:
    return None
  plain = Layout(name, dtype.byteorder == '>', file.tell())
  shape = [n for n in shape if n != 1]
  channels = shape.pop() if len(shape) >= 3 and shape[-1] in (3, 4) and not fortran else 1
  if len(shape) < 2 or min(shape[-2:]) < 2 or (fortran and len(shape) > 2):
    return plain
  height, width = shape[-2:]
  return replace(plain, width=height if fortran else width, height=width if fortran else height, channels=channels, transpose=fortran)


# ---------------------------------------------------------------------------- what's inside files of known formats

def entries_of(content: np.ndarray, name: str) -> Optional[Dict[str, Tuple[int, int]]]:
  """{ name: (size, checksum) } of an archive's files, a model's tensors. Nothing is decompressed. None for other formats, and corrupt files"""
  raw = content.tobytes()
  entries: Dict[str, Tuple[int, int]] = {}
  try:
    if name == 'ZIP':
      with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for info in archive.infolist()[:ENTRIES]:
          if not info.is_dir():
            entries[info.filename] = (info.file_size, info.CRC)
    elif name == 'tar':
      with tarfile.open(fileobj=io.BytesIO(raw), mode='r:') as tar:
        for member in tar:
          if member.isfile() and len(entries) < ENTRIES:
            entries[member.name] = (member.size, zlib.crc32(raw[member.offset_data:member.offset_data + member.size]))
    elif name == 'safetensors model':
      import json
      length = struct.unpack('<Q', raw[:8])[0]
      for tensor, info in list(json.loads(raw[8:8 + length]).items())[:ENTRIES]:
        if tensor != '__metadata__':
          start, end = info['data_offsets']
          entries[f"{tensor} ({info['dtype']} {'x'.join(map(str, info['shape']))})"] = (end - start, zlib.crc32(raw[8 + length + start:8 + length + end]))
    else:
      return None
  except (zipfile.BadZipFile, tarfile.TarError, ValueError, KeyError, TypeError, AttributeError, struct.error, NotImplementedError, OSError, EOFError):
    return None
  return entries


def listed(names: Sequence[str], most: int) -> str:
  return ', '.join(code(one_line(name, 120)) for name in names[:most]) + (f" and {len(names) - most} more" if len(names) > most else '')


def entries_lines(new: Dict[str, Tuple[int, int]], ref: Optional[Dict[str, Tuple[int, int]]], top: int) -> List[str]:
  if ref is None:
    return [f"It has {plural(len(new), 'entry').replace('entrys', 'entries')}: {listed(list(new), top)}."] if new else []
  changed = [name for name in new if name in ref and new[name] != ref[name]]
  groups = (('changed', changed), ('only in the new file', [n for n in new if n not in ref]), ('only in the reference', [n for n in ref if n not in new]))
  same = sum(new[name] == ref.get(name) for name in new)
  return [f"Of its {len(new)} entries, {same} are the same."] + [f"- {what}: {listed(names, top)}" for what, names in groups if names]


TEXT = re.compile(rb'[\x20-\x7e]{6,}')


def text_lines(new: np.ndarray, ref: np.ndarray, top: int) -> List[str]:
  """The texts that programs have on one side only: versions, paths, messages"""
  a, b = ([match.decode('ascii') for match in TEXT.findall(content.tobytes())] for content in (new, ref))
  in_a, in_b = set(a), set(b)
  lines = []
  for what, texts in (('added', [t for t in dict.fromkeys(a) if t not in in_b]), ('removed', [t for t in dict.fromkeys(b) if t not in in_a])):
    if texts:
      lines.append(f"- texts {what}: {listed(texts, top)}")
  return lines


# ---------------------------------------------------------------------------- what the answer says

def shown_layout(layout: Layout) -> str:
  return code(str(layout))


def contents_lines(contents: Contents, given: Union[Layout, Struct, None], layout: Optional[Layout], size: int) -> List[str]:
  """What the file is, or may be"""
  if contents.format:
    name, kind = contents.format
    says = f", with an array: {shown_layout(layout)}" if layout and not given else ''
    return [f"It's a file of the format {name} ({kind}){says}."]
  if given:
    return []
  if not contents.guesses:
    return [f"Nothing says what it is ({contents.entropy:.1f} bits of entropy per byte, of 8)."]
  first, *others = contents.guesses
  names = {'image': 'an image', 'numbers': 'numbers', 'records': 'an array of structs', 'compressed': 'compressed or encrypted data, or noise', 'constant': 'filled with the same byte', 'empty': 'an empty file'}
  text = lambda guess: names[guess.kind] + (f", {code(guess.text)}" if guess.text else '')
  lines = [f"Its bytes don't say what it is. {'It looks like' if first.sure == 'likely' else 'It may be'} {text(first)}: {'; '.join(first.why)}."]
  if first.kind == 'image' and first.layout and first.layout.frames(size) > 1:
    lines.append(f"That makes {first.layout.frames(size)} images.")
  if others:
    lines.append("Or: " + '; '.join(text(guess) for guess in others[:3]) + '.')
  return lines


def numbers_line(content: np.ndarray, layout: Layout) -> Optional[str]:
  if layout.colors in YUV:
    return None
  values = read_numbers(content[layout.offset:layout.offset + 64_000_000], layout.dtype, layout.big)
  finite = values[np.isfinite(values)] if DTYPES[layout.dtype].is_float else values
  if not len(finite):
    return None
  missing = len(values) - len(finite)
  return (f"{len(values):,} numbers from {short_number(np.min(finite))} to {short_number(np.max(finite))}, mean {short_number(float(np.mean(finite, dtype=np.float64)))}"
          + (f", {missing:,} missing or infinite" if missing else ''))


def fenced(text: str, info: str) -> str:
  from . import answers  # it imports us
  return answers.fenced(text, info)


def records_lines(content: np.ndarray, struct: Struct, skip: int) -> List[str]:
  rows = read_records(content[skip:skip + 65536], struct, RECORDS)
  def cell(value: Any) -> str:
    if isinstance(value, list):
      return '[' + ' '.join(cell(v) for v in value[:8]) + (' …]' if len(value) > 8 else ']')
    return value if isinstance(value, str) else str(value) if isinstance(value, int) else short_number(value)
  table = '\n'.join(' | '.join(one_line(cell(value), 40) for value in row) for row in [[item.name for item in struct.fields], *rows])
  return [f"The first {len(rows)} structs, of {struct.size} bytes:", fenced(table, 'text')] if rows else []


def hex_lines(a: np.ndarray, b: np.ndarray, found: Found, top: int) -> List[str]:
  """Where the bytes differ, the first places"""
  if not found.count:
    return []
  regions = found.regions[:top]
  lines = [f"Where ({plural(found.count, 'place')}{f', the first {len(regions)}' if found.count > len(regions) else ''}):"]
  dump = lambda content, at, length: ' '.join(f'{v:02X}' for v in content[at:at + min(length, 16)]) + (' …' if length > 16 else '')
  for region in regions:
    where = f"- {address(region.first)}, {plural(region.length, 'byte')}"
    if region.kind == 'changed':
      lines.append(f"{where}: {dump(b, region.second, region.length)} → {dump(a, region.first, region.length)}")
    else:
      side, at = (a, region.first) if region.kind == 'added' else (b, region.second)
      lines.append(f"{where} {region.kind}: {dump(side, at, region.length)}")
  return lines


def explain_parts(a: Source, b: Source) -> Explained:
  """What the parts we read of two large files say. We can't say they are identical"""
  size = min(a.size, b.size)
  compared = same = differ = 0
  step = 65536
  places = sorted({0, max(0, size - step), *(i * size // SAMPLES // 4096 * 4096 for i in range(SAMPLES))})
  for at in places:
    x, y = a.read(at, min(size, at + step)), b.read(at, min(size, at + step))
    equal = same_bytes(x, y, in_place(len(x), len(y)))
    compared, same, differ = compared + len(x), same + equal, differ + (equal < len(x))
  details = [] if a.size == b.size else [f"{short_size(abs(a.size - b.size))} {'more' if a.size > b.size else 'fewer'} than the reference ({short_size(b.size)})"]
  if same == compared:
    return Explained('unknown', f"No difference in the {short_size(compared)} we read", [*details, 'The rest may differ: the files are too large to read whole here'])
  return Explained('different', f"{percent(1 - same / compared)} of the bytes we read changed", [*details, f"In {differ} of the {plural(len(places), 'part')} we read"])


# ---------------------------------------------------------------------------- images

def as_pixels(content: np.ndarray, layout: Layout) -> images.Pixels:
  values = pixels_of(content, layout)
  if values.dtype != np.uint8:
    values = values.astype(np.float64 if values.dtype.itemsize == 8 else values.dtype.newbyteorder('='))
  return images.Pixels(values, 'binary')


def too_large_image(layout: Layout) -> Optional[str]:
  if layout.frame_bytes > FRAME_BYTES or (layout.width or 0) * (layout.height or 0) > FRAME_PIXELS:
    return f"An image of {layout.width}x{layout.height} is too large to show here: open it in the web app."
  return None


# ---------------------------------------------------------------------------- the answer

def look(new: Source, ref: Optional[Source], header: str, notes: Sequence[str], data: Dict[str, Any], *, path: str, layout: Optional[str] = None,
         where: str = 'differences', region: Optional[Sequence[int]] = None, max_size: int = 768, top: int = 10) -> Optional[Answer]:
  """The answer for a file, next to the reference's. None when it's text, and nobody said how to read it"""
  from .answers import images_answer
  given = reading_of(layout)
  with images.decoding:
    parts = new.parts()
    contents = guess_contents(parts, path)
    if contents.text and not given:
      return None
    best = contents.guesses[0] if contents.guesses else None
    records: Optional[Tuple[Struct, int]] = None
    chosen: Optional[Layout] = None
    if isinstance(given, Struct):
      records = given, 0
    elif given:
      chosen = given
    elif best and best.kind == 'records' and best.stride and best.layout:
      skip = best.layout.offset
      records = infer_struct(parts.head[skip:skip + max(65536, best.stride * 64)], best.stride), skip
    else:
      chosen = layout_of_npy(new.head, new.size) or next((guess.layout for guess in contents.guesses if guess.layout and guess.kind != 'records'), None)
    sure = bool(given or contents.format or (best and best.confidence >= 0.5))

    # to the byte: it says which sizes images can have
    lines = [f"A binary file of {plural(new.size, 'byte')}" + (f", {plural(ref.size, 'byte')} for the reference." if ref else '.')]
    lines += contents_lines(contents, given, chosen, new.size)
    whole, ref_whole = new.read_whole(), ref.read_whole() if ref else None
    explained: Optional[Explained] = None
    found, alignment = Found(), Alignment([], 0)
    if ref and whole is not None and ref_whole is not None:
      alignment = align(whole, ref_whole)
      found = regions_of(whole, ref_whole, alignment.parts)
      explained = explain(whole, ref_whole, alignment, found, chosen if sure else None, records)
    elif ref:
      explained = explain_parts(new, ref)
    if explained:
      lines.append(f"**What changed**: {explained.text}." + ''.join(f"\n- {line}" for line in explained.details))
    data = {**data, 'view': 'binary', 'layout': str(given or chosen or ''), 'change': explained.kind if explained else None}

    # as an image: what models see best
    is_image = chosen and chosen.width and chosen.height and (given or contents.format or (best and best.kind == 'image'))
    if chosen and is_image and chosen.offset < new.size:
      too_large = too_large_image(chosen)
      if too_large:
        lines.append(too_large)
      else:
        return image_answer(new, ref, chosen, found, explained, header, [*notes, *lines], data, images_answer, where, region, max_size, given is None)

    if records:
      struct, skip = records
      if not given:
        lines.append(f"A struct that makes sense of them (its fields' names and types are guesses, give the real one as `layout`):\n{fenced(str(struct), 'c')}")
      elif (new.size - skip) % struct.size:
        lines.append(f"The file isn't a whole number of these structs of {struct.size} bytes: {plural((new.size - skip) % struct.size, 'byte')} left at the end.")
      lines += records_lines(parts.head, struct, skip)
    elif chosen and sure:
      for name, source, content in (('', new, whole), ('Reference: ', ref, ref_whole)):
        if source and (line := numbers_line(content if content is not None else source.read(0, 4 * HEAD), chosen)):
          lines.append(f"{name}{line}{'' if content is not None else ' (in its first MB)'}.")
    if whole is not None and contents.format:
      entries = entries_of(whole, contents.format[0])
      if entries is not None and not (explained and explained.kind == 'identical'):
        lines += entries_lines(entries, entries_of(ref_whole, contents.format[0]) if ref_whole is not None else None, top)
      elif contents.format[1] in ('program', 'firmware') and ref_whole is not None:
        lines += text_lines(whole, ref_whole, top)
    if whole is not None and ref_whole is not None and explained and explained.kind not in ('identical', 'byteswapped', 'offset', 'gain', 'moved'):
      lines += hex_lines(whole, ref_whole, found, top)
    if not given and not contents.format and new.size:
      lines.append("To read it another way, call again with `layout`: e.g. `uint16 640x480 +32`, or a C struct.")
  return Answer('\n'.join([header, *notes, *lines, *files_line(data['links'])]), data)


def image_answer(new: Source, ref: Optional[Source], layout: Layout, found: Found, explained: Optional[Explained], header: str, notes: List[str], data: Dict[str, Any],
                 images_answer: Callable[..., Answer], where: str, region: Optional[Sequence[int]], max_size: int, guessed: bool) -> Answer:
  count, frame = max(1, layout.frames(new.size)), 0
  if count > 1:
    # the first one that changed
    changed = next((r.first for r in found.regions if r.first >= layout.offset), layout.offset)
    frame = min(count - 1, (changed - layout.offset) // layout.frame_bytes)
    notes.append(f"Shown: image {frame + 1} of {count}" + (', the first that changed.' if found.count else '.') + f" For another, add {layout.frame_bytes} bytes per image to the layout's `+` offset.")
  elif new.size - layout.offset < layout.frame_bytes:
    notes.append(f"The file ends before the image does: {percent((new.size - layout.offset) / layout.frame_bytes)} of it is there, the rest is shown as 0.")
  start = layout.offset + frame * layout.frame_bytes
  read = lambda source, layout: as_pixels(source.read(start, start + layout.frame_bytes), layout)
  ref_layout = layout
  if explained and explained.kind == 'byteswapped' and DTYPES[layout.dtype].size > 1:
    ref_layout = replace(layout, big=not layout.big)
    notes.append(f"The reference is read as {'big' if ref_layout.big else 'little'} endian.")
  pixels, ref_pixels = read(new, layout), read(ref, ref_layout) if ref and ref.size > start and not (explained and explained.kind == 'identical') else None
  if line := numbers_line(new.read(start, start + layout.frame_bytes), replace(layout, offset=0)):
    notes.append(f"{line}.")
  difference = None
  if ref_pixels:
    difference = images.Difference(pixels, ref_pixels)
    if difference.peak == 65535 and ref_pixels.values.max() < 4096:
      difference.peak = 4095.0  # a sensor's 12 bits
    pixels.window = ref_pixels.window = images.value_range(ref_pixels)
    if new.whole is None:
      notes.append(f"In this image: {difference.summary()}")
  if layout.channels not in (1, 3, 4):
    notes.append(f"Only the first of its {layout.channels} channels is drawn.")
  if guessed:
    notes.append("If it doesn't look like an image, or it's slanted, call again with `layout`: e.g. `uint16 640x480 +32`, `raw10 4000x3000 rggb`.")
  if explained and explained.kind in ('reordered', 'offset', 'gain'):
    where = 'whole'  # everywhere
  converted = '' if pixels.values.dtype == np.uint8 else 'Drawn in 8 bits' + (', with the same range for both.' if ref_pixels else '.')
  same = '' if not difference or difference.changed else 'This image is the same in both.'
  answer = images_answer(header, notes, data, pixels, ref_pixels, lambda: difference.regions() if difference else [], where, region, max_size, converted,
                         "the largest average difference there, as a share of the values' range", same)
  answer.data.update(view='binary')
  return answer
