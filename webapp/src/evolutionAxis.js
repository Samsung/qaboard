// The y axis of the charts of a metric over commits (CommitsEvolution): its unit, unless the values are relative to
// the first commit (@100), which have none.
export const yAxisSuffix = (metric, relative) => (relative ? '' : (metric?.suffix || ''));

// Whether a commit's batch has every metric, aggregated: the branch chart leaves out the commits that don't, instead
// of drawing a gap
export const hasAllMetrics = (commit, batch_label, metrics, aggregation) => {
  const batch = commit?.batches?.[batch_label];
  if (batch === undefined)
    return false;
  return metrics.every(metric => {
    const value = batch.aggregated_metrics?.[`${metric}_${aggregation}`];
    return value !== undefined && value !== null;
  });
};

// The sum of a metric over a batch's runs, e.g. the number of tests of a commit when each run is a suite of tests.
// Like the backend's `{metric}_sum` (backend/models/Batch.py): values that aren't numbers are left out, and without
// any number there is no sum.
export const sum = values => {
  const numbers = values.filter(x => typeof x === 'number' && !isNaN(x));
  return numbers.length === 0 ? null : numbers.reduce((a, b) => a + b, 0);
};

// A true/false option of the charts from the URL's query (?relative=false), or its default when the URL doesn't say
export const queryFlag = (params, name, fallback) => {
  const value = params.get(name);
  if (value === null)
    return !!fallback;
  return value.toLowerCase() === 'true';
};

// The x axis: commit after commit, oldest on the left, one step each, like the tests and benchmarks' charts
// (src/trends/): commits minutes apart and weeks apart are as far from each other. The commits, oldest first, and
// each one's position.
export const commitsInOrder = commits => {
  const sorted = [...commits].sort((a, b) => new Date(a.authored_datetime) - new Date(b.authored_datetime));
  return { sorted, position: new Map(sorted.map((commit, index) => [commit.id, index])) };
};

export const short_date = date => {
  const d = new Date(date);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString('en', { month: 'short', day: 'numeric' });
};

// At most `max` ticks, the latest commit's always: a tick says its commit's day, or its short hash when the tick
// before it is on the same day (several commits a day would read "Dec 8, Dec 8, Dec 8"). {tickvals, ticktext}
export const commitTicks = (sorted, max = 10) => {
  const count = sorted.length;
  const every = Math.max(1, Math.ceil(count / max));
  const tickvals = [];
  for (let i = count - 1; i >= 0; i -= every) tickvals.unshift(i);
  let previous_day = null;
  const ticktext = tickvals.map(i => {
    const day = short_date(sorted[i].authored_datetime);
    const text = (day && day !== previous_day) ? day : (sorted[i].id ?? '').slice(0, 7);
    previous_day = day;
    return text;
  });
  return { tickvals, ticktext };
};

// What hovering a point says of its commit: "f23c2da · Dec 8 · sharpen: clamp the boost", escaped (Plotly reads
// some HTML in hover labels)
export const commitHoverText = commit => [
  (commit.id ?? '').slice(0, 7),
  short_date(commit.authored_datetime),
  (commit.message ?? '').split('\n')[0].slice(0, 80),
].filter(Boolean).join(' · ').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

// A test's name in the legend: its input, then its configuration, "chart.txt (base)"
export const testName = (test_input_path, configurations) => {
  const parts = (Array.isArray(configurations) ? configurations : (configurations ? [configurations] : []))
    .map(c => typeof c === 'string' ? c : JSON.stringify(c));
  return parts.length > 0 ? `${test_input_path} (${parts.join(' ')})` : `${test_input_path}`;
};

// The range of the y axis, when the first commits have a few extreme values that would flatten all the others: a
// benchmark that took a second before it was fixed, then a few ms for years. {range, left_out}: how many commits have
// values outside of it, and the farthest one: the chart says so. null: every value fits, or is worth its room.
// Only the first commits: a jump later on, recent or not, is what people look for, and stays in full. That's why it's
// not a log scale either: it would shrink those jumps, and still flatten 3 to 5 ms next to a second.
// `series`: [[position, value]...] of each line, positions are the commits' (commitsInOrder). `always`: values that
// stay in the range, e.g. the target.
export const rangeWithoutEarlyOutliers = (series, always = []) => {
  const points = series.flat().filter(([, value]) => typeof value === 'number' && Number.isFinite(value));
  const positions = [...new Set(points.map(([position]) => position))].sort((a, b) => a - b);
  // with fewer commits, there is no telling what is usual
  if (positions.length < 8) return null;
  const extent_from = position => points.reduce(([min, max], [at, value]) => at < position ? [min, max] : [Math.min(min, value), Math.max(max, value)],
    [Math.min(...always), Math.max(...always)]);
  const span = ([min, max]) => max - min;
  const max_start = Math.min(5, Math.max(2, Math.ceil(positions.length / 10)));
  let extent = extent_from(positions[0]);
  let found = false;
  for (let count = 1; count <= max_start; count++) {
    const rest = extent_from(positions[count]);
    // the others would have less than a fifth of the height. When they're all the same, a flat line says it all.
    if (span(rest) > 0 && span(extent) >= 5 * span(rest)) {
      extent = rest;
      found = true;
    }
  }
  if (!found) return null;
  const pad = 0.1 * span(extent);
  // like the other charts, no room under 0 for what can't be negative
  const [min, max] = extent;
  const [low, high] = [min >= 0 && min - pad < 0 ? 0 : min - pad, max + pad];
  const outside = points.filter(([, value]) => value < low || value > high);
  const distance = value => Math.max(low - value, value - high);
  return {
    range: [low, high],
    left_out: {
      commits: new Set(outside.map(([position]) => position)).size,
      value: outside.reduce((farthest, [, value]) => distance(value) > distance(farthest) ? value : farthest, outside[0][1]),
    },
  };
};
