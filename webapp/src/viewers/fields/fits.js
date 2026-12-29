// FITS images, astronomy's format: each HDU with an image of 2 dimensions or more is a variable.
// https://fits.gsfc.nasa.gov/fits_standard.html
//
// Read here: it's a text header and an array, and the packages on npm are either abandoned or made for tiled sky surveys.
// The first pixel of the file is at the bottom left of the screen, like in DS9 and astropy's examples.
import { typed_values } from './values';
import { wcs_of } from './wcs';

const BLOCK = 2880;
const CARD = 80;
export const is_fits = bytes => String.fromCharCode(...bytes.subarray(0, 10)) === 'SIMPLE  = ';

// The value of a card, after its "= ": 'text', T or F, a number
const parse_value = text => {
  const quoted = /^\s*'((?:[^']|'')*)'/.exec(text);
  if (quoted) return quoted[1].replaceAll("''", "'").trimEnd();
  const value = text.split('/')[0].trim();
  if (value === 'T' || value === 'F') return value === 'T';
  // 1.5D3 is a double
  const number = Number(value.replace(/[Dd]/, 'E'));
  return value === '' || Number.isNaN(number) ? value : number;
};
const parse_header = (bytes, start) => {
  const header = {};
  for (let at = start; ; at += CARD) {
    if (at + CARD > bytes.length) throw new Error('The file is cut: it ends in a header');
    const card = new TextDecoder('latin1').decode(bytes.subarray(at, at + CARD));
    const key = card.slice(0, 8).trimEnd();
    if (key === 'END') return { header, end: start + Math.ceil((at + CARD - start) / BLOCK) * BLOCK };
    if (card.slice(8, 10) === '= ' && !(key in header)) header[key] = parse_value(card.slice(10));
  }
};

const TYPES = { 8: 'uint8', 16: 'int16', 32: 'int32', 64: 'int64', '-32': 'float32', '-64': 'float64' };
// Unsigned integers are written as signed ones and an offset
const UNSIGNED = { uint8: ['int8', -128], int16: ['uint16', 32768], int32: ['uint32', 2147483648], int64: ['uint64', 9223372036854775808] };

const image_variable = (bytes, offset, header, index) => {
  const sizes = Array.from({ length: header.NAXIS }, (_, i) => header[`NAXIS${i + 1}`]);
  const [width, height, ...others] = sizes;
  const type = TYPES[header.BITPIX];
  if (!type) throw new Error(`BITPIX ${header.BITPIX} isn't supported`);
  const [scale, add] = [header.BSCALE ?? 1, header.BZERO ?? 0];
  const count = sizes.reduce((total, n) => total * n, 1);
  // BLANK is for integers: floats have NaN
  const blank = header.BITPIX > 0 && typeof header.BLANK === 'number' ? header.BLANK : null;
  const wcs = wcs_of(header);
  const [unsigned, zero] = UNSIGNED[type] ?? [];
  return {
    name: String(header.EXTNAME || (index ? `HDU ${index}` : 'Primary')) + (header.EXTVER > 1 ? ` ${header.EXTVER}` : ''),
    unit: header.BUNIT || undefined,
    datatype: scale === 1 && zero !== undefined && add === zero ? unsigned : type,
    width,
    height,
    // in the order of numpy's arrays, the slowest first
    steps: others.map((size, i) => {
      const axis = i + 3;
      const [value, step] = [header[`CRVAL${axis}`], header[`CDELT${axis}`] ?? header[`CD${axis}_${axis}`]];
      return {
        name: String(header[`CTYPE${axis}`] || `axis ${axis}`),
        size,
        unit: header[`CUNIT${axis}`] || undefined,
        values: value !== undefined && step ? Float64Array.from({ length: size }, (_, k) => value + (k + 1 - (header[`CRPIX${axis}`] ?? 0)) * step) : undefined,
      };
    }).reverse(),
    read: at => {
      let start = 0;
      let stride = width * height;
      others.forEach((size, i) => {
        start += (at[others.length - 1 - i] ?? 0) * stride;
        stride *= size;
      });
      return {
        data: typed_values(bytes, offset, { type, little_endian: false, missing: blank === null ? undefined : raw => raw === blank, scale, add },
          { count, width, height, start: start + (height - 1) * width, dx: 1, dy: -width }),
        grid: { from_bottom: true, ...(wcs ? { wcs, rows: height } : {}) },
      };
    },
  };
};

export const open_fits = bytes => {
  const variables = [];
  const refused = [];
  let at = 0;
  for (let index = 0; at + BLOCK <= bytes.length; index++) {
    const { header, end } = parse_header(bytes, at);
    if (index && header.XTENSION === undefined) break;
    const sizes = Array.from({ length: header.NAXIS ?? 0 }, (_, i) => header[`NAXIS${i + 1}`]);
    const count = sizes.length ? sizes.reduce((total, n) => total * n, 1) : 0;
    const size = Math.abs(header.BITPIX) / 8 * (header.GCOUNT ?? 1) * ((header.PCOUNT ?? 0) + count);
    const is_image = !index || String(header.XTENSION).startsWith('IMAGE');
    const name = header.EXTNAME || `HDU ${index}`;
    if (is_image && count && sizes.length >= 2) {
      if (end + size > bytes.length) throw new Error(`The file is cut: ${name} ends after its last byte`);
      variables.push(image_variable(bytes, end, header, index));
    } else if (header.ZIMAGE === true) refused.push(`${name} is compressed (fpack): the viewer doesn't read it. Save it without compression, e.g. with funpack`);
    at = end + Math.ceil(size / BLOCK) * BLOCK;
  }
  if (!variables.length) throw new Error(refused.length ? refused.join('. ') : 'This FITS file has no image of 2 dimensions or more: only tables or spectra');
  // names people can choose by
  const taken = new Map();
  for (const variable of variables) {
    const n = (taken.get(variable.name) ?? 0) + 1;
    taken.set(variable.name, n);
    if (n > 1) variable.name = `${variable.name} (${n})`;
  }
  return { format: 'FITS', variables, refused };
};
