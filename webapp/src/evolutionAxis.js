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
