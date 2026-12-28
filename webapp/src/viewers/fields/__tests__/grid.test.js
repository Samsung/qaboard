// When two fields can be subtracted, and where their values are
import { format_step, format_value, parse_time, position_at, why_not_subtract } from '../grid';
import { matching_plane } from '../select';

const axis = (name, values, unit) => ({ name, values: Float64Array.from(values), unit });
const field = (more = {}) => ({ width: 3, height: 2, unit: 'K', steps: [], grid: { x: axis('lon', [0, 1, 2], 'degrees_east'), y: axis('lat', [50, 49], 'degrees_north') }, ...more });
const raster = affine => field({ grid: { affine, crs: 'EPSG:32633' } });
const why = (a, b) => why_not_subtract(a, b, { first: 'new', second: 'main' });

describe('why_not_subtract', () => {
  it('accepts the same grid, written with other types or names of units', () => {
    const same = field({ unit: 'kelvin' });
    same.grid = { ...same.grid, x: axis('lon', [0, 1 + 1e-7, 2], 'degree_east') };
    expect(why(field(), same)).toBeNull();
    expect(why({ width: 2, height: 2 }, { width: 2, height: 2, unit: 'K' })).toBeNull();
    expect(why(raster([30, 0, 500000, 0, -30, 4e6]), raster([30, 0, 500000.0001, 0, -30, 4e6]))).toBeNull();
  });
  it.each([
    ['another shape', field(), field({ width: 4 }), /same shape: 3 × 2 for new, 4 × 2 for main/],
    ['another unit', field(), field({ unit: 'degC' }), /same unit: K for new, degC for main/],
    ['a shifted axis', field(), field({ grid: { ...field().grid, x: axis('lon', [1, 2, 3], 'degrees_east') } }), /same grid: lon is 0 to 2 for new, 1 to 3 for main/],
    ['the same ends with other steps', field(), field({ grid: { ...field().grid, x: axis('lon', [0, 1.2, 2], 'degrees_east') } }), /other steps between/],
    ['coordinates on one side only', field(), field({ grid: {} }), /Only new says where/],
    ['a raster half a pixel away', raster([30, 0, 500000, 0, -30, 4e6]), raster([30, 0, 500015, 0, -30, 4e6]), /up to 0.5 pixels apart/],
    ['another coordinate system', raster([30, 0, 0, 0, -30, 0]), field({ grid: { affine: [30, 0, 0, 0, -30, 0], crs: 'EPSG:4326' } }), /coordinate system: EPSG:32633 for new/],
    ['another place on the sky', field({ grid: { wcs: { CRVAL1: 10 }, rows: 2 } }), field({ grid: { wcs: { CRVAL1: 10.001 }, rows: 2 } }), /CRVAL1 is 10 for new, 10.001 for main/],
    ['another time', field({ steps: [{ name: 'time', index: 0, value: 0, unit: 'hours since 2024-01-01' }] }), field({ steps: [{ name: 'time', index: 0, value: 1, unit: 'hours since 2024-01-01' }] }), /same time: 2024-01-01 00:00 for new, 2024-01-01 01:00 for main/],
    ['curvilinear grids that differ', field({ grid: { positions: [{ name: 'lat', values: [1, 2] }] } }), field({ grid: { positions: [{ name: 'lat', values: [1, 3] }] } }), /same grid: the coordinates/],
  ])('refuses %s', (_name, a, b, message) => {
    expect(why(a, b)).toMatch(message);
  });
  it('accepts the same time, counted from another date', () => {
    const at = (value, unit) => field({ steps: [{ name: 'time', index: 0, value, unit }] });
    expect(why(at(24, 'hours since 2024-01-01'), at(1, 'days since 2024-01-01 00:00:00'))).toBeNull();
  });
});

describe('matching_plane', () => {
  const variable = (name, values) => ({ name, steps: [{ name: 'time', size: values.length, values, unit: 'days since 2024-01-01' }] });
  it('takes the same time, wherever it is in the reference', () => {
    expect(matching_plane(variable('t2m', [2, 3]), [1], [variable('u10', [2]), variable('t2m', [1, 2, 3])])).toEqual({ variable: 1, at: [2] });
  });
  it('says what the reference lacks', () => {
    expect(matching_plane(variable('t2m', [2]), [0], [variable('u10', [2])]).missing).toBe('has no t2m');
    expect(matching_plane(variable('t2m', [2]), [0], [variable('t2m', [5])]).missing).toBe('has nothing at time 2024-01-03 00:00');
  });
});

describe('what people read', () => {
  it('writes values with enough digits', () => {
    expect(format_value(281.23456)).toBe('281.23');
    expect(format_value(-0.00001234)).toBe('−1.234e−5');
    expect(format_value(123456.78)).toBe('123457');
    expect(format_value(0)).toBe('0');
    expect(format_value(NaN)).toBe('missing');
  });
  it('writes the steps: times as dates', () => {
    expect(format_step({ value: 6, unit: 'hours since 1900-01-01 00:00:0.0', index: 0 })).toBe('1900-01-01 06:00');
    expect(format_step({ value: 850, unit: 'hPa', index: 3 })).toBe('850 hPa');
    expect(format_step({ index: 3 })).toBe('3');
    expect(parse_time(1, 'days since 2000-01-01', '360_day')).toBeNull();
  });
  it('says where a value is', () => {
    expect(position_at(field().grid, 2, 1)).toEqual([{ name: 'lon', text: '2°E' }, { name: 'lat', text: '49°N' }]);
    expect(position_at(raster([30, 0, 500000, 0, -30, 4e6]).grid, 1, 1).map(({ text }) => text)).toEqual(['500030', '3999970']);
    expect(position_at({}, 1, 1)).toEqual([]);
  });
});
