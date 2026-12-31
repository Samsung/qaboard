// Why a run is where it is, on its card: "● Regressed PSNR -1.8 dB  also worse: Halo +4 pts". It only says what the card and
// the page don't show already: its metrics' tags have their change, its section its kind. So most cards have none.
import { attention_text } from "./text";
import "./attention.css";

// The color and shape of what changed. Decorative: a word next to it says the same
export const KindDot = () => <span className="qa-kind-dot" aria-hidden/>;

// The run's tag says that its area was redrawn, or is another one, or that its annotations changed.
// Runs where nothing changed, or almost, don't need a reason: their metrics are there, without a color. "Same metrics" would
// also be about the metrics that decide only, next to others that changed.
const quiet = new Set(['same', 'small', 'area', 'annotations', 'unmatched', 'uncompared', 'pending']);

// in_kind: its section says the kind ("Regressed").
// shown_metrics: a Set of the metrics whose change the card's tags show, on the same line.
// versus: "new vs main", when the page shows other results too: the card's changes may be relative to another one
export const Reason = ({ attention, available_metrics, reference, versus, in_kind = false, shown_metrics }) => {
  if (!attention || quiet.has(attention.kind) || (attention.kind === 'failed' && !attention.like_reference)) return null;
  const { label, text, more } = attention_text(attention, available_metrics, reference, shown_metrics);
  // fixed runs are among the improved ones
  const says_label = !in_kind || attention.fixed && attention.kind === 'improved';
  if (!says_label && !text && !more) return null;
  return <span className={`qa-kind qa-reason ${shown_metrics ? 'is-inline' : ''}`} data-kind={attention.kind} data-testid="run-reason">
    <KindDot/>
    {says_label ? <span className="qa-reason-label">{label}</span> : <span className="qa-sr-only">{label}: </span>}
    {!!versus && !!attention.change && <span className="qa-reason-detail">{versus}:</span>}
    {text && <span>{text}</span>}
    {more && <span className="qa-reason-detail">{more}</span>}
  </span>;
};
