// The headline numbers above an admin table, and the bars inside its cells: one hue, the numbers are always written
import { Card, Classes } from "@blueprintjs/core";
import styled from "styled-components";


export const Tiles = styled.div`
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 12px;
  margin-bottom: 20px;
`;

export const Tile = ({ label, value, detail, title }) => <Card compact title={title}>
  <div style={{ fontSize: 24, fontWeight: 600, lineHeight: 1.2 }}>{value}</div>
  <div>{label}</div>
  {detail && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 4 }}>{detail}</div>}
</Card>;

const Track = styled.div`
  height: 6px;
  min-width: 80px;
  margin-top: 3px;
  border-radius: 3px;
  background: var(--qa-border-subtle);
  overflow: hidden;
  > div { height: 100%; border-radius: 3px; background: var(--qa-intent-primary); }
`;

// `value`: from 0 to 1. The children say the number: the bar is only to compare rows at a glance
export const Meter = ({ value, children }) => <div style={{ minWidth: 100 }}>
  <div style={{ fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{children}</div>
  <Track aria-hidden="true"><div style={{ width: `${value > 0 ? Math.max(2, Math.min(100, 100 * value)) : 0}%` }}/></Track>
</div>;

export const NumberCell = ({ children }) => <td style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{children}</td>;
