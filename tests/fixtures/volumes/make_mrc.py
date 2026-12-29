"""
Writes the MRC maps in tests/fixtures/volumes/, as mrcfile (CCP-EM's library) writes them, and expected_mrc.json: their
voxels, which the web app's volume viewer must read (webapp/src/viewers/volume/mrc.js).
Run it again after changing it:
    uv run --no-project --python 3.12 --with mrcfile==1.5.4 --with numpy==2.2.6 python tests/fixtures/volumes/make_mrc.py
"""
import gzip
import json
from pathlib import Path

import mrcfile
import numpy as np

here = Path(__file__).resolve().parent
nx, ny, nz = 5, 4, 3
z, y, x = np.meshgrid(np.arange(nz), np.arange(ny), np.arange(nx), indexing='ij')
ramp = x + 10 * y + 100 * z  # each voxel says where it is
voxel = (1.06, 1.25, 2.0)    # along x, y and z, in ångströms
expected = {}


def save(name, stored, values, datatype, *, axes=(1, 2, 3), change=None, extended=b'', **more):
  """stored: the array in the file, sections, rows and columns. values: what it is, z, y and x"""
  path = here / name
  with mrcfile.new(path, overwrite=True) as mrc:
    mrc.set_data(stored)
    mrc.header.mapc, mrc.header.mapr, mrc.header.maps = axes
    mrc.header.mx, mrc.header.my, mrc.header.mz = nx, ny, nz
    mrc.header.cella = tuple(np.float32(n * size) for n, size in zip((nx, ny, nz), voxel))
    if extended:
      mrc.set_extended_header(np.frombuffer(extended, dtype='V1'))
    mrc.header.label[0] = b'made by make_mrc.py'  # mrcfile writes the date
    if change:
      change(mrc.header)
  content = path.read_bytes()
  if name.endswith('.gz'):
    path.write_bytes(gzip.compress(content, mtime=0))
  expected[name] = {'shape': [nx, ny, nz], 'spacing': voxel, 'unit': 'Å', 'datatype': datatype,
                    'values': [float(v) for v in values.astype('float64').flatten()], **more}


# what most programs write, gzipped like EMDB's maps
density = (ramp / 4).astype('<f4')
save('mrcfile.float32.map.gz', density, density, 'float32')
# with an extended header, like micrographs' stacks: the voxels come after it
save('mrcfile.int16.extended.mrc', (ramp - 100).astype('<i2'), ramp - 100, 'int16', extended=b'FEI1' * 40)
# the other byte order
save('mrcfile.float32.big_endian.mrc', density.astype('>f4'), density, 'float32')
# masks and labels
save('mrcfile.int8.mrc', (ramp % 7 - 3).astype('i1'), ramp % 7 - 3, 'int8')
save('mrcfile.uint16.mrc', (ramp * 200).astype('<u2'), ramp * 200, 'uint16')
save('mrcfile.float16.mrc', density.astype('<f2'), density, 'float16')
# CCP4's maps are often stored with z the fastest: columns along z, rows along x, sections along y
save('mrcfile.float32.zxy.map', density.transpose(1, 2, 0).copy(), density, 'float32', axes=(3, 1, 2))
# without the size of the cell


def no_cell(header):
  header.cella = (0, 0, 0)


save('mrcfile.no_cell.mrc', density, density, 'float32', change=no_cell, spacing=[1, 1, 1], unit='voxel')
# complex numbers: not read
with mrcfile.new(here / 'mrcfile.complex64.mrc', overwrite=True) as mrc:
  mrc.set_data((density + 1j).astype('<c8'))
  mrc.header.label[0] = b'made by make_mrc.py'

(here / 'expected_mrc.json').write_text(json.dumps(expected, ensure_ascii=False) + '\n')
