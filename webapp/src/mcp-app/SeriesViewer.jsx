// What a run logged at its steps, next to the reference's: a chart per series
import { useMemo, useState } from "react";

import { axis_choices, axis_title, is_curve, parse_series, plot_axis, smooth, sorted_keys, x_values } from "../viewers/series/series";
import { number, plural } from "./format";
import { LineChart, WhenNear } from "./charts";
import { Button, Empty, Search, Select } from "./ui";

const PAGE = 24;
const parsed = content => {
  if (typeof content !== "string") return {};
  try { return { model: parse_series(content) }; } catch (error) { return { error }; }
};

export function SeriesViewer({ text, ref_text, labels, fallback }) {
  const now = useMemo(() => parsed(text), [text]), reference = useMemo(() => parsed(ref_text), [ref_text]);
  const [query, setQuery] = useState("");
  const [smoothing, setSmoothing] = useState(0);
  const [log, setLog] = useState(false);
  const [axis, setAxis] = useState(undefined);
  const [count, setCount] = useState(PAGE);
  const models = useMemo(() => [now.model, reference.model], [now, reference]);
  const keys = useMemo(() => sorted_keys([...new Set(models.flatMap(model => Object.keys(model?.series ?? {})))]), [models]);
  const axes = useMemo(() => axis_choices(models), [models]);
  const charts = useMemo(() => keys.filter(key => models.some(model => is_curve(model?.series[key]))).map(key => {
    const by = plot_axis(models, key, axis);
    return {
      key, axis: by,
      lines: models.map((model, i) => {
        const x = x_values(model, key, by), y = model?.series[key]?.value;
        return x && { name: i ? labels.reference : labels.new, className: i ? "qa-line-reference" : "qa-line-new", x, y: smooth(y, smoothing), raw: y };
      }).filter(Boolean),
    };
  }), [keys, models, axis, smoothing, labels.new, labels.reference]);
  if (now.error) return fallback(now.error.message);
  const matching = key => query.toLowerCase().split(/\s+/).every(word => key.toLowerCase().includes(word));
  const shown = charts.filter(chart => matching(chart.key));
  // one value isn't a curve
  const single = keys.filter(key => !charts.some(chart => chart.key === key) && matching(key));
  return <div className="qa-series">
    <div className="qa-row qa-table-bar">
      {keys.length > 4 && <Search value={query} onChange={setQuery} placeholder="Filter series"/>}
      <label className="qa-select"><span className="qa-muted">Smoothing</span><input type="range" min={0} max={0.99} step={0.01} value={smoothing} onChange={event => setSmoothing(Number(event.target.value))} aria-valuetext={`${smoothing}`}/></label>
      <Button aria-pressed={log} onClick={() => setLog(!log)}>Log scale</Button>
      <Select label="By" value={axis} onChange={setAxis}>
        <option value="">{axes.declared.length ? "each one's axis" : "step"}</option>{axes.declared.length > 0 && <option value="step">step</option>}<option value="time">time</option>
        {[...axes.declared, ...axes.others].map(name => <option key={name} value={name}>{name}</option>)}
      </Select>
      <span className="qa-muted qa-small">Drag on a chart to zoom, double-click to go back</span>
    </div>
    {reference.error && <div className="qa-note">The reference's file can't be read: {reference.error.message}</div>}
    {!shown.length && !single.length && <Empty>{query ? <>No series matches “{query}”</> : "No series"}</Empty>}
    <div className="qa-charts">{shown.slice(0, count).map(({ key, axis: by, lines }) => <WhenNear key={key}>
      <LineChart title={key} lines={lines} x_title={axis_title(by) ?? "step"} log={log}/>
    </WhenNear>)}</div>
    {shown.length > count && <div className="qa-row qa-center"><Button onClick={() => setCount(count + PAGE)}>Show more ({plural(shown.length - count, "series", "series")} left)</Button></div>}
    {single.length > 0 && <dl className="qa-facts">{single.map(key => <div key={key}><dt>{key}</dt><dd>{models.map(model => number(model?.series[key]?.value[0])).slice(0, reference.model ? 2 : 1).join(" · reference ")}</dd></div>)}</dl>}
  </div>;
}

export default SeriesViewer;
