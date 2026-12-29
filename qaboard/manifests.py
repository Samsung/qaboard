"""The files of a run, with their sizes and hashes: manifest.outputs.json. How two are compared: same_content.py"""
import os
import json
import shutil
import hashlib
import threading
from pathlib import Path
from fnmatch import fnmatch


default_plaintext = set(['.txt', '.cde', '.hex', '.iir', '.dvs'])


def is_plaintext(path, config=None):
  if not config:
    config = {}
  binary_patterns = config.get('bit_accuracy', {}).get('binary')
  if binary_patterns: # remove when everybody updates HW_ALG...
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

  # plaintext EOLs are normalized before hashing on every platform; HW_ALG records raw until it opts in with QA_RECORD_EOL_NORMALIZED=1 (RDI-2127)
  is_hw_alg = (config or {}).get('project', {}).get('name', '').startswith('CDE-Users/HW_ALG')
  normalize_eol = os.environ.get('QA_RECORD_EOL_NORMALIZED') == '1' if is_hw_alg else True
  # without hashes there is nothing to compare: skip the copy (the server refreshes running outputs' manifests this way)
  if compute_hashes and normalize_eol and normalize_eof and is_plaintext(path, config=config) and not looks_binary(path):
    normalized_file = eol_normalized_copy(path)
    try:
      return file_info(normalized_file, normalize_eof=False, has_footer=has_footer)
    finally:
      normalized_file.unlink()

  return _file_info(path, compute_hashes=compute_hashes)


def md5_hex(path, length=None):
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


# we want to allow new hex attributes, but some are critical 
checked_cde_attrs = ("width", "height", "format", "md5_data")


def _file_info(path : Path, compute_hashes=True):
    info: dict[str, int | str] = {
      "st_size": os.stat(path).st_size
    }
    if compute_hashes:
        info['md5'] = md5_hex(path)
        image_meta = None

        # At SIRC we compute hash that only depend
        # on pixel values, not metadata. It needs internal packages (cde, idb_client),
        # without them we only have the md5 of the whole file.
        if path.suffix == '.hex':
          try:
            from cde.image.read import hex_attributes
          except ImportError:
            pass
          else:
            try:
              hex_attr = hex_attributes(path)
            except Exception as e:
              _warn_image_metadata(path, e)
            else:
              hash_length = hex_attr.get('footer_start_pos')
              info['md5_data'] = md5_hex(path, hash_length)
              image_meta = hex_attr
        if path.suffix.lower() in [".png", ".bmp", ".jpg", ".jpeg"]:
          try: # can fail for corrupted/empty images
            from idb_client.v2.utils import Md5HashCalculator
            info['md5_data'] = Md5HashCalculator.from_image(str(path))
          except Exception:
            pass

        if path.suffix == '.raw':
          try:
            from cde.image.read import read_imgprops
          except ImportError:
            pass
          else:
            # the .imgprops next to a RAW is written by capture tools, some write invalid JSON,
            # e.g. Windows paths with unescaped backslashes: the file still gets its md5
            try:
              image_meta = read_imgprops(path)
            except Exception as e:
              _warn_image_metadata(path, e)

        if image_meta:
          for attr in checked_cde_attrs:
            if attr in image_meta:
              info[attr] = image_meta[attr]
          # patch to create consistency in the manifests
          if image_meta.get('imageType') and not info.get('format'):
            info['format'] = image_meta['imageType']
    return info


# The manifest while it's written, before it replaces the previous one: never listed
TEMPORARY_MANIFEST = '.manifest.outputs.json.'


def outputs_manifest(output_directory: Path, config=None, compute_hashes=True) -> dict:
  from . import left_out
  # the server won't have them
  not_sent = left_out.paths(output_directory)
  def should_be_in_manifest(path):
    # backward-compat with manifests created by run_tv.py,
    # which doesn't copy the TV folder in the output directory
    if config is not None and config.get("project", {}).get("name", "").startswith("CDE-Users/HW_ALG"):
      if path.name in ("run.json", "metrics.json", "manifest.outputs.json", "runme_csg.bat") or "Config" in path.parts:
        return False
    # avoid logs with timestamps and temporary NFS files
    # nor which attempt of the run is the latest (qaboard/attempts.py): it's not an output
    illegal_file = path.name in ('log.txt', 'latest_attempt.txt') or path.name.startswith(('.nfs00000', TEMPORARY_MANIFEST))
    # what qa saves about the run, e.g. its local changes (qaboard/local_changes.py): not outputs, not compared
    illegal_file = illegal_file or path.relative_to(output_directory).parts[0] == '.qaboard'
    illegal_file = illegal_file or path.relative_to(output_directory).as_posix() in not_sent
    # avoid source-controled files and logs in HW_ALG
    if config is not None and config.get("project", {}).get("name", "").startswith("CDE-Users/HW_ALG"):
      illegal_file = illegal_file or \
                      path.name in ("run.json", "metrics.json", "manifest.outputs.json", "manifest.inputs.json",  "runme_csg.bat", "cde.log") \
                      or "Config" in path.parts \
                      or path.parent.name == "outputs"
    return path.is_file() and not illegal_file

  return {
    path.relative_to(output_directory).as_posix(): file_info(path, config=config, compute_hashes=compute_hashes)
    for path in output_directory.rglob('*')
    if should_be_in_manifest(path)
  }


def _hashes_still_valid(output_directory: Path, manifest: dict, config=None) -> dict:
  """
  What the manifest saved earlier says about the files that have a hash there and didn't change since. Hashing them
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

  def is_unchanged(name: str, info: dict) -> bool:
    before = saved.get(name)
    if not isinstance(before, dict) or not (before.get('md5') or before.get('md5_data')):
      return False
    path = output_directory / name
    size, size_before = info['st_size'], before.get('st_size')
    # the size saved for plain text is with normalized line endings: see file_info()
    if size != size_before and not (isinstance(size_before, int) and size_before < size and is_plaintext(path, config=config)):
      return False
    try:
      return path.stat().st_mtime_ns <= saved_at
    except OSError:
      return False
  return {name: saved[name] for name, info in manifest.items() if is_unchanged(name, info)}


def save_outputs_manifest(output_directory: Path, config=None, compute_hashes=True) -> dict:
  """
  Save a manifest of all the files from the directory. It helps QA-Board list them quickly.
  Without `compute_hashes`, files keep the hash of the manifest saved earlier if they didn't change since.
  """
  manifest = outputs_manifest(output_directory, config, compute_hashes)
  if not compute_hashes:
    manifest.update(_hashes_still_valid(output_directory, manifest, config))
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
