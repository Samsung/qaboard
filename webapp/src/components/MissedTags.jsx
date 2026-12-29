// Runs that miss their targets (src/metrics/missed.js), next to failed runs: amber, never red
import { Icon, Intent, Tag } from "@blueprintjs/core";

import { missed_reason_text } from "../attention/text";
import { missed_of, missed_text, nb_missed } from "../metrics/missed";

// How many, where there is room for a word, next to "2 failed"
export const MissedCount = ({ count, style }) => count > 0 && <Tag minimal intent={Intent.WARNING} icon="warning-sign" title={missed_text(count)} style={style}>{count} missed</Tag>;

// How the runs of a batch ended, as an icon: the worst first
export const BatchEndIcon = ({ batch }) => batch.failed_outputs > 0 ? <Icon icon="error" intent={Intent.DANGER}/>
  : nb_missed(batch) > 0 ? <Icon icon="warning-sign" intent={Intent.WARNING}/>
  : <Icon icon="tick-circle" intent={Intent.SUCCESS}/>;

// On a run's row. metrics: metric_info of those shown, to say the values like their columns do
export const MissedTag = ({ output, metrics }) => {
  const missed = missed_of(output);
  if (missed.length === 0) return null;
  const definitions = Object.fromEntries((metrics ?? []).map(metric => [metric.key, metric]));
  return <Tag minimal style={{ marginRight: '5px' }} intent={Intent.WARNING} title={`Misses its targets: ${missed.map(reason => missed_reason_text(reason, definitions)).join(' · ')}`}>Missed</Tag>;
};
