// What the tiles and the rows show of a run
import { attention_text } from "../attention/text";
import { KindDot } from "../attention/Reason";
import { useIsCurrentRun, useIsCursor } from "../routing/currentRun";
import { ref } from "../publicIds";
import { runLabel, useRunNameShown } from "../components/runNames";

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

// Why the run is where it is: "● PSNR -1.8 dB". in_kind: its section says the kind already ("Regressed").
// more: with what else changed
export const Why = ({ output, attention, available_metrics, reference, in_kind, more = false, className }) => {
  if (!attention) return <span id={reason_id(output)} className={className}/>;
  const { label, text, more: others } = attention_text(attention, available_metrics, reference);
  const says_label = !in_kind || !text;
  return <span id={reason_id(output)} className={className} data-testid="run-why">
    <KindDot/>
    <span>
      {says_label ? <span data-label>{label}</span> : <span className="qa-sr-only">{label}: </span>}
      {text && <>{says_label && ' '}{text}</>}
      {more && others && <span data-more> {others}</span>}
    </span>
  </span>;
};
