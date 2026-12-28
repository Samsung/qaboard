# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy==2.2.6", "xarray==2025.6.1", "netCDF4==1.7.2", "h5netcdf==1.6.4", "scipy==1.15.3", "rasterio==1.4.3", "astropy==7.1.0", "h5py==3.14.0"]
# ///
"""
Writes the files of numbers in tests/fixtures/fields/, as the usual libraries write them, and expected.json: what these
libraries read in them, which the web app's viewer of fields must read too (webapp/src/viewers/fields/).
Run it again after changing it: uv run tests/fixtures/fields/make.py
"""
import json
from pathlib import Path

import astropy.io.fits
import astropy.wcs
import netCDF4
import numpy as np
import rasterio
import rasterio.transform
import xarray as xr

here = Path(__file__).resolve().parent
expected = {}

# each value says where it is: row 2, column 3 is 23
rows, columns = 4, 5
ramp = np.arange(rows)[:, None] * 10 + np.arange(columns)[None, :]


def numbers(values):
  return [None if np.isnan(v) else float(v) if np.isfinite(v) else str(v) for v in np.asarray(values, dtype=np.float64).ravel()]


def expect(name, planes, **more):
  """planes: [{variable, at, values}], rows from the top of the screen"""
  expected[name] = {
    'planes': [{'variable': variable, 'at': at, 'shape': list(values.shape), 'values': numbers(values)} for variable, at, values in planes],
    **more,
  }


def save_npy(name, array, planes=None, **more):
  np.save(here / name, array)
  expect(name, planes or [('', [], array)], datatype=array.dtype.name, **more)


for dtype in ['<f4', '>f4', '<f8', '>f8', '<f2', '>f2', '|i1', '|u1', '<i2', '>i2', '<u2', '>i4', '<u4', '<i8', '>u8']:
  values = ramp.astype(dtype)
  if values.dtype.kind == 'f':
    values = values / values.dtype.type(4)
    values[1, 2], values[0, 0], values[3, 4] = np.nan, np.inf, -np.inf
    values = values.astype(dtype)
  save_npy(f'numpy.{values.dtype.name}.{"big" if dtype[0] == ">" else "little"}.npy', values)
save_npy('numpy.bool.npy', ramp % 2 == 0)
save_npy('numpy.fortran.npy', np.asfortranarray(ramp.astype('<f4')))
stack = (np.arange(3)[:, None, None] * 100 + ramp).astype('<f4')
save_npy('numpy.stack.npy', stack, [('', [i], stack[i]) for i in range(3)])
save_npy('numpy.stack.fortran.npy', np.asfortranarray(stack), [('', [i], stack[i]) for i in range(3)])
deep = (np.arange(2)[:, None, None, None] * 1000 + stack).astype('>i2')
save_npy('numpy.deep.npy', deep, [('', [1, 2], deep[1, 2]), ('', [0, 1], deep[0, 1])])
channels = np.arange(6 * 7 * 3).reshape(6, 7, 3).astype('u1')
save_npy('numpy.channels.npy', channels, [('', [c], channels[..., c]) for c in range(3)])
waves = (ramp + 1j * ramp[::-1]).astype('<c8')
save_npy('numpy.complex.npy', waves, [('magnitude', [], np.abs(waves)), ('real part', [], waves.real), ('imaginary part', [], waves.imag)])

with np.errstate(all='ignore'):
  np.savez(here / 'numpy.npz', pressure=ramp.astype('<f4'), speed=stack)
  np.savez_compressed(here / 'numpy.compressed.npz', pressure=ramp.astype('<f4'), speed=stack, name=np.array('run 3'))
for name in ['numpy.npz', 'numpy.compressed.npz']:
  expect(name, [('pressure', [], ramp), ('speed', [2], stack[2])], datatype='float32')

# what the viewer refuses
np.save(here / 'refused.objects.npy', np.array([[{}, 1]], dtype=object))
np.save(here / 'refused.records.npy', np.zeros((2, 2), dtype=[('u', '<f4'), ('v', '<f4')]))
np.save(here / 'refused.one_dimension.npy', np.arange(4.0))
np.save(here / 'refused.text.npy', np.array([['a', 'b']]))


# --- FITS: astropy. The first row of the file is at the bottom of the screen ---
fits = astropy.io.fits


def positions(names, xs, ys):
  """coordinates of some values, where people read them: [column and row from the top left of the screen, {name: value}]"""
  return [[int(c), int(r), {name: float(v) for name, v in zip(names, values)}] for (c, r), *values in zip([(0, 0), (4, 1), (2, 3)], xs, ys)]


header = fits.Header()
header['BUNIT'] = 'Jy/beam'
for key, value in {'CTYPE1': 'RA---TAN', 'CTYPE2': 'DEC--TAN', 'CRVAL1': 83.6, 'CRVAL2': 22.01, 'CRPIX1': 2.5, 'CRPIX2': 1.5, 'CDELT1': -0.05, 'CDELT2': 0.05, 'CROTA2': 20.0, 'CUNIT1': 'deg', 'CUNIT2': 'deg'}.items():
  header[key] = value
image = (ramp / 4).astype('>f4')
image[1, 2] = np.nan
sky = astropy.wcs.WCS(header)
columns_, rows_ = np.array([0, 4, 2]), rows - 1 - np.array([0, 1, 3])
ra, dec = sky.all_pix2world(columns_, rows_, 0)
fits.HDUList([
  fits.PrimaryHDU(),
  fits.ImageHDU(image, header, name='SCI'),
  fits.ImageHDU((np.arange(2)[:, None, None] * 100 + ramp).astype('>i4'), name='CUBE'),
  fits.BinTableHDU.from_columns([fits.Column(name='flux', format='E', array=np.arange(3.0))], name='SOURCES'),
]).writeto(here / 'astropy.fits', overwrite=True)
expect('astropy.fits', [('SCI', [], image[::-1]), ('CUBE', [1], (100 + ramp)[::-1])], datatype='float32', unit='Jy/beam', positions=positions(['RA', 'Dec'], ra, dec))
# integers with a scale and BLANK, gzipped
raw = (ramp + 100).astype('>i2')
raw[0, 1] = -999
hdu = fits.PrimaryHDU(raw)
hdu.header['BSCALE'], hdu.header['BZERO'], hdu.header['BLANK'] = 0.5, 10.0, -999
hdu.writeto(here / 'astropy.scaled.fits.gz', overwrite=True)
with fits.open(here / 'astropy.scaled.fits.gz') as file:
  read = file[0].data.astype('f8')
assert np.isnan(read[0, 1]) and read[0, 0] == 60
expect('astropy.scaled.fits.gz', [('Primary', [], read[::-1])], datatype='int16')
fits.PrimaryHDU((ramp + 40000).astype('u2')).writeto(here / 'astropy.uint16.fits', overwrite=True)
expect('astropy.uint16.fits', [('Primary', [], (ramp + 40000)[::-1])], datatype='uint16')
fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(np.zeros((64, 64), 'i2'), name='SCI')]).writeto(here / 'refused.compressed.fits', overwrite=True)

# --- NetCDF: xarray, which draws x to the right and y up (it has the expected values and coordinates) ---
time = np.array([0, 6, 12])
data = (np.arange(3)[:, None, None] * 100 + ramp + 0.25).astype('f4')
data[1, 2, 3] = np.nan


def dataset(lat, lon, **encoding):
  weather = xr.Dataset(
    {'t2m': (('time', 'lat', 'lon'), data, {'units': 'K', 'long_name': '2 metre temperature'}), 'orography': (('lat', 'lon'), ramp.astype('f8'), {'units': 'm'})},
    coords={
      'time': ('time', time, {'units': 'hours since 2024-01-01', 'standard_name': 'time'}),
      'lat': ('lat', np.asarray(lat, 'f4'), {'units': 'degrees_north'}),
      'lon': ('lon', np.asarray(lon, 'f4'), {'units': 'degrees_east'}),
    },
  )
  weather['t2m'].encoding = encoding
  return weather


def save_netcdf(name, weather, index=1, **options):
  weather.to_netcdf(here / name, **options)
  with xr.open_dataset(here / name, decode_times=False) as read:
    shown = {key: read[key].transpose(..., 'lat', 'lon').sortby('lat', ascending=False).sortby('lon') for key in ['t2m', 'orography']}
    one = shown['t2m'].isel(time=index)
    expect(name, [('t2m', [index], one.values.astype('f8')), ('orography', [], shown['orography'].values)], unit='K',
           positions=positions(['lon', 'lat'], one.lon.values[[0, 4, 2]].tolist(), one.lat.values[[0, 1, 3]].tolist()))


packed = {'dtype': 'i2', 'scale_factor': 0.01, 'add_offset': 200.0, '_FillValue': -32768}
save_netcdf('xarray.nc', dataset([40, 41, 42, 43], [5, 6, 7, 8, 9], zlib=True, shuffle=True, chunksizes=(1, 2, 3)), engine='netcdf4')
save_netcdf('xarray.packed.nc', dataset([43, 42, 41, 40], [5, 6, 7, 8, 9], **packed), engine='netcdf4')
# the same weather as xarray.nc, written from the north and the east
save_netcdf('xarray.classic.nc', dataset([40, 41, 42, 43], [5, 6, 7, 8, 9], _FillValue=1e20).sortby(['lat', 'lon'], ascending=False), engine='scipy', format='NETCDF3_CLASSIC')
save_netcdf('xarray.records.nc', dataset([40, 41, 42, 43], [5, 6, 7, 8, 9], **packed), engine='scipy', format='NETCDF3_64BIT', unlimited_dims=['time'])
save_netcdf('xarray.transposed.nc', dataset([40, 41, 42, 43], [5, 6, 7, 8, 9]).transpose('lon', 'time', 'lat'), engine='netcdf4')

# groups, depths, a curvilinear grid, valid_range, and values never written
with netCDF4.Dataset(here / 'netcdf4.ocean.nc', 'w') as file:
  group = file.createGroup('ocean')
  for name, size in {'depth': rows, 'x': columns, 'y': rows}.items():
    group.createDimension(name, size)
  depth = group.createVariable('depth', 'f4', ('depth',))
  depth.positive, depth.units = 'down', 'm'
  depth[:] = [0, 10, 20, 50]
  salinity = group.createVariable('salinity', 'f4', ('depth', 'x'))
  salinity.valid_range = np.array([0, 31], 'f4')
  salinity[:3] = ramp[:3]
  ice = group.createVariable('ice', 'f4', ('y', 'x'))
  ice.coordinates = 'nav_lat nav_lon'
  ice[:] = ramp
  for name in ['nav_lat', 'nav_lon']:
    group.createVariable(name, 'f4', ('y', 'x'))[:] = ramp + len(name)
with netCDF4.Dataset(here / 'netcdf4.ocean.nc') as file:
  salinity = np.ma.filled(file['ocean/salinity'][:].astype('f8'), np.nan)
assert np.isnan(salinity[3]).all()
salinity_shown = np.where(ramp <= 31, salinity, np.nan)
expect('netcdf4.ocean.nc', [('ocean/salinity', [], salinity_shown), ('ocean/ice', [], ramp[::-1].astype('f8'))], datatype='float32')

# unsigned integers in a signed type, like satellites' products: the fill value and the valid range are signed too. What netCDF4 reads
with netCDF4.Dataset(here / 'netcdf4.unsigned.nc', 'w') as file:
  file.createDimension('y', 2)
  file.createDimension('x', 3)
  raw = [100, 20000, -20000, -1, -3, -32767]
  range_, fill = np.array([0, -6], 'i2'), np.int16(-1)
  for name, dtype, values, attributes in [
    ('temperature', 'i2', raw, {'_FillValue': fill, 'valid_range': range_, 'scale_factor': 0.0025, 'add_offset': 190.0}),
    ('byte', 'i1', [1, 100, -100, -1, -2, -127], {'_FillValue': np.int8(-1)}),
    ('limits', 'i2', raw, {'valid_min': np.int16(200), 'valid_max': np.int16(-6)}),
    ('missing', 'i2', raw, {'missing_value': np.int16(-3)}),
    ('default_fill', 'i2', raw, {}),
  ]:
    variable = file.createVariable(name, dtype, ('y', 'x'), fill_value=attributes.pop('_FillValue', None))
    variable.set_auto_maskandscale(False)
    variable.setncatts({'_Unsigned': 'true', **attributes})
    variable[:] = np.array(values, dtype).reshape(2, 3)
with netCDF4.Dataset(here / 'netcdf4.unsigned.nc') as file:
  expect('netcdf4.unsigned.nc', [(name, [], np.ma.filled(variable[:].astype('f8'), np.nan)[::-1]) for name, variable in file.variables.items()], datatype='int16')

# --- GeoTIFF: rasterio, whose arrays have the rows of the file, north up or not ---
north_up = rasterio.transform.from_origin(500000, 4600000, 30, 30)


def save_tiff(name, array, transform=north_up, crs='EPSG:32633', scales=None, offsets=None, unit=None, **options):
  bands = array if array.ndim == 3 else array[None]
  with rasterio.open(here / name, 'w', driver='GTiff', count=len(bands), height=bands.shape[1], width=bands.shape[2], dtype=bands.dtype, transform=transform, crs=crs, **options) as file:
    file.write(bands)
    if scales:
      file.scales, file.offsets = scales, offsets
    if unit:
      file.units = [unit] * len(bands)
  with rasterio.open(here / name) as file:
    read = file.read(masked=True).astype('f8')
    read = np.ma.filled(read, np.nan) * np.array(file.scales)[:, None, None] + np.array(file.offsets)[:, None, None]
    south_up = file.transform.e > 0
    shown = [(0, 0), (4, 1), (2, 3)]
    xs, ys = zip(*[file.xy(file.height - 1 - row if south_up else row, column) for column, row in shown])
    expect(name, [('', [band] if len(read) > 1 else [], values[::-1] if south_up else values) for band, values in enumerate(read)], datatype=str(bands.dtype), unit=unit,
           positions=positions(['lon', 'lat'] if file.crs and file.crs.is_geographic else ['x', 'y'], xs, ys))


# enough rows and columns for several tiles
big = (np.arange(40)[:, None] * 100 + np.arange(35)[None, :]).astype('f4')
big[20, 30] = -9999
save_tiff('rasterio.tiled.tif', big, tiled=True, blockxsize=16, blockysize=16, compress='deflate', predictor=3, nodata=-9999, unit='m')
save_tiff('rasterio.lzw.tif', (np.arange(2)[:, None, None] * 1000 + ramp).astype('i2'), compress='lzw', predictor=2, scales=[0.1, 0.1], offsets=[5, 0], nodata=1012)
save_tiff('rasterio.zstd.tif', ramp.astype('f8'), compress='zstd')
save_tiff('rasterio.south_up.tif', ramp.astype('f4'), transform=rasterio.Affine(0.25, 0, 5, 0, 0.25, 40), crs='EPSG:4326')
save_tiff('rasterio.rotated.tif', ramp.astype('f4'), transform=rasterio.Affine(20, 10, 500000, 10, -20, 4600000))
with rasterio.open(here / 'rasterio.point.tif', 'w', driver='GTiff', count=1, height=rows, width=columns, dtype='float32', transform=north_up, crs='EPSG:32633') as file:
  file.update_tags(AREA_OR_POINT='Point')
  file.write(ramp.astype('f4'), 1)
with rasterio.open(here / 'rasterio.point.tif') as file:
  xs, ys = zip(*[file.xy(row, column) for column, row in [(0, 0), (4, 1), (2, 3)]])
  expect('rasterio.point.tif', [('', [], ramp)], datatype='float32', positions=positions(['x', 'y'], xs, ys))
# ordinary images, which the image viewer keeps
with rasterio.open(here / 'image.rgb.tif', 'w', driver='GTiff', count=3, height=8, width=8, dtype='uint8', photometric='rgb', transform=north_up, crs='EPSG:32633') as file:
  file.write(np.zeros((3, 8, 8), 'u1'))
with rasterio.open(here / 'image.gray16.tif', 'w', driver='GTiff', count=1, height=8, width=8, dtype='uint16') as file:
  file.write(np.zeros((1, 8, 8), 'u2'))

lines = ',\n'.join(f'{json.dumps(name)}:{json.dumps(value, separators=(",", ":"))}' for name, value in expected.items())
(here / 'expected.json').write_text(f'{{\n{lines}\n}}\n')
