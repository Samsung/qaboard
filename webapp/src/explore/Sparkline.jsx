// Batches with runs on each of the last 30 days, a bar per day, with what it counts written under it: a line with no
// axis said nothing, and a project used once looked like a flat line with a tick. Colors follow the theme (App.css tokens).
// Hovering gives the total.
const width = 90;
const height = 20;
const days = 30;

export const Sparkline = ({ activity, label = "Batches with runs per day, last 30 days" }) => {
  const values = (activity ?? []).slice(-days);
  const total = values.reduce((a, b) => a + b, 0);
  const title = total ? `${label}: ${total} in total` : `${label}: none`;
  const max = Math.max(1, ...values);
  const step = width / days;
  // the last day on the right, like a timeline
  const offset = days - values.length;
  return <span style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'flex-end', gap: 2, flex: 'none' }} title={title}>
    <svg width={width} height={height} aria-hidden="true">
      <line x1={0} x2={width} y1={height - 0.5} y2={height - 0.5} stroke="var(--qa-border)" strokeWidth={1}/>
      {values.map((n, i) => n > 0 && <rect
        key={i}
        x={(offset + i) * step + 0.5}
        width={Math.max(step - 1, 1)}
        y={height - 1 - Math.max(2, (n / max) * (height - 2))}
        height={Math.max(2, (n / max) * (height - 2))}
        rx={0.5}
        fill="var(--qa-intent-primary)"
      />)}
    </svg>
    <span className="bp6-text-muted" style={{ fontSize: 10, lineHeight: '12px', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
      {total ? `${total} batch${total === 1 ? '' : 'es'} · 30 days` : 'none in 30 days'}
    </span>
  </span>;
};
