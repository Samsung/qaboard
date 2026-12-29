// The Metrics' Summary with several results shown: one number per result and metric, over the result's runs.
// Each new run is compared with its own run in each reference (side_runs), like on the cards and in the Metrics table: a
// reference's runs that no new run matches don't count, and one that several match counts as often in the averages: if each
// run of a sweep equals its reference, nothing changed. Once in the totals, that add up (compared_values in utils/compare.js).
// People can count all the runs of the references instead (counts_all): e.g. to know a release's own average. What's said
// of runs one by one, like how many got worse, is always of the runs matched.
import { change_direction, diff_cell, finished_runs, metric_values, misses_target, summary_aggregation, summary_stats } from "../utils/compare";
import { metric_cells, side_runs } from "./sides";
import { is_number } from "../utils/types";

// outputs_new: the finished runs the Summary aggregates (summary_outputs)
// => [{ ...side, runs, counted, nb_matched, nb_others }], runs: for each new run, the side's finished run or undefined.
//    counted: the runs in the numbers, each once: those, or with counts_all all of the side's.
//    failed: the side's failed runs, each once: left out of all these unless count_failed
//    compared: those the averages are over, one per new run that has one. With counts_all, counted.
//    nb_matched: how many new runs have one. nb_others: how many of the side's runs no new run matches
// new_batch: to know the runs matched by new runs we don't count (unmatched_runs)
export const summary_sides = (sides, outputs_new, ref_batch, { counts_all = false, count_failed = false, new_batch } = {}) => {
  const uncounted = uncounted_runs(new_batch, outputs_new);
  const counts = run => count_failed || !run.is_failed;
  const rows = outputs_new.map(output => side_runs(sides, output, ref_batch?.outputs?.[output.reference_id])
    .map(({ output }) => output && !output.is_pending ? output : undefined));
  return sides.map((side, index) => {
    const finished = rows.map(row => row[index]);
    const runs = finished.map(run => run && counts(run) ? run : undefined);
    const matched = runs.filter(Boolean);
    const distinct = new Set(matched);
    const unmatched = side.is_new ? [] : side.is_compared
      ? unmatched_runs(ref_batch, finished, uncounted, new_batch?.reference_of)
      : unmatched_runs(side.batch, finished, uncounted, output => side.find(output).output);
    const others = unmatched.filter(counts);
    const failed = side.is_new
      ? finished_runs(new_batch).filter(run => run.is_failed)
      : [...new Set([...finished, ...(counts_all ? unmatched : [])])].filter(run => run?.is_failed);
    const counted = counts_all ? [...distinct, ...others] : [...distinct];
    return { ...side, runs, counted, failed, compared: counts_all ? counted : matched, nb_matched: matched.length, nb_others: others.length };
  });
};

// The finished runs of a reference that no new run matches. matched: those the runs counted match.
// uncounted: the other new runs, hidden by the filter or not finished. reference_of(output): the run one matches. Those aren't
// missing from the new results: "all the runs" doesn't bring back tests people just filtered out.
export const unmatched_runs = (batch, matched, uncounted = [], reference_of = undefined) => {
  const known = new Set(matched);
  const others = finished_runs(batch).filter(run => !known.has(run));
  if (others.length === 0 || !reference_of) return others;
  const elsewhere = new Set(uncounted.map(reference_of));
  return others.filter(run => !elsewhere.has(run));
};
// The new runs that aren't in the numbers
export const uncounted_runs = (new_batch, outputs_new) => {
  const counted = new Set(outputs_new);
  return Object.values(new_batch?.outputs ?? {}).filter(output => !counted.has(output));
};

// A metric's cells, one per side: metric_cells' (value, is_best, delta, change...), of the aggregated values, with
//   count: how many runs have a value. covered, most, is_partial: for how many of the new runs, the most among the results,
//     and whether it's fewer. An average over fewer runs can't be
//     the best, nor be said better or worse: the runs missing may be the hard ones.
//   worse: how many runs got worse than the baseline's though the number didn't. An average hides them. null: it doesn't
//   misses: how many runs miss the metric's target
export const summary_cells = (sides, metric) => {
  const values = sides.map(side => metric_values(side.counted, metric.key));
  // for how many of the new runs
  const covered = sides.map(side => metric_values(side.runs.filter(Boolean), metric.key).length);
  const most = Math.max(...covered);
  const adds_up = summary_aggregation(metric) === 'sum';
  const aggregated = sides.map((side, i) => ({
    ...side,
    output: { metrics: { [metric.key]: summary_stats(adds_up ? values[i] : metric_values(side.compared, metric.key), [], metric).new_value ?? undefined } },
  }));
  const is_partial = i => covered[i] < most;
  // the best of those with all their runs
  const best = new Set();
  const complete = aggregated.map((_, i) => i).filter(i => !is_partial(i));
  metric_cells(complete.map(i => aggregated[i]), metric).forEach((cell, i) => { if (cell.is_best) best.add(complete[i]); });
  const base = sides.findIndex(side => side.is_base);
  return metric_cells(aggregated, metric).map((cell, i) => {
    const change = cell.change && (is_partial(i) || is_partial(base)) && cell.change !== 'same' ? 'changed' : cell.change;
    return {
      ...cell,
      change,
      is_best: best.has(i),
      count: values[i].length,
      covered: covered[i],
      most,
      is_partial: is_partial(i) && values[i].length > 0,
      worse: change === 'worse' || i === base ? null : nb_worse(sides[i].runs, sides[base].runs, metric) || null,
      misses: values[i].filter(value => misses_target(value, metric)).length,
    };
  });
};

const nb_worse = (runs, base_runs, metric) => runs.filter((run, i) => {
  const value = run?.metrics?.[metric.key], base_value = base_runs[i]?.metrics?.[metric.key];
  return is_number(value) && is_number(base_value) && change_direction(diff_cell(value, base_value, metric), metric) === 'worse';
}).length;

// What the numbers are: "average", or null when the metrics have different ones
export const common_aggregation = metrics => {
  const aggregations = new Set(metrics.map(summary_aggregation));
  return aggregations.size === 1 ? [...aggregations][0] : null;
};
