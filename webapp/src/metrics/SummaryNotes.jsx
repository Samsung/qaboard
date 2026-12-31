// What the Summary (MetricsSummary, metrics.jsx) says about its numbers. A line above them only for what changes how to read
// them: which runs they count, and that they mix parameters. How to set metrics up is a hover away: readers rarely own the code.
import { Button, Icon, Intent, PopoverNext, SegmentedControl, Switch } from "@blueprintjs/core";

import { useSiteConfig } from "../hooks/server";
import { aggregation_name } from "../utils/compare";
import { plural } from "../utils/plural";
import { started_from_code } from "../viewers/runView";
import { direction_glyph } from "./metricsTable/stats";
import { analyze, is_tuning } from "../components/tuning/analysis";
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
  const name = aggregation ? aggregation_name(aggregation) : 'numbers';
  const what = `${name.charAt(0).toUpperCase()}${name.slice(1)}`;
  return <p className={styles.line}>
    <span>{what} over {mixed.length === 1 ? `${mixed[0].sets} parameter sets` : 'several parameter sets'}{sides.length > 1 && ` (${mixed.map(({ label, sets }) => mixed.length === 1 ? label : `${label}: ${sets}`).join(', ')})`}</span>
    {!!onCompare && <Button size="small" variant="minimal" intent={Intent.PRIMARY} text="Compare them" onClick={onCompare}/>}
  </p>;
};

// Which runs, per result that has some ({ label, count }): ["2 runs of main", ""], ["3 runs", " (2 of main, 1 of new)"]
const runs_of = (sides, noun) => {
  const total = plural(sides.reduce((sum, { count }) => sum + count, 0), noun);
  return sides.length === 1 ? [`${total} of ${sides[0].label}`, ''] : [total, ` (${sides.map(({ label, count }) => `${count} of ${label}`).join(', ')})`];
};

// Whether the numbers count the runs that failed, with the metrics they sent before. Only when some did.
// failed: [{ label, count }], per result that has some
export const FailedRuns = ({ failed, counts, onChange }) => {
  const [runs, which] = runs_of(failed, 'failed run');
  return <span>
    {!!onChange && <Switch inline className={styles.switch} checked={counts} onChange={e => onChange(e.currentTarget.checked)} label="Count failed runs"/>}
    <span className={counts ? undefined : styles.counted} title={counts ? "With the metrics they sent before failing" : "What a run sent before failing isn't its result"}>
      {counts && <><Icon icon="warning-sign" size={12} className={styles.warning}/>{" "}</>}
      {counts ? `Includes ${runs}${which}` : `${runs} left out${which}`}
    </span>
  </span>;
};

// The runs whose region was redrawn since the reference ran, or that didn't get the same annotations: the same code would give other numbers
export const NotComparable = ({ count, reference_label }) => count > 0 && <span className={styles.counted}
  title={`They didn't get the same annotations as in ${reference_label}, so the same code would give other numbers: someone changed them since, or their batch asks for others. Each run says which.`}>
  {plural(count, 'run')} not compared: other annotations
</span>;

// Which runs the numbers count: the new ones and the reference's matched with them, or all of them. Only when it matters:
// some have no match. It says which, whatever people pick.
// not_matched: [{ label, count }], per reference that has some. nb_new_alone: how many new runs aren't compared.
// can_choose: there's a choice even if both are empty, as some runs aren't comparable (NotComparable)
export const CountedRuns = ({ not_matched, nb_new_alone, new_label, reference_label, counts_all, can_choose = false, onChange }) => {
  const alone = [...not_matched, ...(nb_new_alone > 0 ? [{ label: new_label, count: nb_new_alone }] : [])];
  if (alone.length === 0 && !can_choose) return null;
  const [runs, which] = alone.length > 0 ? runs_of(alone, 'run') : [];
  const why = [not_matched.length > 0 && `Some of the reference's runs match none of ${new_label}.`, nb_new_alone > 0 && `Some of ${new_label}'s have no match in ${reference_label}.`,
    counts_all && 'Part of the change can come from them.'].filter(Boolean).join(' ');
  return <>
    <SegmentedControl
      size="small"
      aria-label={nb_new_alone > 0 || alone.length === 0 ? "Runs to count" : alone.length === 1 ? `Runs of ${alone[0].label} to count` : "Runs of the references to count"}
      value={counts_all ? 'all' : 'matched'}
      onValueChange={value => onChange(value === 'all')}
      options={[{ value: 'matched', label: 'Matched runs' }, { value: 'all', label: 'All runs' }]}
    />
    {!!runs && <span className={styles.counted} title={why}>{counts_all ? `Includes ${runs} without a match${which}` : `${runs} left out${which}`}</span>}
  </>;
};
