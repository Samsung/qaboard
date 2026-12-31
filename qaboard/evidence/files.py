"""
`compare_files` of `qa mcp`: two files of anyone's, next to each other, without a project or a run. By their type, like
look_at_output (qaboard/evidence/answers.py), whose answers, viewers and limits it shares.

A file is named by a path or a URL. Who reads it, and what may be read:
- **A path in QA-Board's storage** (a storage people share with the server), and URLs of QA-Board's files (/s/...):
  QA-Board, with the caller's token. It decides, like in the file browser (backend/backend/api/files.py
  check_read_access). Its image server converts images, whatever their format, and streams them to the app.
- **A path on this computer**, when `qa mcp` runs where the person works (`folders`): only in the folders it was started
  with (`--files`, else the folder it starts in), hidden files left out. A chat client's model reads what we read, and
  text in a log can ask it to: it doesn't get the person's keys because it knows where they are.
- **Any other http(s) URL** (qaboard/public_hosts.py), without any credentials. `qa mcp --http` runs inside a network
  its callers may not be in: public addresses only, and the hosts admins list in QABOARD_MCP_URL_HOSTS.

Files are found by content when their name doesn't say their type: people name them before.json and after.json.
"""
import base64
import json
import os
import posixpath
import re
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote, unquote, urlsplit

from . import outputs as evidence_outputs
from .answers import APP_BYTES, CONVERTED, TEXT_BYTES, Image, asked_part, binary_sizes, bytes_answer, decode_text, image_services, images_answer, text_diff
from .base import Answer, Api, EvidenceError, TooLarge, code, extension, files_line, format_bytes, one_line
from .outputs import FORMATS, FORMAT_BYTES, Context, OutputType
from ..http_client import ResultsError

# Images we decode ourselves
IMAGE_BYTES = 64_000_000
DOCS = 'https://samsung.github.io/qaboard/docs/mcp#compare-files'


def url_hosts() -> List[str]:
  """The hosts admins let `qa mcp --http` read URLs from, wherever they are: QABOARD_MCP_URL_HOSTS, or `none` for no URLs"""
  from ..site_config import site_config
  return [host for host in re.split(r'[\s,]+', str(site_config('QABOARD_MCP_URL_HOSTS') or '').lower()) if host]


def default_folders() -> List[Path]:
  """The folder `qa mcp` starts in: a project's, for coding agents. Chat clients start it in / or in the home: nothing"""
  here = Path.cwd().resolve()
  return [] if here in (Path(here.anchor), Path.home().resolve()) or here in Path.home().resolve().parents else [here]


@dataclass
class File:
  name: str                                    # its base name: it says its type
  shown: str                                   # how answers name it
  read: Callable[[int, bool], bytes]           # (at most this many bytes, cut or raise TooLarge)
  link: Optional[str] = None                   # where people open it
  served: Optional[str] = None                 # its path on QA-Board's server, /s/...
  read_part: Optional[Callable[[int, int], Tuple[bytes, int]]] = None

  def part(self, start: int, end: int) -> Tuple[bytes, int]:
    """(The bytes from `start` to `end`, excluded, the file's size)"""
    if self.read_part:
      return self.read_part(start, end)
    content = self.read(IMAGE_BYTES, False)
    return content[start:end], len(content)

  @property
  def run(self) -> Dict[str, Any]:
    """What evidence.Image and the images' endpoints take: the folder it's in"""
    assert self.served
    return {'output_dir_url': posixpath.dirname(self.served)}


class Files:
  """Finds the files people and models name. `folders`: those we may read on this computer, None when it isn't theirs"""

  def __init__(self, api: Api, folders: Optional[Sequence[Path]] = None):
    self.api = api
    self.folders = None if folders is None else [Path(folder).expanduser().resolve() for folder in folders]

  @property
  def shared(self) -> bool:
    """Whether QA-Board's server has a storage that people know by its paths"""
    return bool((self.api.config().get('storage') or {}).get('shared_paths'))

  def find(self, place: str) -> File:
    place = place.strip()
    if not place or '\x00' in place:
      raise EvidenceError("Which files? Give a path or a URL for `new` and for `reference`.")
    if re.match(r'https?://', place, re.IGNORECASE):
      return self.at_url(place)
    if place.lower().startswith('file://'):
      place = unquote(urlsplit(place).path)
    elif re.match(r'[a-z][a-z0-9+.-]+://', place, re.IGNORECASE):
      raise EvidenceError(f"{code(place.split('://')[0] + '://')} isn't read here: give an http(s) URL (for a bucket's file, a pre-signed one).")
    return self.at_path(place)

  # ---- paths
  def at_path(self, place: str) -> File:
    why = None
    if self.folders is not None:
      found, why = self.on_this_computer(place)
      if found:
        return found
    if place.startswith('/') and self.shared:
      file = self.on_the_server(posixpath.normpath('/' + place.lstrip('/')))
      try:
        file.read(1, True)
        return file
      except (ResultsError, TooLarge) as e:
        refused = f"QA-Board's server doesn't give {code(place)}: {one_line(str(e), 200)}."
        raise EvidenceError(f"{why} {refused}" if why else refused) from e
    if why:
      raise EvidenceError(why)
    if self.shared:
      raise EvidenceError(f"{code(place)} isn't an absolute path: give the file's path in the storage shared with QA-Board, or a URL.")
    raise EvidenceError(f"This QA-Board can't read {code(place)}: it shares no storage with you. Give URLs, or run `qa mcp` on the computer that has the files ({DOCS}).")

  def on_this_computer(self, place: str) -> Tuple[Optional[File], Optional[str]]:
    """(the file, None), or (None, why not)"""
    folders = self.folders or []
    path = Path(place).expanduser()
    if not path.is_absolute():
      if not folders:
        return None, f"{code(place)}: `qa mcp` reads no folder of this computer. Start it with `--files <folder>` ({DOCS})."
      path = folders[0] / path
    # symlinks resolved: one in a folder can lead out of it
    real = Path(os.path.realpath(path))
    folder = next((folder for folder in folders if real.is_relative_to(folder)), None)
    if folder is None:
      return None, (f"{code(place)} isn't in a folder `qa mcp` may read on this computer ({', '.join(code(f) for f in folders) or 'none'}): "
                    f"the person can start it with `--files <folder>` ({DOCS}).")
    if any(part.startswith('.') for part in real.relative_to(folder).parts):
      return None, f"{code(place)} is hidden, or in a hidden folder: `qa mcp` doesn't read those."
    if real.is_dir():
      names = sorted(p.name for p in real.iterdir() if not p.name.startswith('.'))
      return None, f"{code(place)} is a folder: give a file. It has {evidence_outputs.names(names) if names else 'none'}."
    if not real.is_file():  # nor devices and pipes, that never end
      return None, f"There is no file {code(place)} on this computer."

    def read(most: int, cut: bool) -> bytes:
      try:
        with open(real, 'rb') as f:
          content = f.read(most + 1)
      except OSError as e:
        raise EvidenceError(f"Can't read {code(place)}: {e.strerror}.") from e
      return limited(content, most, cut)

    def read_part(start: int, end: int) -> Tuple[bytes, int]:
      try:
        with open(real, 'rb') as f:
          f.seek(start)
          return f.read(max(0, end - start)), os.fstat(f.fileno()).st_size
      except OSError as e:
        raise EvidenceError(f"Can't read {code(place)}: {e.strerror}.") from e
    return File(real.name, place, read, read_part=read_part), None

  def on_the_server(self, path: str) -> File:
    served = f"/s{quote(path)}"
    # evidence.Image and the API quote the name themselves: `served` is a URL's path, its last part apart
    folder, name = posixpath.split(path)
    file = File(name, path, lambda most, cut: self.api.fetch(served, max_bytes=most, truncate=cut), link=f"{self.api.public_url}{served}")
    file.served = f"/s{quote(folder).rstrip('/')}/{name}"
    file.read_part = lambda start, end: self.api.fetch_part(served, start, end)
    return file

  # ---- URLs
  def at_url(self, url: str) -> File:
    for ours in (self.api.public_url, self.api.server):
      if url.startswith(f"{ours}/s/"):
        return self.on_the_server(posixpath.normpath(unquote(urlsplit(url[len(ours) + 2:]).path)))
      if url.startswith(f"{ours}/"):
        raise EvidenceError("This URL is a page of QA-Board, not a file: `compare` and `look_at_output` read results. Files' URLs have /s/ after the server's name.")
    from .. import public_hosts
    hosts = url_hosts() if self.folders is None else []
    if hosts == ['none']:
      raise EvidenceError("This QA-Board doesn't read URLs of other servers (QABOARD_MCP_URL_HOSTS): give paths in its storage.")
    source = raw_url(url)
    # URLs can be signed: what's after the ? isn't repeated, here or in links
    parts = urlsplit(url)
    shown = f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}{parts.path}"
    name = unquote(parts.path).rstrip('/').rpartition('/')[2] or public_hosts.host_of(url)
    kept: List[bytes] = []

    def read(most: int, cut: bool) -> bytes:
      import requests
      if not kept:
        try:
          # whole, once: servers may not take ranges, and signed URLs may work once
          content, content_type = public_hosts.read_url(source, max(most, IMAGE_BYTES), public_only=self.folders is None, trusted=hosts)
        except public_hosts.Refused as e:
          advice = (" Files of your own network: paths in its storage, `qa mcp` on your computer, or an admin adds the host to QABOARD_MCP_URL_HOSTS."
                    if self.folders is None else '')
          raise EvidenceError(f"{code(shown)} isn't read: {e}.{advice}") from e
        except public_hosts.TooMuch as e:
          raise TooLarge(f"{shown} is larger than {format_bytes(max(most, IMAGE_BYTES))}") from e
        except requests.HTTPError as e:
          raise EvidenceError(f"{code(shown)} answered {e.response.status_code}. URLs are read without signing in: use a public or a pre-signed one.") from e
        except requests.RequestException as e:
          raise EvidenceError(f"Can't read {code(shown)} ({type(e).__name__}).") from e
        if content_type.startswith('text/html') and extension(name) not in ('html', 'htm'):
          raise EvidenceError(f"{code(shown)} is a web page, not a file: maybe one to sign in, or that shows the file. Use the URL that downloads it.")
        kept.append(content)
      return limited(kept[0], most, cut)
    return File(name, shown, read, link=None if parts.query else url)


def limited(content: bytes, most: int, cut: bool) -> bytes:
  if len(content) > most and not cut:
    raise TooLarge(f"larger than {format_bytes(most)}")
  return content[:most]


def raw_url(url: str) -> str:
  """The file itself, for the pages where GitHub and GitLab show a file: people copy those"""
  parts = urlsplit(url)
  if parts.netloc.lower() == 'github.com':
    path = re.sub(r'^(/[^/]+/[^/]+)/blob/', r'\1/raw/', parts.path)
  else:
    path = parts.path.replace('/-/blob/', '/-/raw/', 1)
  return parts._replace(path=path, fragment='').geturl() if path != parts.path else url


# ---------------------------------------------------------------------------- their type

def type_of(file: File, declared: Optional[str]) -> OutputType:
  """The type the caller says (like `type` in qaboard.yaml), else by the file's name, else by its content"""
  if declared:
    if not evidence_outputs.has_viewer(declared):
      closest = evidence_outputs.closest_viewer_type(declared)
      raise EvidenceError(f"Unknown type {code(declared)}." + (f" Did you mean {code(closest)}?" if closest else '') + " Leave it out to have it found.")
    return OutputType(evidence_outputs.declared_kind(declared), declared)
  kind = evidence_outputs.output_type(file.name, [])
  if kind.kind not in ('text', 'binary'):
    return kind
  head = file.part(0, 65536)[0]
  if kind.kind == 'binary' and head[:2] != b'\x1f\x8b' and b'\x00' in head[:8000]:
    # its start says enough: it may have gigabytes
    return OutputType(kind_of_content(head, file.name) or 'binary')
  try:
    found = kind_of_content(evidence_outputs.gunzipped(file.read(FORMAT_BYTES, False)), file.name)
  except (TooLarge, OSError, EOFError, zlib.error):
    return kind
  return OutputType(found) if found else kind


def kind_of_content(content: bytes, name: str) -> Optional[str]:
  """The type of a file whose name doesn't say it, when its content does"""
  if b'\x00' in content[:8000]:
    from .images import peek
    return 'image' if peek(content) else None
  if extension(name) in ('json', '') or content.lstrip()[:1] in (b'{', b'['):
    try:
      data = json.loads(content)
    except (ValueError, RecursionError):
      data = None
    if isinstance(data, dict) and isinstance(data.get('data'), list) and isinstance(data.get('layout'), dict):
      return 'plotly'
  for kind in ('junit', 'benchmarks'):
    try:
      if evidence_outputs.in_format(FORMATS[kind], content, Context(name, None)):
        return kind
    except (ValueError, TooLarge, RecursionError):
      continue
  return None


# ---------------------------------------------------------------------------- answers

def compare_files(files: Files, new: str, reference: str, type: Optional[str] = None, where: str = 'differences',
                  region: Optional[Sequence[int]] = None, max_size: int = 768, top: int = 10, layout: Optional[str] = None) -> Answer:
  """Two files, by their type: what changed from `reference` to `new`. layout: how to read binary files (qaboard/binary.py)"""
  a, b = files.find(new), files.find(reference)
  header = f"## {code(a.shown)} vs {code(b.shown)}"
  links = {name: link for name, link in (('file', a.link), ('reference_file', b.link)) if link}
  # `compared`: what the app asks compare_files_content for
  data: Dict[str, Any] = {'version': 1, 'path': a.name, 'links': links, 'compared': {'new': new, 'reference': reference, **({'type': type} if type else {})},
                          'names': {'new': a.shown, 'reference': b.shown}}

  def as_binary() -> Optional[Answer]:
    from . import binaries
    return binaries.look(binaries.Source(a.part), binaries.Source(b.part), header, [], data, path=a.name, layout=layout, where=where, region=region, max_size=max_size, top=top)
  try:
    kind = OutputType('binary', 'binary') if layout else type_of(a, type)
    if kind.kind in ('binary', 'other'):
      answer = as_binary()
      if answer:
        return answer
    if kind.kind == 'image':
      return compare_images(files, a, b, header, data, where, region, max_size)
    notes: List[str] = []
    if kind.kind in FORMATS:
      form, context = FORMATS[kind.kind], Context(a.name, kind.declared)
      try:
        contents = [evidence_outputs.in_format(form, file.read(FORMAT_BYTES, False), Context(file.name, kind.declared)) for file in (a, b)]
        return evidence_outputs.compared(kind, *contents, context, header, notes, data, top)
      except ValueError as e:
        notes.append(f"Not both {form.label} files QA-Board reads ({one_line(str(e), 200)}): compared as text.")
    return compare_text(a, b, header, notes, data, as_binary)
  except TooLarge as e:
    raise EvidenceError(f"Too large to compare here: {e}.") from e
  except ResultsError as e:
    raise EvidenceError(f"QA-Board's server doesn't give one of the files: {e}") from e


def compare_text(a: File, b: File, header: str, notes: List[str], data: Dict[str, Any], as_binary: Callable[[], Optional[Answer]]) -> Answer:
  contents = []
  for file in (a, b):
    content = file.read(FORMAT_BYTES, True)
    try:
      contents.append(evidence_outputs.gunzipped(content))
    except (OSError, EOFError, zlib.error) as e:
      raise EvidenceError(f"Can't decompress {code(file.shown)}: {e}") from e
  lines = [header, *notes]
  sizes = f"{format_bytes(len(contents[0]))}, {format_bytes(len(contents[1]))} for the reference"
  if contents[0] == contents[1]:
    lines += [f"The files are identical ({format_bytes(len(contents[0]))}).", *files_line(data['links'])]
    return Answer('\n'.join(lines), {**data, 'view': 'identical'})
  texts = [decode_text(content[:TEXT_BYTES]) for content in contents]
  if texts[0] is None or texts[1] is None:
    answer = as_binary()
    if answer:
      return answer
    first = next((i for i, (x, y) in enumerate(zip(*contents)) if x != y), min(map(len, contents)))
    lines += [f"Binary files, different from byte {first} on ({sizes}).", *files_line(data['links'])]
    return Answer('\n'.join(lines), {**data, 'view': 'binary'})
  lines += text_diff(texts[0], texts[1], a.name, b.name, any(len(content) > TEXT_BYTES for content in contents))
  lines += files_line(data['links'])
  return Answer('\n'.join(lines), {**data, 'view': 'text'})


def compare_images(files: Files, a: File, b: File, header: str, data: Dict[str, Any], where: str, region: Optional[Sequence[int]], max_size: int) -> Answer:
  api = files.api
  if a.served and b.served:
    # the image server's work: any format, nothing is downloaded here
    (new, name), (reference, ref_name) = (posixpath.split(a.served), posixpath.split(b.served))
    def differences() -> List[Dict[str, Any]]:
      return api.post('output/image/diff', {'output_dir_url_new': new, 'output_dir_url_ref': reference, 'path': name, 'path_ref': ref_name, 'count': 3})
    return images_answer(header, [], data, Image(api, a.run, name), Image(api, b.run, ref_name), differences, where, region, max_size, CONVERTED)

  from . import images
  most = images.MAX_PIXELS_SHARED if files.folders is None else images.MAX_PIXELS
  contents = [file.read(IMAGE_BYTES, False) for file in (a, b)]
  with images.decoding:
    pixels, ref_pixels = (images.decode(content, code(file.shown), most) for content, file in zip(contents, (a, b)))
    notes = [note for note in (pixels.note, ref_pixels.note) if note]
    difference = None
    try:
      difference = images.Difference(pixels, ref_pixels)
      notes.append(difference.summary())
    except EvidenceError as e:
      notes.append(str(e))
    if pixels.values.dtype == ref_pixels.values.dtype:
      # drawn alike: a brighter image must look brighter
      pixels.window = ref_pixels.window = images.value_range(ref_pixels)
    converted = "" if pixels.values.dtype == 'uint8' else "Drawn in 8 bits, with the same range for both: the numbers above are of the files' own values."
    data = {**data, 'notes': notes}
    return images_answer(header, notes, data, pixels, ref_pixels, lambda: difference.regions() if difference else [], where, region, max_size, converted,
                         "the largest average difference there, as a share of the values' range", "" if difference is None or difference.changed else "The images are the same.")


def files_part(files: Files, place: str, part: Sequence[int]) -> Answer:
  """Some bytes of one of the files, for the app's viewer of binary files, like output_part for runs"""
  start, end = asked_part(part)
  try:
    content, size = files.find(place).part(start, end)
  except ResultsError as e:
    raise EvidenceError(f"Can't read {code(one_line(place, 200))}: {e}") from e
  return bytes_answer(content, size, start)


def files_content(files: Files, new: str, reference: str, type: Optional[str] = None) -> Answer:
  """
  The two files for the viewers of the app (webapp/src/mcp-app/), like output_content and image_access for runs: text
  and formats whole (`content`); images as QA-Board streams them (`image_access`), or the files (`image_files`).
  Not an answer for models: compare_files is.
  """
  a, b = files.find(new), files.find(reference)
  links = {name: link for name, link in (('file', a.link), ('reference_file', b.link)) if link}
  said = "The files are in this answer's data, for QA-Board's app. To compare files, call `compare_files`."
  base = {'version': 1, 'path': a.name, 'names': {'new': a.shown, 'reference': b.shown}, 'links': links}
  try:
    kind = type_of(a, type)
    if kind.kind == 'image':
      if a.served and b.served:
        return Answer(said, {**base, **stream(files.api, a, b)})
      return Answer(said, {**base, 'view': 'image_files', 'new': image_file(a), 'reference': image_file(b)})
    if kind.kind in ('binary', 'other'):
      sizes = binary_sizes([a.part, b.part], True)
      if sizes:
        return Answer(said, {**base, 'view': 'content', 'kind': 'binary', 'declared': kind.declared, 'sizes': {'new': sizes[0], 'reference': sizes[1]}, 'notes': []})
    # formats are parsed whole; text can be cut
    cut, truncated, texts = kind.kind not in FORMATS and kind.kind != 'other', False, []
    for file in (a, b):
      content = evidence_outputs.gunzipped(file.read(APP_BYTES + 1 if cut else APP_BYTES, cut))
      if len(content) > APP_BYTES:
        if not cut:
          raise TooLarge(f"{file.shown} is larger than {format_bytes(APP_BYTES)}")
        content, truncated = content[:APP_BYTES], True
      text = decode_text(content)
      if text is None:
        raise EvidenceError(f"{code(file.shown)} is a binary file.")
      texts.append(text)
  except TooLarge as e:
    raise EvidenceError(f"Too large for the app: {e}.") from e
  except ResultsError as e:
    raise EvidenceError(f"QA-Board's server doesn't give one of the files: {e}") from e
  except (OSError, EOFError, zlib.error) as e:
    raise EvidenceError(f"Can't decompress one of the files: {e}") from e
  return Answer(said, {**base, 'view': 'content', 'kind': kind.kind, 'declared': kind.declared, 'new': texts[0], 'reference': texts[1], 'truncated': truncated, 'notes': []})


def image_file(file: File) -> Dict[str, str]:
  from .images import as_browser_shows
  content = file.read(APP_BYTES, False)
  mime = as_browser_shows(content)
  if not mime:
    raise EvidenceError(f"Browsers don't show {code(file.shown)} as it is.")
  return {'mime': mime, 'data': base64.b64encode(content).decode()}


def stream(api: Api, a: File, b: File) -> Dict[str, Any]:
  runs = {side: (file.run, posixpath.basename(file.served or '')) for side, file in (('new', a), ('reference', b))}
  return {'view': 'image_access', **image_services(api, runs)}

