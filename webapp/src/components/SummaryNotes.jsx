// What the Summary (MetricsSummary, metrics.jsx) says about its numbers. A line above them only for what changes how to read
// them: which runs they count, and that they mix parameters. How to set metrics up is a hover away: readers rarely own the code.
import { Button, Icon, Intent, PopoverNext, SegmentedControl } from "@blueprintjs/core";

import { useSiteConfig } from "../hooks";
import { is_number } from "../utils/compare";
import { plural } from "../utils/plural";
import { started_from_code } from "../viewers/runView";
import { direction_glyph } from "./metricsTable/stats";
import { analyze, is_tuning } from "./tuning/analysis";
import styles from "./SummaryNotes.module.css";

const Hint = ({ children, className = '', ...button }) => <PopoverNext interactionKind="hover" placement="top" hoverOpenDelay={150} content={<div className={styles.hint}>{children}</div>}>
  <Button size="small" variant="minimal" className={`${styles.muted} ${className}`} {...button}/>
</PopoverNext>;

const DocsLink = ({ page, children }) => {
  const { docs_root } = useSiteConfig();
  return <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/computing-quantitative-metrics#${page}`}>{children}</a>;
};

// The metrics' selector, and why these ones when the project didn't choose any. count: how many QA-Board chose, 0 when it didn't
export const ChosenMetrics = ({ count, has_reference, children }) => <div className={styles.metrics}>
  {children}
  {count > 0 && <Hint icon="info-sign" aria-label="Why these metrics?">
    {has_reference
      ? `By default, the ${count} metrics to look at first: those with targets, those that say which way is better, then those that changed the most.`
      : `By default, the first ${plural(count, 'metric')}.`}{" "}
    To choose them for everyone, mark them with <code>key=True</code>, or star them in Admin → Quality.{" "}
    <DocsLink page="choosing-the-metrics-shown-by-default">Learn more</DocsLink>
  </Hint>}
</div>;

// Next to a metric's name when nobody said which way is better, like in the tables' headers: "?", or "↓?" for a guess
export const MetricName = ({ metric, children }) => <div className={styles.name}>
  <span>{children}</span>
  {metric.smaller_is_better === null
    ? <Hint className={styles.glyph} text={direction_glyph(metric)} aria-label={`${metric.label}: higher or lower is better?`}>
      Higher or lower is better? QA-Board doesn't know, so changes have neutral colors. <DocsLink page="declaring-metrics">Declare it</DocsLink> where your code computes it.
    </Hint>
    : metric.direction_guessed && <Hint className={styles.glyph} text={direction_glyph(metric)} aria-label={`${metric.label}: a guess that ${metric.smaller_is_better ? 'lower' : 'higher'} is better`}>
      {metric.smaller_is_better ? 'Lower' : 'Higher'} is better: QA-Board guesses it from the metric's name. If it's wrong, <DocsLink page="declaring-metrics">declare it</DocsLink>, or say it in Admin → Quality.
    </Hint>}
</div>;

// How many parameter sets these runs tried, 0 when it's not worth a word. Runs started from code: trying others is their point
export const parameter_sets = outputs => {
  if (outputs.every(started_from_code)) return 0;
  const analysis = analyze(outputs);
  return is_tuning(analysis) ? analysis.sets.length : 0;
};

// One number for several parameter sets says little about each.
// sides: [{ label, sets }], onCompare(): opens what compares them, when nothing else on the page offers it
export const MixedParameters = ({ aggregation, sides, onCompare }) => {
  const mixed = sides.filter(({ sets }) => sets > 0);
  if (mixed.length === 0) return null;
  const what = aggregation ? `${aggregation.charAt(0).toUpperCase()}${aggregation.slice(1)}` : 'Numbers';
  return <p className={styles.line}>
    <span>{what} over {mixed.length === 1 ? `${mixed[0].sets} parameter sets` : 'several parameter sets'}{sides.length > 1 && ` (${mixed.map(({ label, sets }) => mixed.length === 1 ? label : `${label}: ${sets}`).join(', ')})`}</span>
    {!!onCompare && <Button size="small" variant="minimal" intent={Intent.PRIMARY} text="Compare them" onClick={onCompare}/>}
  </p>;
};

// Failed runs count in the numbers with the metrics they sent before they failed, like in the quality gate's medians
// sides: [{ label, runs }]
export const FailedRuns = ({ sides, metrics }) => {
  const failed = sides
    .map(({ label, runs }) => ({ label, count: runs.filter(run => run.is_failed && metrics.some(({ key }) => is_number(run.metrics?.[key]))).length }))
    .filter(({ count }) => count > 0);
  if (failed.length === 0) return null;
  const total = failed.reduce((sum, { count }) => sum + count, 0);
  return <p className={styles.line} title="With the metrics they sent before they failed. Filter them out to compare the others.">
    <span><Icon icon="warning-sign" size={12} className={styles.warning}/> Counts {plural(total, 'failed run')}: {failed.map(({ label, count }) => `${count} of ${label}`).join(', ')}</span>
  </p>;
};

// Which of the references' runs the numbers count: those matched with the new ones, or all of them. Only when it matters:
// some reference has runs that no new run matches. It says which, whatever people pick.
// not_matched: [{ label, count }], per reference that has some
export const CountedRuns = ({ not_matched, new_label, counts_all, onChange }) => {
  const one = not_matched.length === 1 ? not_matched[0] : null;
  const runs = plural(not_matched.reduce((sum, { count }) => sum + count, 0), 'run');
  const which = not_matched.map(({ label, count }) => `${count} of ${label}`).join(', ');
  return <div className={styles.line}>
    <SegmentedControl
      size="small"
      aria-label={one ? `Runs of ${one.label} to count` : "Runs of the references to count"}
      value={counts_all ? 'all' : 'matched'}
      onValueChange={value => onChange(value === 'all')}
      options={[{ value: 'matched', label: 'Matched runs' }, { value: 'all', label: 'All runs' }]}
    />
    <span title={`Without a match in ${new_label}: ${which}.${counts_all ? ' Part of the change can come from them.' : ''}`}>
      {counts_all ? `Includes ${runs} without a match` : `${runs} left out`}{!one && ` (${which})`}
    </span>
  </div>;
};
