// Small SVG charts: curves of new and reference (outputs compared by their format), a metric over commits
import { useLayoutEffect, useRef, useState } from "react";

import { ask, openLink } from "./host";
import { change, number, quoted, text } from "./format";

const HEIGHT = 170;
const PAD = { l: 46, r: 8, t: 8, b: 18 };

function useWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(320);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(120, Math.round(entry.contentRect.width))));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

const finite = value => typeof value === "number" && isFinite(value);
// a range that isn't empty
const spread = (lo, hi) => lo === hi ? [lo - (Math.abs(lo) * 0.05 || 1), hi + (Math.abs(hi) * 0.05 || 1)] : [lo, hi];

const Grid = ({ width, y, ticks }) => ticks.map(tick => <g key={tick}>
  <line x1={PAD.l} x2={width - PAD.r} y1={y(tick)} y2={y(tick)} stroke="var(--qa-border)" strokeWidth={1}/>
  <text x={PAD.l - 4} y={y(tick) + 4} textAnchor="end" fontSize={10} fill="var(--qa-fg2)">{number(tick)}</text>
</g>);

const path = (points, x, y) => points.map((p, k) => `${k ? "L" : "M"}${x(p[0])},${y(p[1])}`).join("");

// chart: { name, new: [[x, y]...], reference }
export function Curves({ chart }) {
  const [ref, width] = useWidth();
  const points = curve => (Array.isArray(curve) ? curve : []).filter(p => Array.isArray(p) && finite(p[0]) && finite(p[1]));
  const now = points(chart.new), reference = points(chart.reference);
  const all = [...now, ...reference];
  const [x0, x1] = spread(Math.min(...all.map(p => p[0])), Math.max(...all.map(p => p[0])));
  const [y0, y1] = spread(Math.min(...all.map(p => p[1])), Math.max(...all.map(p => p[1])));
  const x = v => PAD.l + (v - x0) / (x1 - x0) * (width - PAD.l - PAD.r);
  const y = v => PAD.t + (1 - (v - y0) / (y1 - y0)) * (HEIGHT - PAD.t - PAD.b);
  return <div className="qa-chart" ref={ref}>
    <strong>{text(chart.name)}</strong>
    <span className="qa-legend"><span>new</span>{reference.length > 0 && <span className="qa-legend-ref">reference</span>}</span>
    {all.length === 0 ? <div className="qa-empty">No values</div> : <svg role="img" aria-label={text(chart.name)} viewBox={`0 0 ${width} ${HEIGHT}`}>
      <Grid width={width} y={y} ticks={[y0, (y0 + y1) / 2, y1]}/>
      <text x={x(x0)} y={HEIGHT - 2} textAnchor="start" fontSize={10} fill="var(--qa-fg2)">{number(x0)}</text>
      <text x={x(x1)} y={HEIGHT - 2} textAnchor="end" fontSize={10} fill="var(--qa-fg2)">{number(x1)}</text>
      {/* the reference under the new curve */}
      {reference.length > 0 && <path d={path(reference, x, y)} fill="none" stroke="var(--qa-fg2)" strokeWidth={1.6} strokeDasharray="4 3"/>}
      {now.length > 0 && <path d={path(now, x, y)} fill="none" stroke="var(--qa-accent)" strokeWidth={1.6}/>}
    </svg>}
  </div>;
}

// A metric over commits (its average over the runs, or its own aggregation): the biggest steps the wrong way in red; a click opens the commit, shift-click asks why
export function History({ series, points, data }) {
  const [ref, width] = useWidth();
  const [hovered, setHovered] = useState(null);
  const values = points.map((p, i) => ({ i, p, v: p?.values?.[series.metric] })).filter(d => finite(d.v));
  const steps = Array.isArray(series.worst_steps) ? series.worst_steps : [];
  const step_of = commit => [...steps, ...(Array.isArray(series.best_steps) ? series.best_steps : [])].find(s => s.commit === commit);
  let lo = Math.min(...values.map(d => d.v)), hi = Math.max(...values.map(d => d.v));
  if (finite(series.target)) { lo = Math.min(lo, series.target); hi = Math.max(hi, series.target); }
  [lo, hi] = spread(lo, hi);
  const margin = (hi - lo) * 0.08;
  lo -= margin; hi += margin;
  const x = i => PAD.l + (points.length === 1 ? 0.5 : i / (points.length - 1)) * (width - PAD.l - PAD.r);
  const y = v => PAD.t + (1 - (v - lo) / (hi - lo)) * (HEIGHT - PAD.t - PAD.b);
  const why = d => `Why did the metric ${quoted(series.metric)} change at commit ${quoted(d.p.commit)} in the project ${quoted(data.project)}? Use compare with reference ${step_of(d.p.commit) ? quoted(step_of(d.p.commit).from_commit) : "the commit before it"}.`;
  const worst = steps[0];
  const tip = hovered !== null && values.find(d => d.i === hovered);
  const tip_step = tip && steps.find(s => s.commit === tip.p.commit);
  return <div className="qa-chart" ref={ref}>
    <div className="qa-row qa-spread"><strong>{text(series.metric)}</strong>
      <span className="qa-muted">{series.smaller_is_better === true ? "lower is better" : series.smaller_is_better === false ? "higher is better" : ""}{series.direction_guessed === true && " (a guess)"}</span></div>
    {values.length === 0 ? <div className="qa-empty">No values</div> : <svg role="img" aria-label={`${text(series.metric)} over commits`} viewBox={`0 0 ${width} ${HEIGHT}`}>
      <Grid width={width} y={y} ticks={[lo, (lo + hi) / 2, hi]}/>
      {finite(series.target) && <line x1={PAD.l} x2={width - PAD.r} y1={y(series.target)} y2={y(series.target)} stroke="var(--qa-accent)" strokeDasharray="4 3" strokeWidth={1}/>}
      <path d={path(values.map(d => [d.i, d.v]), x, y)} fill="none" stroke="var(--qa-accent)" strokeWidth={1.8}/>
      {values.map(d => {
        const bad = steps.some(s => s.commit === d.p.commit);
        return <circle key={d.i} cx={x(d.i)} cy={y(d.v)} r={bad ? 5 : 3} fill={bad ? "var(--qa-worse)" : "var(--qa-accent)"} stroke="var(--qa-bg)" strokeWidth={1.5}
          style={{ cursor: "pointer" }} onMouseEnter={() => setHovered(d.i)} onMouseLeave={() => setHovered(null)}
          onClick={event => event.shiftKey ? ask(why(d)) : openLink(d.p.url)}/>;
      })}
    </svg>}
    {/* on the side of the point with room, so that it doesn't hide it */}
    {tip && <div className="qa-tip" style={{ top: Math.max(0, y(tip.v) + 14), ...(x(tip.i) > width / 2 ? { right: width - x(tip.i) + 14 } : { left: x(tip.i) + 14 }) }}>
      <strong>{number(tip.v, series.suffix, series.scale)}</strong> · {text(tip.p.commit).slice(0, 8)} · {text(tip.p.date).slice(0, 10)}<br/>
      {text(tip.p.message)}
      {tip_step && <><br/><span className="qa-worse">{change(tip_step.delta_relative)} vs the commit before</span></>}
      <br/><span className="qa-muted">click: open · shift-click: ask why</span>
    </div>}
    {worst && <div className="qa-row"><button type="button" className="qa-button" title="The biggest step the wrong way, in red"
      onClick={() => ask(`Why did the metric ${quoted(series.metric)} change at commit ${quoted(worst.commit)} in the project ${quoted(data.project)}? Use compare with reference ${quoted(worst.from_commit)} and label ${quoted(data.label)}.`)}>
      Ask about {text(worst.commit).slice(0, 8)} ({change(worst.delta_relative)})</button></div>}
  </div>;
}
