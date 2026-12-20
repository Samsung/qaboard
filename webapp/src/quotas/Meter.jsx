// How full a storage quota is, and typing sizes
import { Classes, Colors, ControlGroup, HTMLSelect, Icon, InputGroup, Intent, Tag } from "@blueprintjs/core";
import styled from "styled-components";

import { formatBytes } from "../storage/format";


// Decimal units, like the rest of Storage usage
export const units = { MB: 1000 ** 2, GB: 1000 ** 3, TB: 1000 ** 4 };
export const toSize = bytes => {
  if (bytes === null || bytes === undefined) return { value: '', unit: 'GB' };
  const unit = bytes >= units.TB && bytes % (units.TB / 10) === 0 ? 'TB' : bytes >= units.GB || bytes === 0 ? 'GB' : 'MB';
  return { value: String(Number((bytes / units[unit]).toFixed(3))), unit };
};
// null when it isn't a size
export const toBytes = ({ value, unit }) => {
  const number = Number(String(value).trim().replace(',', '.'));
  return String(value).trim() === '' || !Number.isFinite(number) || number < 0 ? null : Math.round(number * units[unit]);
};

export const SizeInput = ({ size, onChange, label, autoFocus, disabled, id }) => <ControlGroup>
  <InputGroup id={id} aria-label={label} value={size.value} onChange={e => onChange({ ...size, value: e.target.value })} inputMode="decimal" placeholder="e.g. 500"
    autoFocus={autoFocus} disabled={disabled} style={{ width: 120 }} intent={size.value !== '' && toBytes(size) === null ? Intent.DANGER : Intent.NONE}/>
  <HTMLSelect aria-label={`${label}: unit`} value={size.unit} onChange={e => onChange({ ...size, unit: e.target.value })} options={Object.keys(units)} disabled={disabled}/>
</ControlGroup>;

export const state_words = { warning: 'Nearly full', over: 'Full' };
const state_colors = { ok: Colors.BLUE3, warning: Colors.ORANGE3, over: Colors.RED3 };
const state_intents = { warning: Intent.WARNING, over: Intent.DANGER };

const Track = styled.div`
  height: 8px;
  border-radius: 4px;
  background: var(--qa-border, ${Colors.LIGHT_GRAY3});
  overflow: hidden;
  min-width: 80px;
  > div {
    height: 100%;
    border-radius: 4px;
  }
`;

export const percent = meter => meter.ratio === null || meter.ratio === undefined ? null
  : meter.ratio > 0 && meter.ratio < 0.01 ? '<1%' : `${Math.round(100 * meter.ratio)}%`;

export const limitText = meter => meter.limit === null || meter.limit === undefined ? 'No limit' : formatBytes(meter.limit);

// "48.2 GB of 50 GB", with a bar. Without a limit, only what is used.
export const QuotaMeter = ({ meter, label, style }) => {
  const limited = meter.limit !== null && meter.limit !== undefined;
  const text = limited ? `${formatBytes(meter.used)} of ${formatBytes(meter.limit)}` : `${formatBytes(meter.used)} · no limit`;
  return <div style={{ minWidth: 150, ...style }} data-state={meter.state}>
    <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 8, fontVariantNumeric: 'tabular-nums' }}>
      <span><strong>{formatBytes(meter.used)}</strong>{limited ? <span className={Classes.TEXT_MUTED}> of {formatBytes(meter.limit)}</span> : <span className={Classes.TEXT_MUTED}> · no limit</span>}</span>
      {state_words[meter.state]
        ? <Tag minimal intent={state_intents[meter.state]} icon={<Icon icon={meter.state === 'over' ? 'error' : 'warning-sign'} size={12}/>}>{state_words[meter.state]}</Tag>
        : limited && <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>{percent(meter)}</span>}
    </div>
    {limited && <Track role="meter" aria-label={label ?? 'Storage quota'} aria-valuemin={0} aria-valuemax={meter.limit} aria-valuenow={Math.min(meter.used, meter.limit)} aria-valuetext={text} style={{ marginTop: 4 }}>
      <div style={{ width: `${Math.min(100, Math.max(meter.used > 0 ? 2 : 0, Math.round(100 * (meter.ratio ?? 0))))}%`, background: state_colors[meter.state] ?? state_colors.ok }}/>
    </Track>}
  </div>;
};

export const place_names = { server: "QA-Board's storage", bucket: "The project's bucket" };

// "$11.50 / month": an estimate, storage only
export const formatCost = (monthly, currency) => {
  if (monthly === null || monthly === undefined) return null;
  const amount = monthly >= 100 ? Math.round(monthly).toLocaleString('en-US') : monthly.toFixed(2);
  return `≈ ${amount} ${currency} / month`;
};
