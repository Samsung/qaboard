"""
The files of a run, with their sizes and hashes: manifest.outputs.json. How two are compared: same_content.py

A site package can say more about its own formats, and has rules for its projects: an entry point in the group
"qaboard.manifests", a module installed on the server and where runs run, with any of

    EXTENSIONS = {".raw", ".hex"}

    def file_info(path: pathlib.Path) -> dict:             # for files with these extensions, added to their entry
        return {"width": 640, "height": 480, "format": "BAYER10", "md5_data": md5_hex(path, end_of_the_pixels)}

    def leaves_out(path: pathlib.Path, config: dict) -> bool:    # files that aren't listed as outputs
        ...

    def normalizes_line_endings(config: dict) -> bool:     # False: text files are hashed as they are
        ...

    [project.entry-points."qaboard.manifests"]
    my_raws = "my_site.manifests"

Changing what it returns changes what runs are compared with: bit accuracy then sees differences with older runs.
Import what is slow in the functions: `qa` loads the module to know its extensions.
"""
import os
import json
import shutil
import hashlib
import threading
from functools import lru_cache
from pathlib import Path
from fnmatch import fnmatch
from typing import Any, Callable, NamedTuple

from .file_stats import stat_many
from .images import clean_extension
from .site_config import ignores_site, site_entry_points


class SiteManifests(NamedTuple):
  """What a site package adds to manifests: see the module"""
  name: str
  extensions: frozenset[str] = frozenset()
  file_info: Callable[[Path], dict[str, Any]] | None = None
  leaves_out: Callable[[Path, dict], bool] | None = None
  normalizes_line_endings: Callable[[dict], bool] | None = None


@lru_cache(maxsize=None) # reset by reset_process_state() in _testing.py
def site_manifests() -> tuple[SiteManifests, ...]:
  """Those installed here, none with QABOARD_IGNORE_SITE. Those that don't load are skipped, with a warning."""
  if ignores_site():
    return ()
  loaded = []
  for entry_point in site_entry_points("qaboard.manifests"):
    try:
      module = entry_point.load()
      loaded.append(SiteManifests(
        entry_point.name,
        frozenset(map(clean_extension, getattr(module, 'EXTENSIONS', ()))),
        *(getattr(module, name, None) for name in ('file_info', 'leaves_out', 'normalizes_line_endings')),
      ))
    except Exception as e:
      from .ui import warning
      warning(f"Could not load your site package's manifests ({entry_point.name}), files have only their md5: {type(e).__name__}: {e}")
  return tuple(loaded)


default_plaintext = set(['.txt', '.cde', '.hex', '.iir', '.dvs'])


def is_plaintext(path, config=None):
  if not config:
    config = {}
  binary_patterns = config.get('bit_accuracy', {}).get('binary')
  if binary_patterns:
    # don't append to the config's list: this is called for each file
    binary_patterns = [*binary_patterns, '.exe', '.dll']
    binary_patterns = ['*' + b if b.startswith('.') else b for b in binary_patterns]

  plaintext_patterns = config.get('bit_accuracy', {}).get('plaintext')

  if not plaintext_patterns and not binary_patterns:
    return path.suffix in default_plaintext
  if plaintext_patterns and not binary_patterns:
    return any(fnmatch(path.name, p) for p in plaintext_patterns)
  if not plaintext_patterns and binary_patterns:
    return not any(fnmatch(path.name, p) for p in binary_patterns)
  from .ui import fail
  fail("qaboard.yaml can't define both bit_accuracy.binary and bit_accuracy.plaintext.", hint="Keep one of them")


def looks_binary(path) -> bool:
  """A NUL byte in the first 8000 bytes, like git: binary whatever the bit_accuracy patterns say"""
  with Path(path).open('rb') as f:
    return b'\0' in f.read(8000)


def eol_normalized_copy(path) -> Path:
  """A temp copy of a plaintext file with universal-newline EOLs (CRLF/CR -> LF):
  the transform file_info() applies to plaintext files before hashing. The caller deletes it.
  Works on bytes, so bytes that aren't valid UTF-8 are kept."""
  path = Path(path)
  data = path.read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n')

  from tempfile import mkstemp
  fd, normalized_file_name = mkstemp(suffix=path.suffix)
  temp_path = Path(normalized_file_name)
  completed = False
  try:
    with open(fd, 'wb') as normalized_file:
      normalized_file.write(data)
    completed = True
  finally:
    if not completed:
      temp_path.unlink(missing_ok=True)  # missing_ok: purely defensive (mkstemp() has already created the file)
  return temp_path


def file_info(path, normalize_eof=True, config=None, compute_hashes=True, has_footer=False):
  """Return metadata about a file."""
  path = Path(path)

  # plaintext EOLs are normalized before hashing on every platform, unless the site says otherwise for the project
  normalize_eol = all(site.normalizes_line_endings(config or {}) for site in site_manifests() if site.normalizes_line_endings)
  # without hashes there is nothing to compare: skip the copy (the server refreshes running outputs' manifests this way)
  if compute_hashes and normalize_eol and normalize_eof and is_plaintext(path, config=config) and not looks_binary(path):
    normalized_file = eol_normalized_copy(path)
    try:
      return file_info(normalized_file, normalize_eof=False, has_footer=has_footer)
    finally:
      normalized_file.unlink()

  return _file_info(path, compute_hashes=compute_hashes)


def md5_hex(path, length=None):
  """The md5 of the file, or of its first `length` bytes: site packages hash pixels with it, without what follows them"""
  md5 = hashlib.md5()
  block_size = 4**10
  bytes_read = 0

  # for some reason st_size return None sometimes
  file_size = os.stat(path).st_size or 0
  end_byte = length if isinstance(length, int) else file_size

  with path.open('rb') as f:
    while bytes_read < end_byte:
      pos_after_read = bytes_read + block_size
      if pos_after_read >= end_byte:            # if we exceed read limit we will read until end_byte and not further
          block_size = end_byte - bytes_read
          bytes_read = end_byte                 # setting bytes read to a value which will make the loop break in the next iter
      data = f.read(block_size)
      if not data: break
      md5.update(data)
      bytes_read += block_size
  return md5.hexdigest()


def _warn_image_metadata(path: Path, e: Exception):
  from .ui import warning
  warning(f"Could not read the image metadata of {path}, its manifest has only its md5: {type(e).__name__}: {e}")


def _site_file_info(path: Path) -> dict[str, Any]:
  """What the site packages say of the file, e.g. a hash of its pixels"""
  info: dict[str, Any] = {}
  for site in site_manifests():
    if site.file_info and path.suffix.lower() in site.extensions:
      try:
        info.update(site.file_info(path) or {})
      except Exception as e:
        # e.g. a metadata file next to a RAW that isn't valid JSON: the file still gets its md5
        _warn_image_metadata(path, e)
  return info


def _file_info(path: Path, compute_hashes=True) -> dict[str, Any]:
  info: dict[str, Any] = {"st_size": os.stat(path).st_size}
  if compute_hashes:
    info['md5'] = md5_hex(path)
    # its size and hash are never the site's
    info = {**_site_file_info(path), **info}
  return info


# The manifest while it's written, before it replaces the previous one: never listed
TEMPORARY_MANIFEST = '.manifest.outputs.json.'


def _output_files(output_directory: Path, config=None) -> dict[str, Path]:
  """{path in the folder: path} of a run's files, those its manifest lists. Lists each folder once, without a stat per file"""
  from . import left_out
  # the server won't have them
  not_sent = left_out.paths(output_directory)
  leaves_out = [site.leaves_out for site in site_manifests() if site.leaves_out]
  files = {}
  folders = [(str(output_directory), '')]
  while folders:
    folder, prefix = folders.pop()
    try:
      with os.scandir(folder) as entries:
        listed = list(entries)
    except OSError:
      continue
    for entry in listed:
      relative = f"{prefix}{entry.name}"
      # links to folders aren't followed
      if entry.is_dir(follow_symlinks=False):
        # what qa saves about the run, e.g. its local changes (qaboard/local_changes.py): not outputs, not compared
        if relative != '.qaboard':
          folders.append((entry.path, f"{relative}/"))
        continue
      # avoid logs with timestamps and temporary NFS files
      # nor which attempt of the run is the latest (qaboard/attempts.py): it's not an output
      if entry.name in ('log.txt', 'latest_attempt.txt') or entry.name.startswith(('.nfs00000', TEMPORARY_MANIFEST)):
        continue
      if relative in not_sent or relative == '.qaboard':
        continue
      path = output_directory / relative
      if any(site_leaves_out(path, config or {}) for site_leaves_out in leaves_out):
        continue
      try:
        if entry.is_file():
          files[relative] = path
      except OSError:
        pass
  return files


def outputs_manifest(output_directory: Path, config=None, compute_hashes=True) -> dict:
  files = _output_files(output_directory, config)
  if not compute_hashes:
    return {name: {"st_size": stat.st_size} for name, stat in _stats(files).items()}
  return {name: file_info(path, config=config) for name, path in files.items()}


def _stats(files: dict[str, Path]) -> dict[str, os.stat_result]:
  """Those of the files that are still there"""
  return {name: stat for name, stat in zip(files, stat_many(files.values())) if stat is not None}


def _hashes_still_valid(output_directory: Path, stats: dict[str, os.stat_result], config=None) -> dict:
  """
  `stats`: the run's files now. What the manifest saved earlier says about the files that have a hash there and didn't change since. Hashing them
  again could take minutes, and dropping their hashes would make the run impossible to compare.
  """
  manifest_path = output_directory / 'manifest.outputs.json'
  try:
    saved_at = manifest_path.stat().st_mtime_ns
    saved = json.loads(manifest_path.read_text())
  except (OSError, ValueError):
    return {}
  if not isinstance(saved, dict):
    return {}

  def is_unchanged(name: str, stat: os.stat_result) -> bool:
    before = saved.get(name)
    if not isinstance(before, dict) or not (before.get('md5') or before.get('md5_data')):
      return False
    size, size_before = stat.st_size, before.get('st_size')
    # the size saved for plain text is with normalized line endings: see file_info()
    if size != size_before and not (isinstance(size_before, int) and size_before < size and is_plaintext(output_directory / name, config=config)):
      return False
    return stat.st_mtime_ns <= saved_at
  return {name: saved[name] for name, stat in stats.items() if is_unchanged(name, stat)}


def save_outputs_manifest(output_directory: Path, config=None, compute_hashes=True) -> dict:
  """
  Save a manifest of all the files from the directory. It helps QA-Board list them quickly.
  Without `compute_hashes`, files keep the hash of the manifest saved earlier if they didn't change since.
  """
  if compute_hashes:
    manifest = outputs_manifest(output_directory, config)
  else:
    stats = _stats(_output_files(output_directory, config))
    manifest = {name: {"st_size": stat.st_size} for name, stat in stats.items()}
    manifest.update(_hashes_still_valid(output_directory, stats, config))
  if not output_directory.exists():
     output_directory.mkdir(parents=True, exist_ok=True)
  path = output_directory / 'manifest.outputs.json'
  text = json.dumps(manifest, sort_keys=True, indent=2)
  # whoever reads it meanwhile gets the previous manifest or this one, never half of it
  temporary = output_directory / f'{TEMPORARY_MANIFEST}{os.getpid()}-{threading.get_ident()}'
  try:
    temporary.write_text(text)
    if path.exists():
      shutil.copymode(path, temporary)
    os.replace(temporary, path)
  except PermissionError: # we can write the file, but not add others to its folder, or not replace someone else's
    path.write_text(text)
  finally:
    temporary.unlink(missing_ok=True)
  return manifest


def total_storage(manifest):
  return sum([f['st_size'] for f in manifest.values()])
