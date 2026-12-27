// Opens a file of numbers: says its variables, and reads a plane of one of them when it's shown. The format is the content's:
// the name doesn't matter.
//
// A reader gives { format, refused?, variables: [variable], close? }: refused says what can't be shown. A variable is
//   { name, label?, unit?, datatype, width, height, steps, read }
//   - steps: the dimensions people step along, [{ name, size, unit?, calendar?, values? }]
//   - read(at): the plane at these indices of the steps, { data, grid? } or a promise of it. data: width x height floats,
//     rows from the top of the screen, NaN where there's no value. grid: where its values are (grid.js)
// Libraries that read a format load with the first file of that format.
import { is_fits, open_fits } from './fits';
import { inflate } from './inflate';
import { is_classic, is_hdf5, open_netcdf } from './netcdf';
import { NOT_A_FIELD } from './not_a_field';
import { is_npy, is_zip, open_npy, open_npz } from './npy';
import { is_tiff, open_tiff } from './geotiff';

// More, and browsers run out of memory
const MAX_VALUES = 2 ** 28;

export const open_field = async buffer => {
  let bytes = new Uint8Array(buffer);
  if (bytes[0] === 0x1f && bytes[1] === 0x8b) bytes = await inflate(bytes, 'gzip');
  const file = await (async () => {
    if (is_npy(bytes)) return open_npy(bytes);
    if (is_zip(bytes)) return open_npz(bytes);
    if (is_fits(bytes)) return open_fits(bytes);
    if (is_tiff(bytes)) return open_tiff(bytes);
    if (is_classic(bytes) || is_hdf5(bytes)) return open_netcdf(bytes);
    throw new Error(NOT_A_FIELD);
  })();
  for (const { width, height, name } of file.variables)
    if (width * height > MAX_VALUES) throw new Error(`${name || 'This field'} has ${width.toLocaleString('en')} × ${height.toLocaleString('en')} values, more than browsers can show: save a part of it, or one value in two (array[::2, ::2])`);
  return file;
};
