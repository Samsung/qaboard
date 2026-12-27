// Why a run is where it is: "● Regressed PSNR -1.8 dB  also worse: Halo +4 pts". The card's metrics say by how many %. Runs where nothing changed say it
// with a pale dot. Nothing when their card says it: runs that failed, or without a reference run.
import { attention_text } from "./text";
import "./attention.css";

// The color and shape of what changed. Decorative: a word next to it says the same
export const KindDot = () => <span className="qa-kind-dot" aria-hidden/>;

const quiet = new Set(['unmatched', 'uncompared', 'pending']);

// versus: "new vs main", when the page shows other results too: the card's changes may be relative to another one
export const Reason = ({ attention, available_metrics, reference, versus }) => {
  if (!attention || quiet.has(attention.kind) || (attention.kind === 'failed' && !attention.like_reference)) return null;
  const { label, text, more } = attention_text(attention, available_metrics, reference);
  return <div className="qa-kind qa-reason" data-kind={attention.kind} data-testid="run-reason">
    <KindDot/>
    <span className="qa-reason-label">{label}</span>
    {!!versus && !!attention.change && <span className="qa-reason-detail">{versus}:</span>}
    {text && <span>{text}</span>}
    {more && <span className="qa-reason-detail">{more}</span>}
  </div>;
};
