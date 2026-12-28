// The app's charts, in SVG: curves of new and reference, and a metric over commits. Hovering reads the values of every
// line at once, dragging zooms, a double click goes back; the arrows do the same from the keyboard.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { ask, openLink } from "./host";
import { ago, change, finite, list, number, quoted, sha, text } from "./format";
import { extent, linePath, logTicks, nearest, scale, spread, tick, ticks } from "./scale";
import { useNav } from "./nav";
import { Button } from "./ui";

const HEIGHT = 180;
const PAD = { l: 50, r: 12, t: 8, b: 22 };

export function useWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(320);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(120, Math.round(entry.contentRect.width))));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

const Axes = ({ width, height, x, y, x_ticks, y_ticks, x_name = tick, y_name = tick, title }) => <>
  {y_ticks.map(v => <g key={v}>
    <line x1={PAD.l} x2={width - PAD.r} y1={y(v)} y2={y(v)} className="qa-gridline"/>
    <text x={PAD.l - 6} y={y(v) + 3.5} textAnchor="end">{y_name(v)}</text>
  </g>)}
  {/* what they are, at the end of their line: ticks leave it room */}
  {x_ticks.filter(v => !title || x(v) < width - PAD.r - title.length * 6 - 14).map(v => <text key={v} x={x(v)} y={height - 6} textAnchor="middle">{x_name(v)}</text>)}
  {title && <text x={width - PAD.r} y={height - 6} textAnchor="end" className="qa-axis-title">{title}</text>}
</>;

// lines: [{ name, x: [], y: [], className: qa-line-new | qa-line-reference | qa-line-<n>, min?, max? }]
// marker: an x that is marked, e.g. the step whose images show. onPick(x): a click
export function LineChart({ title, lines, x_title, log = false, height = HEIGHT, target, marker, onPick, note }) {
  const [ref, width] = useWidth();
  const [hidden, setHidden] = useState(() => new Set());
  const [zoom, setZoom] = useState(null);
  const [drag, setDrag] = useState(null);
  const [hovered, setHovered] = useState(null);
  const shown = lines.filter(line => !hidden.has(line.name));
  // a log axis has no place for 0
  const is_log = log && shown.some(line => line.y.some(v => finite(v) && v > 0));
  const all_x = useMemo(() => extent(lines.map(line => line.x)), [lines]);
  const [x0, x1] = zoom ?? spread(...(all_x ?? [0, 1]));
  const inside = shown.map(line => line.y.filter((v, i) => line.x[i] >= x0 && line.x[i] <= x1 && (!is_log || v > 0)));
  let [y0, y1] = spread(...(extent(finite(target) && !zoom && (!is_log || target > 0) ? [...inside, [target]] : inside) ?? (is_log ? [1, 10] : [0, 1])));
  if (is_log && y0 <= 0) y0 = y1 / 10;
  if (!is_log) { const margin = (y1 - y0) * 0.06; [y0, y1] = [y0 - margin, y1 + margin]; }
  const x = scale([x0, x1], [PAD.l, width - PAD.r]), y = scale([y0, y1], [height - PAD.b, PAD.t], is_log);
  const clip = `clip-${title}-${width}`.replace(/[^\w-]/g, "_");

  const at = event => {
    const box = event.currentTarget.getBoundingClientRect();
    return Math.min(width - PAD.r, Math.max(PAD.l, (event.clientX - box.left) * width / (box.width || width)));
  };
  const found = value => {
    // the nearest value of any line: that's where the crosshair goes
    let best = null;
    for (const line of shown) {
      const i = nearest(line.x, value);
      if (i >= 0 && line.x[i] >= x0 && line.x[i] <= x1 && (best === null || Math.abs(line.x[i] - value) < Math.abs(best - value))) best = line.x[i];
    }
    return best;
  };
  const release = event => {
    if (drag && Math.abs(drag.to - drag.from) > 6) setZoom([Math.min(drag.from, drag.to), Math.max(drag.from, drag.to)].map(x.invert));
    else if (onPick) { const picked = found(x.invert(at(event))); if (picked !== null) onPick(picked); }
    setDrag(null);
  };
  const keys = event => {
    const xs = [...new Set(shown.flatMap(line => line.x))].filter(v => finite(v) && v >= x0 && v <= x1).sort((a, b) => a - b);
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (step && xs.length) { event.preventDefault(); setHovered(xs[Math.min(xs.length - 1, Math.max(0, hovered === null ? (step > 0 ? 0 : xs.length - 1) : nearest(xs, hovered) + step))]); }
    if (event.key === "Enter" && hovered !== null) onPick?.(hovered);
    if (event.key === "Escape") { setZoom(null); setHovered(null); }
  };
  const readings = hovered === null ? [] : shown.map(line => ({ line, i: nearest(line.x, hovered) })).filter(({ line, i }) => i >= 0 && finite(line.y[i]));
  const tip_x = hovered === null ? 0 : x(hovered);
  const toggle = name => setHidden(last => { const next = new Set(last); if (!next.delete(name) && next.size < lines.length - 1) next.add(name); return next; });
  return <div className="qa-chart" ref={ref}>
    <div className="qa-row qa-spread qa-chart-head"><strong className="qa-ellipsis" title={text(title)}>{text(title)}</strong>
      {/* one line needs no legend: the title names it */}
      {lines.length > 1 && <span className="qa-legend">{lines.map(line => <button type="button" key={line.name} aria-pressed={!hidden.has(line.name)} title="Show or hide" onClick={() => toggle(line.name)}>
        <svg width="16" height="6" aria-hidden="true"><line x1="0" x2="16" y1="3" y2="3" className={line.className}/></svg>{text(line.name)}</button>)}</span>}
      {zoom && <Button className="qa-quiet" onClick={() => setZoom(null)}>Reset zoom</Button>}</div>
    {!all_x ? <div className="qa-empty">No values</div> : <>
      {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions, jsx-a11y/no-noninteractive-tabindex -- the arrows read its values */}
      <svg role="img" aria-label={`${text(title)}${x_title ? ` by ${text(x_title)}` : ""}`} viewBox={`0 0 ${width} ${height}`} style={{ height }} tabIndex={0} className="qa-plot"
        onPointerDown={event => { if (event.button === 0) { const from = at(event); setDrag({ from, to: from }); event.currentTarget.setPointerCapture?.(event.pointerId); } }}
        onPointerMove={event => { const to = at(event); setHovered(found(x.invert(to))); if (drag) setDrag({ ...drag, to }); }}
        onPointerUp={release} onPointerCancel={() => setDrag(null)} onPointerLeave={() => setHovered(null)}
        onDoubleClick={() => setZoom(null)} onKeyDown={keys} onBlur={() => setHovered(null)}>
        <clipPath id={clip}><rect x={PAD.l} y={0} width={Math.max(0, width - PAD.l - PAD.r)} height={height - PAD.b + 2}/></clipPath>
        <Axes width={width} height={height} x={x} y={y} x_ticks={ticks(x0, x1, Math.max(3, Math.floor(width / 110)))} y_ticks={is_log ? logTicks(y0, y1) : ticks(y0, y1)} title={text(x_title)}/>
        {finite(target) && (!is_log || target > 0) && <line x1={PAD.l} x2={width - PAD.r} y1={y(target)} y2={y(target)} className="qa-target" clipPath={`url(#${clip})`}/>}
        {finite(marker) && marker >= x0 && marker <= x1 && <line x1={x(marker)} x2={x(marker)} y1={PAD.t} y2={height - PAD.b} className="qa-marker"/>}
        <g clipPath={`url(#${clip})`}>
          {/* the reference under the new curve: lines come new first */}
          {shown.toReversed().map(line => <path key={line.name} d={linePath(line.x, line.y, x, y)} className={line.className}/>)}
        </g>
        {/* a line of one point has no length */}
        {shown.filter(line => line.x.length === 1 && finite(line.y[0])).map(line => <circle key={line.name} cx={x(line.x[0])} cy={y(line.y[0])} r={4} className={`${line.className}-dot`}/>)}
        {drag && Math.abs(drag.to - drag.from) > 6 && <rect x={Math.min(drag.from, drag.to)} width={Math.abs(drag.to - drag.from)} y={PAD.t} height={height - PAD.t - PAD.b} className="qa-brush"/>}
        {readings.length > 0 && <line x1={tip_x} x2={tip_x} y1={PAD.t} y2={height - PAD.b} className="qa-crosshair"/>}
        {readings.map(({ line, i }) => (!is_log || line.y[i] > 0) && <circle key={line.name} cx={x(line.x[i])} cy={y(line.y[i])} r={4} className={`${line.className}-dot`}/>)}
      </svg>
      {readings.length > 0 && !drag && <div className="qa-tip" style={{ top: 30, ...(tip_x > width / 2 ? { right: width - tip_x + 12 } : { left: tip_x + 12 }) }}>
        <div className="qa-muted">{x_title ? `${text(x_title)} ` : ""}{tick(hovered)}</div>
        {readings.map(({ line, i }) => <div key={line.name} className="qa-row qa-reading">
          <svg width="14" height="6" aria-hidden="true"><line x1="0" x2="14" y1="3" y2="3" className={line.className}/></svg><strong>{number((line.raw ?? line.y)[i])}</strong> <span className="qa-muted">{lines.length > 1 && text(line.name)}{line.x[i] !== hovered && ` at ${tick(line.x[i])}`}</span></div>)}
      </div>}
    </>}
    {note}
  </div>;
}

// chart: { name, new: [[x, y]...], reference }, what look_at_output answers
export function Curves({ chart }) {
  const lines = useMemo(() => [["new", chart.new], ["reference", chart.reference]].map(([name, curve]) => {
    const points = (Array.isArray(curve) ? curve : []).filter(p => Array.isArray(p) && finite(p[0]) && finite(p[1]));
    return { name, className: `qa-line-${name}`, x: points.map(p => p[0]), y: points.map(p => p[1]) };
  }).filter(line => line.x.length), [chart]);
  return <LineChart title={text(chart.name)} lines={lines}/>;
}

// A metric over commits (its average over the runs, or its own aggregation): the biggest steps the wrong way in red; a
// click opens the commit, shift-click asks why
export function History({ series, points, data }) {
  const nav = useNav();
  const [ref, width] = useWidth();
  const [hovered, setHovered] = useState(null);
  const values = points.map((p, i) => ({ i, p, v: p?.values?.[series.metric] })).filter(d => finite(d.v));
  const steps = list(series.worst_steps);
  const step_of = commit => [...steps, ...list(series.best_steps)].find(s => s.commit === commit);
  const [low, high] = spread(...(extent([values.map(d => d.v), finite(series.target) ? [series.target] : []]) ?? [0, 1]));
  const margin = (high - low) * 0.1;
  // the axis is in the unit people read: 0.05 is 5%
  const by = Number(series.scale) || 1;
  const x = scale([0, Math.max(1, points.length - 1)], points.length === 1 ? [width / 2, width / 2] : [PAD.l + 4, width - PAD.r - 4]);
  const y = scale([low - margin, high + margin], [HEIGHT - PAD.b, PAD.t]);
  const why = d => `Why did the metric ${quoted(series.metric)} change at commit ${quoted(d.p.commit)} in the project ${quoted(data.project)}? Use compare with reference ${step_of(d.p.commit) ? quoted(step_of(d.p.commit).from_commit) : "the commit before it"}.`;
  const open = d => nav.can("browse")
    ? nav.go({ page: "batch", project: data.project, commit: d.p.commit, label: text(data.label) || "default", tab: "overview", ...(d.i > 0 && step_of(d.p.commit) ? { reference: step_of(d.p.commit).from_commit, reference_label: text(data.label) || "default" } : {}) })
    : openLink(d.p.url);
  const worst = steps[0];
  const tip = hovered !== null && values.find(d => d.i === hovered);
  const tip_step = tip && [...steps, ...list(series.best_steps)].find(s => s.commit === tip.p.commit);
  const near = event => {
    const box = event.currentTarget.getBoundingClientRect();
    const px = (event.clientX - box.left) * width / (box.width || width);
    return values.reduce((best, d) => best === null || Math.abs(x(d.i) - px) < Math.abs(x(best.i) - px) ? d : best, null);
  };
  const keys = event => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    const now = values.findIndex(d => d.i === hovered);
    if (step) { event.preventDefault(); setHovered(values[Math.min(values.length - 1, Math.max(0, now < 0 ? (step > 0 ? 0 : values.length - 1) : now + step))].i); }
    if (event.key === "Enter" && tip) open(tip);
  };
  // a few dates under the axis, away from each other
  const every = Math.max(1, Math.ceil(points.length / Math.max(2, Math.floor(width / 90))));
  const dated = points.map((p, i) => i).filter(i => i % every === 0);
  return <div className="qa-chart" ref={ref}>
    <div className="qa-row qa-spread qa-chart-head"><strong className="qa-ellipsis">{text(series.label || series.metric)}</strong>
      <span className="qa-muted qa-small">{series.smaller_is_better === true ? "lower is better" : series.smaller_is_better === false ? "higher is better" : ""}{series.direction_guessed === true && " (a guess)"}</span></div>
    {values.length === 0 ? <div className="qa-empty">No values</div> :
      // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions, jsx-a11y/no-noninteractive-tabindex -- the arrows read its values
      <svg role="img" aria-label={`${text(series.metric)} over commits`} viewBox={`0 0 ${width} ${HEIGHT}`} style={{ height: HEIGHT, cursor: "pointer" }} tabIndex={0} className="qa-plot"
        onPointerMove={event => setHovered(near(event).i)} onPointerLeave={() => setHovered(null)} onBlur={() => setHovered(null)} onKeyDown={keys}
        onClick={event => { const d = near(event); if (event.shiftKey) ask(why(d)); else open(d); }}>
        <Axes width={width} height={HEIGHT} x={x} y={y} x_ticks={dated} x_name={i => text(points[i]?.date).slice(5, 10)} y_ticks={ticks((low - margin) * by, (high + margin) * by).map(v => v / by)} y_name={v => tick(v * by)}/>
        {finite(series.target) && <line x1={PAD.l} x2={width - PAD.r} y1={y(series.target)} y2={y(series.target)} className="qa-target"/>}
        <path d={linePath(values.map(d => d.i), values.map(d => d.v), x, y)} className="qa-line-new"/>
        {tip && <line x1={x(tip.i)} x2={x(tip.i)} y1={PAD.t} y2={HEIGHT - PAD.b} className="qa-crosshair"/>}
        {/* a point for each commit while they can be told apart, always for the steps the wrong way */}
        {values.filter(d => d.i === hovered || values.length <= width / 9 || steps.some(s => s.commit === d.p.commit)).map(d => {
          const bad = steps.some(s => s.commit === d.p.commit);
          return <circle key={d.i} cx={x(d.i)} cy={y(d.v)} r={bad || d.i === hovered ? 5 : 3.5} className={bad ? "qa-worse-dot" : "qa-line-new-dot"}/>;
        })}
        {finite(series.target) && <text x={width - PAD.r} y={y(series.target) - 4} textAnchor="end">target {number(series.target, series.suffix, series.scale)}</text>}
      </svg>}
    {/* on the side of the point with room, so that it doesn't hide it */}
    {tip && <div className="qa-tip" style={{ top: 30, ...(x(tip.i) > width / 2 ? { right: width - x(tip.i) + 14 } : { left: x(tip.i) + 14 }) }}>
      <strong>{number(tip.v, series.suffix, series.scale)}</strong>{tip_step && <span className={steps.includes(tip_step) ? "qa-worse" : "qa-better"}> {change(tip_step.delta_relative)}</span>} <span className="qa-muted">{sha(tip.p.commit)} · {ago(tip.p.date)}</span><br/>
      {text(tip.p.message)}
      <br/><span className="qa-muted">{[text(tip.p.committer), tip.p.runs && `${text(tip.p.runs)} runs`, tip.p.failed && `${text(tip.p.failed)} failed`].filter(Boolean).join(" · ")}</span>
      <br/><span className="qa-muted">click: open · shift-click: ask why</span>
    </div>}
    {worst && <div className="qa-row"><Button className="qa-quiet" title="The biggest step the wrong way, in red"
      onClick={() => ask(`Why did the metric ${quoted(series.metric)} change at commit ${quoted(worst.commit)} in the project ${quoted(data.project)}? Use compare with reference ${quoted(worst.from_commit)} and label ${quoted(data.label)}.`)}>
      Ask about {sha(worst.commit)} ({change(worst.delta_relative)})</Button></div>}
  </div>;
}

// The runs per day of a project's last weeks: a bar each, no axis. For what's active at a glance
export function Activity({ days }) {
  const values = (Array.isArray(days) ? days : []).map(v => finite(v) ? v : 0);
  const max = Math.max(...values);
  if (!(max > 0)) return null;
  return <svg className="qa-activity" width={values.length * 4} height={18} role="img" aria-label={`Runs of the last ${values.length} days: ${values.reduce((a, b) => a + b, 0)}`}>
    <title>{`${values.reduce((a, b) => a + b, 0).toLocaleString("en")} runs in ${values.length} days`}</title>
    {values.map((v, i) => { const h = v ? Math.max(2, 18 * Math.sqrt(v / max)) : 0; return <rect key={i} x={i * 4} width={3} y={18 - h} height={h} rx={1}/>; })}
  </svg>;
}

// A curve that a page's cursor follows after people stop scrolling: draws once it's near the screen
export function WhenNear({ height = HEIGHT + 50, children }) {
  const ref = useRef(null);
  const [near, setNear] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (near) return undefined;
    const observer = new IntersectionObserver(entries => entries.some(e => e.isIntersecting) && setNear(true), { rootMargin: "300px" });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [near]);
  return near ? children : <div ref={ref} style={{ height }}/>;
}
