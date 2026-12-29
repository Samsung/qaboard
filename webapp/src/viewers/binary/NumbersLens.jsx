// The bytes as an array of numbers: their statistics, histogram and curve, and how far they are from the reference's
import { useMemo } from 'react';

import { compare_numbers, hex, short_number, short_size } from './explain';
import { DTYPES, other_order, read_numbers } from './layout';
import { LayoutForm } from './LayoutForm';
import { Histogram, Line } from './plots';
import { describe_numbers } from './stats';
import { Side, useWidth } from './ui';

// The numbers of the parts we read, from whole numbers
const numbers_of = (parts, { dtype, big, offset }) => {
  const { size } = DTYPES[dtype];
  const read = parts.flatMap(({ from, bytes }) => {
    const start = from <= offset ? offset - from : (size - (from - offset) % size) % size;
    const part = bytes.subarray(start);
    return part.length >= size ? [{ from: from + start, values: read_numbers(part, dtype, big), bytes: part }] : [];
  });
  if (read.length === 1) return { ...read[0], places: read };
  const all = new Float64Array(read.reduce((sum, { values }) => sum + values.length, 0));
  let at = 0;
  const places = read.map(part => { all.set(part.values, at); at += part.values.length; return { ...part, index: at - part.values.length }; });
  return { values: all, places };
};
const histogram_between = (values, low, high, bins = 160) => {
  const counts = Array.from({ length: bins }, () => 0);
  const scale = bins / ((high - low) || 1);
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (v >= low && v <= high) counts[Math.min(bins - 1, Math.floor((v - low) * scale))]++;
  }
  return counts;
};

const ROWS = [['count', 'Values'], ['min', 'Lowest'], ['max', 'Highest'], ['mean', 'Mean'], ['std', 'Standard deviation'], ['zeros', 'Zeros'], ['missing', 'Missing (NaN)'], ['infinite', 'Infinite']];

export function NumbersLens({ analysis, layout: given, is_guess, swapped, onLayout, labels, onGo }) {
  const [ref, width] = useWidth();
  const { first, second, whole } = analysis;
  const layout = useMemo(() => (given && !DTYPES[given.dtype].packed ? given : { ...given, dtype: 'uint8', big: false, offset: given?.offset ?? 0, width: null, height: null, channels: 1 }), [given]);
  const { dtype, big, offset } = layout;
  const read = useMemo(() => {
    const options = { dtype, big, offset };
    const a = numbers_of(first.parts, options), b = second && numbers_of(second.parts, other_order(options, swapped));
    const stats = [describe_numbers(a.values), b && describe_numbers(b.values)];
    const known = stats.filter(one => one?.count);
    const low = Math.min(...known.map(({ min }) => min)), high = Math.max(...known.map(({ max }) => max));
    // files of the same size: their parts are at the same places
    const together = b && (whole || first.size === second.size);
    const difference = together ? compare_numbers(a.values, b.values, { dtype, bytes: !big && !swapped && a.places.length === 1 && b.places.length === 1 ? [a.places[0].bytes, b.places[0].bytes] : null }) : null;
    const apart = difference?.differing ? Float64Array.from({ length: Math.min(a.values.length, b.values.length) }, (_, i) => a.values[i] - b.values[i]) : null;
    return { a, b, stats, low, high, difference, apart, histograms: known.length ? [a, b].map(one => one && histogram_between(one.values, low, high)) : null };
  }, [first, second, whole, dtype, big, offset, swapped]);
  const { a, b, stats, low, high, difference, apart, histograms } = read;
  const address_of = index => {
    const place = a.places.findLast(({ index: start = 0 }) => start <= index);
    return place.from + (index - (place.index ?? 0)) * DTYPES[dtype].size;
  };
  const sides = [{ side: 'first', values: a.values }, ...(b ? [{ side: 'second', values: b.values }] : [])];
  const half = width > 760 ? Math.floor((width - 16) / 2) : width;
  return <div className="qa-binary-lens" ref={ref}>
    <LayoutForm image={false} layout={layout} size={first.size} is_guess={is_guess} onChange={onLayout}/>
    {!whole && <div className="qa-binary-muted">From the {short_size(first.parts.reduce((sum, { bytes }) => sum + bytes.length, 0))} we read of each file, not all the values.</div>}
    {second && swapped && other_order(layout, true) !== layout && <div className="qa-binary-muted">{labels.second} is read as {big ? 'little' : 'big'} endian.</div>}
    <div className="qa-binary-columns">
      <table className="qa-binary-table">
        <thead><tr><th aria-label="What"/><th><Side side="first" labels={labels}/></th>{second && <th><Side side="second" labels={labels}/></th>}</tr></thead>
        <tbody>{ROWS.filter(([key]) => key === 'zeros' || !['missing', 'infinite'].includes(key) || stats.some(one => one?.[key])).map(([key, name]) => <tr key={key} className={second && stats[0][key] !== stats[1][key] ? 'qa-binary-row-differs' : undefined}>
          <th>{name}</th><td>{short_number(stats[0][key])}</td>{second && <td>{short_number(stats[1][key])}</td>}
        </tr>)}</tbody>
      </table>
      {difference && <table className="qa-binary-table" aria-label="Difference">
        <thead><tr><th colSpan={2}>Difference</th></tr></thead>
        <tbody>
          <tr><th>Values that differ</th><td>{short_number(difference.differing)}{difference.count > 0 && ` (${(100 * difference.differing / (difference.count + difference.missing)).toFixed(difference.differing / difference.count < 0.01 ? 3 : 1)}%)`}</td></tr>
          {difference.differing > 0 && <>
            <tr><th>Largest</th><td>{short_number(difference.largest)} {difference.at >= 0 && <button type="button" className="qa-binary-link" title="Show its bytes" onClick={() => onGo(address_of(difference.at))}>at {hex(address_of(difference.at))}</button>}</td></tr>
            <tr><th>Mean, of those that changed</th><td>{short_number(difference.mean)}</td></tr>
            <tr><th>Mean, signed</th><td>{short_number(difference.bias)}</td></tr>
            <tr><th>RMS</th><td>{short_number(difference.rmse)}</td></tr>
            {difference.psnr !== null && <tr><th>PSNR</th><td>{difference.psnr.toFixed(2)} dB</td></tr>}
            {difference.steps !== null && <tr><th title="How many floats there are between the two, at most (units in the last place)">Largest, in ULP</th><td>{short_number(difference.steps)}</td></tr>}
            {difference.missing > 0 && <tr><th>NaN on one side only</th><td>{short_number(difference.missing)}</td></tr>}
          </>}
        </tbody>
      </table>}
    </div>
    <div className="qa-binary-columns">
      {histograms && <figure><figcaption>How many of each value <span className="qa-binary-muted">log scale</span></figcaption><Histogram width={half} sides={histograms.flatMap((histogram, i) => (histogram ? [{ side: ['first', 'second'][i], histogram, low, high }] : []))}/></figure>}
      <figure><figcaption>Values in order <span className="qa-binary-muted">click to see the bytes</span></figcaption><Line width={half} sides={sides} onPick={index => onGo(address_of(index))}/></figure>
      {apart && <figure><figcaption>{labels.first} − {labels.second}, in order</figcaption><Line width={half} height={90} sides={[{ side: 'difference', values: apart }]} onPick={index => onGo(address_of(index))}/></figure>}
    </div>
  </div>;
}
