// Reads Touchstone files (.s1p, .s2p... .sNp): the network parameters of a filter, an antenna or a cable over frequency, as
// network analyzers and simulators write them. Versions 1.1 and 2.0: https://ibis.org/touchstone_ver2.1/
//
// => { x, signals, ports }, like spice.js: x and signals are { name, unit, re, im } columns of numbers. Pure JS.

const HERTZ = { HZ: 1, KHZ: 1e3, MHZ: 1e6, GHZ: 1e9 };

// "# GHz S MA R 50", in any order. What isn't said has these defaults
const read_options = line => {
  const options = { hertz: HERTZ.GHZ, parameter: 'S', format: 'MA' };
  const words = line.slice(1).trim().toUpperCase().split(/\s+/);
  for (let i = 0; i < words.length; i++) {
    const word = words[i];
    if (HERTZ[word]) options.hertz = HERTZ[word];
    else if (['MA', 'DB', 'RI'].includes(word)) options.format = word;
    else if (word === 'R') i++;  // the impedance
    else if (/^[SYZHG]$/.test(word)) options.parameter = word;
  }
  return options;
};

const complex = {
  MA: (magnitude, angle) => [magnitude * Math.cos(angle * Math.PI / 180), magnitude * Math.sin(angle * Math.PI / 180)],
  DB: (db, angle) => complex.MA(10 ** (db / 20), angle),
  RI: (re, im) => [re, im],
};

// Which parameter each pair of a frequency is: [[row, column]], from 0. Rows, but for 2 ports: N11 N21 N12 N22
const pairs_of = (ports, { order, matrix }) => {
  if (ports === 2 && matrix === 'full') return order === '12_21' ? [[0, 0], [0, 1], [1, 0], [1, 1]] : [[0, 0], [1, 0], [0, 1], [1, 1]];
  const pairs = [];
  for (let i = 0; i < ports; i++)
    for (let j = 0; j < ports; j++)
      if (matrix === 'full' || (matrix === 'lower' ? j <= i : j >= i)) pairs.push([i, j]);
  return pairs;
};

// "S21", "S10,2"
const name_of = (parameter, i, j, ports) => ports > 9 ? `${parameter}${i + 1},${j + 1}` : `${parameter}${i + 1}${j + 1}`;

// path: its extension says the number of ports, in version 1. Raises an Error whose message is for people
export const read_touchstone = (text, path = '') => {
  let ports = Number(/\.s(\d+)p$/i.exec(path)?.[1] ?? 0);
  let options;
  const layout = { order: '21_12', matrix: 'full' };
  const numbers = [];
  for (const raw of text.split(/\r\n|\r|\n/)) {
    const line = raw.split('!', 1)[0].trim();
    if (!line) continue;
    if (line.startsWith('#')) {
      // only the first one counts
      options ??= read_options(line);
      continue;
    }
    const keyword = /^\[([^\]]+)\]\s*(.*)$/.exec(line);
    if (keyword) {
      const [name, value] = [keyword[1].toLowerCase(), keyword[2].trim().toLowerCase()];
      if (name === 'number of ports') ports = Number(value);
      else if (name === 'two-port data order' || name === 'two-port order') layout.order = value;
      else if (name === 'matrix format') layout.matrix = value;
      else if (name === 'noise data' || name === 'end') break;
      // the impedances can go on the next lines: what matters starts here
      else if (name === 'network data') numbers.length = 0;
      continue;
    }
    for (const word of line.split(/\s+/)) numbers.push(Number(word));
  }
  if (!(ports >= 1)) throw new Error('nothing says how many ports it has: name it .s1p, .s2p...');
  if (numbers.length === 0) throw new Error('it has no data');
  if (numbers.some(Number.isNaN)) throw new Error('some of its data are not numbers');
  options ??= read_options('#');

  const pairs = pairs_of(ports, layout);
  const size = 1 + 2 * pairs.length;
  // after those of a 2-port, the noise parameters: they start again from a lower frequency
  let length = 0;
  while ((length + 1) * size <= numbers.length && (length === 0 || numbers[length * size] > numbers[(length - 1) * size])) length++;
  if (length === 0) throw new Error(`it has ${numbers.length} numbers, ${ports} ports have ${size} for each frequency`);

  const frequency = Float64Array.from({ length }, (_, r) => numbers[r * size] * options.hertz);
  const by_name = new Map();
  pairs.forEach(([i, j], k) => {
    const re = new Float64Array(length), im = new Float64Array(length);
    for (let r = 0; r < length; r++) [re[r], im[r]] = complex[options.format](numbers[r * size + 1 + 2 * k], numbers[r * size + 2 + 2 * k]);
    by_name.set(`${i} ${j}`, { re, im });
    // half of a symmetric matrix
    if (layout.matrix !== 'full' && i !== j) by_name.set(`${j} ${i}`, { re, im });
  });
  // by the port the signal goes in: S11, S21, then S12, S22
  const signals = [];
  for (let j = 0; j < ports; j++)
    for (let i = 0; i < ports; i++) signals.push({ name: name_of(options.parameter, i, j, ports), from_port: j + 1, in_db: options.parameter === 'S', ...by_name.get(`${i} ${j}`) });
  return { name: 'Network parameters', x: { name: 'Frequency', unit: 'Hz', values: frequency }, signals, length, ports, is_complex: true };
};
