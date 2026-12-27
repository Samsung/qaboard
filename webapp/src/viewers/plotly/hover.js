// Side by side, the figures show their values together: the points of a figure that are at the same place as another's,
// on the same curves.
import { is_array, position_axis, type_of, values } from './figure';

const to_number = value => typeof value === 'number' ? value : Date.parse(String(value).replace(' ', 'T'));
// The index of the value closest to this one: not further than the values are from each other. -1: none
export const closest = (list, value) => {
  const exact = list.indexOf(value);
  if (exact >= 0) return exact;
  const wanted = to_number(value);
  if (!Number.isFinite(wanted)) return -1;
  let best = -1, distance = Infinity, low = Infinity, high = -Infinity;
  for (let i = 0; i < list.length; i++) {
    const number = to_number(list[i]);
    if (!Number.isFinite(number)) continue;
    low = Math.min(low, number);
    high = Math.max(high, number);
    if (Math.abs(number - wanted) < distance) [best, distance] = [i, Math.abs(number - wanted)];
  }
  return distance <= 2 * (high - low) / Math.max(1, list.length - 1) ? best : -1;
};

// points: a Plotly hover event's, with the number of each trace's curve in its figure (align.js), and in the graph div
// that follows. => its points, as Plotly's hover takes them
export const same_points = (points, curves, gd, their_curves) => points.flatMap(({ curveNumber, pointNumber, ...point }) => {
  const index = their_curves?.indexOf(curves?.[curveNumber]) ?? -1;
  const trace = gd.data[index];
  if (!trace) return [];
  const along = position_axis(trace);
  // only Plotly knows the bars of a histogram: it leaves out the empty ones at the ends
  const list = type_of(trace) === 'histogram' ? gd.calcdata?.[index]?.map(bar => bar.p) ?? []
    // cells are [row, column], and points without positions are numbered
    : Array.isArray(pointNumber) || !is_array(trace[along]) || point[along] === undefined ? null : [...values(trace[along])];
  const found = list ? closest(list, point[along]) : pointNumber;
  return found === -1 ? [] : [{ curveNumber: index, pointNumber: found }];
});
