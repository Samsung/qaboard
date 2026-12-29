// The metrics that changed and aren't in the Summary
import { Fragment } from "react";
import styled from "styled-components";
import { Classes, Button, Intent } from "@blueprintjs/core";

import { unshown_changes } from "../metricsTable/stats";

// Metrics not shown whose runs changed vs the baseline's: of the result where the most runs got worse
export const hidden_changes_of = (sides, metrics) => {
  const base = sides.find(side => side.is_base);
  const by_metric = new Map();
  for (const side of sides) {
    if (side === base || side.nb_matched === 0) continue;
    // the runs both have
    const pairs = side.runs.map((run, i) => [run, base.runs[i]]).filter(([run, base_run]) => run && base_run);
    for (const change of unshown_changes(pairs.map(([run]) => run), pairs.map(([, base_run]) => base_run), metrics)) {
      const known = by_metric.get(change.metric.key);
      if (!known || (change.worse ?? 0) > (known.worse ?? 0)) by_metric.set(change.metric.key, { ...change, side: side.label });
    }
  }
  return [...by_metric.values()].sort((a, b) => (b.worse ?? 0) - (a.worse ?? 0));
};

// e.g. "4 of 8 runs worse", in the Metrics Diff's words
const change_words = c => {
  const total = c.changed + c.unchanged;
  const runs = count => count < total ? `${count} of ${total} runs` : count === 1 ? 'the run' : `all ${count} runs`;
  if (c.worse > 0) return <span className="worse">{runs(c.worse)} worse</span>;
  if (c.better > 0) return <span className="better">{runs(c.better)} better</span>;
  return `${runs(c.changed)} changed`;
};
const max_hidden_named = 3;
const HiddenChangesNote = styled.p`
  margin: 12px 0 0;
  .name { color: var(--qa-text); }
  .worse { color: var(--qa-text-danger); }
  .better { color: var(--qa-text-success); }
  .bp6-button { vertical-align: baseline; }
`;

// Metrics the Summary doesn't show whose runs changed vs their reference run: worse, or more than 1% either way.
// e.g. "Not shown, but changed: Runtime, 4 runs worse. Show". Nothing when nothing hidden changed.
// changes: unshown_changes(), onShow(keys) adds them to the Summary
export const HiddenChanges = ({ changes, onShow }) => {
  if (changes.length === 0) return null;
  const named = changes.slice(0, max_hidden_named);
  const more = changes.length - named.length;
  return <HiddenChangesNote className={Classes.TEXT_MUTED} title="Counted like the Diff's columns: the runs whose value changed vs their reference run's">
    Not shown, but changed:{' '}
    {named.map((c, i) => <Fragment key={c.metric.key}>
      {i > 0 && ' · '}
      <span className="name">{c.metric.label}</span>, {change_words(c)}{!!c.side && ` in ${c.side}`}
    </Fragment>)}
    {more > 0 && ` · and ${more} more`}{' '}
    <Button
      size="small"
      variant="minimal"
      intent={Intent.PRIMARY}
      text={changes.length === 1 ? "Show it" : "Show them"}
      onClick={() => onShow(changes.map(c => c.metric.key))}
    />
  </HiddenChangesNote>;
};
