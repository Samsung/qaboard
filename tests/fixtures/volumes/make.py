"""
Writes the volumes in tests/fixtures/volumes/, as nibabel writes them, and expected.json: their voxels, which the web
app's volume viewer must read (webapp/src/viewers/volume/).
Run it again after changing it:
    uv run --no-project --python 3.12 --with nibabel==5.3.2 --with numpy==2.2.6 python tests/fixtures/volumes/make.py
"""
import json
from pathlib import Path

import nibabel as nib
import numpy as np

here = Path(__file__).resolve().parent
shape = (5, 4, 3)
zooms = (0.5, 0.75, 2.0)
affine = np.diag([*zooms, 1.0])
x, y, z = np.meshgrid(*[np.arange(n) for n in shape], indexing='ij')
ramp = x + 10 * y + 100 * z  # each voxel says where it is
expected = {}


def save(name, image, values, **more):
  nib.save(image, here / name)
  expected[name] = {
    'shape': list(values.shape[:3]),
    'zooms': [float(v) for v in image.header.get_zooms()[:3]],
    # x fastest, like the file; null for NaN
    'values': [None if np.isnan(v) else float(v) for v in np.asarray(values, dtype=np.float64).flatten(order='F')],
    **more,
  }


def nifti1(data, endianness='<', units='mm'):
  header = nib.Nifti1Header(endianness=endianness)
  header.set_data_dtype(data.dtype)
  if units:
    header.set_xyzt_units(units)
  return nib.Nifti1Image(data, affine, header)


# float32, gzipped: what most pipelines write
values = (ramp / 4).astype(np.float32)
values[1, 2, 0] = np.nan
save('nibabel.float32.nii.gz', nifti1(values), values, datatype='float32', unit='mm')

# floats saved as int16: nibabel picks a slope and an intercept, like CT scans in Hounsfield units
image = nifti1((ramp * 1000.5 - 20000).astype(np.float64))
image.header.set_data_dtype(np.int16)
nib.save(image, here / 'nibabel.int16.scaled.nii')
read_back = nib.load(here / 'nibabel.int16.scaled.nii')
slope, inter = read_back.dataobj.slope, read_back.dataobj.inter  # the header nibabel gives back forgets them
assert slope not in (None, 1.0), 'the file has a slope'
save('nibabel.int16.scaled.nii', read_back, read_back.get_fdata(), datatype='int16', unit='mm', slope=float(slope), inter=float(inter))

# big endian, uint16, no units in the header
values = (ramp * 100).astype(np.uint16)
save('nibabel.uint16.big_endian.nii', nifti1(values.astype('>u2'), endianness='>', units=None), values, datatype='uint16', unit='')

# labels: uint8 and int32
labels = ((x >= 2) * 1 + (y >= 2) * 2).astype(np.uint8)
save('nibabel.labels.uint8.nii.gz', nifti1(labels), labels, datatype='uint8', unit='mm')
values = (ramp * 1000 - 5000).astype(np.int32)
save('nibabel.int32.nii', nifti1(values), values, datatype='int32', unit='mm')

# float64, NIfTI-2, in micrometers
values = (ramp / 8).astype(np.float64)
header = nib.Nifti2Header()
header.set_data_dtype(np.float64)
header.set_xyzt_units('micron')
save('nibabel.float64.nifti2.nii.gz', nib.Nifti2Image(values, affine, header), values, datatype='float64', unit='µm', version=2)

# 4D: two volumes, the viewer shows the first
values = np.stack([ramp, ramp + 1000], axis=3).astype(np.int16)
save('nibabel.int16.4d.nii.gz', nifti1(values), values[..., 0], datatype='int16', unit='mm', volumes=2)

# RGB voxels: not read
rgb = np.zeros(shape, dtype=[('R', 'u1'), ('G', 'u1'), ('B', 'u1')])
nib.save(nib.Nifti1Image(rgb, affine), here / 'nibabel.rgb.nii')

# the two files of a NIfTI pair: not read either
pair = nib.Nifti1Pair((ramp).astype(np.int16), affine)
(here / 'nibabel.pair.hdr').write_bytes(pair.header.binaryblock)

(here / 'expected.json').write_text(json.dumps(expected, allow_nan=False) + '\n')
print(*sorted(p.name for p in here.iterdir()), sep='\n')
