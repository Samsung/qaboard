// New runs this month against the limit admins set per person (backend/limits.py): on Storage usage → Quotas for
// the signed-in user, and in Admin → Users for each user
import { useQuery } from "@tanstack/react-query";
import { Card, Classes, Colors, Intent, Tag } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { myLimitsQuery } from "./api";
import { Callout, Heading } from "../components/headings";


const WARN_AT = 0.8;
export const runsState = ({ used, limit }) => !limit ? 'unlimited' : used >= limit ? 'over' : used / limit >= WARN_AT ? 'warning' : 'ok';
const colors = { ok: Colors.BLUE3, warning: Colors.ORANGE3, over: Colors.RED3 };
// "January 1", when new runs are accepted again
export const resetsOn = resets_at => {
  const date = DateTime.fromISO(resets_at ?? '', { zone: 'utc' });
  return date.isValid ? date.toFormat('LLLL d') : null;
};

// "812 of 1,000", with a bar. Without a limit, only the count
export const RunsMeter = ({ runs, label = 'New runs this month', style }) => {
  const { used = 0, limit } = runs;
  const state = runsState(runs);
  const text = limit ? `${used.toLocaleString('en')} of ${limit.toLocaleString('en')}` : `${used.toLocaleString('en')} · no limit`;
  return <div style={{ minWidth: 150, ...style }} data-state={state}>
    <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 8, fontVariantNumeric: 'tabular-nums' }}>
      <span><strong>{used.toLocaleString('en')}</strong><span className={Classes.TEXT_MUTED}>{limit ? ` of ${limit.toLocaleString('en')} new runs` : ' new runs · no limit'}</span></span>
      {state === 'over' ? <Tag minimal intent={Intent.DANGER}>Reached</Tag> : state === 'warning' ? <Tag minimal intent={Intent.WARNING}>Nearly reached</Tag> : null}
    </div>
    {limit && <div role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={limit} aria-valuenow={Math.min(used, limit)} aria-valuetext={text}
      style={{ marginTop: 4, height: 8, borderRadius: 4, overflow: 'hidden', background: `var(--qa-border, ${Colors.LIGHT_GRAY3})` }}>
      <div style={{ height: '100%', borderRadius: 4, width: `${Math.min(100, Math.max(used > 0 ? 2 : 0, Math.round(100 * used / limit)))}%`, background: colors[state] }}/>
    </div>}
  </div>;
};

// The signed-in user's: only when a limit applies to them
export const RunsThisMonth = () => {
  const { data } = useQuery(myLimitsQuery);
  const runs = data?.runs;
  if (!runs?.limit) return null;
  const state = runsState(runs);
  const date = resetsOn(runs.resets_at);
  return <Card compact style={{ marginBottom: 12 }} data-testid="runs-this-month">
    <Heading look={5} style={{ marginTop: 0 }}>New runs this month</Heading>
    <RunsMeter runs={runs} style={{ maxWidth: 520 }}/>
    <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '8px 0 0' }}>
      Runs you create in all projects, counted by the account that sends them{runs.counted_for ? '' : ' (yours, and the service accounts of projects you created)'}.
      Runs done again aren't new, and deleting runs gives none back.{date && ` The count starts again on ${date} (UTC).`}
    </p>
    {state !== 'ok' && <Callout compact intent={state === 'over' ? Intent.DANGER : Intent.WARNING} style={{ marginTop: 8 }}>
      {state === 'over' ? 'QA-Board refuses your new runs until the count starts again.' : 'When the limit is reached, QA-Board refuses your new runs until the count starts again.'}{' '}
      To get more, ask QA-Board's administrators.
    </Callout>}
  </Card>;
};
