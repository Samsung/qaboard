// The Summary of one metric
import { Tag, Intent, Tooltip, Icon } from "@blueprintjs/core";

import { plotly_palette } from "../../utils/colors";
import { metric_values, summary_stats, pass_rate, reads_as_percent, compared_values, aggregation_name } from "../../utils/compare";
import { delta_words } from "../../comparison/sides";
import { MetricName } from "../SummaryNotes";
import { MetricHeader } from "../MetricTag";
import { format_metric, percent_formatter, tolerance_text, format_delta, is_direction_unknown, better_when, delta_text, signed, metric_formatter, direction_unknown, change_intent } from "../metricFormat";
import { BoxPlots } from "./BoxPlots";

// e.g. "≥ 32 dB"
const target_words = m => `${m.smaller_is_better ? '≤' : '≥'} ${format_metric(m.target, m)}`;
// e.g. "80% of new's runs meet the target (≤ 10ms)"
const success_words = (success_frac, side, m) =>
  `${percent_formatter.format(100 * success_frac)}% of ${side}'s runs meet the target (${target_words(m)})`;
// e.g. "all 8 meet", "3 of 8 miss"
const success_count = (success_frac, count) => {
  const met = Math.round(success_frac * count);
  if (met === count) return count === 1 ? 'meets' : `all ${count} meet`;
  if (met === 0) return count === 1 ? 'misses' : `all ${count} miss`;
  return `${count - met} of ${count} miss`;
};
export const capitalized = text => text.charAt(0).toUpperCase() + text.slice(1);

// Quiet when the runs meet the target, the expected case; in red with how many miss it otherwise.
// The reference's under it, unless both sides meet it.
const TargetStatus = ({ metric: m, new_pc_good, new_count, ref_pc_good, ref_count, sides }) => {
  const misses = new_pc_good < 1;
  const shows_reference = ref_pc_good !== null && (misses || ref_pc_good < 1);
  return <Tooltip content={<span>
    {success_words(new_pc_good, sides.new, m)}
    {ref_pc_good !== null && <><br/>{success_words(ref_pc_good, sides.reference, m)}</>}
  </span>}>
    <span>
      {misses
        ? <span className="misses"><Icon icon="warning-sign" size={12}/>{capitalized(success_count(new_pc_good, new_count))}</span>
        : <><Icon icon="tick" size={12}/>{capitalized(success_count(new_pc_good, new_count))}</>}
      {' '}{target_words(m)}
      {shows_reference && <span className="other">{sides.reference}: {success_count(ref_pc_good, ref_count)}</span>}
    </span>
  </Tooltip>;
};

// How a value changed vs the baseline's, where several results are compared (metric_cells in src/comparison/sides.js):
// "+4%", colored when better or worse, and in words on hover: which way deltas read depends on the baseline.
// From a baseline's 0, or close to it, the change itself: "+2"
export const BaselineDelta = ({ cell, metric, label, baseline_label, className = 'delta' }) => {
  if (cell.delta_relative === undefined) return null;
  if (!reads_as_percent(cell.delta_relative, metric)) {
    const words = `${label} is ${format_metric(Math.abs(cell.delta), metric)} ${cell.delta > 0 ? 'higher' : 'lower'} than ${baseline_label}, the baseline, which is ${format_metric(cell.value - cell.delta, metric)}`;
    return <span className={`${className} ${cell.change}`} title={words}>
      {cell.delta > 0 ? '+' : ''}{format_metric(cell.delta, metric, { unit: false })}
    </span>;
  }
  const tolerated = cell.tolerated && cell.delta !== 0 ? `, within the tolerance of ${tolerance_text(metric)}` : '';
  return <span className={`${className} ${cell.change}`} title={`${delta_words(label, cell.delta_relative, baseline_label)}${tolerated}`}>
    {cell.delta_relative === 0 ? '=' : format_delta(cell.delta_relative)}
  </span>;
};

// Values that aren't all above 0 have no geometric mean
export const NoGeomean = () => <span title="No geometric mean: some values aren't above 0">–</span>;

// sides: the names and colors of what we compare (useComparison().labels). columns: those of the table, the same on
// every row
// summary: summary_outputs(), counted_ref: the reference's runs to count, each once
export const MetricSummary = ({ metric: m, summary, counted_ref, counts_all, outputs_by_tag, columns, sides, is_new }) => {
  const breakdown_by_tag = outputs_by_tag !== undefined;
  // The runs in the plots and the targets' counts
  const new_values = metric_values(summary.outputs_new, m.key);
  if (new_values.length === 0) return null;
  const ref_values = breakdown_by_tag ? [] : metric_values(counted_ref, m.key);
  // The numbers are over those compared, input by input: the same as GET /api/v1/commit/<sha>/compare, see utils/compare.js
  const compared = breakdown_by_tag || counts_all ? { new_values, ref_values } : compared_values(summary, m);
  const { aggregation: aggregation_, new_value, ref_value, delta, delta_relative, tolerated } = summary_stats(compared.new_values, compared.ref_values, m);
  const aggregation = aggregation_name(aggregation_);
  const new_pc_good = pass_rate(new_values, m), ref_pc_good = pass_rate(ref_values, m);
  const over = count => count < new_values.length ? `${count} of ${runs(new_values.length)}, those with a value in ${sides.reference} too` : runs(count);
  // e.g. 100 tests in 10 runs against 80 in 8: more, neither better nor worse
  const other_runs = aggregation_ === 'sum' && new_values.length !== ref_values.length;
  const runs = count => `${count} run${count === 1 ? '' : 's'}`;
  const { key: _key, ...header } = m;
  const direction = is_direction_unknown(m) ? undefined : better_when(m);

  return (
    <tr>
      <th scope="row" className="metric-name">
        <MetricName metric={m}><MetricHeader condensed {...header} hint={direction}/></MetricName>
        {is_new && <Tooltip content="This commit's code marks it as a key metric. The project's owners haven't chosen it.">
          <Tag minimal round intent={Intent.PRIMARY} style={{ marginLeft: 6 }}>new</Tag>
        </Tooltip>}
      </th>
      {/* oxlint-disable-next-line jsx-a11y/control-has-associated-label -- the value is in the tooltip's target */}
      <td className="new number">
        <Tooltip content={`${m.label}: ${aggregation} ${new_value === null ? `needs values above 0` : `${m.scale * new_value}${m.suffix ?? ''}`} over ${over(compared.new_values.length)}`}>
          <span className="value">{new_value === null ? <NoGeomean/> : format_metric(new_value, m)}</span>
        </Tooltip>
        {columns.aggregation && <span className="aggregation">{aggregation}</span>}
      </td>
      {columns.reference && <>
        <td className="change">
          {/* near 0 a relative change means nothing (0.5 failed tests vs 0): the difference then */}
          {delta !== null && <Tooltip content={[
            `Change of the ${aggregation} vs ${sides.reference}: ${delta === 0 ? 'none' : delta_text(delta, m)}${delta !== 0 && reads_as_percent(delta_relative, m) ? ` (${signed(metric_formatter(100 * delta_relative))}%)` : ''}.`,
            tolerated !== undefined && delta !== 0 && `${tolerated ? 'Within' : 'Over'} the tolerance of ${tolerance_text(m)}.`,
            direction ?? direction_unknown,
            other_runs && `They don't have the same number of runs: ${new_values.length} and ${ref_values.length}.`,
          ].filter(Boolean).join(' ')}>
            <Tag intent={other_runs ? Intent.DEFAULT : change_intent({ delta, delta_relative, tolerated }, m)} minimal round>
              {reads_as_percent(delta_relative, m) ? format_delta(delta_relative) : delta_text(delta, m)}
            </Tag>
          </Tooltip>}
        </td>
        <td className="reference number">
          {ref_values.length > 0 && <Tooltip content={`${sides.reference}'s ${aggregation}: ${ref_value === null ? `needs values above 0` : `${m.scale * ref_value}${m.suffix ?? ''}`} over ${runs(ref_values.length)}`}>
            <span className="value">{ref_value === null ? <NoGeomean/> : format_metric(ref_value, m)}</span>
          </Tooltip>}
          {ref_values.length > 0 && columns.aggregation && <span className="aggregation">{aggregation}</span>}
        </td>
      </>}
      {columns.target && <td className="target">
        {new_pc_good !== null && <TargetStatus
          metric={m}
          new_pc_good={new_pc_good}
          new_count={new_values.length}
          ref_pc_good={ref_pc_good}
          ref_count={ref_values.length}
          sides={sides}
        />}
      </td>}
      <td className="plots">
        {breakdown_by_tag
          // in the colors of the tags' counts
          ? <BoxPlots
            series={Object.values(outputs_by_tag).map(outputs => metric_values(outputs, m.key))}
            metric={m}
            labels={Object.keys(outputs_by_tag).map(tag => `@${tag}`)}
            colors={Object.keys(outputs_by_tag).map((_, i) => plotly_palette(i))}
            show_labels
          />
          : <BoxPlots
            series={ref_values.length > 0 ? [new_values, ref_values] : [new_values]}
            metric={m}
            labels={[sides.new, sides.reference]}
            colors={[sides.colors.new.css, sides.colors.reference.css]}
            show_labels
          />}
      </td>
    </tr>
  );
};
