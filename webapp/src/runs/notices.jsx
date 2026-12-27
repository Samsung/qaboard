// What the Runs page can't do as people expect, said where they look for it: a link that doesn't carry their selection,
// a filter on a metric
import { Button, Classes, Icon, Intent } from "@blueprintjs/core";

import { Callout } from "../components/headings";
import { compared_names } from "./table";
import { updateRuns } from "./state";

const WORDS = { selected: 'ticked', hidden: 'hidden' };
// "512 runs ticked and 430 hidden", null without any
const counts_text = counts => {
  const [first, second] = Object.keys(WORDS).filter(key => counts[key] > 0).map(key => ({ count: counts[key], word: WORDS[key] }));
  if (!first) return null;
  const number = count => count.toLocaleString('en-US');
  return `${number(first.count)} run${first.count === 1 ? '' : 's'} ${first.word}${second ? ` and ${number(second.count)} ${second.word}` : ''}`;
};

// state: runs_state()
export const LinkNotice = ({ state: { not_in_link, lost } }) => {
  const lost_text = counts_text(lost);
  if (lost_text) return <Callout icon="link" intent={Intent.WARNING} style={{ marginBottom: 12 }} title="This link doesn't say which runs were chosen">
    <p>The page had {lost_text}, too many for a link: only the tab where they were chosen has them. You see every run that matches the filters.</p>
    <Button text="OK" onClick={() => updateRuns(Object.fromEntries(Object.keys(WORDS).filter(key => lost[key] > 0).map(key => [key, []])))}/>
  </Callout>;
  const text = counts_text(not_in_link);
  return text && <p role="note" className={Classes.TEXT_MUTED} style={{ marginBottom: 8 }}>
    <Icon icon="link" size={12}/> A link to this page won't have the {text}: they are too many. To share them, filter the runs instead.
  </p>;
};

// Why a filter like "val/mAP>0.5" finds nothing. metric_keys: the metrics the page knows about
export const MetricFilterHint = ({ q, metric_keys = [] }) => {
  const names = compared_names(q);
  if (names.length === 0) return null;
  const metric = names.find(name => metric_keys.some(key => key.toLowerCase() === name.toLowerCase()));
  return <p>
    {metric ? <><code>{metric}</code> is a metric: filters only read parameters.</> : <>Filters only read parameters, not metrics: nothing has a parameter that matches <code>{names[0]}</code>.</>}
    {" "}To find the best runs, clear the filter and click the title of the metric&apos;s column.
  </p>;
};
