// Small plots of numbers, in SVG: the new file's in its color, the reference's in its own
import { short_number } from './explain';

/** How many values of each size: both files over the same range */
export function Histogram({ sides, width, height = 130, log = true }) {
  const most = Math.max(1, ...sides.flatMap(({ histogram }) => histogram));
  const scale = n => (log ? Math.log1p(n) / Math.log1p(most) : n / most);
  const { low, high } = sides[0];
  const inner = height - 18;
  return <svg className="qa-binary-plot" width={width} height={height} role="img" aria-label={`Histogram of the values, from ${short_number(low)} to ${short_number(high)}`}>
    {sides.map(({ side, histogram }) => {
      const step = width / histogram.length;
      const points = histogram.flatMap((n, i) => [`${(i * step).toFixed(1)},${(inner * (1 - scale(n))).toFixed(1)}`, `${((i + 1) * step).toFixed(1)},${(inner * (1 - scale(n))).toFixed(1)}`]);
      return side === 'first' ? <polygon key={side} points={`0,${inner} ${points.join(' ')} ${width},${inner}`} fill="var(--binary-first)" fillOpacity={0.35} stroke="var(--binary-first)"/>
        : <polyline key={side} points={points.join(' ')} fill="none" stroke="var(--binary-second)" strokeWidth={1.5}/>;
    })}
    <text x={0} y={height - 4}>{short_number(low)}</text>
    <text x={width} y={height - 4} textAnchor="end">{short_number(high)}</text>
  </svg>;
}

// The lowest and the highest value of each column: { points: [[column's share of the width, value]], low, high }
const outline = (values, columns_most) => {
  const n = values.length;
  const columns = Math.max(1, Math.min(Math.floor(columns_most), n));
  const points = [];
  let low = Infinity, high = -Infinity;
  for (let c = 0; c < columns; c++) {
    let least = Infinity, most = -Infinity;
    const end = Math.max(Math.floor((c + 1) * n / columns), Math.floor(c * n / columns) + 1);
    for (let i = Math.floor(c * n / columns); i < end && i < n; i++) {
      const v = values[i];
      if (v - v !== 0) continue;
      if (v < least) least = v;
      if (v > most) most = v;
    }
    if (least > most) continue;
    low = Math.min(low, least);
    high = Math.max(high, most);
    const x = columns > 1 ? c / (columns - 1) : 0.5;
    points.push([x, least], ...(most > least ? [[x, most]] : []));
  }
  return { points, low, high };
};

/** Values in order. Where there are more than pixels, the lowest and the highest of each */
export function Line({ sides, width, height = 130, onPick }) {
  const drawn = sides.map(({ side, values }) => ({ side, ...outline(values, width) }));
  const low = Math.min(...drawn.map(one => one.low)), high = Math.max(...drawn.map(one => one.high));
  const y = v => 4 + (height - 8) * (1 - (high > low ? (v - low) / (high - low) : 0.5));
  const longest = Math.max(...sides.map(({ values }) => values.length));
  const plot = <svg className="qa-binary-plot" width={width} height={height} role="img" aria-label={`Values in order, from ${short_number(low)} to ${short_number(high)}`}>
    {drawn.toReversed().map(({ side, points }) => <polyline key={side} points={points.map(([a, b]) => `${(a * width).toFixed(1)},${y(b).toFixed(1)}`).join(' ')} fill="none" stroke={`var(--binary-${side})`} strokeWidth={1}/>)}
    {low <= high && height > 60 && <><text x={2} y={12}>{short_number(high)}</text><text x={2} y={height - 4}>{short_number(low)}</text></>}
  </svg>;
  if (!onPick) return plot;
  // from the keyboard: the first value
  return <button type="button" className="qa-binary-plot-button" title="Show the bytes there" onClick={event => {
    const x = event.detail ? event.clientX - event.currentTarget.getBoundingClientRect().left : 0;
    onPick(Math.max(0, Math.min(longest - 1, Math.floor(x / width * longest))));
  }}>{plot}</button>;
}
