"""
Folder listings for the file browser, and which access rules apply to a path.

nginx serves the files under /s/ (the URL of /algo/x is /s/algo/x). For folders, browsers get
the web app's file browser, which asks the backend for the listing (see backend/api/files.py).
"""
import os
import re
import stat
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Any, Dict, FrozenSet, Generic, List, NamedTuple, Optional, Tuple, TypeVar
from urllib.parse import unquote, urlsplit

from qaboard.file_stats import in_threads

from . import accounts
from .config import storage_roots
from .storage import private_dirs
from . import locations, data_folders


# Above this, we show the first entries and say the listing is truncated
MAX_ENTRIES = 100_000

T = TypeVar('T')


def normalize(path: str) -> str:
  """'/algo//x/../y/' => '/algo/y'"""
  return os.path.normpath('/' + path.lstrip('/'))


def url_path(url: str) -> str:
  """The path of a URL as clients send it, not decoded: '/s/a%20b?x=1' => '/s/a%20b'. '//s/a' is a path, not a host"""
  split = urlsplit(url)
  return split.path if split.scheme else url.split('?', 1)[0].split('#', 1)[0]


def path_from_url(url: str) -> Optional[str]:
  """
  The path of a file URL: '/s/algo/a%20b?x=1' => '/algo/a b'. None if it's not under /s/.
  Read like nginx does: decoded once, then `.`, `..` and `//` resolved, before we look for /s/: nginx serves
  '/s/%2e%2e/s/a' and '//s/a' from /a.
  """
  path = normalize(unquote(url_path(url)))
  if path != '/s' and not path.startswith('/s/'):
    return None
  return normalize(path[2:])


def path_from_nginx(uri: str) -> Optional[str]:
  """
  The file of nginx's $uri, the path it serves: '/s/algo/a b' => '/algo/a b'. None if it's not under /s/.
  nginx decoded it and resolved its `..`: not decoded again ('%252e' is a folder named '%2e', not '..'), and its `?`
  and `#` are part of the name.
  """
  if uri != '/s' and not uri.startswith('/s/'):
    return None
  return normalize(uri[2:])


def is_image_server_url(url: str) -> bool:
  """URLs of the image server (Cantaloupe, IIIF), which nginx proxies under /iiif/<version or server>/"""
  return url_path(url).startswith('/iiif/')


def image_server_path(url: str) -> Optional[str]:
  """
  The file an image server's URL reads: '/iiif/2/algo%2Fx.png/full/max/0/default.jpg' => '/algo/x.png'. Its identifier
  is the file's path with its slashes encoded, decoded once, like Cantaloupe does (FilesystemSource, path_prefix /).
  '' for its URLs without an image (e.g. /iiif/2/), None for URLs we refuse because the image server and we could
  read them differently: nginx passes it the URL as the client sent it, and its web server resolves `.` and `..` parts
  (also encoded) and drops `;parameters`, e.g. /iiif/2/a/../<identifier>/... is not a's. And identifiers with `..`.
  """
  raw = url_path(url)
  parts = raw.split('/')
  if any(c in raw for c in ';#\\') or any(unquote(part) in ('.', '..') or (not part and 0 < i < len(parts) - 1) for i, part in enumerate(parts)):
    return None
  if len(parts) < 4 or not parts[3]:
    return ''
  path = unquote(parts[3])
  if '\0' in path or '\\' in path or '..' in path.split('/'):
    return None
  return normalize(path)


def is_inside(path: str, folder: str) -> bool:
  """Whether a path is a folder or in it. Both absolute, with their links, ".." and "//" resolved (os.path.realpath)"""
  return path == folder or path.startswith(folder if folder.endswith('/') else f"{folder}/")


def is_readable(path: str) -> bool:
  """
  Whether the server may read (list, send, make thumbnails of) `path`, symlinks resolved: in the storage it manages
  ($QABOARD_STORAGE_ROOTS, the storage locations) or in the data folders admins added (backend/data_folders.py),
  never in the server's own folders.
  Only for reading: before writing, deleting, cleaning or running code, the check is storage.check_storage_path,
  which never includes the data folders.
  """
  from . import bucket_inputs
  if bucket_inputs.is_virtual(normalize(str(path))):
    # an input in a bucket connected for inputs (bucket_inputs.py): nothing of the server's is under that name
    return bucket_inputs.connected_for(normalize(str(path)))
  # exports ask it for each of their files: texts are compared, much faster than Path.is_relative_to
  real = os.path.realpath(path)
  if any(is_inside(real, str(private_dir)) for private_dir in private_dirs()):
    return False
  if any(is_inside(real, os.path.realpath(root)) for root in [*storage_roots, *locations.paths()]):
    return True
  return data_folders.contains(Path(real))


def not_readable(path: str) -> dict:
  """The body of the 403 for a file is_readable refuses: {error, reason: 'not-listable', detail} that says what to change"""
  real = Path(os.path.realpath(path))
  if any(real.is_relative_to(private_dir) for private_dir in private_dirs()):
    detail, message = 'server_folder', ("QA-Board reads only its storage and the data folders admins add, never the server's own "
                                    "folders or the system's: this file is in one.")
  else:
    detail, message = data_folders.why_not_read(real)
  return {"error": message, "reason": "not-listable", "detail": detail}


# The previous name: reading only, like is_readable
is_listable = is_readable


# In folders from the storage settings, e.g. /algo/outputs/{user}/project
USER_PLACEHOLDER = '{user}'


def folder_and_parents(path: str) -> List[str]:
  """'/algo/x/y' => ['/algo/x/y', '/algo/x', '/algo']"""
  folders = []
  path = normalize(path)
  while path != '/':
    folders.append(path)
    path = os.path.dirname(path)
  return folders


def longest_prefix(path: str, prefixes: Dict[str, T]) -> Optional[T]:
  """The value of the most specific folder in `prefixes` that contains `path` (or is `path`)."""
  best, best_length = None, -1
  for prefix, value in prefixes.items():
    prefix = normalize(prefix)
    if (path == prefix or path.startswith(prefix.rstrip('/') + '/')) and len(prefix) > best_length:
      best, best_length = value, len(prefix)
  return best


class FolderIndex(Generic[T]):
  """
  Finds the most specific of many folders that contains a path, in as many steps as the path has folders: servers have
  thousands of projects, and nginx asks for each file. Folders are normalized, and {user} in them matches any folder
  name (or its part): '/algo/outputs/{user}/repo' contains '/algo/outputs/alice/repo/run', in the folder
  '/algo/outputs/alice/repo'. When two are the same folder, the first one given counts.
  """
  def __init__(self, folders: Dict[str, T]):
    self.root = _IndexNode()
    for rank, (pattern, value) in enumerate(folders.items()):
      node = self.root
      for segment in pattern.strip('/').split('/') if pattern != '/' else ():
        if USER_PLACEHOLDER in segment:
          node = node.patterns.setdefault(segment, (_segment_regex(segment), _IndexNode()))[1]
        else:
          node = node.children.setdefault(segment, _IndexNode())
      node.found = (rank, value)

  def find(self, path: str) -> Optional[Tuple[str, T]]:
    """(the folder, its value), or None"""
    best = (0, self.root.found) if self.root.found and path.startswith('/') else None
    nodes = [self.root]
    segments = path[1:].split('/')
    for depth, segment in enumerate(segments, start=1):
      nodes = [
        *(child for node in nodes if (child := node.children.get(segment)) is not None),
        *(child for node in nodes for regex, child in node.patterns.values() if regex.fullmatch(segment)),
      ]
      if not nodes:
        break
      if found := [node.found for node in nodes if node.found]:
        best = (depth, min(found, key=lambda f: f[0]))
    if best is None:
      return None
    depth, (_, value) = best
    return '/' + '/'.join(segments[:depth]), value


class _IndexNode:
  __slots__ = ('children', 'patterns', 'found')

  def __init__(self):
    self.children: Dict[str, '_IndexNode'] = {}
    self.patterns: Dict[str, Tuple[re.Pattern, '_IndexNode']] = {}
    # (its rank among the folders given, its value) when one of them ends here
    self.found: Optional[Tuple[int, Any]] = None


def _segment_regex(segment: str) -> re.Pattern:
  return re.compile(re.escape(segment).replace(re.escape(USER_PLACEHOLDER), '[^/]+'))


class UnixAccount(NamedTuple):
  uid: int
  gids: FrozenSet[int]

# Users without an account (e.g. anonymous) only get the permissions of "others"
NOBODY = UnixAccount(uid=-1, gids=frozenset())


def unix_account(user_name: Optional[str]) -> UnixAccount:
  """The Unix account of a QA-Board user, see backend/accounts.py"""
  return _unix_account(user_name, accounts.version())

@lru_cache(maxsize=4096)
def _unix_account(user_name: Optional[str], accounts_version) -> UnixAccount:
  if not user_name:
    return NOBODY
  account = accounts.account(user_name)
  if not account:
    return NOBODY
  return UnixAccount(uid=account.uid, gids=accounts.group_ids(user_name, account.gid))


def _permissions(st: os.stat_result, account: UnixAccount) -> int:
  """The rwx bits that apply to the account, e.g. 0b101 for r-x"""
  if st.st_uid == account.uid:
    return (st.st_mode >> 6) & 0o7
  if st.st_gid in account.gids:
    return (st.st_mode >> 3) & 0o7
  return st.st_mode & 0o7


def unix_can_read(path: str, root: str, account: UnixAccount) -> bool:
  """
  Whether the account could read the file, or list the folder, at path: it needs to read it,
  and to traverse the folders above it, starting at root. Symlinks must be resolved already.
  ACLs are not supported. If the server can't see the file, we don't know: nginx can't send it either.
  """
  root, path = normalize(root), normalize(path)
  parts = path[len(root):].strip('/').split('/') if path != root else []
  folders = [root] + [os.path.join(root, *parts[:i]) for i in range(1, len(parts))]
  try:
    for folder in folders:
      if not _permissions(os.stat(folder), account) & 0o1:
        return False
    st = os.stat(path)
  except OSError:
    return True
  needed = 0o5 if stat.S_ISDIR(st.st_mode) else 0o4
  return _permissions(st, account) & needed == needed


def owner_name(uid: int) -> str:
  """The name of the user with this uid, else the uid"""
  return _owner_name(uid, accounts.version())

@lru_cache(maxsize=4096)
def _owner_name(uid: int, accounts_version) -> str:
  return accounts.user_name(uid) or str(uid)


def describe(entry: os.DirEntry) -> dict:
  item = {"name": entry.name}
  try:
    is_symlink = entry.is_symlink()
    try:
      st = entry.stat() # follows symlinks
      is_broken = False
    except OSError:
      st = entry.stat(follow_symlinks=False)
      is_broken = is_symlink
  except OSError:
    item["type"] = "other"
    return item
  if is_symlink:
    try:
      item["link"] = os.readlink(entry.path)
    except OSError:
      item["link"] = ""
    if is_broken:
      item["broken"] = True
  if stat.S_ISDIR(st.st_mode):
    item["type"] = "directory"
  elif stat.S_ISREG(st.st_mode):
    item["type"] = "file"
    item["size"] = st.st_size
  else:
    item["type"] = "other"
  item["mtime"] = int(st.st_mtime)
  item["owner"] = owner_name(st.st_uid)
  item["mode"] = stat.filemode(st.st_mode)
  return item


def _stat_entry(entry: os.DirEntry) -> None:
  try:
    entry.stat()
  except OSError:
    pass # describe() says why


def list_directory(path: str, max_entries: int = MAX_ENTRIES) -> dict:
  """
  Raises FileNotFoundError, NotADirectoryError or PermissionError.
  """
  with os.scandir(path) as it:
    listed = list(islice(it, max_entries + 1))
  truncated = len(listed) > max_entries
  listed = listed[:max_entries]
  # entries keep their stat, for describe(): several at a time when the storage is slow
  in_threads(_stat_entry, listed)
  return {
    "path": path,
    "entries": [describe(entry) for entry in listed],
    "truncated": truncated,
  }
