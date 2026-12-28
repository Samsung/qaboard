// @ts-check
// Numbers for people, and their averages
// of the runs that have the metric, like the median
/** @type {(array: Array<number | null | undefined>) => number | null} */
export const average = array => {
  const values = array.filter(x => x !== undefined && x !== null);
  return values.length > 0 ? values.reduce((a, b) => a + b, 0) / values.length : null;
};
/** @type {(array: Array<number | null | undefined>) => number | null} */
export const median = array => {
  const sorted = array.filter(x => x !== undefined && x !== null).sort((a, b) => a - b);
  if (sorted.length === 0) return null;
  const middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
};

// 1234567.5 => "1,234,567.5". `integer`: only digits
/** @type {(integer: string) => string} */
export const with_thousands = integer => integer.replace(/\B(?=(\d{3})+$)/g, ',');

// Formats numbers for people: `precision` significant digits rounded half up from the shortest representation
// (1.005 => "1.01"), no trailing zeros, thousands separators. format(1234.5, {precision: 3}) => "1,230"
// - Whole numbers are counts: in full, whatever the precision. format(1001542, {precision: 3}) => "1,001,542"
// - Exponential notation below 1e-3, and from 1e5 when it's shorter: format(1234567.8, {precision: 3}) => "1.23e+6",
//   but with {precision: 7} => "1,234,568"
// - A `precision` of 0, that metrics can have, gives whole numbers: format(80.09, {precision: 0}) => "80", 0.02 => "0.02"
/** @type {(value: number, options?: { precision?: number | null }) => string} */
export const format = (value, { precision } = {}) => {
  if (!Number.isFinite(value)) return String(value);
  if (precision === 0) return Math.abs(value) < 0.5 ? format(value, { precision: 1 }) : format(Math.round(value));
  // past 2^53, doubles are whole but their last digits mean nothing
  if (Number.isSafeInteger(value)) return `${value < 0 ? '-' : ''}${with_thousands(String(Math.abs(value)))}`;
  // 1234.5 => digits "12345", exponent 3
  const [, sign, mantissa, exp = '0'] = /** @type {RegExpExecArray} */ (/^(-?)([\d.]+)(?:e([+-]\d+))?$/.exec(String(value)));
  const dot = mantissa.indexOf('.');
  let digits = mantissa.replace('.', '');
  let exponent = Number(exp) + (dot === -1 ? mantissa.length : dot) - 1;
  const leading_zeros = /** @type {RegExpExecArray} */ (/^0*/.exec(digits))[0].length;
  exponent -= leading_zeros;
  digits = digits.slice(leading_zeros).replace(/0+$/, '');
  if (!digits) { digits = '0'; exponent = 0; }
  if (precision && digits.length > precision) {
    const round_up = digits[precision] >= '5';
    digits = digits.slice(0, precision);
    if (round_up) {
      // 999 => 1000
      const rounded = String(BigInt(digits) + 1n);
      if (rounded.length > digits.length) exponent++;
      digits = rounded.slice(0, precision);
    }
    digits = digits.replace(/0+$/, '') || '0';
  }
  // the lengths with all the digits asked for: values of the same size read the same way, whatever their zeros
  const length = precision || digits.length;
  const exponential = length + (length > 1 ? 1 : 0) + `e+${exponent}`.length;
  const in_full = Math.max(length, exponent + 1) + Math.floor(exponent / 3) + (length > exponent + 1 ? 1 : 0);
  if (exponent < -3 || (exponent >= 5 && exponential < in_full))
    return `${sign}${digits[0]}${digits.length > 1 ? `.${digits.slice(1)}` : ''}e${exponent >= 0 ? '+' : ''}${exponent}`;
  if (exponent < 0) return `${sign}0.${'0'.repeat(-exponent - 1)}${digits}`;
  if (digits.length <= exponent + 1) return sign + with_thousands(digits.padEnd(exponent + 1, '0'));
  return `${sign}${with_thousands(digits.slice(0, exponent + 1))}.${digits.slice(exponent + 1)}`;
};
