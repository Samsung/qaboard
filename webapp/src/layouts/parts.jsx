// What the tiles, the rows and the sheet show of a run
import { attention_text } from "../attention/text";
import { KindDot } from "../attention/Reason";
import { useIsCurrentRun, useIsCursor } from "../routing/currentRun";
import { ref } from "../publicIds";
import { runLabel, useRunNameShown } from "../components/runNames";
import { why_failed } from "../runs/runStatus";
import styles from "./layouts.module.css";

const reason_id = output => `run-reason-${output.id}`;

// What keyboards and screen readers open the run with. One of the list is a stop of the Tab key: the arrows go to the
// others (metricsTable/openRuns.jsx)
export const OpenButton = ({ output, className, children }) => {
  const run = ref(output);
  const is_current = useIsCurrentRun(run);
  const is_cursor = useIsCursor(run);
  const name = runLabel(output, useRunNameShown(output));
  return <button
    type="button"
    className={className}
    data-open-run
    tabIndex={is_cursor ? 0 : -1}
    aria-label={`Open the outputs of ${name}`}
    aria-describedby={reason_id(output)}
    aria-expanded={is_current}
    aria-controls={is_current ? 'run-pane' : undefined}
  >{children}</button>;
};

// Kinds that metrics say by themselves: their change, with its sign and color. "Same metrics" is what no color says
const said_by_metrics = new Set(['regressed', 'changed', 'improved', 'small', 'same']);

// Why the run is where it is, when what's next to it doesn't say it: "▲ PSNR 28 dB, target ≥ 30 dB", "◆ Out of memory".
// Screen readers always hear all of it.
// in_kind: its section says the kind already ("Regressed"). more: with what else changed.
// shown: a Set of the metrics that show next to it, with their change
export const Why = ({ output, attention, available_metrics, reference, in_kind, more = false, shown, className }) => {
  if (!attention) return <span id={reason_id(output)} className={className}/>;
  const { kind } = attention;
  const { label, text: whole } = attention_text(attention, available_metrics, reference);
  const { text, more: others } = attention_text(attention, available_metrics, reference, shown);
  const failure = kind === 'failed' ? why_failed(output) : undefined;
  // small changes and none: nobody has to read about them
  const details = more && kind !== 'small' ? others : '';
  const says_text = [failure, text].filter(Boolean).join(' · ');
  const says_label = !in_kind && !(said_by_metrics.has(kind) && !attention.fixed);
  const is_said = !says_label && !says_text && !details;
  return <span id={reason_id(output)} className={className} data-testid="run-why">
    {!is_said && <KindDot/>}
    <span className={is_said ? 'qa-sr-only' : undefined} title={failure}>
      {says_label ? <span data-label>{label}</span> : <span className="qa-sr-only">{label}{(whole || says_text) && ': '}</span>}
      {whole && !text && <span className="qa-sr-only">{whole}</span>}
      {says_text && <>{says_label && ' '}{says_text}</>}
      {details && <span data-more>{(says_label || says_text) && ' '}{details}</span>}
    </span>
  </span>;
};

// A run's metrics (run_metrics): a line each with how it changed, or when nothing did, their values on one muted line
export const RunMetrics = ({ cells, quiet, decides, className = '' }) => {
  if (cells.length === 0) return null;
  if (quiet) return <span className={`${styles.values} ${className}`} title={cells.map(([, { title }]) => title).join('\n')} data-testid="run-metrics">
    {cells.map(([metric, cell]) => <span key={metric.key}>
      {metric.short_label} <span data-value data-misses={cell.misses || undefined}>{cell.value}</span>{cell.change !== null && cell.change !== '=' && ` ${cell.change}`}
    </span>)}
  </span>;
  return <dl className={`${styles.facts} ${className}`} data-testid="run-metrics">
    {cells.map(([metric, cell]) => <div key={metric.key} title={cell.title} data-decides={metric.key === decides || undefined}>
      <dt>{metric.short_label}</dt>
      <dd data-value data-misses={cell.misses || undefined}>{cell.value}</dd>
      <dd data-change data-tone={cell.tone ?? undefined}>{cell.change}</dd>
    </div>)}
  </dl>;
};
