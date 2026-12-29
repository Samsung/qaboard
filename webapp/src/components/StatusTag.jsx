import { Classes, Icon, Intent, Spinner, Tag } from "@blueprintjs/core";

import { missed_reason_text } from "../attention/text";
import { missed_of } from "../metrics/missed";
import { run_status, why_failed } from "../runs/runStatus";

// A run's status, quiet when it went fine. The same width for all statuses: the names next to it line up.
const status_style = { display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flex: 'none', width: 26 };
const status_icons = {
  failed: <Tag minimal intent={Intent.DANGER} icon="cross" aria-label="Failed"/>,
  running: <Spinner size={12} aria-label="Running"/>,
  pending: <Icon icon="time" size={12} className={Classes.TEXT_MUTED} title="Pending"/>,
  missed: <Icon icon="warning-sign" size={12} intent={Intent.WARNING} title="Misses its targets" style={{ color: "var(--qa-text-warning)" }}/>,
  succeeded: <Icon icon="tick-circle" size={12} intent={Intent.SUCCESS} title="Succeeded"/>,
};
const status_titles = { failed: "Failed", running: "Running", pending: "Pending", succeeded: "Succeeded" };

// available_metrics: how the project's metrics are defined, to say why it misses its targets like the page says values
export const StatusTag = ({ output, style, available_metrics }) => {
  const status = run_status(output);
  const title = status === 'missed'
    ? `Misses its targets: ${missed_of(output).map(reason => missed_reason_text(reason, available_metrics)).join(' · ')}`
    : why_failed(output) ? `Failed: ${why_failed(output)}` : status_titles[status];
  return <span title={title} style={{ ...status_style, ...style }}>{status_icons[status]}</span>;
};
