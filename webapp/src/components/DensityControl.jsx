// Comfortable or compact: how lists of commits and batches look. Users choose it above them, or in Settings → Preferences.
import { SegmentedControl, Tooltip } from "@blueprintjs/core";

import { usePrefsStore, useCommitListDensity } from "../stores/prefs";


export const density_options = [
  { value: 'comfortable', label: 'Comfortable', icon: 'list' },
  { value: 'compact', label: 'Compact', icon: 'list-columns' },
];

export const commit_density_help = "Comfortable: a few lines per commit or batch. Compact: one line each, hover for details.";

const DensityControl = ({ label, help, value, onChange }) => <Tooltip content={<div style={{ maxWidth: 320 }}>{help}</div>} placement="left" openOnTargetFocus={false}>
  <SegmentedControl
    aria-label={label}
    size="small"
    options={density_options}
    value={value}
    onValueChange={onChange}
  />
</Tooltip>;

export const CommitListDensityControl = () => {
  const density = useCommitListDensity();
  const setDensity = usePrefsStore(state => state.setCommitListDensity);
  return <DensityControl label="Commit list density" help={commit_density_help} value={density} onChange={setDensity}/>;
};
