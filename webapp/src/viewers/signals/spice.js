// Reads the raw files of SPICE simulators (.raw), ngspice's and LTspice's, binary or ASCII: a text header, then the values
// of each signal at each time or frequency. ngspice's manual describes the format ("rawfile"); LTspice's differs: its
// header is often in UTF-16, and its values have 32 bits but for the time's.
//
// => [{ name: "Transient Analysis", x, signals, length, is_complex, truncated }], a file can have several. x and signals are
// { name, unit, re, im } columns of numbers, im only for complex ones. Pure JS.

const UNITS = { time: 's', frequency: 'Hz', voltage: 'V', current: 'A', device_current: 'A', power: 'W', charge: 'C', capacitance: 'F', conductance: 'S', temperature: '°C' };
const is_utf16 = bytes => bytes.length > 1 && bytes[0] !== 0 && bytes[1] === 0;

// Cameras' images are .raw too: only the header says. bytes: the first 12 are enough
export const is_spice = bytes => new TextDecoder(is_utf16(bytes) ? 'utf-16le' : 'utf-8').decode(bytes.subarray(0, 12)).startsWith('Title:');

// The header that starts at `offset`, and where the values start
const read_header = (bytes, offset, wide) => {
  const decoder = new TextDecoder(wide ? 'utf-16le' : 'utf-8');
  const step = wide ? 2 : 1;
  const header = { name: '', flags: [], variables: [], points: 0, command: '' };
  const add_variable = line => {
    const [, name, type] = line.trim().split(/\s+/);
    if (name) header.variables.push({ name, type: (type ?? '').toLowerCase() });
  };
  let at = offset, in_variables = false;
  while (at < bytes.length) {
    let end = at;
    while (end < bytes.length && !(bytes[end] === 10 && (!wide || bytes[end + 1] === 0))) end += step;
    const line = decoder.decode(bytes.subarray(at, end)).replace(/\r$/, '');
    at = end + step;
    if (/^(Binary|Values):/i.test(line)) return { ...header, ascii: /^V/i.test(line), start: at };
    const [, key, value] = /^([\w. ]+?)\s*:\s*(.*)$/.exec(line) ?? [];
    if (/^\s*\d+\s+\S/.test(line) && in_variables) add_variable(line);
    else if (/^plotname$/i.test(key)) header.name = value.trim();
    else if (/^flags$/i.test(key)) header.flags = value.trim().toLowerCase().split(/\s+/);
    else if (/^no\. points$/i.test(key)) header.points = parseInt(value, 10) || 0;
    else if (/^command$/i.test(key)) header.command = value;
    else if (/^variables$/i.test(key)) {
      in_variables = true;
      if (value.trim()) add_variable(value);
    }
  }
  return null;
};

// Whether a plot's values can end there: the file does, or another plot starts
const ends_plot = (bytes, at, wide) => at === bytes.length || (bytes.length - at >= 12 && is_spice(bytes.subarray(at)) && is_utf16(bytes.subarray(at)) === wide);

// The bytes of a point: all in 64 bits, or in LTspice's files, 64 bits for the first signal and 32 for the others. LTspice
// doesn't always say it: it's what makes the values end where the file does, or where the next plot starts
const sizes_of = (header, bytes, wide) => {
  const { flags, variables, points, start, command } = header;
  const n = variables.length;
  if (flags.includes('complex')) return { first: 16, others: 16 };
  const [doubles, singles] = [{ first: 8, others: 8 }, { first: 8, others: 4 }];
  if (flags.includes('double') || n === 1) return doubles;
  const fits = ({ first, others }) => points > 0 && ends_plot(bytes, start + points * (first + (n - 1) * others), wide);
  if (fits(doubles)) return doubles;
  return fits(singles) || wide || /ltspice|linear technology/i.test(command) ? singles : doubles;
};

const read_binary = (header, bytes, wide) => {
  const { flags, variables, start } = header;
  const is_complex = flags.includes('complex');
  const { first, others } = sizes_of(header, bytes, wide);
  const point = first + (variables.length - 1) * others;
  const there = Math.floor((bytes.length - start) / point);
  // killed simulations didn't come back to write their number of points
  const length = header.points > 0 ? Math.min(header.points, there) : there;
  // signal after signal, instead of point after point: only the whole file can be read
  const by_signal = flags.includes('fastaccess') && !is_complex;
  if (by_signal && length < header.points) throw new Error('it is cut short');
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let before = 0;  // the bytes of the signals before, in a point
  const columns = variables.map((_, k) => {
    const size = k === 0 ? first : others;
    const from = by_signal ? start + before * length : start + before;
    const step = by_signal ? size : point;
    before += size;
    const re = new Float64Array(length), im = is_complex ? new Float64Array(length) : undefined;
    for (let r = 0, at = from; r < length; r++, at += step) {
      re[r] = size === 4 ? view.getFloat32(at, true) : view.getFloat64(at, true);
      if (is_complex) im[r] = view.getFloat64(at + 8, true);
    }
    return { re, im };
  });
  return { columns, length, end: start + length * point };
};

// "Values:", then for each point its number and its values, "re,im" for complex ones
const read_ascii = (header, bytes, wide) => {
  const text = new TextDecoder(wide ? 'utf-16le' : 'utf-8').decode(bytes.subarray(header.start));
  const next = text.search(/^Title:/m);
  const words = (next < 0 ? text : text.slice(0, next)).trim().split(/\s+/);
  const n = header.variables.length;
  const length = Math.floor(words.length / (n + 1));
  const is_complex = header.flags.includes('complex');
  const columns = header.variables.map((_, k) => {
    const re = new Float64Array(length), im = is_complex ? new Float64Array(length) : undefined;
    for (let r = 0; r < length; r++) {
      const parts = words[r * (n + 1) + 1 + k].split(',');
      re[r] = Number(parts[0]);
      if (is_complex) im[r] = Number(parts[1] ?? 0);
    }
    return { re, im };
  });
  return { columns, length, end: next < 0 ? bytes.length : header.start + (wide ? 2 * next : new TextEncoder().encode(text.slice(0, next)).length) };
};

// Raises an Error whose message is for people
export const read_spice = bytes => {
  if (!is_spice(bytes)) throw new Error("it doesn't start like SPICE's raw files, with a title");
  const plots = [];
  let at = 0;
  while (at < bytes.length && is_spice(bytes.subarray(at))) {
    const wide = is_utf16(bytes.subarray(at));
    const header = read_header(bytes, at, wide);
    if (!header || header.variables.length === 0) break;
    const { columns, length, end } = (header.ascii ? read_ascii : read_binary)(header, bytes, wide);
    const [x, ...signals] = header.variables.map(({ name, type }, k) => ({ name, unit: UNITS[type], ...columns[k] }));
    plots.push({
      name: header.name || 'Simulation', length, is_complex: header.flags.includes('complex'), truncated: length < header.points,
      // LTspice flags the points it left out with negative times
      x: { name: x.name, unit: x.unit, values: x.unit === 's' ? x.re.map(Math.abs) : x.re },
      signals: signals.map(signal => ({ ...signal, in_db: true })),
    });
    at = end;
  }
  if (plots.length === 0) throw new Error('it has no signals');
  return plots;
};
