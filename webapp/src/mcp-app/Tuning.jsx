// A tuning's results: which values were best, what each parameter does, every combination on parallel coordinates; and
// the values to try next, that people start in the web app
import { useMemo, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { ParallelCoordinates } from "../viewers/parallel/ParallelCoordinates";
import { ask, callTool, isDark, openLink, useHost, useLooking } from "./host";
import { direction, directionHint, finite, list, number, plural, quoted, strings, text } from "./format";
import { DataTable } from "./DataTable";
import { useMemory, useNav } from "./nav";
import { Button, Notes, Out } from "./ui";

const name_of = params => Object.entries(params ?? {}).map(([name, value]) => `${name}=${text(value)}`).join(" ");

// What a parameter does: the average of the ranking metric for each value tried
function Effect({ effect, metric, edge }) {
  const values = list(effect.values);
  const means = values.map(v => v.mean).filter(finite);
  const [lo, hi] = [Math.min(...means), Math.max(...means)];
  // the difference is what matters: bars start a little before the lowest
  const from = lo - (hi - lo) * 0.15;
  return <div className="qa-chart">
    <div className="qa-row qa-spread qa-chart-head"><strong className="qa-ellipsis" title={text(effect.name)}>{text(effect.name)}</strong><span className="qa-muted qa-small" title={`Its share of the difference between the best and the worst combination`}>{finite(effect.share) ? `${Math.round(100 * Math.min(1, effect.share))}% of the range` : ""}</span></div>
    <div className="qa-bars" role="table" aria-label={`${text(metric.label)} by ${text(effect.name)}`}>{values.slice(0, 20).map((v, i) => {
      const best = JSON.stringify(v.value) === JSON.stringify(effect.best);
      return <div role="row" key={i} title={plural(Number(v.combinations) || 0, "combination")}>
        <span role="cell" className="qa-ellipsis">{text(v.value)}{best && <span className="qa-better" title="The best on average"> ★</span>}</span>
        <span role="presentation"><i style={{ width: `${hi > lo ? 100 * (v.mean - from) / (hi - from) : 100}%` }} className={best ? "qa-bar-best" : undefined}/></span>
        <span role="cell" className="qa-num">{number(v.mean, metric.suffix, metric.scale)}</span>
      </div>;
    })}</div>
    {edge && <div className="qa-small qa-warning"><Icon icon="warning-sign" size={11}/> The best is at the edge of what was tried: better ones may be further.</div>}
  </div>;
}

// "0.1, 0.2" => [0.1, 0.2]; words stay words
export const valuesOf = typed => typed.split(",").map(v => v.trim()).filter(Boolean).map(v => {
  try { return JSON.parse(v); } catch { return v; }
});

// The values to try next. Nothing starts here: `prepare_tuning` makes a link to the web app's form, filled in
export function TryMore({ route, effects }) {
  const [rows, setRows] = useMemory("try", effects.length ? effects.map(effect => ({ name: text(effect.name), values: list(effect.values).map(v => text(v.value)).join(", ") })) : [{ name: "", values: "" }]);
  const [batches, setBatches] = useMemory("try batches", "");
  const [label, setLabel] = useMemory("try label", "");
  const [state, setState] = useState({});
  const parameters = Object.fromEntries(rows.filter(row => row.name.trim() && valuesOf(row.values).length).map(row => [row.name.trim(), valuesOf(row.values)]));
  const combinations = Object.values(parameters).reduce((n, values) => n * values.length, 1);
  const change = (i, patch) => { setRows(rows.map((row, k) => k === i ? { ...row, ...patch } : row)); setState({}); };
  const wanted = batches.split(",").map(b => b.trim()).filter(Boolean);
  const prepare = async () => {
    setState({ loading: true });
    try {
      const { structuredContent: data } = await callTool("prepare_tuning", {
        project: route.project, commit: route.commit, batches: wanted,
        ...(Object.keys(parameters).length ? { parameters } : {}), ...(label.trim() ? { label: label.trim() } : {}),
      }, { fresh: true });
      setState({ data });
    } catch (error) { setState({ error }); }
  };
  // no <form>: hosts sandbox the app without `allow-forms`, where they never submit
  return <div className="qa-card qa-form" role="group" aria-label="Values to try">
    <p className="qa-muted">Fills in the web app&apos;s Run Tests / Tuning form for this commit. You check it and start it there.</p>
    <label>Batches <input value={batches} onChange={event => { setBatches(event.target.value); setState({}); }} placeholder="night, indoor-*"/></label>
    {rows.map((row, i) => <div className="qa-row" key={i}>
      <input aria-label="Parameter" placeholder="parameter" value={row.name} onChange={event => change(i, { name: event.target.value })}/>
      <input aria-label={`Values of ${row.name || "the parameter"}`} className="qa-grow" placeholder="0.1, 0.2, 0.4" value={row.values} onChange={event => change(i, { values: event.target.value })}/>
      <Button className="qa-quiet" aria-label={`Remove ${row.name || "the parameter"}`} onClick={() => setRows(rows.filter((_, k) => k !== i))}><Icon icon="cross" size={12}/></Button>
    </div>)}
    <div className="qa-row"><Button className="qa-quiet" onClick={() => setRows([...rows, { name: "", values: "" }])}><Icon icon="plus" size={12}/> Parameter</Button></div>
    <label>Label <input value={label} onChange={event => { setLabel(event.target.value); setState({}); }} placeholder="tuning-denoise-2"/></label>
    <div className="qa-row"><Button className="qa-primary" disabled={state.loading || !wanted.length} title={wanted.length ? undefined : "Which batches of tests?"} onClick={prepare}>Prepare {plural(combinations, "combination")}</Button>
      {state.data && <><Button className="qa-primary" onClick={() => openLink(state.data.url)}>Open the form, filled in <Icon icon="share" size={11}/></Button>
        {finite(state.data.tests) && <span className="qa-muted">about {plural(state.data.tests * combinations, "run")}</span>}</>}</div>
    {state.error && <pre role="alert">{state.error.message}</pre>}
  </div>;
}

const NONE = [];
export function Tuning({ data, route }) {
  const nav = useNav();
  const dark = isDark(useHost().context);
  const [trying, setTrying] = useMemory("trying", false);
  const metrics = useMemo(() => list(data.metrics), [data.metrics]);
  const combinations = useMemo(() => list(data.combinations), [data.combinations]);
  const params = useMemo(() => strings(data.params), [data.params]);
  const ranked_by = metrics.find(m => m.metric === data.ranked_by) ?? metrics[0] ?? {};
  const effects = list(data.effects), edges = strings(data.edges);
  const best = combinations.find(c => c.rank === 1);
  const reference = data.reference;
  useLooking(1, `the tuning's results: ${plural(Number(data.count) || 0, "combination")} of ${params.map(quoted).join(", ")}, ranked by ${quoted(data.ranked_by)}`);
  const columns = useMemo(() => [
    { key: "rank", name: "Rank", numeric: true, value: c => c.rank, render: c => <>{c.compromise && <span title="No other combination is better on both of the first two metrics">◆ </span>}{text(c.rank ?? "–")}</> },
    ...params.map(name => ({ key: name, name, value: c => c.params?.[name], render: c => <span className="qa-ellipsis">{text(c.params?.[name])}</span> })),
    ...metrics.map(metric => ({ key: metric.metric, name: text(metric.label || metric.metric), head: <>{text(metric.label || metric.metric)} {direction(metric)}</>, title: directionHint(metric), numeric: true, highFirst: true,
      value: c => c.metrics?.[metric.metric], render: c => number(c.metrics?.[metric.metric], "", metric.scale) })),
    ...(reference ? [{ key: "vs", name: "vs reference", title: "Tests better, worse, same as the reference's", numeric: true, highFirst: true, value: c => c.vs_reference && c.vs_reference.better - c.vs_reference.worse,
      render: c => c.vs_reference ? <><span className="qa-better">{text(c.vs_reference.better)}</span> / <span className="qa-worse">{text(c.vs_reference.worse)}</span> / {text(c.vs_reference.same)}</> : "–" }] : []),
    { key: "tests", name: "Tests", numeric: true, value: c => c.tests },
    { key: "failed", name: "Failed", numeric: true, highFirst: true, hidden: !combinations.some(c => c.failed), value: c => c.failed, render: c => c.failed ? <span className="qa-worse">{text(c.failed)}</span> : "0" },
  ], [params, metrics, combinations, reference]);
  const plot_columns = useMemo(() => [
    ...params.map(name => ({ key: `param ${name}`, label: name, group: "Parameters" })),
    ...metrics.map(metric => ({ key: `metric ${metric.metric}`, label: text(metric.label || metric.metric), suffix: text(metric.suffix), better: metric.smaller_is_better === true ? "lower" : metric.smaller_is_better === false ? "higher" : undefined, group: "Metrics" })),
  ], [params, metrics]);
  const plot_rows = useMemo(() => combinations.map((c, i) => ({ id: i, label: name_of(c.params), values: {
    ...Object.fromEntries(params.map(name => [`param ${name}`, c.params?.[name]])), ...Object.fromEntries(metrics.map(m => [`metric ${m.metric}`, finite(c.metrics?.[m.metric]) ? c.metrics[m.metric] * (Number(m.scale) || 1) : undefined])),
  } })), [combinations, params, metrics]);
  const marks = useMemo(() => Object.fromEntries(combinations.flatMap((c, i) => c.rank === 1 ? [[i, { label: "Best" }]] : [])), [combinations]);
  // the runs of a combination: the batch's table, filtered
  const show = c => nav.can("browse") && nav.go({ ...nav.route, tab: "runs", given: undefined, filter: params.map(name => `${name}=${text(c.params?.[name])}`).filter(word => !/\s/.test(word)).join(" ") });
  return <>
    {best && <div className="qa-card qa-best"><div>
      <div className="qa-muted qa-small">Best {text(ranked_by.label || ranked_by.metric)} of {plural(Number(data.count) || combinations.length, "combination")}</div>
      <strong>{Object.entries(best.params ?? {}).map(([name, value]) => <span key={name} className="qa-param">{name} <code>{text(value)}</code></span>)}</strong></div>
      <div className="qa-big">{number(best.metrics?.[ranked_by.metric], ranked_by.suffix, ranked_by.scale)}
        {finite(reference?.metrics?.[ranked_by.metric]) && <div className="qa-muted qa-small">{finite(best.metrics_in_reference?.[ranked_by.metric]) && best.metrics_in_reference[ranked_by.metric] !== best.metrics?.[ranked_by.metric] ? `${number(best.metrics_in_reference[ranked_by.metric], ranked_by.suffix, ranked_by.scale)} on the reference's ${plural(Number(reference.tests) || 0, "test")}, where ` : ""}{text(reference.name)} has {number(reference.metrics[ranked_by.metric], ranked_by.suffix, ranked_by.scale)}</div>}</div>
    </div>}
    <Notes notes={[
      data.unfinished ? `${plural(Number(data.unfinished), "run")} not finished: the ranking may change.` : null, data.failed ? `${plural(Number(data.failed), "run")} failed: ${Number(data.failed) === 1 ? "it doesn't" : "they don't"} count in the averages.` : null,
      data.tests_left_out ? `Averages are over the ${plural(Number(data.tests) || 0, "test")} that every combination ran (${data.tests_left_out} left out).` : null, data.tests_with_other_annotations ? `${plural(Number(data.tests_with_other_annotations), "test")} not scored against the same annotations with every combination: someone changed them in between, so the ranking can be wrong.` : null,
      data.same_tests === false ? "The combinations didn't run the same tests: compare them with care." : null,
    ].filter(Boolean)}/>
    <div className="qa-row qa-links">
      <Button aria-pressed={trying} onClick={() => setTrying(!trying)}><Icon icon="cog" size={12}/> Try other values</Button>
      <Button onClick={() => ask(`Which values should I try next for ${params.map(quoted).join(", ")} in the project ${quoted(data.project)}, commit ${quoted(data.commit?.id)}, label ${quoted(data.commit?.batch)}? Use tuning_results, then prepare_tuning.`)}>Ask what to try next</Button>
      <Out url={data.links?.tuning}>Tuning Analysis</Out>
    </div>
    {trying && <TryMore route={route} effects={effects}/>}
    {effects.length > 0 && <><h3>What each parameter does <span className="qa-muted qa-small">average {text(ranked_by.label || ranked_by.metric)} for each value, {ranked_by.smaller_is_better ? "lower" : "higher"} is better</span></h3>
      <div className="qa-charts">{effects.slice(0, 12).map(effect => <Effect key={text(effect.name)} effect={effect} metric={ranked_by} edge={edges.includes(effect.name)}/>)}</div></>}
    {plot_rows.length > 2 && <><h3>Every combination</h3>
      <ParallelCoordinates columns={plot_columns} rows={plot_rows} colorBy={`metric ${ranked_by.metric}`} marks={marks} dark={dark} height={300} onRowClick={row => show(combinations[row.id])}/></>}
    <h3>Ranking {Number(data.count) > combinations.length && <span className="qa-muted qa-small">the first {combinations.length} of {text(data.count)}</span>}</h3>
    <DataTable id="combinations" columns={columns} rows={combinations.length ? combinations : NONE} rowKey={c => JSON.stringify(c.params)} unit="combination" onOpen={nav.can("browse") ? show : undefined}/>
  </>;
}

export default Tuning;
