// Signals over time or frequency (touchstone.js, spice.js) as a table of numbers, which ../csv/curves.js draws. Pure JS.

export const QUANTITIES = { magnitude: 'Magnitude', phase: 'Phase' };
const to_db = value => value > 0 ? 20 * Math.log10(value) : -Infinity;

const values_of = ({ re, im, in_db }, quantity) => {
  if (!im) return re;
  if (quantity === 'phase') return re.map((v, r) => Math.atan2(im[r], v) * 180 / Math.PI);
  return re.map((v, r) => in_db ? to_db(Math.hypot(v, im[r])) : Math.hypot(v, im[r]));
};
const unit_of = ({ im, in_db, unit }, quantity) => !im ? unit : quantity === 'phase' ? 'degrees' : in_db ? 'dB' : unit;

// Simulations with several steps start again from the first time: a gap there, else a line would cross the plot.
// => the rows, with -1 for gaps
const rows_with_gaps = x => {
  const direction = Math.sign(x[x.length - 1] - x[0]) || 1;
  const rows = [];
  let gaps = 0;
  for (let r = 0; r < x.length; r++) {
    if (r > 0 && (x[r] - x[r - 1]) * direction < 0) {
      rows.push(-1);
      gaps++;
    }
    rows.push(r);
  }
  // back and forth all along: it's how it is
  return gaps > 0 && gaps < x.length / 10 ? rows : null;
};

export const axis_name = ({ name, unit }) => unit ? `${name} (${unit})` : name;

export const signals_table = ({ x, signals }, quantity) => {
  const rows = rows_with_gaps(x.values);
  const spread = (values, gap) => rows ? Float64Array.from(rows, r => r < 0 ? gap : values[r]) : values;
  return {
    columns: [
      // the gap is anywhere in the plot: NaN would hide the axis' type
      { name: axis_name(x), kind: 'number', unit: x.unit, values: rows ? Float64Array.from(rows, (r, i) => x.values[r < 0 ? rows[i + 1] : r]) : x.values },
      ...signals.map(signal => ({ name: signal.name, kind: 'number', unit: unit_of(signal, quantity), values: spread(values_of(signal, quantity), NaN) })),
    ],
    length: rows?.length ?? x.values.length,
  };
};

// Frequencies in decades, as AC analyses sweep them: on a log axis. The numbers have prefixes: 2.4G, 10µ
export const axis_style = ({ unit, values }) => {
  const [first, second, last, before] = [values[0], values[1], values.at(-1), values.at(-2)];
  const is_geometric = unit === 'Hz' && values.length > 2 && first > 0 && last / first >= 10 && Math.abs(Math.log(second / first) / Math.log(last / before) - 1) < 0.1;
  return { exponentformat: 'SI', ...(is_geometric ? { type: 'log', ...(last / first >= 1000 ? { dtick: 1 } : {}) } : {}) };
};

// S-parameters: a plot for 1 or 2 ports, else one for each port the signal goes in, as people read them
const MAX_CURVES = 8;
export const plan_ports = ({ signals, ports }, unit, names) => {
  const shown = signals.filter(({ name }) => names.includes(name));
  if (ports <= 2) return shown.length > 0 ? [{ names: shown.map(({ name }) => name), unit, log: false }] : [];
  const plots = [];
  for (const { name, from_port } of shown) {
    const last = plots.at(-1);
    if (last?.from_port === from_port && last.names.length < MAX_CURVES) last.names.push(name);
    else plots.push({ names: [name], unit, log: false, from_port, title: `From port ${from_port}${last?.from_port === from_port ? ' (next)' : ''}` });
  }
  return plots;
};
