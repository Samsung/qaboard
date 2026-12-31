"""
"Export" on the commit page: links or copies of runs' files, gathered in a folder.

The web app decides what goes where: it sends the runs to export, what each run's new and reference results are
called, the settings that tell runs on the same input apart (`fields`), and a naming template. The server lists each
run's files matching a pattern, names them with the same logic as the web app (qaboard/export_names.py), and:
- POST /api/v1/exports/preview: says what the export would do, without writing anything: the names, the names used
  by several files, the files already there, the paths too long for Windows, the errors.
- POST /api/v1/exports: exports, into a new folder by default (one per export), and writes what it did next to the
  files: 0.export.csv (each file, and where it comes from) and 0.export.json (with the runs' configurations).

With `windows` (the default), names must work on Windows: names that differ only by case are the same name, and full
paths, as Windows users see them (qaboard.compat.linux_to_windows), must be under 260 characters.

The request: {project, runs: [{id, side, fields, regions}], files (a pattern), template, separator, windows, type
(link|copy), folder: {name, id} or {path}, sides, file_in_names, whole_files, folders, collection}.
- `collection`: {name, description?, notes?, shared?}: the exported files are saved as a collection of the project, each
  file an input with a lineage edge to its run (backend/export_collections.py, docs/design/export-to-collection.md).
  Copies only, into files that aren't there yet. The preview says if it can (`collection_check`; without `name`, it
  checks all but the name), the export answers `collection`: what was saved, or {error, reason} with the files
  exported all the same.
- `folders`: true (the default) exports the folders the pattern matches with the files in them, e.g. "dma_out": the
  folder is named with the template (its path is the {file}), and keeps its files' names and subfolders, e.g.
  "scenes_a__dma_out__new/frame_0.bin". Folders with files the pattern matches too (e.g. "**/*") export those files,
  not the folder. Links are made file by file, in real folders: symbolic links to folders don't open on Windows shares.
  false: matched folders are skipped (`folders_skipped`). The preview's files from folders have `folder`: {to, file}.
- `file_in_names`: true (the default), or "auto": when each run has at most one matching file, names leave it out
  ("{input}__{file}__{side}" gives "scenes_a__new.png"), unless different files would then get the same name.
  The answer says what was used (`file_in_names`), and `max_files_per_run`.
- `regions`: regions of interest of images, exported as crops: [{name, x, y, w, h, unit: "px"|"fraction",
  image_width, image_height, file, label, source}]. `file`: the image they belong to (its path in the run's folder),
  else every matching image. Pixels are scaled when image_width/image_height differ from the image's size. Crops are
  named with the {region} field (the template gets "__{region}" if it doesn't have it), and are new files, never links.
  Files that aren't images we can crop are counted (`nb_not_croppable`), not errors.
- `whole_files`: true (the default), false to export only the crops.
The preview's files say which entry of `runs` they come from (`item`), and their `region` (null for whole files).
0.export.csv has the crops' region and where they are in the source's pixels ("x,y,w,h").

Copies are made as the user (fs_utils.as_user), so that they own them. Before copying, preview and export check, as
the user, that they can write in the folder (if it exists) and read a few runs' files of each side: `copy_check`
{user, groups_known, nb_checked, folder_error, unreadable: [{side, error}], error}. The export refuses a folder they can't
write in, not one the filesystem doesn't say (`error`): permission calls often fail on NFS (fs_utils.can_write). `groups_known`: false when QA-Board only knows the user's primary group (accounts.groups_known).
The server itself only needs to see what's in the folder (check_server_sees), e.g. a folder of the user's that nobody else
writes in. It makes the links: for them, it must write there (check_server_writes, `folder_not_writable`).

Files that fail are grouped by kind of problem (backend/export_problems.py): `problems` [{step, actor, code, about,
count, examples, message, hint}], `nb_failed`, `nb_not_attempted` (when the first files all fail, we stop), and a
`reference` that admins find in the server's logs and in Sentry, with the tracebacks. `errors` has one line per problem.

Runs of projects that connected a bucket (backend/buckets.py) keep their files there, the server only their index.
Their files are listed from the server's folder and the bucket (one listing per run, under what the pattern names,
at most MAX_BUCKET_OBJECTS objects: beyond, a note says the others weren't considered), the server's copy first when
both have a path. They can't be linked: they're downloaded, from a URL signed for that file only (as the user for
copies: they own them, and never get the bucket's credentials), to a temporary name in the folder, then renamed. With
"link" they're copies all the same: `nb_downloaded`, and "copy" in 0.export.csv's `exported_as`. Crops of their images
read a copy cached on the server (bucket_files.local_copy). Exports run in the request: the preview says how many
files are downloaded and their size (`nb_downloads`, `download_bytes`), an export refuses to download more than
download_max() (`limit`), and downloads stop after DOWNLOAD_DEADLINE seconds. A run whose bucket isn't connected
anymore, or can't be listed, has a note in `errors`: its other files are exported.

The older API, /api/v1/export (backend/api/export_to_folder.py), is deprecated: unchanged for scripts where people open
the server's folders, refused elsewhere like folders here (no_shared_paths_refusal). It downloads the files runs keep
in a bucket too (list_bucket, fetch).

In folders that were there before, we only add files: they're someone's, maybe not the user's.
We replace files only in the folders of our exports, and never delete folders.

Destinations: exports go into a folder here, are downloaded as a zip (backend/api/export_zip.py,
POST /api/v1/exports/zip), or are made later: a zip the server prepares, a folder in the project's bucket, a folder on
a team's machine (backend/export_jobs.py, backend/export_destinations/). All read the request the same way
(read_request), make the same plan (make_plan: names, sources, crops), write it with write_with_report: its files
(write_files), then the same report (report_files: the links back to the page, 0.export.csv, 0.export.json, and
0.export-errors.txt when files failed). A Writer says where files go: FolderWriter (links or copies, as above),
export_zip.ZipWriter and ArchiveWriter, export_bucket.BucketWriter; an agent writes them itself
(api/export_agents.py, with report_of). describe() says what an export would do, with its destination's
own keys (Folder, export_zip.Zip) and `limit`: what it moves in the request against download_max().
Folders only make sense where people open the server's storage (storage.shared_paths): elsewhere they're refused
(no_shared_paths_refusal), and the web app offers only zips. Which destinations a server offers is
export_destinations.offered() (storage.export_destinations): by default folders where shared, zips elsewhere; the
endpoints refuse the others (refused_offer). The folder people choose (`folder.path`) may be a Windows path on a share
of the path mappings: chosen_folder.
"""
import logging
import os
import re
import csv
import io
import sys
import json
import time
import errno
import shutil
import stat
import fnmatch
from backend import clock
from pathlib import Path
from collections import defaultdict
from dataclasses import dataclass, field
from typing import ClassVar, Iterable, Optional, Protocol

from requests.utils import quote
from flask import request, jsonify, g
from sqlalchemy.orm import defer, selectinload


from qaboard.compat import linux_to_windows, mapped_to_linux, is_windows_path, pasted_path, windows_roots
from qaboard.conventions import Reason
from qaboard.export_names import FIELDS, ExportNameError, file_name, input_fields, parse_template, render, split_extension
from qaboard.file_stats import in_threads, stat_many, stat_of
from qaboard.metrics import is_number
from backend.flask_app import app
from backend.database import db_session

from backend.fs_utils import as_user, CannotActAsError, can_write, mkdir_shared, unix_identity, UnknownAccountError
from backend.storage import check_storage_path, check_inside, UnsafePathError, shared_paths, all_storage_roots
from backend.export_problems import Problems, DownloadError, NotACopyError, RefusedFile, MISSING, REFUSED, what_about, user_error
from backend import buckets
from backend import export_collections
from backend.accounts import groups_known
from backend.inputs.collections import CollectionError
from backend.export_destinations import refused_offer
from ..models import Batch, Output
from ..public_ids import parse_ref, ids_of, ref_of
from .. import integer_ids
from ..config import qaboard_url
from .auth import login_required, require_project_access
from .inputs import current_user_info

logger = logging.getLogger(__name__)


# what the preview lists: the counts are always complete
LISTED_FILES = 500
LISTED_PROBLEMS = 50
MAX_RUNS = 50_000
MAX_REGIONS = 500
MAX_CROPS = 50_000
# the files in the folders exported, for all runs
MAX_FOLDER_FILES = 200_000
# files that fail before any is exported: the others would fail too, we stop
GIVE_UP_AFTER = 50
# before copies, the runs of each side whose files we check the user can read
COPY_CHECKS = 3
# images Pillow can open, crop and write again in the same format
CROPPABLE = ('.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.webp')
# Windows' MAX_PATH is 260 characters with the final NUL: Explorer and many apps can't open longer paths
WINDOWS_MAX_PATH = 259
DEFAULT_TEMPLATE = "{input}__{settings}__{file}__{side}"
# **/**.png => Invalid pattern: '**' can only be an entire path component
invalid_globstar = re.compile(r'(?:^|/)(\*\*(?!/?$|/))')
folder_id = re.compile(r'^[0-9a-f]{8}$')
# the objects listed in a run's bucket, under what the pattern names: runs can have hundreds of thousands
MAX_BUCKET_OBJECTS = 100_000
# exports run in the request, which ends after 300 s (uWSGI's harakiri, nginx): files of buckets not downloaded after
# this many seconds are left, and said so, rather than having the export killed without a word
DOWNLOAD_DEADLINE = 200
# (connect, read) seconds, for each file downloaded from a bucket
DOWNLOAD_TIMEOUT = (10, 60)
# exports into a folder, on servers whose storage people don't open from their computers (storage.shared_paths)
NO_SHARED_PATHS_ERROR = ("This QA-Board server's storage isn't opened from your computer: exports can't go into one of its folders. "
                         "Download them as a zip instead (POST /api/v1/exports/zip).")


def no_shared_paths_refusal():
  """The answer to exports into a folder where people don't open the server's storage: /api/v1/exports, /api/v1/export"""
  return jsonify({"error": NO_SHARED_PATHS_ERROR, "reason": Reason.NO_SHARED_PATHS}), 400


def download_max(environ=os.environ) -> int:
  """
  What an export moves at most in its request, in bytes: into a folder, what it downloads from buckets; as a zip, what
  it sends (api/export_zip.py). $QABOARD_EXPORT_DOWNLOAD_MAX_MB, 2 GB by default
  """
  try:
    return max(0, int(float(environ.get('QABOARD_EXPORT_DOWNLOAD_MAX_MB') or 2048) * 1024 * 1024))
  except ValueError:
    return 2048 * 1024 * 1024


class ExportError(Exception):
  """The request can't be done: a 4xx with this message, and a `reason` (qaboard.conventions.Reason) and more for programs"""
  def __init__(self, message, status=400, reason=None, **details):
    super().__init__(message)
    self.status = status
    self.reason = reason
    self.details = details

  def body(self) -> dict:
    """The JSON of its response"""
    return {"error": str(self), **({"reason": self.reason} if self.reason else {}), **self.details}


@dataclass
class Item:
  """A run to export, under a name: the same reference run can be exported once per new run it's compared to"""
  output: Output
  side: str
  fields: dict = field(default_factory=dict)
  # regions of interest to crop, see check_regions
  regions: list = field(default_factory=list)


def default_fields(output) -> dict:
  commit = output.batch.ci_commit
  return {
    **input_fields(str(output.test_input.path)),
    'platform': output.platform or '',
    'commit': (commit.hexsha or '')[:8],
    'batch': output.batch.label or '',
    'run': str(integer_ids.name_of(output)),
    'side': '',
    'settings': '',
    # set for each crop
    'region': '',
  }


def check_pattern(pattern: str) -> str:
  pattern = (pattern or '').strip().replace('\\', '/')
  if not pattern:
    raise ExportError("Which files? Give a pattern, like *.png")
  if pattern.startswith('/'):
    raise ExportError("File patterns are relative to the runs' folders, like *.png or **/*.jpg")
  if '..' in pattern.split('/'):
    raise ExportError("File patterns can't go out of the runs' folders (..)")
  if invalid_globstar.search(pattern):
    raise ExportError("** must be a whole folder in patterns, like **/*.jpg")
  return pattern


def check_regions(regions, index):
  """A run's regions of interest, to crop: [{name, x, y, w, h, unit, image_width, image_height, file, label, source}]. Raises ExportError"""
  if regions is None:
    return []
  where = f"`runs[{index}].regions`"
  if not isinstance(regions, list):
    raise ExportError(f"{where}: a list of regions, like {{name, x, y, w, h}}")
  if len(regions) > MAX_REGIONS:
    raise ExportError(f"{where}: at most {MAX_REGIONS} regions per run, not {len(regions)}")
  checked = []
  for number, region in enumerate(regions):
    where = f"`runs[{index}].regions[{number}]`"
    if not isinstance(region, dict):
      raise ExportError(f"{where}: a region, like {{name, x, y, w, h}}")
    name = region.get('name')
    if not isinstance(name, str) or not name.strip():
      raise ExportError(f"{where}: regions need a `name`, it names their crops")
    numbers: dict = {}
    for key in ('x', 'y', 'w', 'h', 'image_width', 'image_height'):
      value = region.get(key)
      if value is None and key.startswith('image_'):
        numbers[key] = None
        continue
      if not is_number(value):
        raise ExportError(f"{where}: `{key}` must be a number")
      numbers[key] = value
    if numbers['w'] <= 0 or numbers['h'] <= 0:
      raise ExportError(f"{where}: `w` and `h` must be positive")
    if any(numbers[key] is not None and numbers[key] <= 0 for key in ('image_width', 'image_height')):
      raise ExportError(f"{where}: `image_width` and `image_height` must be positive")
    unit = region.get('unit') or 'px'
    if unit not in ('px', 'fraction'):
      raise ExportError(f'{where}: `unit`: "px" or "fraction"')
    texts = {}
    for key in ('file', 'label', 'source'):
      value = region.get(key)
      if value is not None and not isinstance(value, str):
        raise ExportError(f"{where}: `{key}` must be a string")
      texts[key] = value or None
    if texts['file']:
      texts['file'] = texts['file'].replace('\\', '/')
    checked.append({"name": name.strip(), **numbers, "unit": unit, **texts})
  return checked


def path_in(folder, path) -> str:
  """The path of a file in one of the folders above it, with "/": path.relative_to(folder).as_posix(), 20 times faster"""
  text, prefix = str(path), f"{folder}/"
  return text[len(prefix):] if text.startswith(prefix) else path.relative_to(folder).as_posix()


def region_key(region):
  """What makes crops different: the same crop under several names isn't a collision"""
  if region is None:
    return None
  return tuple(region[k] for k in ('name', 'x', 'y', 'w', 'h', 'unit', 'image_width', 'image_height'))


@dataclass(frozen=True)
class InBucket:
  """A run's file in its project's bucket"""
  bucket: buckets.Bucket
  key: str
  size: int


def glob_files(folder, pattern):
  """{path: is it a folder} of what matches the pattern. Without broken links. Raises OSError, ValueError"""
  matches = list(folder.glob(pattern))
  by_parent = defaultdict(list)
  for path in matches:
    by_parent[os.path.dirname(str(path))].append(path)
  found = {}
  for parent, paths in by_parent.items():
    entries = {}
    if len(paths) > 1:
      # listing their folder says what they are: on network filesystems, a stat per file is the time exports take
      try:
        with os.scandir(parent) as listed:
          entries = {entry.name: entry for entry in listed if not entry.is_symlink()}
      except OSError:
        pass
    for path in paths:
      if (entry := entries.get(path.name)) is not None:
        found[path] = entry.is_dir(follow_symlinks=False)
      elif (info := stat_of(path)) is not None:
        found[path] = stat.S_ISDIR(info.st_mode)
  # in the order of the matches
  return {path: found[path] for path in matches if path in found}


def existing_names(folder, names):
  """Which of these paths in a folder there is something at, also broken links. Lists their folders, once each"""
  by_parent = defaultdict(list)
  for name in names:
    by_parent[os.path.dirname(name)].append(name)
  existing = set()
  for parent, inside in by_parent.items():
    if len(inside) > 1:
      try:
        there = set(os.listdir(os.path.join(folder, parent)))
      except (FileNotFoundError, NotADirectoryError):
        continue
      except OSError:
        pass # we may see its files without being allowed to list them
      else:
        existing.update(name for name in inside if os.path.basename(name) in there)
        continue
    existing.update(name for name in inside if os.path.lexists(os.path.join(folder, name)))
  return existing


def list_files(output, pattern, found=None):
  """
  The run's files matching the pattern, and the folders it matches that are exported whole: [(folder, [files in it])].
  A folder is exported whole if the pattern matches none of its files (else those files are exported), and isn't in
  another folder exported whole.
  Runs with a bucket: the files there too, at their path in the run's folder (the server's copy first when both have
  one). Returns (files, folders, in_bucket: {path: InBucket} for the files only the bucket has, note: why some aren't).
  `found`: glob_files of its folder, when it was read already.
  """
  if output.deleted:
    return [], [], {}, None
  output_dir = output.output_dir
  found = glob_files(output_dir, pattern) if found is None else found
  objects, matched, note = list_bucket(output, pattern)
  in_bucket = {}
  for relative, is_folder in matched:
    path = output_dir / relative
    if path not in found:
      found[path] = is_folder
      if not is_folder:
        in_bucket[path] = objects[relative]
  # in the order of their folders, like paths are, but without comparing them as paths: runs have thousands of files
  def by_folder(path):
    return str(path).split('/')
  files = sorted((path for path, is_folder in found.items() if not is_folder), key=by_folder)
  dirs = sorted((path for path, is_folder in found.items() if is_folder), key=by_folder)
  # the folders with a file that matches
  with_files: set[str] = set()
  for path in files if dirs else ():
    parent = os.path.dirname(str(path))
    while parent not in with_files:
      with_files.add(parent)
      parent = os.path.dirname(parent)
  folders = []
  for folder in dirs:
    # what's in an exported folder comes right after it
    if str(folder) in with_files or (folders and str(folder).startswith(f"{folders[-1][0]}/")):
      continue
    inner = folder_files(folder) if folder.is_dir() else []
    if objects:
      relative = folder.relative_to(output_dir).as_posix()
      prefix = '' if relative == '.' else f"{relative}/"
      here = set(inner)
      for name, item in objects.items():
        path = output_dir / name
        if name.startswith(prefix) and path not in here:
          inner.append(path)
          in_bucket[path] = item
      if len(inner) > len(here):
        inner.sort(key=lambda path: walk_order(path.relative_to(folder).parts))
    folders.append((folder, inner))
  return files, folders, in_bucket, note


def walk_order(parts):
  """Sorts a folder's files like folder_files: a folder's files, then its subfolders'"""
  return (*((1, part) for part in parts[:-1]), (0, parts[-1]))


def folder_files(folder):
  """The files in a folder and its subfolders, sorted. Links to folders aren't followed: they may be anywhere"""
  try:
    with os.scandir(folder) as listed:
      entries = sorted(listed, key=lambda entry: entry.name)
  except OSError:
    return []
  # neither links to folders, nor broken links. Only links need a stat
  found = [folder / entry.name for entry in entries if not entry.is_dir() and (not entry.is_symlink() or os.path.exists(entry.path))]
  for entry in entries:
    if entry.is_dir(follow_symlinks=False):
      found.extend(folder_files(folder / entry.name))
  return found


def in_bucket_note(output, why):
  """
  Runs whose bucket can't be read: the export has what the server holds, their log and metrics, and says so rather
  than exporting less without a word. Only the bucket is named, not the key: it says the project and the commit.
  """
  bucket = '/'.join(output.storage_url.split('/')[:3])
  return f"Some runs keep their files in their project's bucket ({bucket}/...), {why}: those files aren't exported, only what the server holds (logs, metrics)."


_wildcard = re.compile(r'[*?[]')


def pattern_segments(pattern):
  """(the pattern's segments, whether it names only folders, like "dma_out/")"""
  return [s for s in pattern.split('/') if s not in ('', '.')], pattern.endswith('/')


def glob_match(segments, parts, is_folder):
  """Whether a path (its parts) matches a pattern's segments like Path.glob: ** is zero or more folders"""
  if not segments:
    return not parts
  if segments[0] == '**':
    if len(segments) == 1:
      # at the end: folders, and their files since Python 3.13
      return is_folder or sys.version_info >= (3, 13)
    return glob_match(segments[1:], parts, is_folder) or (bool(parts) and glob_match(segments, parts[1:], is_folder))
  return bool(parts) and fnmatch.fnmatchcase(parts[0], segments[0]) and glob_match(segments[1:], parts[1:], is_folder)


def literal_prefix(segments):
  """What the paths a pattern matches start with: "dma_out/" for dma_out/*.bin, all of it without wildcards"""
  literal = []
  for segment in segments:
    if segment == '**' or _wildcard.search(segment):
      return ''.join(f"{s}/" for s in literal)
    literal.append(segment)
  return '/'.join(literal)


def list_bucket(output, pattern):
  """
  What a run keeps in its project's bucket under what the pattern names, listed once: ({relative path: InBucket},
  [(relative path, is a folder)] the pattern matches, a note when some or all can't be). Folders are the keys'.
  """
  storage_url = getattr(output, 'storage_url', None)
  if not isinstance(storage_url, str) or not storage_url:
    return {}, [], None
  bucket = buckets.of_url(storage_url, output.batch.ci_commit.project_id)
  if bucket is None:
    return {}, [], in_bucket_note(output, "which isn't connected to their project anymore (a project owner can connect it again in Admin → Storage)")
  segments, folders_only = pattern_segments(pattern)
  run_prefix = buckets.key_of(storage_url)
  objects, note = {}, None
  try:
    for item in buckets.list_objects(bucket, run_prefix + literal_prefix(segments), limit=MAX_BUCKET_OBJECTS + 1):
      if 'key' not in item:
        continue
      if len(objects) >= MAX_BUCKET_OBJECTS:
        note = (f"Some runs have more than {MAX_BUCKET_OBJECTS} files in their project's bucket where the pattern looks: only the first "
                f"{MAX_BUCKET_OBJECTS}, by name, were considered. Use a narrower pattern, e.g. a folder: dma_out/*.bin")
        break
      relative = item['key'][len(run_prefix):]
      # folders' markers, the connection test's objects, keys that don't make paths
      if any(part in ('', '.', '..') or part.startswith('.qaboard-') for part in relative.split('/')):
        continue
      objects[relative] = InBucket(bucket, item['key'], item['size'])
  except Exception as e:
    logger.warning("Could not list the files of run %s in %s: %s", output.id, bucket.url, buckets.describe(e))
    return {}, [], in_bucket_note(output, f"which couldn't be listed ({buckets.describe(e)})")
  folders = {''} if objects else set()
  for relative in objects:
    parts = relative.split('/')
    folders.update('/'.join(parts[:n]) for n in range(1, len(parts)))
  matched = [(relative, False) for relative in objects if not folders_only and glob_match(segments, relative.split('/'), False)]
  matched += [(folder, True) for folder in sorted(folders) if glob_match(segments, folder.split('/') if folder else [], True)]
  return objects, matched, note


def _glob_files_or_error(folder, pattern):
  try:
    return glob_files(folder, pattern)
  except (OSError, ValueError) as e:
    return e


def list_runs(items, pattern, listing):
  """Lists each run's files once, in `listing`: {run id: (files, folders, error, in_bucket)}, see list_files"""
  outputs = list({item.output.id: item.output for item in items if item.output.id not in listing}.values())
  # several folders at a time when the storage is slow. Threads only read files: not the database, nor the request
  folders_of_runs = [None if output.deleted else output.output_dir for output in outputs]
  globbed = in_threads(lambda folder: folder and _glob_files_or_error(folder, pattern), folders_of_runs, timed=8, slow_s=5e-3)
  for output, found in zip(outputs, globbed):
    try:
      if isinstance(found, Exception):
        raise found
      files, folders, in_bucket, note = list_files(output, pattern, found)
      listing[output.id] = (files, folders, note, in_bucket)
    except (OSError, ValueError) as e:
      listing[output.id] = ([], [], f"Could not list the files of run {ref_of(output)}: {e}", {})
  return listing


_forbidden_windows = re.compile(r'[<>:"|?*\x00-\x1f]')

def inner_path(path, windows):
  """A file's path in an exported folder: as in the run, but with names Windows can open"""
  if not windows:
    return path
  return '/'.join(_forbidden_windows.sub('-', segment).rstrip('. ') or '_' for segment in path.split('/'))


def export_name(template, fields, file, separator, windows, with_file=True):
  if with_file:
    return file_name(template, fields, file, separator, windows=windows)
  # without the file, its extension still ends the name
  _, extension = split_extension(str(file).replace('\\', '/'))
  return render(template, {**fields, 'file': ''}, separator=separator, extension=extension, windows=windows)


def folder_export_name(template, fields, folder, separator, windows, with_file=True):
  """A folder's name: like a file's, without an extension"""
  return render(template, {**fields, 'file': folder if with_file else ''}, separator=separator, windows=windows)


def make_plan(items, pattern, template, separator, export_dir=None, folder=None, windows=True, *, file_in_names=True, whole_files=True, listing=None,
              folders=True):
  """
  What goes where: {files: [{to, source, file, item, region}], collisions, errors...}.
  `export_dir`: a folder that exists, to say which files are there already. `folder`: where the export goes.
  With `windows`, names are case-insensitive (Windows shares can't have img.png and IMG.png), and full paths, as
  Windows users see them, must be short enough.
  `file_in_names`: True, or "auto" to leave the file out of names when runs have at most one file, if names stay unique.
  `whole_files`: False exports only the crops of the items' regions. `listing`: the runs' files, if already listed.
  `folders`: export the folders the pattern matches, with their files (see list_files), else skip them.
  """
  parts = parse_template(template)
  listing = list_runs(items, pattern, {} if listing is None else listing)
  # a folder counts as one file: names say the file if a run has several files or folders
  max_files = max((len(listing[item.output.id][0]) + (len(listing[item.output.id][1]) if folders else 0) for item in items), default=0)
  uses_file = ('field', 'file') in parts
  options = dict(windows=windows, whole_files=whole_files, folders=folders)
  if file_in_names == 'auto' and uses_file and max_files <= 1:
    plan = name_files(items, listing, template, separator, export_dir, folder, with_file=False, **options)
    # names can't be made without the file, or several files have the same name: we keep the file
    if not plan['collisions'] and not plan['name_errors']:
      return {**plan, "max_files_per_run": max_files}
  plan = name_files(items, listing, template, separator, export_dir, folder, with_file=file_in_names != 'auto' or uses_file, **options)
  return {**plan, "max_files_per_run": max_files}


def name_files(items, listing, template, separator, export_dir, folder, windows, with_file, whole_files, folders=True):
  # crops are named with their region: if the template doesn't say where, it goes at the end
  crop_template = template if ('field', 'region') in parse_template(template) else template + '__{region}'
  files, errors, name_errors = [], defaultdict(int), 0
  without_files, folders_skipped, counted = set(), 0, set()
  exported_folders, in_folders = set(), 0
  not_croppable = {}
  seen = set()
  for index, item in enumerate(items):
    output = item.output
    run_files, run_folders, error, in_bucket = listing[output.id]
    if output.id not in counted:
      counted.add(output.id)
      if not folders:
        folders_skipped += len(run_folders)
      if error:
        errors[error] += 1
    if not run_files and not (folders and any(inner for _, inner in run_folders)):
      without_files.add(output.id)
      continue
    output_dir = output.output_dir
    fields = {**default_fields(output), **item.fields}
    # the folders matched, with their files: only whole files, crops are of the images matched
    for path, inner in (run_folders if folders and whole_files else []):
      rel = path_in(output_dir, path)
      try:
        name = folder_export_name(template, {**fields, 'region': ''}, rel, separator, windows, with_file=with_file)
      except ExportNameError as e:
        errors[str(e)] += 1
        name_errors += 1
        continue
      for source in inner:
        to = f"{name}/{inner_path(path_in(path, source), windows)}"
        key = (str(source), None, to)
        if key in seen:
          continue
        seen.add(key)
        exported_folders.add((str(path), name))
        in_folders += 1
        files.append({"to": to, "source": source, "file": path_in(output_dir, source), "item": index, "region": None,
                      "folder": {"to": name, "file": rel}, "bucket": in_bucket.get(source)})
    for path in run_files:
      rel = path_in(output_dir, path)
      regions = [r for r in item.regions if r['file'] is None or r['file'] == rel]
      croppable = os.path.splitext(rel)[1].lower() in CROPPABLE
      if regions and not croppable:
        not_croppable[str(path)] = rel
      entries = [(template, None)] if whole_files else []
      if croppable:
        entries += [(crop_template, region) for region in regions]
      for entry_template, region in entries:
        try:
          to = export_name(entry_template, {**fields, 'region': region['name'] if region else ''}, rel, separator, windows, with_file=with_file)
        except ExportNameError as e:
          errors[str(e)] += 1
          name_errors += 1
          continue
        key = (str(path), region_key(region), to)
        if key in seen:
          continue
        seen.add(key)
        files.append({"to": to, "source": path, "file": rel, "item": index, "region": region, "bucket": in_bucket.get(path)})
  by_name = defaultdict(list)
  for f in files:
    by_name[f['to'].lower() if windows else f['to']].append(f)
  collisions = [same for same in by_name.values() if len(same) > 1 and len({(str(f['source']), region_key(f['region'])) for f in same}) > 1]
  there = existing_names(export_dir, [f['to'] for f in files]) if export_dir is not None else ()
  for f in files:
    f['exists'] = f['to'] in there
  existing = [f for f in files if f['exists']]
  too_long = []
  if windows and folder is not None:
    windows_folder = linux_to_windows(str(folder))
    for f in files:
      length = len(windows_folder) + 1 + len(f['to'])
      if length > WINDOWS_MAX_PATH:
        too_long.append((length, f))
    too_long.sort(key=lambda lf: -lf[0])
  return {
    "files": files,
    "collisions": collisions,
    "existing": existing,
    "too_long": too_long,
    "errors": errors,
    "runs": len({item.output.id for item in items}),
    "runs_without_files": len(without_files),
    "folders_skipped": folders_skipped,
    "nb_folders": len(exported_folders),
    "nb_in_folders": in_folders,
    "nb_crops": sum(1 for f in files if f['region']),
    "not_croppable": list(not_croppable.values()),
    "file_in_names": with_file,
    "name_errors": name_errors,
  }


def plan_bytes(plan):
  """About what the plan's files weigh: its whole files, on the server or as their bucket listed them. Not crops"""
  whole = [f for f in plan['files'] if not f['region']]
  stats = stat_many(f['source'] for f in whole if not f.get('bucket'))
  return sum(f['bucket'].size for f in whole if f.get('bucket')) + sum(info.st_size for info in stats if info is not None)


def check_sendable(path):
  """
  Files the server reads for the user and sends (zips, exports made later, an agent's files): only the files they
  could open from QA-Board, as the file server checks them (backend/files.py is_readable: in its storage, never the
  server's own files, links resolved; api/files.py check_read_access: the rules admins set). Not other files, e.g. a
  run's link to the server's secrets. Raises RefusedFile, without the path: the report names the file
  """
  from backend.files import is_readable
  from .files import check_read_access
  if not is_readable(str(path)):
    raise RefusedFile("QA-Board doesn't send files outside its storage, e.g. a link to another file")
  if check_read_access(str(path)) is not None:
    raise RefusedFile("Your account can't open this file from QA-Board")


def check_entry(name):
  """Names of files the server writes elsewhere than in a folder of its own (zips, buckets): relative, without "..", which tools would extract elsewhere"""
  parts = name.split('/')
  if not name or name.startswith('/') or '\\' in name or any(part in ('', '.', '..') for part in parts):
    raise UnsafePathError(f"{name} can't be a name in an export")


def downloads(plan):
  """(how many files come from buckets, their bytes): each file exported whole, and once each image cropped"""
  whole = [f for f in plan['files'] if f.get('bucket') and not f['region']]
  whole_sources = {str(f['source']) for f in whole}
  cropped = {str(f['source']): f['bucket'].size for f in plan['files'] if f.get('bucket') and f['region'] and str(f['source']) not in whole_sources}
  return len(whole) + len(cropped), sum(f['bucket'].size for f in whole) + sum(cropped.values())


def too_much_to_download(nb, size, limit):
  return (f"This export would download {buckets.human_size(size)} ({nb} files) from the project's bucket: QA-Board downloads at most "
          f"{buckets.human_size(limit)} per export. Export fewer runs or files (a narrower pattern), get them from the bucket itself, "
          "or ask your QA-Board admins to raise the limit.")


@dataclass
class Folder:
  """
  Where an export goes on the shared storage (see describe): `created`, QA-Board creates it; `ours`, it's one of its
  exports' folders, where files are replaced (else kept)
  """
  path: Path
  created: bool
  ours: bool
  kind: ClassVar[str] = 'folder'

  def describe(self, plan) -> dict:
    existing = plan['existing']
    return {
      "folder": str(self.path),
      "folder_exists": not self.created,
      "ours": self.ours,
      "existing_policy": "replace" if self.ours else "keep",
      "nb_existing": len(existing),
      "existing": [f['to'] for f in existing[:LISTED_PROBLEMS]],
    }

  def size(self, plan):
    """(what the export moves in its request, why it's too much or None): links and copies are quick, files of buckets are downloaded"""
    nb, size = downloads(plan)
    limit = download_max()
    return size, too_much_to_download(nb, size, limit) if size > limit else None


def describe(plan, items, destination):
  """
  The plan, for the web app and scripts: the same keys for every destination, then its own (`destination.describe`:
  Folder, export_zip.Zip), and `limit` {bytes, max, error}: what the export moves in its request (`destination.size`),
  what the server moves at most (download_max), and why it's too much
  """
  def source(f):
    item = items[f['item']]
    return {"run": integer_ids.name_of(item.output), "side": item.side, "file": f['file'], "region": f['region']['name'] if f['region'] else None}
  def stored(f):
    return {"storage": "bucket", "size": f['bucket'].size} if f.get('bucket') else {}
  collisions = plan['collisions']
  nb_downloads, download_bytes = downloads(plan)
  size, error = destination.size(plan)
  return {
    "destination": destination.kind,
    "nb_files": len(plan['files']),
    "nb_runs": plan['runs'],
    "runs_without_files": plan['runs_without_files'],
    "folders_skipped": plan['folders_skipped'],
    "nb_folders": plan['nb_folders'],
    "nb_in_folders": plan['nb_in_folders'],
    "files": [{"to": f['to'], **source(f), "item": f['item'], "exists": f['exists'], **({"folder": f['folder']} if f.get('folder') else {}), **stored(f)}
              for f in plan['files'][:LISTED_FILES]],
    # files runs keep in their project's bucket: downloaded, even for links
    "nb_downloads": nb_downloads,
    "download_bytes": download_bytes,
    "nb_crops": plan['nb_crops'],
    "nb_not_croppable": len(plan['not_croppable']),
    "not_croppable": list(dict.fromkeys(plan['not_croppable']))[:LISTED_PROBLEMS],
    "file_in_names": plan['file_in_names'],
    "max_files_per_run": plan['max_files_per_run'],
    "nb_collisions": len(collisions),
    "collisions": [{"to": same[0]['to'], "sources": [source(f) for f in same[:5]], "count": len(same)} for same in collisions[:LISTED_PROBLEMS]],
    "nb_too_long": len(plan['too_long']),
    "too_long": [{"to": f['to'], "length": length} for length, f in plan['too_long'][:LISTED_PROBLEMS]],
    "max_path": WINDOWS_MAX_PATH,
    "errors": describe_errors(plan)[:LISTED_PROBLEMS],
    "nb_errors": sum(plan['errors'].values()),
    **destination.describe(plan),
    "limit": {"bytes": size, "max": download_max(), "error": error},
  }


def describe_errors(plan):
  """The plan's own errors, one line each"""
  return [f"{message} ({count} files)" if count > 1 else message for message, count in plan['errors'].items()]


def copy_new(source, dest):
  """Copies a file, never over another: run as the user, who may see files the server doesn't (NFS caches, private folders)"""
  if os.path.lexists(dest):
    raise FileExistsError(errno.EEXIST, "File exists", str(dest))
  shutil.copyfile(source, dest)


def export_file(source, dest, type, user=None):
  """How it was exported: "link" (a hard link), "symlink" (hard links don't cross filesystems) or "copy"."""
  if type == "link":
    try:
      os.link(str(source), str(dest))
      return "link"
    except OSError:
      os.symlink(str(source), str(dest))
      return "symlink"
  elif type == "copy":
    if user is None:
      raise Exception("Need Login")
    as_user(user.user_name, copy_new, str(source), str(dest))
    return "copy"
  else:
    raise ValueError("Invalid type. Use 'link' or 'copy'.")


_s3_code = re.compile(r'<Code>([^<]{1,64})</Code>')


def stream_download(url, size, checks, chunk_size=1024 * 1024):
  """
  The bytes of a file of a project's bucket, as they come, from a URL signed for that file (buckets.sign_download).
  Raises DownloadError with the storage's code: before the first bytes when it refuses, after the last ones when it
  gave another size than it listed (the file isn't whole: download and zips drop it), 'Unreachable' when the
  connection fails, also midway. The URL is never in errors: it's what lets anyone read the file for a while.
  `checks`: buckets.address_checks of the file's bucket, for where the request connects (stream_remote passes it).
  """
  import requests
  import urllib3
  from backend import outbound
  received = 0
  try:
    verify = buckets.ca_bundle()
  except buckets.BucketError as e:
    raise as_download_error(e) from None
  try:
    with buckets.http_session(checks) as session, session.get(url, stream=True, allow_redirects=False, timeout=DOWNLOAD_TIMEOUT, verify=verify) as response:
      if response.status_code >= 300:
        found = _s3_code.search(response.text or '')
        code = found.group(1) if found else f"HTTP{response.status_code}"
        raise DownloadError(f"The project's bucket didn't give the file: HTTP {response.status_code} {code}", code)
      # the bytes stored: not decompressed when the object has a Content-Encoding
      for chunk in response.raw.stream(chunk_size, decode_content=False):
        received += len(chunk)
        yield chunk
  # midway, urllib3's own errors (ProtocolError, ReadTimeoutError...) come from response.raw
  except (requests.RequestException, urllib3.exceptions.HTTPError) as e:
    # not `e`: its text has the URL. A refusal doesn't
    raise DownloadError(outbound.refusal_of(e) or f"Could not reach the project's bucket ({type(e).__name__})", 'Unreachable') from None
  if received != size:
    raise DownloadError(f"The bucket gave {received} bytes, not the {size} it listed: the file changed meanwhile", 'SizeMismatch')


def primed(chunks):
  """Starts `chunks` now (see started): errors before the first bytes are raised here, not where they're read"""
  chunks = iter(chunks)
  try:
    first = next(chunks)
  except StopIteration:
    return iter(())
  return _chain(first, chunks)


def _chain(first, rest):
  yield first
  yield from rest


def download(url, dest, size, checks):
  """
  Saves a file of a project's bucket at `dest`, from a URL signed for that file: as the user for copies
  (fs_utils.as_user), who never gets the bucket's credentials. Written to a temporary name next to `dest`, then
  renamed: never a partial file, and never replaces one (FileExistsError). Raises DownloadError with the storage's code.
  `checks`: buckets.address_checks.
  """
  dest = Path(dest)
  temporary = dest.parent / f".qaboard-{os.urandom(6).hex()}.part"
  try:
    chunks = primed(stream_download(url, size, checks))
    # 'x': never through a link someone put there
    with open(temporary, 'xb') as f:
      for chunk in chunks:
        f.write(chunk)
    if os.path.lexists(dest):
      raise FileExistsError(errno.EEXIST, "File exists", str(dest))
    os.rename(temporary, dest)
  finally:
    try:
      os.unlink(temporary)
    except OSError:
      pass


def as_download_error(error):
  """What buckets.py raises, as the storage's code: buckets.BucketError says it in its reason and message"""
  text = str(error)
  if getattr(error, 'reason', None) == 'not_found':
    return DownloadError(text, 'NoSuchKey')
  code = next((c for c in ('AccessDenied', 'InvalidAccessKeyId', 'SignatureDoesNotMatch', 'ExpiredToken') if c in text), 'BucketRefused')
  return DownloadError(text, code)


def signed_url(remote):
  """A URL to download a run's file in its bucket (InBucket), signed for that file only"""
  try:
    return buckets.sign_download(remote.bucket, remote.key)
  except Exception as e:
    raise as_download_error(e) from e


def stream_remote(remote, chunk_size=1024 * 1024):
  """The bytes of a run's file in its bucket (InBucket), as they come (stream_download), from a URL signed for it"""
  return stream_download(signed_url(remote), remote.size, buckets.address_checks(remote.bucket.options), chunk_size=chunk_size)


def gone_from_bucket(remote, error):
  """
  Storages answer 403 for keys that aren't there to whoever can't list the bucket, and some (moto) for any missing
  key: the server asks, so that users hear "removed" rather than "refused". The error to raise instead, if any.
  """
  if error.code in MISSING or error.code in REFUSED:
    try:
      buckets.client(remote.bucket).head_object(Bucket=remote.bucket.name, Key=remote.key)
    except Exception as head_error:
      if buckets.error_code(head_error) in ('404', 'NoSuchKey', 'NotFound'):
        return DownloadError(f"The file isn't in the project's bucket anymore: {error}", 'NoSuchKey')
  return None


def fetch(remote, dest, type, user=None):
  """A run's file in its bucket (InBucket), downloaded at `dest`: by the user for copies, else by the server"""
  url = signed_url(remote)
  try:
    if type == 'copy':
      if user is None:
        raise Exception("Need Login")
      as_user(user.user_name, download, url, str(dest), remote.size, buckets.address_checks(remote.bucket.options))
    else:
      download(url, str(dest), remote.size, buckets.address_checks(remote.bucket.options))
  except DownloadError as e:
    if gone := gone_from_bucket(remote, e):
      raise gone from None
    raise


def bucket_copy(path):
  """A copy on the server of a run's file in its bucket, to read its pixels: bucket_files.local_copy, cached by ETag"""
  from backend import bucket_files
  try:
    copy = bucket_files.local_copy(str(path))
  except buckets.BucketError as e:
    raise as_download_error(e) from e
  if copy is None:
    raise DownloadError("The run's bucket isn't connected to its project anymore", 'NotConnected')
  return copy


def make_folders(path, type, user=None):
  """
  The export's subfolders, e.g. new/ and reference/ with "{side}/...": made by whoever writes the files in them.
  Copies are written as the user: the server may not be able to create folders where the user can (e.g. NFS root squash,
  a folder the user chose), and the user may not be able to write in a folder the server made (e.g. ACLs, chmod ignored).
  """
  if type == "copy":
    if user is None:
      raise Exception("Need Login")
    as_user(user.user_name, mkdir_shared, path)
  else:
    mkdir_shared(path)


def crop_box(region, width, height):
  """(left, top, right, bottom): the region in the image's pixels. Raises ValueError if it's outside the image"""
  x, y, w, h = region['x'], region['y'], region['w'], region['h']
  if region['unit'] == 'fraction':
    x, w, y, h = x * width, w * width, y * height, h * height
  else:
    # regions drawn on another version of the image, e.g. a smaller preview
    if region.get('image_width') and region['image_width'] != width:
      x, w = x * width / region['image_width'], w * width / region['image_width']
    if region.get('image_height') and region['image_height'] != height:
      y, h = y * height / region['image_height'], h * height / region['image_height']
  left, top = min(max(round(x), 0), width), min(max(round(y), 0), height)
  right, bottom = min(max(round(x + w), 0), width), min(max(round(y + h), 0), height)
  if right <= left or bottom <= top:
    raise ValueError(f"region {region['name']} is outside the image ({width}x{height})")
  return left, top, right, bottom


class OpenImages:
  """The last image read: its crops follow each other in the plan, it's decoded once for all of them"""
  def __init__(self):
    self.path, self.image, self.info = None, None, {}

  def get(self, path):
    from PIL import Image
    if self.path != str(path):
      self.close()
      # closing an image frees its pixels: we keep a copy
      with Image.open(path) as image:
        image.load()
        self.image = image.copy()
        self.info = dict(image.info)
      self.path = str(path)
    return self.image

  def close(self):
    self.path, self.image = None, None


def crop_image(source, region, extension, images=None):
  """The crop's bytes in the format of `extension`, and where it is in the source's pixels: x,y,w,h as text"""
  from PIL import Image
  images = images or OpenImages()
  image = images.get(source)
  left, top, right, bottom = crop_box(region, *image.size)
  cropped = image.crop((left, top, right, bottom))
  image_format = Image.registered_extensions().get(extension.lower())
  if not image_format:
    raise ValueError(f"QA-Board can't write {extension} images")
  options = {}
  if images.info.get('icc_profile') and image_format in ('PNG', 'JPEG', 'TIFF', 'WEBP'):
    options['icc_profile'] = images.info['icc_profile']
  if image_format == 'JPEG':
    options['quality'] = 95
    if cropped.mode not in ('L', 'RGB', 'CMYK'):
      cropped = cropped.convert('L' if cropped.mode in ('LA', 'I', 'F') or cropped.mode.startswith('I;') else 'RGB')
  data = io.BytesIO()
  try:
    cropped.save(data, format=image_format, **options)
  except (OSError, ValueError, KeyError):
    # a mode the format can't write: we keep the mode when we can, e.g. 16-bit PNGs and TIFFs
    data = io.BytesIO()
    cropped.convert('RGBA' if 'A' in cropped.mode else 'RGB').save(data, format=image_format, **options)
  return data.getvalue(), f"{left},{top},{right - left},{bottom - top}"


def write_bytes(path, data):
  # 'x': never through a link someone put there
  with open(path, 'xb') as f:
    f.write(data)


def check_can_copy(user):
  """Copies are made as the user, so that they own them: QA-Board needs their Unix account (backend/accounts.py)"""
  if user is None:
    raise ExportError("Log in to export copies", 401)
  try:
    unix_identity(user.user_name)
  except UnknownAccountError:
    raise ExportError(f"QA-Board can't copy files as {user.user_name}: it doesn't know their Unix account. "
                      "Export links instead, or ask your QA-Board admins to check the server's accounts.", 403)


def copy_samples(plan, items, per_side=COPY_CHECKS):
  """A file from each of the first runs of each side: what users can't read in one run, they usually can't in the others"""
  samples, seen = {}, set()
  for f in plan['files']:
    # files of buckets are downloaded: there's nothing to read on the server
    if f.get('bucket'):
      continue
    item = items[f['item']]
    if (item.side, item.output.id) in seen:
      continue
    picked = samples.setdefault(item.side, [])
    if len(picked) < per_side:
      picked.append(str(f['source']))
      seen.add((item.side, item.output.id))
  return samples


def can_copy(folder, samples):
  """Run as the user: can they write in the folder (if it exists), and read the runs' files"""
  folder_error, error = None, None
  if folder is not None:
    # what the user's account can do, not the server's (the real uid): with ACLs too, e.g. on NFS
    writable, e = can_write(folder, effective_ids=True)
    if writable is False:
      folder_error = f"{e.strerror or 'Permission denied'}: '{folder}'"
    elif writable is None:
      # permission calls often fail on network filesystems: not knowing doesn't refuse the export
      error = f"the filesystem didn't say if it can write in '{folder}' ({e.strerror or e}). The export tries anyway."
  unreadable = []
  for side, paths in samples.items():
    for path in paths:
      try:
        with open(path, 'rb') as file:
          file.read(1)
      except OSError as e:
        unreadable.append({"side": side, "error": user_error(e)})
  return {"folder_error": folder_error, "unreadable": unreadable, **({"error": error} if error else {})}


def check_copies(user, folder, plan, items):
  """
  Copies are made as the user: before exporting, we check what their account can do, instead of failing file after
  file. `folder`: the export's folder if it exists (else the server creates it, writable by all). One child process.
  """
  samples = copy_samples(plan, items)
  try:
    found = as_user(user.user_name, can_copy, folder, samples)
  except CannotActAsError as e:
    # every copy would fail the same way: the server's setup, for admins (uwsgi.ini's cap)
    logger.error("Copies can't be made as %s: %s", user.user_name, e)
    found = {"folder_error": None, "unreadable": [], "server_error": "QA-Board's server can't act as you, so it can't make copies. "
             "Export links instead, and tell your QA-Board admins: the server's process needs the CAP_SETUID and CAP_SETGID capabilities."}
  except Exception as e:
    logger.warning("Could not check what %s can copy", user.user_name, exc_info=e)
    found = {"folder_error": None, "unreadable": [], "error": str(e)}
  try:
    known = groups_known(user.user_name)
  except Exception:
    known = None
  return {"user": user.user_name, "groups_known": known, "nb_checked": sum(len(paths) for paths in samples.values()), **found}


# what a writer found where a file goes: the file itself, exported already
EXPORTED = 'exported'


@dataclass
class Doing:
  """What an export was doing when a file failed: the step (export_problems.STEPS), and who did it (a user, "server")"""
  step: str
  actor: str


class Writer(Protocol):
  """
  Where write_files puts an export's files, and its report (report_files): a folder of the shared storage
  (FolderWriter), a zip sent while it's written (export_zip.ZipWriter). A new destination (a bucket, a team's agent)
  provides the same. Methods that write return the bytes to send, if any (a zip's): the caller of write_files sends
  them, a folder's are empty. Methods with a body here are defaults, for writers that subclass Writer.
  """
  # the step a file starts at (export_problems.STEPS: e.g. 'folder', while its folders are made), and a whole file's
  first_step: str
  file_step: str
  # who writes: the user's name (e.g. copies, made as the user), else "server"
  writer: str
  # time.monotonic() when the export started
  started: float

  def deadline(self, f) -> Optional[float]:
    """Seconds after `started` past which the file isn't written (TooSlow), None for none"""
    return None

  def too_slow(self, seconds) -> str:
    """Why a file past the deadline isn't written, for people"""
    return f"Not exported: the export took more than {seconds} seconds"

  def readable(self, path) -> None:
    """Raises if the server mustn't read a run's file for the user, e.g. an image it crops. Nothing to check by default"""
    return None

  def place(self, f, doing: Doing) -> Optional[str]:
    """Makes ready where the file goes: None, else what's there (EXPORTED, or why the file is skipped). Says what it does in `doing`"""
    ...

  def write_file(self, f) -> Iterable[bytes]:
    """A run's file on the server: f['source']"""
    ...

  def download(self, f, remote) -> Iterable[bytes]:
    """A run's file in its project's bucket (InBucket)"""
    ...

  def write_crop(self, f, data: bytes) -> Iterable[bytes]:
    """A crop: crop_image's bytes"""
    ...

  def write_report(self, files: dict) -> Iterable[bytes]:
    """The export's own files, {name: text} (report_files), after the others"""
    ...


class FolderWriter(Writer):
  """
  Writes an export in a folder of the shared storage: links, or copies made as the user (fs_utils.as_user), so that
  they own them. What's there is only replaced if it's a file, and `replace` (in our exports' folders). `key`: the
  export's id, for its report's names in a folder with an export already. Nothing to send.
  """
  first_step = 'folder'

  def __init__(self, export_dir, type, user, replace, key=None):
    self.export_dir, self.type, self.user, self.replace, self.key = export_dir, type, user, replace, key
    # who writes: copies are made as the user, links by the server
    self.writer = user.user_name if type == 'copy' and user is not None else 'server'
    self.file_step = type
    self.started = time.monotonic()
    # the name of the export's 0.export.csv, once written
    self.mapping = None

  def deadline(self, f):
    """Only downloads: the rest is quick"""
    return DOWNLOAD_DEADLINE if f.get('bucket') else None

  def too_slow(self, seconds):
    return f"Not downloaded: the export took more than {seconds} seconds"

  def place(self, f, doing):
    dest = self.export_dir / f['to']
    check_inside(dest, self.export_dir)
    if not dest.parent.is_dir():
      make_folders(dest.parent, self.type, user=self.user)
      check_inside(dest, self.export_dir)
    if os.path.lexists(dest):
      same = not f.get('bucket') and os.path.exists(dest) and os.path.samefile(dest, f['source'])
      if same and not f['region'] and self.type == 'copy':
        # a link to the run's file (hard or symbolic), e.g. from an export of links into this folder: not a copy.
        # Collections register copies (backend/export_collections.py): we copy it, in our exports' folders only
        if not self.replace:
          raise NotACopyError(f"{f['to']} is a link to the run's file, not a copy, in a folder QA-Board doesn't replace files in")
        doing.step, doing.actor = 'replace', 'server'
        dest.unlink()
        return None
      if same and not f['region']:
        return EXPORTED
      if same:
        return f"{f['to']} is the image it's cropped from, QA-Board doesn't replace it"
      if not self.replace or (dest.is_dir() and not dest.is_symlink()):
        return f"{f['to']} already exists, QA-Board doesn't replace it"
      doing.step, doing.actor = 'replace', 'server'
      dest.unlink()
    return None

  def write_file(self, f):
    if export_file(f['source'], self.export_dir / f['to'], self.type, user=self.user) == "symlink":
      f['symlink'] = True
    return ()

  def download(self, f, remote):
    fetch(remote, self.export_dir / f['to'], self.type, user=self.user)
    return ()

  def write_crop(self, f, data):
    """Crops are new files: with "copy" the user owns them like copies, else the server writes them like 0.export.csv"""
    dest = self.export_dir / f['to']
    if self.type == "copy":
      if self.user is None:
        raise Exception("Need Login")
      as_user(self.user.user_name, write_bytes, str(dest), data)
    else:
      write_bytes(dest, data)
    return ()

  def write_report(self, files):
    """
    Next to the files, if they're not there (replaced in our exports' folders). In a folder with an export already:
    0.export-<key>.csv, 0.export-<key>.json...
    The files are there by now: a report that can't be written is logged, it doesn't fail the export.
    """
    reports = [name for name in files if name.startswith('0.export')]
    if not self.replace and any(os.path.lexists(self.export_dir / name) for name in reports):
      key = self.key or os.urandom(4).hex()
      files = {(f"0.export-{key}{name[len('0.export'):]}" if name in reports else name): text for name, text in files.items()}
    for name, text in files.items():
      try:
        self.write_text(self.export_dir / name, text)
      except Exception as e:
        logger.warning("Could not write %s in the export %s: %s", name, self.export_dir, e, exc_info=e)
        continue
      if name.endswith('.csv'):
        self.mapping = name
    return ()

  def write_text(self, path, text):
    """In a folder people chose, next to copies: written by the user, like them. The server may not write there"""
    if self.type == 'copy' and not self.replace and self.user is not None:
      try:
        return as_user(self.user.user_name, write_new, path, text)
      except Exception as e:
        # e.g. their quota is full: the report says so, if the server can write it
        logger.info("Could not write %s as %s, the server tries: %s", path, self.user.user_name, e)
    return write_new(path, text, replace=self.replace)


def write_files(plan, writer: Writer, items=None, tick=None):
  """
  Writes the plan's files with a writer (FolderWriter, export_zip.ZipWriter, ArchiveWriter, export_bucket.BucketWriter):
  a generator of the bytes the writer sends (a zip's), that returns (exported, skipped, problems): what failed,
  grouped (backend/export_problems.py). Exported files that are symbolic links have `symlink`: Windows shares often
  can't open them. Skipped files have `skipped`. When the first GIVE_UP_AFTER files all fail, the others would too: we
  stop (`problems.not_attempted`). Files of buckets are downloaded (`downloaded`), until the writer's deadline. Their
  crops read the server's cached copy (bucket_copy). `tick(nb files done)`, before each file: what an export made later
  saves of its progress (export_jobs.Ticker; what it raises stops the export)
  """
  exported, skipped = [], []
  problems = Problems()
  images = OpenImages()
  for index, f in enumerate(plan['files']):
    if tick is not None:
      tick(index)
    if not exported and problems.count >= GIVE_UP_AFTER:
      problems.not_attempted = len(plan['files']) - index
      break
    remote = f.get('bucket')
    doing = Doing(writer.first_step, writer.writer)
    read_from = f['source']
    f.pop('skipped', None)
    try:
      found = writer.place(f, doing)
      if found == EXPORTED:
        exported.append(f)  # already exported
        continue
      if found:
        skipped.append(found)
        f['skipped'] = True
        continue
      deadline = writer.deadline(f)
      if deadline is not None and time.monotonic() - writer.started > deadline:
        doing.step, doing.actor = 'download' if remote else writer.file_step, writer.writer
        raise DownloadError(writer.too_slow(deadline), 'TooSlow')
      if f['region']:
        if remote:
          # the server reads the images it crops: from its own cache, never from a whole file it downloaded into
          # the export's folder, which the user may have replaced since (e.g. by a link to another image)
          doing.step, doing.actor = 'download', 'server'
          read_from = bucket_copy(f['source'])
        else:
          writer.readable(read_from)
        doing.step, doing.actor = 'crop', writer.writer
        data, f['crop'] = crop_image(read_from, f['region'], os.path.splitext(f['to'])[1], images)
        yield from writer.write_crop(f, data)
      elif remote:
        doing.step, doing.actor = 'download', writer.writer
        yield from writer.download(f, remote)
        f['downloaded'] = True
      else:
        doing.step, doing.actor = writer.file_step, writer.writer
        yield from writer.write_file(f)
      exported.append(f)
    except Exception as e:
      # the server reads the images it crops
      if doing.step == 'crop' and what_about(e, read_from) != 'destination':
        doing.actor = 'server'
      side = items[f['item']].side if items is not None else None
      problems.add(e, step=doing.step, actor=doing.actor, source=f['source'], f=f, side=side)
  images.close()
  return exported, skipped, problems


def report_of(req, plan, exported, problems, *, destination, where, folder=None, context=None):
  """
  (the report's files, {name: text}: report_files, the reference of the problems for admins or None): what every
  export writes after its files. `destination`, `context` (a dict, or what returns one): what the logs say of the
  problems, for admins
  """
  reference = problems.report({
    "destination": destination, "user": g.user.get('user_name'), "project_id": req.project_id, "template": req.template,
    "nb_files": len(plan['files']), "nb_exported": len(exported), "not_attempted": problems.not_attempted,
    **((context() if callable(context) else context) or {}),
  }) if problems.count else None
  return report_files(plan, exported, problems, req, reference=reference, where=where, folder=folder), reference


def write_with_report(req, plan, writer: Writer, *, destination, where, folder=None, context=None, tick=None):
  """
  Writes the plan's files (write_files), then the report's (report_of): what every destination the server writes
  does. A generator of the bytes the writer sends, that returns (exported, skipped, problems, reference)
  """
  exported, skipped, problems = yield from write_files(plan, writer, items=req.items, tick=tick)
  files, reference = report_of(req, plan, exported, problems, destination=destination, where=where, folder=folder, context=context)
  yield from writer.write_report(files) or ()
  return exported, skipped, problems, reference


def pump(chunks, sink, tick):
  """Writes a generator's bytes with `sink`, calls `tick()` after each chunk, returns what the generator returns"""
  try:
    while True:
      try:
        chunk = next(chunks)
      except StopIteration as done:
        return done.value
      if chunk:
        sink(chunk)
      tick()
  finally:
    # stopped midway (tick raised): e.g. the zip's entry being written is dropped
    chunks.close()


def drain(steps):
  """Runs a generator to its end: what it returns"""
  while True:
    try:
      next(steps)
    except StopIteration as done:
      return done.value


def execute(plan, export_dir, type, user, replace, items=None, key=None):
  """
  Links or copies the files in a folder, and writes the crops (FolderWriter, write_files).
  Returns (exported, skipped, problems).
  """
  return drain(write_files(plan, FolderWriter(export_dir, type, user, replace, key=key), items=items))


def write_new(path, text, replace=False):
  """Writes one of the export's own files, if it's not there. `replace`: in our exports' folders"""
  if os.path.lexists(path):
    if not replace:
      return False
    # e.g. a link someone put there: we remove the link, we don't write where it points
    path.unlink()
  with path.open('x') as f:
    try:
      f.write(text)
      f.flush()
    except OSError:
      # e.g. a full quota: no empty file left
      path.unlink()
      raise
  return True


def page_url(sides):
  """The commit page the export comes from"""
  new = sides.get('new') or {}
  ref = sides.get('reference') or {}
  hexsha = lambda side: side.get('commit') if re.match(r'^[0-9a-f]{7,40}$', str(side.get('commit') or '')) else None
  if not new.get('project') or not hexsha(new):
    return None
  params = {
    "batch": new.get('batch'),
    "filter": new.get('filter'),
    "reference": hexsha(ref),
    "batch_ref": ref.get('batch') if hexsha(ref) else None,
    "filter_ref": ref.get('filter') if hexsha(ref) else None,
    # a reference from another project: the page looks for it there
    "ref_project": ref.get('project') if hexsha(ref) and ref.get('project') and ref.get('project') != new['project'] else None,
  }
  query = '&'.join(f'{k}={quote(str(v), safe="")}' for k, v in params.items() if v)
  return f"{qaboard_url}/{quote(str(new['project']), safe='/')}/commit/{hexsha(new)}{'?' + query if query else ''}"


def page_links(url):
  """The export's links back to the commit page: {name: text}, for browsers and for Windows' Explorer"""
  if not url:
    return {}
  redirect = f"""<!DOCTYPE HTML>
  <html lang="en-US">
      <head>
          <meta charset="UTF-8">
          <meta http-equiv="refresh" content="0; url={url}">
          <script type="text/javascript">
              window.location.href = "{url}"
          </script>
          <title>Page Redirection</title>
      </head>
      <body>
          <!-- Note: don't tell people to `click` the link, just tell them that it is a link. -->
          If you are not redirected automatically, follow this <a href='{url}'>link to the QA results</a>.
      </body>
  </html>"""
  return {'0.qa.html': redirect, '0.qa.url': f"[InternetShortcut]\nURL={url}\n"}


def exported_as(f, type):
  """How a file was exported: "link", "symlink", "copy" (also files of buckets, downloaded for links), "crop" """
  if f['region']:
    return 'crop'
  if f.get('downloaded') or f.get('bucket'):
    return 'copy'
  if f.get('symlink'):
    return 'symlink'
  return type or ''


def mapping_texts(exported, items, details, paths=True):
  """
  (0.export.csv, 0.export.json): each file, and where it comes from; the same, with the runs' configurations and
  the export's `details`. `paths`: the files' and runs' paths on the server, else the files' in their run's folder
  (where people don't open the server's storage, storage.shared_paths)
  """
  runs = {}
  rows = []
  described = {}  # by item: its fields, its run's name
  for f in exported:
    item = items[f['item']]
    output = item.output
    if f['item'] not in described:
      described[f['item']] = {**default_fields(output), **item.fields}, integer_ids.name_of(output)
    fields, name = described[f['item']]
    if str(name) not in runs:
      runs[str(name)] = {
        "project": output.batch.ci_commit.project_id,
        "commit": output.batch.ci_commit.hexsha,
        "batch": output.batch.label,
        "input": str(output.test_input.path),
        "database": str(output.test_input.database),
        "platform": output.platform,
        "configurations": output.configurations,
        "extra_parameters": output.extra_parameters,
        **({"folder": str(output.output_dir)} if paths else {}),
      }
    rows.append({"name": f['to'], "side": item.side, "side_label": fields.get('side', ''), "input": str(output.test_input.path),
                 "settings": fields.get('settings', ''), "file": f['file'], "run": name, "source": str(f['source']) if paths else f['file'],
                 "region": f['region']['name'] if f['region'] else '', "crop": f.get('crop') or '',
                 "exported_as": exported_as(f, details.get('type')), "storage": "bucket" if f.get('bucket') else "server"})
  text = io.StringIO()
  writer = csv.DictWriter(text, fieldnames=["name", "side", "side_label", "input", "settings", "file", "run", "source", "region", "crop", "exported_as", "storage"],
                          lineterminator='\n')
  writer.writeheader()
  writer.writerows(rows)
  return text.getvalue(), json.dumps({**details, "files": rows, "runs": runs}, indent=2, default=str)


def report_files(plan, exported, problems, req, *, reference=None, where='the export', folder=None) -> dict:
  """
  The export's own files, {name: text}, the same for every destination (a Writer's write_report puts them with the
  files): 0.qa.html and 0.qa.url, the links back to the commit page; 0.export.csv and 0.export.json (mapping_texts),
  each file and where it comes from, with the runs, the export's settings and what failed; and 0.export-errors.txt
  when files failed, with what to do and the files that aren't there. `where`: what the problems call the export's
  destination (its folder, "the zip"), `folder`: its folder, in 0.export.json. Server paths only where people open
  the server's storage (storage.shared_paths).
  """
  url = page_url(req.sides)
  errors = [*describe_errors(plan), *problems.as_errors(where)]
  described = problems.describe(where)
  details = {**req.details, "qaboard": url, **({"folder": str(folder)} if folder is not None else {}), "file_in_names": plan['file_in_names'],
             "nb_crops": plan['nb_crops'], "nb_files": len(plan['files']), "nb_exported": len(exported), "nb_failed": problems.count,
             "nb_not_attempted": problems.not_attempted, "errors": errors, "problems": described, "reference": reference}
  csv_text, json_text = mapping_texts(exported, req.items, details, paths=shared_paths())
  files = {**page_links(url), '0.export.csv': csv_text, '0.export.json': json_text}
  if errors:
    done = {id(f) for f in exported}
    missing = [f['to'] for f in plan['files'] if id(f) not in done and not f.get('skipped')]
    lines = [f"{len(exported)} of the {len(plan['files'])} files are in {where}.", *describe_errors(plan),
             *(f"{p['message']}{count_of(p)} {p['hint']}" for p in described)]
    if reference:
      lines.append(f"Reference for your QA-Board admins: {reference}")
    if missing:
      lines += ["", "Not there:", *missing]
    files['0.export-errors.txt'] = '\n'.join(lines) + '\n'
  return files


def count_of(problem):
  return f" ({problem['count']} files)" if problem['count'] > 1 else ""


def new_folder(user_name, project_id, commit, name, key):
  """A new folder for each export: <date>-<name>-<id>, in storage.exports_root if admins chose it, else next to the commit's runs"""
  from ..exports import default_dir, dir_next_to_runs, folder_name
  return default_dir(user_name, project_id, key, name=name) or dir_next_to_runs(commit, folder_name(name, key))


def check_folder(export_dir):
  """(created, ours): if QA-Board will create the folder, and if it's one of its exports' folders. Raises ExportError"""
  from ..models import Export
  from ..exports import in_chosen_folder
  from .. import uploads
  try:
    check_storage_path(export_dir)
  except UnsafePathError:
    raise ExportError(f"QA-Board can't export to {export_dir}: it only writes in its storage. Choose a folder in {' or '.join(dict.fromkeys(map(str, all_storage_roots())))}.", 403)
  # the folders of the runs and artifacts sent to the server are its own (backend/uploads.py): nobody adds files there,
  # e.g. to another project's runs, whose folders are listed as theirs
  if any(uploads.project_of(p) for p in {os.path.normpath(export_dir), os.path.realpath(export_dir)}):
    raise ExportError(f"ERROR: '{export_dir}' is where the server keeps the files runs send it: exports can't go there.", 403)
  try:
    os.lstat(export_dir)
    created = False
  except PermissionError:
    # not "it doesn't exist": we'd take someone's folder for one of our exports
    raise unseen_folder(export_dir)
  except OSError:
    created = True
  if not created:
    if not export_dir.is_dir() or export_dir.is_symlink():
      raise ExportError(f"ERROR: '{export_dir}' is not a folder", 403)
  tracked = None if created else Export.query.filter(Export.path == str(export_dir), Export.deleted_at.is_(None)).first()
  # an export a scan found in a folder someone chose isn't ours: users may have other files there
  ours = created or (tracked is not None and not in_chosen_folder(tracked))
  return created, ours


def unseen_folder(export_dir):
  return ExportError(f"The QA-Board server can't open {export_dir}, so it can't tell what's there already. Let it look: "
                     "chmod a+x this folder and those it's in, or export into a new folder.", 403)


def check_server_writes(export_dir):
  """Links are made by the server: it must write in the folder. Raises ExportError"""
  writable, e = can_write(export_dir)
  if writable is False:
    raise ExportError(f"Links are made by the QA-Board server, and it can't write in {export_dir}. Export copies instead: they're made as you. "
                      f"Or let everyone write there: chmod a+w '{export_dir}'", 403, reason=Reason.FOLDER_NOT_WRITABLE)
  if writable is None:
    # permission calls often fail on network filesystems: we try, files that fail say why
    logger.warning("Could not check if the server can write in %s: %s", export_dir, e)


def check_server_sees(export_dir):
  """Copies are made by the user, but the server says which files are there already. Raises ExportError"""
  try:
    os.stat(os.path.join(export_dir, '.'))
  except PermissionError:
    raise unseen_folder(export_dir)
  except OSError as e:
    logger.warning("Could not check if the server sees what's in %s: %s", export_dir, e)


def make_new_folder(path):
  """Run as the user. A folder that was there isn't our export's: people can delete those from QA-Board"""
  if os.path.lexists(path):
    raise FileExistsError(errno.EEXIST, "File exists", str(path))
  mkdir_shared(path)


def create_folder(export_dir, type='link', user=None):
  try:
    # all users write their exports there
    try:
      mkdir_shared(export_dir)
    except PermissionError:
      # in a folder only the user writes in: they make it, like their copies
      if type != 'copy' or user is None:
        raise
      as_user(user.user_name, make_new_folder, export_dir)
  except Exception as e:
    raise ExportError(f"ERROR: When creating '{export_dir}': {e}", 403)


def check_plan(plan):
  """What no export does, whatever its destination: too many crops, too many files in the folders matched"""
  if plan['nb_crops'] > MAX_CROPS:
    raise ExportError(f"Too many crops: {plan['nb_crops']}, at most {MAX_CROPS}. Export fewer regions or files.")
  if plan['nb_in_folders'] > MAX_FOLDER_FILES:
    raise ExportError(f"Too many files in the folders matched: {plan['nb_in_folders']}, at most {MAX_FOLDER_FILES}. "
                      "Export fewer runs, or only some of the folders' files, e.g. dma_out/*.bin.")


def plan_request(req):
  """The plan of an export that names its files itself (a zip, an archive...: not a folder, whose files may be there), checked"""
  plan = make_plan(req.items, req.pattern, req.template, req.separator, windows=req.windows, file_in_names=req.file_in_names,
                   whole_files=req.whole_files, folders=req.folders)
  check_plan(plan)
  return plan


def check_names(plan):
  """Before exporting: names used by several files, and paths too long for Windows"""
  if plan['collisions']:
    raise ExportError(f"{len(plan['collisions'])} names are used by several files, e.g. {plan['collisions'][0][0]['to']}: change how files are named", 409)
  if plan['too_long']:
    length, f = plan['too_long'][0]
    raise ExportError(f"{len(plan['too_long'])} paths are too long for Windows ({length} characters, at most {WINDOWS_MAX_PATH}), e.g. {f['to']}: "
                      "shorten the names, or turn off Windows-compatible names", 409)


def run_export(req, export_dir, dry_run, collection=None, user_id=None):
  """
  The plan of an export into a folder (dry run), or the export. Returns the response's body.
  `collection` (backend/export_collections.py CollectionSpec): saves the exported files as a collection, after
  checking it can before anything is written (`collection_check`).
  """
  created, ours = check_folder(export_dir)
  if not created:
    if req.export_type == 'copy':
      check_server_sees(export_dir)
    else:
      check_server_writes(export_dir)
  # the preview and the export plan the same way: the export is what was previewed
  plan = make_plan(req.items, req.pattern, req.template, req.separator, export_dir=None if created else export_dir, folder=export_dir, windows=req.windows,
                   file_in_names=req.file_in_names, whole_files=req.whole_files, folders=req.folders)
  check_plan(plan)
  result = {**describe(plan, req.items, Folder(export_dir, created, ours)), "type": req.export_type, "windows": req.windows}
  if req.export_type == 'copy':
    check_can_copy(g.actor.user)
    result["copy_check"] = check_copies(g.actor.user, None if created else export_dir, plan, req.items)
  if collection is not None:
    result["collection_check"] = export_collections.check(collection, req.project_id, req.export_type, len(plan['files']), user_id,
                                                          nb_existing=len(plan['existing']))
  # downloads happen in this request: not a 200 GB one by mistake
  if dry_run:
    return result
  if result["limit"]["error"]:
    raise ExportError(result["limit"]["error"], 413)
  if collection is not None and result["collection_check"]["error"]:
    check = result["collection_check"]
    raise ExportError(check["error"], export_collections.REFUSALS.get(check["reason"], 400))
  if req.export_type == 'copy' and result["copy_check"].get("server_error"):
    raise ExportError(result["copy_check"]["server_error"], 503)
  if req.export_type == 'copy' and result["copy_check"]["folder_error"]:
    raise ExportError(f"Copies are made as you, and your account ({g.actor.user.user_name}) can't write in {export_dir}. "
                      "Export links, or into a folder you can write in.", 403)
  check_names(plan)
  if created:
    create_folder(export_dir, req.export_type, g.actor.user)
  writer = FolderWriter(export_dir, req.export_type, g.actor.user, replace=ours, key=req.key)
  # admins get the tracebacks, in the logs and Sentry, users a reference
  exported, skipped, problems, reference = drain(write_with_report(req, plan, writer, destination='folder', where=export_dir, folder=export_dir,
                                                                   context=lambda: debug_context(export_dir, req.export_type, g.actor.user)))
  # users see their exports, and their size, in "Storage usage" (backend/exports.py), and can delete them:
  # not folders that were there before
  export_id, export_public_id = None, None
  new = req.sides.get('new') or {}
  try:
    from ..exports import record
    export = record(export_dir, project_id=req.project_id, hexsha=new.get('commit'), batch_label=new.get('batch'), user_name=g.user.get('user_name'),
                    export_type=req.export_type, filter=new.get('filter'), nb_files=len(exported),
                    name=req.details.get('name'), details={"files_pattern": req.pattern, "template": req.template, "separator": req.separator,
                                                           "windows": req.windows, "runs": plan['runs'], "nb_crops": plan['nb_crops']}) if ours else None
    db_session.commit()
    export_id = export.id if export else None
    export_public_id = export.public_id if export else None
  except Exception as e:
    db_session.rollback()
    logger.warning("Could not track the export %s: %s", export_dir, e)
  # the exported files, as a collection: in its own transaction, the files stay whatever happens
  saved = None
  if collection is not None:
    saved = export_collections.save(collection, project_id=req.project_id, items=req.items, exported=exported, export_dir=export_dir,
                                    user_id=user_id, export_id=export_id, export_public_id=export_public_id,
                                    details={**req.details, "nb_crops": plan['nb_crops']}) if exported else \
            {"error": "Nothing was exported: no collection was saved.", "reason": "nothing_exported", "name": collection.name}
  return {
    **({"collection": saved} if saved is not None else {}),
    **result,
    "export_id": export_id,
    "nb_files_exported": len(exported),
    # hard links don't cross filesystems: these are symbolic links, Windows shares often can't open them
    "nb_symlinks": sum(1 for f in exported if f.get('symlink')),
    # files of buckets: copies, even with links
    "nb_downloaded": sum(1 for f in exported if f.get('downloaded')),
    "downloaded_bytes": sum(f['bucket'].size for f in exported if f.get('downloaded')),
    "skipped": skipped[:LISTED_PROBLEMS],
    "nb_skipped": len(skipped),
    # one line per kind of problem; `problems` says more: what it means, what to do, examples
    "errors": [*result['errors'], *problems.as_errors(export_dir)[:LISTED_PROBLEMS]],
    "problems": problems.describe(export_dir)[:LISTED_PROBLEMS],
    "nb_failed": problems.count,
    "nb_not_attempted": problems.not_attempted,
    "reference": reference,
    "mapping": writer.mapping,
  }


def debug_context(export_dir, export_type, user, **context):
  """What admins need to understand failures, e.g. permissions: who the server and the user are, who owns the folder"""
  def stat(path):
    try:
      s = os.stat(path)
      return {"uid": s.st_uid, "gid": s.st_gid, "mode": oct(s.st_mode & 0o7777)}
    except OSError as e:
      return {"error": str(e)}
  identity = None
  if export_type == 'copy' and user is not None:
    try:
      uid, gid, groups = unix_identity(user.user_name)
      identity = {"user": user.user_name, "uid": uid, "gid": gid, "groups": groups, "groups_known": groups_known(user.user_name)}
    except Exception as e:
      identity = {"user": user.user_name, "error": str(e)}
  return {
    **context,
    "folder": str(export_dir),
    "type": export_type,
    "folder_stat": stat(export_dir),
    "parent_stat": stat(export_dir.parent),
    "server": {"uid": os.geteuid(), "gid": os.getegid()} if hasattr(os, 'geteuid') else None,
    "copies_as": identity,
  }


def strings(d, keys):
  return {k: str(v) for k, v in (d or {}).items() if k in keys and isinstance(v, (str, int, float)) and not isinstance(v, bool)}


def check_runs_access(outputs, project_id):
  """The project's runs: the user acts on them. Others' (e.g. the reference's): they read them"""
  projects = {o.batch.ci_commit.project_id for o in outputs}
  for project in sorted(projects):
    if forbidden := require_project_access(g.user, project, 'runs.act' if project == project_id else 'project.read'):
      return forbidden
  return None


def export_key(body):
  """The export's id: `folder.id`, chosen by the web app so that the preview and the export agree, else a new one"""
  folder = body.get('folder') or {}
  if not isinstance(folder, dict):
    raise ExportError("`folder`: {name, id} for a new folder, or {path}")
  key = folder.get('id') or os.urandom(4).hex()
  if not folder_id.match(str(key)):
    raise ExportError("`folder.id`: 8 hexadecimal characters")
  return key


def chosen_folder(text) -> Path:
  """
  The folder people chose (`folder.path`), as the server mounts it: a Linux path, or a Windows one on a share or drive
  of the path mappings (QABOARD_PATH_MAPPINGS: qaboard.compat.mapped_to_linux), with slashes or backslashes, in quotes
  and spaces as people paste them (Explorer's "Copy as path" adds quotes). Raises ExportError for a Windows path on no
  share the server knows (`shares`: the ones it knows), and for relative paths
  """
  path = pasted_path(str(text))
  linux = mapped_to_linux(path)
  if linux is None and is_windows_path(path):
    shares = windows_roots()
    if shares:
      raise ExportError(f"QA-Board doesn't know where {path} is: it isn't on a share of its storage. The shares it knows are "
                        f"{', '.join(shares)}: choose a folder there, or give its Linux path.", reason=Reason.UNKNOWN_WINDOWS_SHARE, shares=shares)
    raise ExportError(f"QA-Board doesn't know where {path} is: this server knows no Windows shares (its admins map them to its "
                      "folders with QABOARD_PATH_MAPPINGS). Give the folder's Linux path, e.g. /mnt/storage/exports.",
                      reason=Reason.UNKNOWN_WINDOWS_SHARE, shares=[])
  linux = linux if linux is not None else path
  if not linux.startswith('/'):
    shares = windows_roots()
    raise ExportError(f"Give the folder's full path, not {path}: e.g. /mnt/storage/exports{f', or a folder of {shares[0]}' if shares else ''}.")
  return Path(linux).resolve()


def export_folder(body, user_name, project_id, commit, key):
  folder = body.get('folder') or {}
  if folder.get('path') and str(folder['path']).strip():
    return chosen_folder(folder['path'])
  name = str(folder.get('name') or '')
  return new_folder(user_name, project_id, commit, name, key)


@dataclass
class ExportRequest:
  """An export, as its request asks: its runs loaded, the caller's access checked (read_request)"""
  project_id: str
  items: list
  pattern: str
  template: str
  separator: str
  windows: bool
  folders: bool
  whole_files: bool
  file_in_names: object
  export_type: str
  sides: dict
  details: dict
  key: str
  # the first new run, else the first run: its commit is the export's
  first: Item


def read_request(body, destination='folder'):
  """
  The export a request asks for: (ExportRequest, None), else (None, the response that refuses it), with the same
  checks for every destination. Raises ExportError and ExportNameError for what the request gets wrong.
  """
  project_id = body.get('project') or request.args.get('project')
  if not project_id:
    return None, (jsonify({"error": "Which project? `project`"}), 400)
  # collections are of files in the server's folders (backend/export_collections.py): not zips, buckets or team machines
  if destination != 'folder' and body.get('collection') is not None:
    return None, (jsonify({"error": "Only exports into the server's folders can be saved as a collection.", "reason": "collection_needs_folder"}), 400)
  runs = body.get('runs')
  if not isinstance(runs, list) or not runs or not all(isinstance(r, dict) and parse_ref(r.get('id')) is not None for r in runs):
    return None, (jsonify({"error": "Which runs? `runs`: [{id, side, fields, regions}]"}), 400)
  # runs named by their public id or their integer id (backend/public_ids.py)
  found = ids_of(Output, dict.fromkeys(str(r['id']) for r in runs))
  if unknown := [ref for ref, id in found.items() if id is None]:
    return None, (jsonify({"error": f"Unknown runs: {', '.join(unknown[:10])}"}), 404)
  runs = [{**r, 'id': found[str(r['id'])]} for r in runs]
  if len(runs) > MAX_RUNS:
    return None, (jsonify({"error": f"Too many runs: at most {MAX_RUNS}. Filter them."}), 400)
  # it creates links or copies in a folder, or sends them: an action on the project's runs
  if forbidden := require_project_access(g.user, project_id):
    return None, forbidden
  ids = sorted({id for id in found.values() if id is not None})
  outputs = {o.id: o for o in (Output.query
    # the runs are often of a few batches: read them once, not with each run. Metrics can be big, and names don't use them
    .options(selectinload(Output.batch).joinedload(Batch.ci_commit), defer(Output.metrics))
    .filter(Output.id.in_(ids))
    .all())}
  if missing := [i for i in ids if i not in outputs]:
    return None, (jsonify({"error": f"Unknown runs: {', '.join(map(str, missing[:10]))}"}), 404)
  if forbidden := check_runs_access(outputs.values(), project_id):
    return None, forbidden
  # the file and the region are set for each file and crop
  user_fields = [f for f in FIELDS if f not in ('file', 'region')]
  # zips have copies: there's nothing to link to
  export_type = body.get('type', 'link') if destination == 'folder' else 'copy'
  if export_type not in ('link', 'copy'):
    return None, (jsonify({"error": "`type`: link or copy"}), 400)
  sides = {key: strings(side, ('project', 'commit', 'batch', 'filter', 'label')) for key, side in (body.get('sides') or {}).items() if key in ('new', 'reference') and isinstance(side, dict)}
  items = [Item(output=outputs[r['id']], side=str(r.get('side') or 'new'), fields=strings(r.get('fields'), user_fields),
                regions=check_regions(r.get('regions'), index)) for index, r in enumerate(runs)]
  file_in_names = body.get('file_in_names', True)
  if file_in_names is not True and file_in_names != 'auto':
    raise ExportError('`file_in_names`: true, or "auto" to leave the file out of names when runs have one file')
  whole_files = body.get('whole_files', True) is not False
  pattern = check_pattern(body.get('files'))
  template = str(body.get('template') or DEFAULT_TEMPLATE)
  separator = str(body.get('separator') or '_')
  windows = body.get('windows', True) is not False
  folders = body.get('folders', True) is not False
  parse_template(template)
  first = next((i.output for i in items if i.side == 'new'), items[0].output)
  key = export_key(body)
  details = {
    "name": str((body.get('folder') or {}).get('name') or '') or None,
    "exported_at": clock.utcnow().isoformat() + 'Z',
    "by": g.user.get('user_name'),
    "project": project_id,
    "files_pattern": pattern,
    "template": template,
    "separator": separator,
    "windows": windows,
    "type": export_type,
    "sides": sides,
    "whole_files": whole_files,
    "folders": folders,
    **({"destination": destination} if destination != 'folder' else {}),
  }
  return ExportRequest(project_id=project_id, items=items, pattern=pattern, template=template, separator=separator, windows=windows,
                       folders=folders, whole_files=whole_files, file_in_names=file_in_names, export_type=export_type, sides=sides,
                       details=details, key=key, first=first), None


@app.route("/api/v1/exports/preview", methods=['POST'])
@app.route("/api/v1/exports", methods=['POST'])
@login_required
def export_runs():
  dry_run = request.path.rstrip('/').endswith('/preview')
  # a folder of the server is no use to people who don't open its storage: they download zips (api/export_zip.py)
  if not shared_paths():
    return no_shared_paths_refusal()
  # admins may offer zips, buckets or team machines instead (storage.export_destinations)
  if refused := refused_offer('folder'):
    return refused
  body = request.get_json(silent=True) or {}
  try:
    req, refused = read_request(body)
    if refused:
      return refused
    # saved as a collection (backend/export_collections.py). The preview checks the name only if it has one: the web
    # app checks it apart (GET /collections/name-check), so that typing it doesn't plan the export again
    collection = export_collections.parse(body.get('collection'), name_required=not dry_run)
    export_dir = export_folder(body, g.user['user_name'], req.project_id, req.first.batch.ci_commit, req.key)
    return jsonify(run_export(req, export_dir, dry_run, collection=collection,
                              user_id=current_user_info()[1] if collection is not None else None))
  except ExportNameError as e:
    return jsonify({"error": str(e)}), 400
  except CollectionError as e:
    return jsonify({"error": str(e), "reason": e.reason}), e.status
  except ExportError as e:
    return jsonify(e.body()), e.status
