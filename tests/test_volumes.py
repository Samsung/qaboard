"""qaboard/volumes.py and run.log_volume(): the NIfTI files that the volume viewer (webapp/src/viewers/volume/nifti.js) reads"""
import gzip
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy

from qaboard.media import MediaError
from qaboard.volumes import DATATYPES, nifti, volume_name, write_volume
from tests.test_active_run import ActiveRunTestCase
from tests.test_media import imported_modules, loaded_by_the_cli


def read(content: bytes):
  """(sizes along x, y and z, spacing, unit's code, voxels[z, y, x]), with the offsets of the NIfTI-1 standard"""
  data = gzip.decompress(content) if content[:2] == b'\x1f\x8b' else content
  assert struct.unpack_from('<i', data, 0) == (348,) and data[344:348] == b'n+1\0' and data[348:352] == bytes(4)
  rank, *sizes = struct.unpack_from('<4h', data, 40)
  code, bits = struct.unpack_from('<2h', data, 70)
  offset, slope, intercept = struct.unpack_from('<3f', data, 108)
  assert (rank, offset, slope, intercept) == (3, 352, 1, 0)
  dtype = numpy.dtype({v: k for k, v in DATATYPES.items()}[code])
  assert bits == 8 * dtype.itemsize
  voxels = numpy.frombuffer(data, dtype.newbyteorder('<'), offset=352).reshape(sizes[::-1])
  return tuple(sizes), tuple(round(s, 6) for s in struct.unpack_from('<3f', data, 80)), data[123], voxels


class TestNifti(unittest.TestCase):
  # 2 slices of 3 rows and 4 columns
  STACK = numpy.arange(24, dtype=numpy.int16).reshape(2, 3, 4)

  def test_a_stack_of_slices(self):
    sizes, spacing, unit, voxels = read(nifti(self.STACK, spacing=(0.9, 0.3, 0.2)))
    self.assertEqual((sizes, spacing, unit), ((4, 3, 2), (0.2, 0.3, 0.9), 2))
    numpy.testing.assert_array_equal(voxels, self.STACK)
    self.assertEqual(voxels.dtype, numpy.int16)

  def test_the_whole_file(self):
    content = nifti(numpy.array([[[1, 2]]], dtype=numpy.uint8), spacing=0.5, compress=False)
    expected = bytearray(352)
    expected[0:4] = b'\x5c\x01\x00\x00'                                               # 348
    expected[40:56] = b'\x03\x00\x02\x00\x01\x00\x01\x00\x01\x00\x01\x00\x01\x00\x01\x00'  # 3 axes: 2 x 1 x 1
    expected[70:74] = b'\x02\x00\x08\x00'                                              # uint8, 8 bits
    expected[76:92] = b'\x00\x00\x80\x3f' + 3 * b'\x00\x00\x00\x3f'                    # 1, then 0.5 mm three times
    expected[108:120] = b'\x00\x00\xb0\x43\x00\x00\x80\x3f\x00\x00\x00\x00'            # voxels at 352, times 1, plus 0
    expected[123] = 2                                                                  # mm
    expected[344:348] = b'n+1\0'
    self.assertEqual(content, bytes(expected) + b'\x01\x02')

  def test_arrays_of_x_y_z(self):
    xyz = self.STACK.transpose(2, 1, 0)
    self.assertEqual(nifti(xyz, spacing=(0.2, 0.3, 0.9), axes='xyz'), nifti(self.STACK, spacing=(0.9, 0.3, 0.2)))

  def test_units(self):
    self.assertEqual([read(nifti(self.STACK, spacing=2, unit=unit))[1:3] for unit in ('mm', 'um', 'm')], [((2, 2, 2), 2), ((2, 2, 2), 3), ((2, 2, 2), 1)])
    # nobody said the size of a voxel
    self.assertEqual(read(nifti(self.STACK))[1:3], ((1, 1, 1), 0))

  def test_types(self):
    for given, saved in [('bool', 'uint8'), ('uint8', 'uint8'), ('int8', 'int8'), ('uint16', 'uint16'), ('>i2', 'int16'), ('int32', 'int32'),
                         ('uint32', 'uint32'), ('int64', 'int16'), ('float16', 'float32'), ('float32', 'float32'), ('>f8', 'float32')]:
      with self.subTest(given):
        array = (self.STACK % 2).astype(given)
        voxels = read(nifti(array))[3]
        self.assertEqual(voxels.dtype.name, saved)
        numpy.testing.assert_array_equal(voxels, array)
    for value, saved in [(-1, 'int16'), (40_000, 'uint16'), (-40_000, 'int32'), (3_000_000_000, 'uint32')]:
      voxels = read(nifti(numpy.full((1, 1, 2), value, dtype=numpy.int64)))[3]
      self.assertEqual((voxels.dtype.name, voxels.tolist()), (saved, [[[value, value]]]))
    self.assertTrue(numpy.isnan(read(nifti(numpy.full((1, 1, 1), numpy.nan)))[3]).all())

  def test_identical_volumes_are_identical_files(self):
    self.assertEqual(nifti(self.STACK), nifti(self.STACK.copy(order='F')))

  def test_what_is_not_a_volume(self):
    for value, message in [
      (self.STACK[0], r'not one of shape \(3, 4\)$'),
      (self.STACK[None], r'take one channel, array\[0\]'),
      (self.STACK.astype(complex), 'voxels are numbers, not complex128'),
      (numpy.zeros((0, 2, 2)), 'voxels along each axis'),
      (numpy.zeros((1, 1, 40_000), dtype=bool), 'voxels along each axis'),
      (numpy.full((1, 1, 1), 2 ** 40), 'save them as floats'),
      ('scan.dcm', 'a volume is a 3D array, not str'),
    ]:
      with self.subTest(message), self.assertRaisesRegex(MediaError, message):
        nifti(value)

  def test_wrong_arguments(self):
    for spacing in (0, -1, (1, 2), (1, 2, float('nan')), 'mm', ('a', 'b', 'c')):
      with self.subTest(spacing), self.assertRaisesRegex(ValueError, 'expected the size of a voxel'):
        nifti(self.STACK, spacing=spacing)
    with self.assertRaisesRegex(ValueError, "expected 'mm', 'um' or 'm'"):
      nifti(self.STACK, unit='cm')
    with self.assertRaisesRegex(ValueError, "expected 'zyx'"):
      nifti(self.STACK, axes='yxz')


class TestWriteVolume(unittest.TestCase):
  def test_names(self):
    self.assertEqual([volume_name(name) for name in ('scan', 'scan.nii', 'scan.nii.gz', 'scan.v2')], ['scan.nii.gz', 'scan.nii', 'scan.nii.gz', 'scan.v2.nii.gz'])

  def test_files(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = write_volume(Path(tmp) / 'scan', TestNifti.STACK)
      self.assertEqual(path, Path(tmp) / 'scan.nii.gz')
      self.assertEqual(path.read_bytes()[:2], b'\x1f\x8b')
      raw = write_volume(f'{tmp}/scan.nii', TestNifti.STACK)
      self.assertEqual(raw.stat().st_size, 352 + 2 * 24)
      self.assertEqual(gzip.decompress(path.read_bytes()), raw.read_bytes())
      self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ['scan.nii', 'scan.nii.gz'])


class TestLogVolume(ActiveRunTestCase):
  def test_log_volume(self):
    result = self.python(code="""
import numpy as np
import qaboard as qb
with qb.start_run(input="patient-3", share=False) as run:
  stack = np.zeros((2, 3, 4), dtype=np.float64)
  print(run.log_volume("ct/volume", stack, spacing=(0.9, 0.3, 0.3)) == run.output_dir / "ct/volume.nii.gz")
  run.log_volume("ct/labels", stack > 0, spacing=(0.9, 0.3, 0.3))
  run.log_volume("ct/lists", [[[1, 2]]])
  print(run.log_volume("slice", stack[0]), run.log_volume("jagged", [[1], [2, 3]]))
  for call in (lambda: run.log_volume("../volume", stack), lambda: run.log_volume("volume", stack, spacing=0), lambda: run.log_volume(stack, "volume")):
    try:
      call()
    except (TypeError, ValueError) as e:
      print(e)
print(sorted(p.relative_to(run.output_dir).as_posix() for p in run.output_dir.rglob("*.nii*")))
print(run.log_volume("late", stack))
""")
    self.assertEqual(result.returncode, 0, result.stderr)
    lines = result.stdout.splitlines()
    self.assertEqual(lines[:2], ['True', 'None None'], result.stdout)
    self.assertIn("log_volume() takes a path inside the run's folder", lines[2])
    self.assertIn('spacing=0: expected the size of a voxel', lines[3])
    self.assertIn('run.log_volume() takes a name and an array', lines[4])
    self.assertEqual(lines[-2:], ["['ct/labels.nii.gz', 'ct/lists.nii.gz', 'ct/volume.nii.gz']", 'None'])
    self.assertIn('WARNING: not logging slice: a volume is a 3D array, not one of shape (3, 4)', result.stderr)
    self.assertIn('WARNING: not logging jagged', result.stderr)
    self.assertIn('the run is finished', result.stderr)


class TestIsolation(unittest.TestCase):
  """Projects import qaboard.volumes from their run(): numpy is only loaded with an array to write"""
  def test_imports(self):
    path = Path(__file__).resolve().parent.parent / 'qaboard' / 'volumes.py'
    allowed = set(sys.stdlib_module_names) | {'.media', 'numpy'}
    for name in imported_modules(path):
      self.assertTrue((name if name.startswith('.') else name.split('.')[0]) in allowed, f'volumes.py imports {name}')
    code = "import sys, qaboard.volumes; print('numpy' in sys.modules)"
    self.assertEqual(subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True).stdout.strip(), 'False')

  def test_not_loaded_by_import_qaboard_or_the_cli(self):
    self.assertNotIn('qaboard.volumes', loaded_by_the_cli())


if __name__ == '__main__':
  unittest.main()
