"""
Inputs in a bucket: a project whose inputs are in object storage connects it in Admin → Storage with the purpose
`inputs` (backend/buckets.py), and names them by URL: database `s3://bucket/folder`, path `scene/0001.raw`.
QA-Board only reads them. Design: docs/design/bucket-inputs.md.

- **Who reaches what**: the buckets of inputs a project's scope connects (several if it wants), and under them only.
  A URL nobody connected is a name, like the path of a folder the server doesn't mount.
- **A path on the server for each**: VIRTUAL_ROOT/<bucket>/<key>. Nothing is there: it is how the code that reads files by
  path (the viewers' /s/ URLs, the image server, thumbnails, pixel readouts) names them. `bucket_files.find` gives their
  bucket and key, so nginx proxies them and `bucket_files.local_copy` copies them like the runs' files in buckets;
  `api/files.py` `check_read_access` says who reads them: who reads a project a bucket that reaches them is for,
  and with that bucket's credentials (`bucket_for`).
  The web app builds the same path (webapp/src/utils/paths.js `input_file_path`).
- **`qa` gets them through us**: it asks what is under a folder (`listing`) and for URLs signed for an input's files
  (`signed`), then downloads from the bucket (qaboard/bucket_inputs.py). Credentials never leave the server.
"""
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, List, Optional, Tuple

from . import buckets

logger = logging.getLogger(__name__)

SCHEME = 's3://'
# where inputs in buckets are for the code that names files by path. No folder of the server: nothing is ever there
VIRTUAL_ROOT = '/qaboard-bucket-inputs'
# what one listing gives `qa`, and one request signs
MAX_LISTED = 100_000
MAX_SIGNED = 5_000
# `qa` downloads right after it asks; a batch of big inputs on a slow link still needs time
SIGNED_LIFETIME = 3600
KEY = re.compile(r'[^\0\\]+')


def is_url(value) -> bool:
  return isinstance(value, str) and value.startswith(SCHEME)


def join(database: str, path: str = '') -> str:
  """s3://bucket/folder + scene/0001.raw => s3://bucket/folder/scene/0001.raw"""
  database, path = str(database).rstrip('/'), str(path or '').strip('/')
  return f"{database}/{path}" if path else database


def parse(url: str) -> Optional[Tuple[str, str]]:
  """(the bucket's name, the key) of s3://bucket/some/key, None when it isn't one we'd read ("..", "//", a bad name)"""
  if not is_url(url):
    return None
  name, _, key = url[len(SCHEME):].partition('/')
  key = key.strip('/')
  if not buckets.BUCKET_NAME.fullmatch(name):
    return None
  if key and (not KEY.fullmatch(key) or any(part in ('', '.', '..') for part in key.split('/'))):
    return None
  return name, key


def virtual_path(database, path='') -> Optional[str]:
  """The server path that names an input in a bucket (see the module's docstring), None when it isn't one"""
  parsed = parse(join(str(database or ''), str(path or '')))
  if parsed is None:
    return None
  name, key = parsed
  return f"{VIRTUAL_ROOT}/{name}/{key}" if key else f"{VIRTUAL_ROOT}/{name}"


def is_virtual(path) -> bool:
  path = str(path)
  return path == VIRTUAL_ROOT or path.startswith(VIRTUAL_ROOT + '/')


def url_of(path) -> Optional[str]:
  """s3://bucket/key of a virtual path, None for other paths (and for the root itself)"""
  path = str(path)
  if not path.startswith(VIRTUAL_ROOT + '/'):
    return None
  rest = path[len(VIRTUAL_ROOT) + 1:].strip('/')
  return f"{SCHEME}{rest}" if rest and parse(f"{SCHEME}{rest}") is not None else None


# Requests that have no user of their own (the image server asks for files nginx already checked for who asks)
_any_reader: ContextVar[bool] = ContextVar('bucket_inputs_any_reader', default=False)


@contextmanager
def for_any_reader():
  token = _any_reader.set(True)
  try:
    yield
  finally:
    _any_reader.reset(token)


def reaching(url: str) -> List[buckets.Bucket]:
  """The enabled buckets of inputs that reach a URL, whoever connected them: the longest folder first"""
  if parse(url) is None or buckets.policy() == 'off':
    return []
  url = url if url.endswith('/') else url + '/'
  found = [b for b in buckets.buckets() if b.enabled and 'inputs' in b.purposes and url.startswith(b.url)]
  return sorted(found, key=lambda b: (-len(b.url), b.id or 0))


def bucket_for(url: str, project_id: Optional[str] = None) -> Optional[buckets.Bucket]:
  """
  The bucket of inputs a URL is read from. For a project: its own (the most specific). Without one, in a request:
  the first one connected for a project **the user reads** (api/files.py `reads_scope`): files are signed with the
  credentials of a bucket the reader has a right to, never with another project's that happens to reach the same
  bucket. Outside of requests (jobs), and for the image server: any.
  """
  if project_id is not None:
    return buckets.for_inputs(url, project_id) if parse(url) is not None else None
  found = reaching(url)
  if not found or _any_reader.get():
    return found[0] if found else None
  from flask import has_request_context
  if not has_request_context():
    return found[0]
  from .api.files import reads_scope
  return next((b for b in found if reads_scope(b.scope)), None)


def key_of(url: str) -> str:
  parsed = parse(url)
  return parsed[1] if parsed else ''


def find(path):
  """The BucketFile of a virtual path, for bucket_files.find: None when no bucket of inputs the user reads reaches it"""
  from .bucket_files import BucketFile
  url = url_of(path)
  bucket = bucket_for(url) if url else None
  if bucket is None:
    return None
  key = key_of(url)
  relative = key[len(bucket.prefix):] if key.startswith(bucket.prefix) else ''
  return BucketFile(bucket, key, relative, '', bucket.url)


def connected_for(path) -> bool:
  """Whether any bucket of inputs reaches a virtual path, whoever reads it"""
  url = url_of(path)
  return bool(url and reaching(url))


def server_reads(database, path='', project_id: Optional[str] = None) -> bool:
  """Whether a bucket of inputs (of the project, when given) reaches the input: the server makes its thumbnails, the viewers open it"""
  if not is_url(str(database or '')):
    return False
  url = join(str(database), str(path or ''))
  return bool(buckets.for_inputs(url, project_id) if project_id else reaching(url))


def connected(project_id: str) -> List[dict]:
  """The buckets of inputs a project reads, for `qa` and the web app: [{url, scope}]. No secrets, no options"""
  return [{"url": b.url, "scope": b.scope} for b in buckets.inputs_of(project_id)]


class NotConnected(buckets.BucketError):
  def __init__(self, url: str, project_id: str):
    known = ', '.join(b.url for b in buckets.inputs_of(project_id))
    super().__init__(
      f"No bucket of inputs connected for {project_id} reaches {url}"
      + (f" (it reads {known})." if known else ": its owners connect one in the project's Admin → Storage, for \"Inputs\"."),
      'bucket_not_connected', 404)


def bucket_of(project_id: str, url: str) -> buckets.Bucket:
  """The project's bucket of inputs for a URL, or NotConnected (also for URLs we wouldn't read)"""
  bucket = bucket_for(url, project_id)
  if bucket is None:
    raise NotConnected(url, project_id)
  return bucket


def objects(bucket: buckets.Bucket, prefix: str, limit: int) -> Iterator[dict]:
  """The files under a key prefix: {"key", "size", "modified", "etag"?}, without the empty "folders" consoles make"""
  for item in buckets.list_objects(bucket, prefix, limit=limit):
    if 'key' in item and not item['key'].endswith('/'):
      yield item


def listing(project_id: str, database: str, prefix: str = '', limit: int = MAX_LISTED) -> dict:
  """
  The files of a database in a bucket whose path starts with `prefix` (any text, not only a folder: a glob's literal
  start): {"files": [{"path", "size"}], "truncated"}, paths relative to the database, sorted. Raises BucketError.
  """
  bucket = bucket_of(project_id, database)
  root = key_of(database)
  root = f"{root}/" if root else ''
  files = []
  truncated = False
  try:
    for item in objects(bucket, root + prefix.lstrip('/'), limit + 1):
      if len(files) >= limit:
        truncated = True
        break
      files.append({"path": item['key'][len(root):], "size": item['size']})
  except buckets.BucketError:
    raise
  except Exception as e:
    raise buckets.BucketError(f"The bucket of inputs ({bucket.url}) couldn't be listed: {buckets.describe(e)}", 'bucket_refused', 502)
  files.sort(key=lambda f: f['path'])
  return {"files": files, "truncated": truncated}


GLOB_CHARACTERS = re.compile(r'[*?\[]')


def sidecar_patterns(key: str, rules=None) -> List[str]:
  """
  The keys, or glob patterns of keys, of a file input's sidecars by the sidecar rules qa and the server share
  (QABOARD_INPUT_SIDECARS, qaboard.input_collections.sidecar_rules), but those input_objects lists anyway: next to it
  and named `<stem>.<anything>`. 'night/0001.raw' with {".raw": ["{stem}/{stem}.cde"]}: ['night/0001/0001.cde'].
  The default rules ({stem}.metadata.yaml, {stem}.yaml) need nothing more.
  """
  import posixpath
  from qaboard.input_collections import sidecar_rules
  rules = sidecar_rules() if rules is None else rules
  folder, _, name = key.rpartition('/')
  stem, dot, suffix = name.rpartition('.')
  stem, suffix = (stem, f".{suffix}".lower()) if dot and stem else (name, '')
  patterns = [*rules.get('*', []), *(rules.get(suffix, []) if suffix else [])]
  found: List[str] = []
  for pattern in patterns:
    glob = bool(GLOB_CHARACTERS.search(pattern))
    escape = (lambda text: re.sub(r'([*?\[])', r'[\1]', text)) if glob else (lambda text: text)
    try:
      relative = pattern.format(stem=escape(stem), name=escape(name))
    except (KeyError, IndexError, ValueError):
      continue
    full = posixpath.normpath(f"{folder}/{relative}" if folder else relative)
    if full.startswith('../') or full == '..' or full.startswith('/') or full == key:
      continue
    # listed with the input already: next to it, `<stem>.<anything>`
    covered = full.rpartition('/')[0] == folder and full.rpartition('/')[2].startswith(f"{escape(stem)}.")
    if not covered and full not in found:
      found.append(full)
  return found


def input_objects(bucket: buckets.Bucket, key: str, limit: int) -> Tuple[List[dict], bool, bool]:
  """
  What an input is made of: (its objects, is_folder, truncated). A file: the object, and the files next to it that
  share its name up to the extension (sidecars: 0001.raw, 0001.metadata.yaml), with those of the sidecar rules
  elsewhere (sidecar_patterns: a request each, none by default). A folder: all that is under it.
  """
  found, truncated = {}, False
  is_folder = False
  stem = key.rsplit('.', 1)[0] if '.' in key.rsplit('/', 1)[-1] else key
  # asked for what it is made of only: the neighbours that start alike (scene-night/ next to scene/) aren't listed
  exact = next(objects(bucket, key, 1), None)
  if exact is not None and exact['key'] == key:
    found[key] = exact
  for prefix, wanted in ((f"{key}/", lambda rest: True), (f"{stem}.", lambda rest: '/' not in rest)):
    for item in objects(bucket, prefix, limit + 1):
      if not wanted(item['key'][len(prefix):]) or item['key'] in found:
        continue
      if len(found) >= limit:
        truncated = True
        break
      is_folder = is_folder or prefix.endswith('/')
      found[item['key']] = item
  if not is_folder and key in found:
    import fnmatch
    # never outside the folder the bucket was connected for
    for pattern in [p for p in sidecar_patterns(key) if p.startswith(bucket.prefix)]:
      glob = GLOB_CHARACTERS.search(pattern)
      start = pattern[:glob.start()] if glob else pattern
      for item in objects(bucket, start, limit + 1 if glob else 1):
        # like Path.glob: `*` stays in its folder
        matches = (fnmatch.fnmatchcase(item['key'], pattern) and item['key'].count('/') == pattern.count('/')) if glob else item['key'] == pattern
        if not matches or item['key'] in found:
          continue
        if len(found) >= limit:
          truncated = True
          break
        found[item['key']] = item
  return sorted(found.values(), key=lambda item: item['key']), is_folder, truncated


def signed(project_id: str, database: str, path: str, limit: int = MAX_SIGNED) -> dict:
  """
  What `qa` downloads to run on an input: {"files": [{"path", "size", "modified"?, "url"}], "is_folder", "truncated"}, paths
  relative to the database, URLs signed for one file each (GET, an hour). Raises BucketError; `not_found` when
  nothing is there.
  """
  url = join(database, path)
  bucket = bucket_of(project_id, url)
  root = key_of(database)
  root = f"{root}/" if root else ''
  key = key_of(url)
  if not key:
    raise buckets.BucketError("Which input? Its path in the database is missing.", 'invalid', 400)
  try:
    found, is_folder, truncated = input_objects(bucket, key, limit)
    # sidecars by a site's rules may be above the database: `qa` only writes files under it
    found = [item for item in found if item['key'].startswith(root)]
    # `modified` (seconds since the epoch): `qa` downloads again a file replaced by one of the same size
    files = [{"path": item['key'][len(root):], "size": item['size'],
              **({"modified": item['modified'].timestamp()} if item.get('modified') else {}),
              "url": buckets.sign_download(bucket, item['key'], lifetime=SIGNED_LIFETIME)} for item in found]
  except buckets.BucketError:
    raise
  except Exception as e:
    raise buckets.BucketError(f"The bucket of inputs ({bucket.url}) didn't answer: {buckets.describe(e)}", 'bucket_refused', 502)
  if not any(f['path'] == key[len(root):] or f['path'].startswith(key[len(root):] + '/') for f in files):
    raise buckets.BucketError(f"{url} isn't in the bucket (anymore?).", 'not_found', 404)
  return {"files": files, "is_folder": is_folder, "truncated": truncated}


def stat(path) -> Optional[dict]:
  """{"size", "is_folder", "etag"?, "modified"? (a datetime)} of a virtual path, None when nothing is there. Raises BucketError when the bucket refuses"""
  found = find(path)
  if found is None or not found.key:
    return None
  try:
    head = buckets.client(found.bucket).head_object(Bucket=found.bucket.name, Key=found.key)
    return {"size": int(head.get('ContentLength') or 0), "is_folder": False, "etag": str(head.get('ETag') or '').strip('"'),
            "modified": head.get('LastModified')}
  except Exception as e:
    if buckets.error_code(e) not in ('404', 'NoSuchKey', 'NotFound'):
      raise buckets.BucketError(f"The bucket of inputs ({found.bucket.url}) didn't answer: {buckets.describe(e)}", 'bucket_refused', 502)
  try:
    under = next(objects(found.bucket, f"{found.key}/", 1), None)
  except Exception as e:
    raise buckets.BucketError(f"The bucket of inputs ({found.bucket.url}) didn't answer: {buckets.describe(e)}", 'bucket_refused', 502)
  return {"size": 0, "is_folder": True} if under is not None else None


def folder_files(path, limit: int) -> Tuple[List[Tuple[str, int]], bool]:
  """([(name, size)] of the files right in a virtual folder, whether there are more), like input_files.folder_files"""
  found = find(path)
  if found is None:
    return [], False
  prefix = f"{found.key}/"
  files, truncated = [], False
  for item in buckets.list_objects(found.bucket, prefix, delimiter='/', limit=limit + 1):
    if 'key' not in item or item['key'].endswith('/'):
      continue
    if len(files) >= limit:
      truncated = True
      break
    files.append((item['key'][len(prefix):], item['size']))
  return sorted(files), truncated


IMAGE_NAMES = re.compile(r'\.(jpe?g|png|gif|webp|bmp|tiff?|avif)$', re.IGNORECASE)


def folder_cover(path) -> Optional[str]:
  """The virtual path of a folder input's first image by name (right in it, else one level down), like input_files.folder_cover"""
  found = find(path)
  if found is None:
    return None
  prefix = f"{found.key}/"
  below = None
  # like the server's folders: the first entries only, a folder of 100k frames isn't listed whole
  for item in objects(found.bucket, prefix, 2000):
    name = item['key'][len(prefix):]
    if not IMAGE_NAMES.search(name) or any(part.startswith('.') for part in name.split('/')):
      continue
    if '/' not in name:
      return f"{str(path).rstrip('/')}/{name}"
    if below is None and name.count('/') == 1:
      below = name
  return f"{str(path).rstrip('/')}/{below}" if below else None


def image_copy(path) -> Tuple[Optional[str], Optional[dict]]:
  """
  (a copy on the server of the image that shows an input in a bucket, its stat), to make its thumbnail: the file, or
  a folder input's first image. (None, stat) for a folder without an image, (None, None) when nothing is there.
  Raises BucketError (the bucket refuses, the file is too big to copy).
  """
  from . import bucket_files
  info = stat(path)
  if info is None:
    return None, None
  if info['is_folder']:
    path = folder_cover(path)
    if path is None:
      return None, info
  copy = bucket_files.local_copy(str(path))
  return (str(copy) if copy is not None else None), info
