"""
3D arrays as files the web app's volume viewer reads: CT, MRI and ultrasound scans, microscopy stacks, simulation
fields, and their label maps.

    run.log_volume("volume", stack, spacing=(0.9, 0.3, 0.3))                            # code that calls start_run()
    write_volume(context.output_dir / "volume.nii.gz", stack, spacing=(0.9, 0.3, 0.3))  # in a run() function

They are NIfTI-1 files, compressed when their name ends with .gz. The viewer that reads them is
webapp/src/viewers/volume/nifti.js: what we write must be in its DATATYPES, UNITS and MAX_VOXELS.
We don't write the orientation of the patient (qform, sform): the viewer draws the voxels along the file's axes, and an
array doesn't say. Files for other software, with their orientation, are nibabel's or SimpleITK's job.

This module needs only the standard library and qaboard.media; numpy is imported when there is an array to write.
Docs: /docs/viewers#volumes
"""
import gzip
import io
import math
import struct
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from .media import MediaError, _array

Axes = Literal['zyx', 'xyz']
Unit = Literal['mm', 'um', 'm']
SUFFIXES = ('.nii.gz', '.nii')
# what the viewer reads: beyond, it asks for a smaller copy
MAX_VOXELS = 512 ** 3
# NIfTI-1's codes
DATATYPES = {'uint8': 2, 'int16': 4, 'int32': 8, 'float32': 16, 'float64': 64, 'int8': 256, 'uint16': 512, 'uint32': 768}
UNITS = {'m': 1, 'mm': 2, 'um': 3}
MAX_SIDE = 32767  # the header has 16-bit sizes


def volume_name(name: str | Path) -> str:
  """The file's name: "volume" is volume.nii.gz, "volume.nii" stays"""
  return str(name) if str(name).endswith(SUFFIXES) else f'{name}.nii.gz'


def grid(spacing: float | Sequence[float] | None, unit: str, axes: str) -> tuple[tuple[float, float, float], int]:
  """The size of a voxel along x, y and z, and the code of its unit, 0 when nobody said the size. Raises ValueError"""
  if axes not in ('zyx', 'xyz'):
    raise ValueError(f"axes={axes!r}: expected 'zyx' (slices, rows, columns) or 'xyz'")
  if unit not in UNITS:
    raise ValueError(f"unit={unit!r}: expected 'mm', 'um' or 'm'")
  if spacing is None:
    return (1.0, 1.0, 1.0), 0
  sizes = [spacing] * 3 if isinstance(spacing, (int, float)) else list(spacing)
  try:
    sizes = [float(size) for size in sizes]
  except (TypeError, ValueError):
    sizes = []
  if len(sizes) != 3 or not all(math.isfinite(size) and size > 0 for size in sizes):
    raise ValueError(f"spacing={spacing!r}: expected the size of a voxel, a positive number, or one for each axis of the array, in its order")
  x, y, z = sizes if axes == 'xyz' else reversed(sizes)
  return (x, y, z), UNITS[unit]


def _voxels(array: Any) -> Any:
  """The array with a type the viewer reads. Labels stay integers"""
  import numpy
  kind, size = array.dtype.kind, array.dtype.itemsize
  if kind == 'b':
    return array.astype(numpy.uint8)
  if kind == 'f':
    # float64 is what numpy computes with, rarely what was measured: half the size
    return array.astype('<f4')
  if kind in 'iu' and size == 8:
    low, high = (int(array.min()), int(array.max()))
    for name in ('int16', 'uint16', 'int32', 'uint32'):
      if numpy.iinfo(name).min <= low and high <= numpy.iinfo(name).max:
        return array.astype(numpy.dtype(name).newbyteorder('<'))
    raise MediaError(f"the integers go from {low} to {high}, NIfTI viewers read 32 bits: save them as floats")
  if kind in 'iu':
    return array.astype(array.dtype.newbyteorder('<'))
  raise MediaError(f"voxels are numbers, not {array.dtype}")


def nifti(volume: Any, *, spacing: float | Sequence[float] | None = None, unit: Unit = 'mm', axes: Axes = 'zyx', compress: bool = True) -> bytes:
  """A 3D array as the bytes of a NIfTI-1 file: see write_volume(). The same array gives the same bytes"""
  (dx, dy, dz), unit_code = grid(spacing, unit, axes)
  array = _array(volume)
  if array is None:
    raise MediaError(f"a volume is a 3D array, not {type(volume).__name__}")
  if array.ndim != 3:
    raise MediaError(f"a volume is a 3D array, not one of shape {tuple(array.shape)}{': take one channel, array[0]' if array.ndim == 4 else ''}")
  if array.size == 0 or max(array.shape) > MAX_SIDE:
    raise MediaError(f"a volume has 1 to {MAX_SIDE} voxels along each axis, not {tuple(array.shape)}")
  if axes == 'xyz':
    array = array.transpose(2, 1, 0)
  array = _voxels(array)
  nz, ny, nx = array.shape

  header = bytearray(352)  # 348 bytes, and 4 that say there are no extensions
  struct.pack_into('<i', header, 0, 348)
  struct.pack_into('<8h', header, 40, 3, nx, ny, nz, 1, 1, 1, 1)
  struct.pack_into('<2h', header, 70, DATATYPES[array.dtype.name], 8 * array.dtype.itemsize)
  struct.pack_into('<8f', header, 76, 1, dx, dy, dz, 0, 0, 0, 0)
  struct.pack_into('<3f', header, 108, 352, 1, 0)  # where the voxels start, and value = 1 * voxel + 0
  header[123] = unit_code
  header[344:348] = b'n+1\0'

  # x changes the fastest in the file, as in numpy's zyx arrays
  if not compress:
    return bytes(header) + array.tobytes()
  file = io.BytesIO()
  # no time nor name in the file: identical volumes have the same hash. Level 1: scans are noise, more takes longer for
  # files 1 or 2% smaller
  with gzip.GzipFile(filename='', mode='wb', fileobj=file, compresslevel=1, mtime=0) as f:
    f.write(bytes(header))
    for plane in array:
      f.write(plane.tobytes())
  return file.getvalue()


def write_volume(path: str | Path, volume: Any, *, spacing: float | Sequence[float] | None = None, unit: Unit = 'mm', axes: Axes = 'zyx') -> Path:
  """
  Saves a 3D array as a NIfTI file, for the web app's volume viewer. Returns its path.
  - path: its name ends with .nii.gz, or .nii to not compress it. Without either, .nii.gz is added.
  - volume: an array, or a PyTorch, TensorFlow or JAX tensor. By default its axes are slices, rows and columns ("zyx"), as in
    stacks of images read with pydicom, tifffile or SimpleITK. For nibabel's arrays, say axes="xyz".
  - spacing: the size of a voxel, a number or one for each axis of the array, in the same order: (0.9, 0.3, 0.3) for slices
    every 0.9 mm and pixels of 0.3 mm. Without it, voxels are drawn as cubes, and the viewer gives sizes in voxels.
  - unit: of the spacing, "mm", "um" for micrometers, or "m".
  Floats are saved with 32 bits. Integers stay integers, booleans become 0 and 1: label maps need nothing else.
  """
  path = Path(path)
  path = path.with_name(volume_name(path.name))
  content = nifti(volume, spacing=spacing, unit=unit, axes=axes, compress=path.name.endswith('.gz'))
  # atomic: the web app may read the previous file
  temporary = path.with_name(f'.{uuid.uuid4().hex[:16]}.tmp')
  try:
    temporary.write_bytes(content)
    temporary.replace(path)
  finally:
    temporary.unlink(missing_ok=True)
  return path
