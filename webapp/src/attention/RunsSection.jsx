// A section of the runs (src/selectors/groups.js): a header that folds it, and stays in view while its runs scroll.
// What reads them on the page: sectionElements.js
import { Icon } from "@blueprintjs/core";

import { attention_kinds, attention_order } from "../selectors/attention";
import { Heading } from "../components/headings";
import { attention_text } from "./text";
import { KindDot } from "./Reason";
import "./attention.css";

// What the header says about the runs under it. By what changed: the largest change, so that people can tell without
// unfolding it. Else how many runs need a look.
const Hint = ({ section, attention, available_metrics, reference }) => {
  const of = section.ids.map(id => attention[id]).filter(Boolean);
  if (section.kind) {
    const largest = of.reduce((max, a) => a.change && a.kind === section.kind && (!max || a.change.size > max.change.size) ? a : max, null);
    const known = of.filter(a => a.like_reference).length;
    if (section.kind === 'failed' && known > 0) return `${known === of.length ? 'all' : known} fail in ${reference} too`;
    if (section.kind === 'missed') return known > 0 ? `${known === of.length ? 'all' : known} in ${reference} too` : null;
    if (!largest || of.length < 2) return null;
    // with its %: that's what makes it the largest, another run may have more dB
    const { text, detail } = attention_text({ ...largest, others: [], missed: null }, available_metrics);
    return `largest: ${text}${detail && ` (${detail})`}`;
  }
  const counts = attention_order.map(kind => [kind, of.filter(a => a.kind === kind).length]).filter(([, count]) => count > 0);
  return <span className="qa-kind-counts">
    {counts.map(([kind, count]) => <span key={kind} className="qa-kind qa-kind-count" data-kind={kind} title={`${count} ${attention_kinds[kind].label.toLowerCase()}`}>
      <KindDot/>{count}<span className="qa-sr-only"> {attention_kinds[kind].label.toLowerCase()}</span>
    </span>)}
  </span>;
};

// versus: "new vs main", when the page shows other results too
const of_change = new Set(['regressed', 'improved', 'changed', 'small', 'same']);
// position: where people are among its runs, and buttons to go through them (SectionPosition), when it's unfolded
// joined: folded after another folded one, they read as a list
export const RunsSectionHeader = ({ section, folded, onFold, attention, available_metrics, reference, versus, position, joined = false }) => <>
  {/* where the section starts, wherever its header is */}
  <div className="qa-runs-section-start" data-joined={joined ? '' : undefined}/>
  <Heading look={5} className="qa-kind qa-runs-section-header" data-kind={section.kind ?? undefined} data-folded={folded ? '' : undefined}>
    <button type="button" className="qa-runs-section-toggle" aria-expanded={!folded} onClick={() => onFold(!folded)}>
      <Icon icon="chevron-right" size={14} className="qa-runs-section-chevron"/>
      {section.kind && <KindDot/>}
      <span className="qa-runs-section-label">{section.label}</span>
      <span className="qa-runs-section-count">{section.ids.length}</span>
      <span className="qa-runs-section-hint">{!!versus && section.kind && of_change.has(section.kind) && `${versus} · `}<Hint {...{ section, attention, available_metrics, reference }}/></span>
    </button>
    {!folded && position}
  </Heading>
</>;

// ...with its runs, as tiles or rows. The cards are after the headers in one list: they stay when the sections change
export const RunsSection = ({ children, ...props }) => (
  <section
    className="qa-kind qa-runs-section"
    data-kind={props.section.kind ?? undefined}
    data-folded={props.folded ? '' : undefined}
    aria-label={`${props.section.label}: ${props.section.ids.length} run${props.section.ids.length === 1 ? '' : 's'}`}
  >
    <RunsSectionHeader {...props}/>
    {!props.folded && <div className="qa-runs-cards">{children}</div>}
  </section>
);
