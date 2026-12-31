// A run: whether it worked, its outputs, its metrics and settings next to the reference's, its log, and how the same input did before
import { useEffect, useMemo } from "react";
import { Icon } from "@blueprintjs/core";

import { ask, useLooking } from "./host";
import { useTool } from "./useTool";
import { useNav } from "./nav";
import { allWhole, change, changeOf, delta, direction, directionHint, duration, finite, list, moment, number, quoted, runId, sha, strings, text, verdictClass } from "./format";
import { useAnswer } from "./Batch";
import { LineChart } from "./charts";
import { DataTable } from "./DataTable";
import { Files, Output } from "./outputs";
import { RunsAcross } from "./runs";
import { Ago, Button, Copy, Empty, Label, Loaded, Out, Sha, Status, Tabs } from "./ui";

const LOG = { path: "log.txt", type: "text" };

const metric_columns = [
  { key: "metric", name: "Metric", value: m => text(m.metric), render: m => <span title={[text(m.metric), directionHint(m)].filter(Boolean).join(": ")}>{text(m.label || m.metric)} <span className="qa-muted">{direction(m)}</span></span> },
  { key: "new", name: "This run", numeric: true, highFirst: true, value: m => m.new, render: m => <strong>{number(m.new, m.suffix, m.scale, allWhole(m.new, m.ref))}</strong> },
  { key: "ref", name: "Reference", numeric: true, highFirst: true, value: m => m.ref, render: m => number(m.ref, m.suffix, m.scale, allWhole(m.new, m.ref)) },
  { key: "change", name: "Change", numeric: true, highFirst: true, value: m => m.change === "absolute" ? m.delta : m.delta_relative, render: m => <span className={verdictClass(m.verdict)}>{m.new === m.ref ? "=" : m.change === "absolute" ? delta(m.delta, m) : change(m.delta_relative)}</span> },
  { key: "target", name: "Target", numeric: true, value: m => m.target, render: m => finite(m.target) ? <span className={m.on_target === false ? "qa-warning" : "qa-muted"}><Icon icon={m.on_target === false ? "warning-sign" : "tick"} size={11}/> {number(m.target, m.suffix, m.scale)}</span> : "" },
];

function Metrics({ data }) {
  const metrics = list(data.metrics), texts = Object.entries(data.texts ?? {});
  if (!metrics.length && !texts.length) return <Empty>This run has no metrics.</Empty>;
  const has_target = metrics.some(m => finite(m.target)), has_reference = metrics.some(m => finite(m.ref));
  return <>
    {metrics.length > 0 && <DataTable id="metrics" columns={metric_columns.filter(c => (c.key !== "target" || has_target) && (!["ref", "change"].includes(c.key) || has_reference))} rows={metrics} rowKey={m => text(m.metric)} unit="metric" plain={metrics.length <= 8}/>}
    {texts.length > 0 && <dl className="qa-facts">{texts.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{text(value)}</dd></div>)}</dl>}
  </>;
}

function Details({ data }) {
  const params = list(data.params);
  const facts = [
    ["Input", data.input], ["Database", data.database], ["Configurations", strings(data.configurations).join(" · ")], ["Platform", data.platform],
    ["Started", moment(data.started)], ["Finished", moment(data.finished)], ["Took", duration(data.seconds) + (finite(data.reference?.seconds) ? ` (reference: ${duration(data.reference.seconds)})` : "")],
    ["Who", data.user], ["Machine", data.host], ["Attempts", data.attempts > 1 ? data.attempts : null], ["Run", data.run_id],
  ].filter(([, value]) => value);
  return <>
    <dl className="qa-facts">{facts.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{text(value)} {["Input", "Run", "Configurations"].includes(name) && <Copy what={`Copy: ${name.toLowerCase()}`} value={text(value)}/>}</dd></div>)}</dl>
    {params.length > 0 && <><h3>Settings</h3><DataTable id="params" plain={params.length <= 8} unit="setting" rows={params} rowKey={p => text(p.name)} columns={[
      { key: "name", name: "Name", value: p => text(p.name) },
      { key: "new", name: "This run", value: p => p.new, render: p => p.changed ? <strong>{text(p.new) || "not set"}</strong> : text(p.new) },
      { key: "ref", name: "Reference", value: p => p.ref, render: p => p.changed ? <span className="qa-other">{text(p.ref) || "not set"}</span> : <span className="qa-muted">{text(p.ref)}</span> },
    ]}/></>}
  </>;
}

// The same input over time, as this run was configured
function Past({ data }) {
  const answer = useTool("browse", data.project && data.input ? { page: "runs", project: data.project, input: text(data.input), days: 365, limit: 200 } : null);
  return <Loaded answer={answer} what="its past runs">{found => {
    const configs = strings(data.configs).join(" · ");
    const runs = list(found.runs).filter(run => run.input === data.input);
    const alike = runs.filter(run => strings(run.configs).join(" · ") === configs && run.platform === data.platform).toReversed();
    const charts = list(found.metrics).slice(0, 4).map(metric => {
      const points = alike.map(run => [Date.parse(run.date), run.metrics?.[metric.metric]]).filter(([x, y]) => finite(x) && finite(y));
      return { metric, x: points.map((_, i) => i + 1), y: points.map(([, y]) => y * (Number(metric.scale) || 1)) };
    }).filter(chart => chart.x.length > 1);
    return <>
      {charts.length > 0 && <div className="qa-charts">{charts.map(({ metric, x, y }) => <LineChart key={metric.metric} title={`${text(metric.label)}${text(metric.suffix) && ` (${text(metric.suffix).trim()})`}`} target={finite(metric.target) ? metric.target * (Number(metric.scale) || 1) : undefined} lines={[{ name: text(metric.label), className: "qa-line-new", x, y }]} x_title="run, oldest first" height={150}/>)}</div>}
      <RunsAcross id="past" project={data.project} data={{ ...found, runs }}/>
    </>;
  }}</Loaded>;
}

export function Run({ route }) {
  const nav = useNav();
  const given = route.given?.run;
  // look_at_run's answer is cut to what a model reads: the page asks for the rest
  const cut = given && ((given.files_count ?? 0) > list(given.files).length);
  const answer = useAnswer("browse", { page: "run", run_id: route.run_id, ...(route.reference_run_id ? { reference_run_id: route.reference_run_id } : {}) }, cut ? null : given);
  const shown = answer.result || !given ? answer : { result: { structuredContent: given }, loading: answer.loading };
  const siblings = list(route.siblings);
  const at = siblings.findIndex(run => String(run.run_id) === String(route.run_id));
  const step = by => { const next = siblings[at + by]; if (at >= 0 && next) nav.replace({ ...route, given: undefined, path: undefined, wanted: route.path ?? route.wanted, run_id: next.run_id, reference_run_id: next.reference_run_id, name: next.name }); };
  useEffect(() => {
    const keys = event => {
      if (event.ctrlKey || event.metaKey || event.altKey || event.target.closest?.("input, select, textarea, [contenteditable], table, .qiv")) return;
      if (event.key === "j") step(1); else if (event.key === "k") step(-1); else return;
      event.preventDefault();
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  });
  const data = shown.result?.structuredContent ?? {};
  useLooking(0, `run ${runId(route.run_id)}${data.test ? ` of ${quoted(data.project)}, the test ${quoted(data.test)}` : ""}${data.reference_run_id ? `, next to reference run ${runId(data.reference_run_id)}` : ""}`);
  return <>
    {siblings.length > 1 && at >= 0 && <div className="qa-row qa-siblings">
      <Button className="qa-quiet" disabled={at === 0} onClick={() => step(-1)} title="The run before (k)" aria-label="The run before"><Icon icon="chevron-left" size={12}/></Button>
      <span className="qa-muted qa-small">{at + 1} of {siblings.length}</span>
      <Button className="qa-quiet" disabled={at === siblings.length - 1} onClick={() => step(1)} title="The next run (j)" aria-label="The next run"><Icon icon="chevron-right" size={12}/></Button>
    </div>}
    <Loaded answer={shown} what={`run ${text(route.run_id)}`}>{run => <Shown key={text(run.run_id)} route={route} data={run}/>}</Loaded>
  </>;
}

function Shown({ route, data }) {
  const nav = useNav();
  const files = useMemo(() => list(data.files).filter(file => typeof file.path === "string"), [data.files]);
  const failed = data.status === "failed";
  const tab = route.tab ?? (failed ? "log" : files.length ? "outputs" : "metrics");
  // the file of the run before, when this one has it: walking through runs compares the same output
  const path = route.path ?? (files.some(file => file.path === route.wanted) ? route.wanted : undefined);
  const reference = data.reference;
  const pair = { run_id: data.run_id, reference_run_id: data.reference_run_id ?? undefined };
  const metrics = list(data.metrics).filter(m => finite(m.new)).slice(0, 4);
  return <>
    <header className="qa-header">
      <h2 className="qa-ellipsis" title={text(data.input)}>{text(data.test || data.input)}</h2>
      <div className="qa-row qa-meta">
        <Status status={data.status} reason={data.reason}/>
        {strings(data.configs).map(config => <span className="qa-badge" key={config}>{config}</span>)}
        {data.commit && <Button className="qa-quiet" title="The commit's page" onClick={() => nav.go({ page: "batch", project: data.project, commit: data.commit, label: text(data.batch) || "default", tab: "overview" })}><Sha commit={data.commit}/></Button>}
        <Label label={data.batch}/>
        {finite(data.seconds) && <span className="qa-muted" title={finite(reference?.seconds) ? `reference: ${duration(reference.seconds)}` : undefined}><Icon icon="time" size={12}/> {duration(data.seconds)}</span>}
        <Ago date={data.date}/>
        <span className="qa-muted">{reference ? <>vs {sha(reference.commit)}{reference.batch !== data.batch && ` ${text(reference.batch)}`}{reference.status === "failed" && <span className="qa-worse"> (failed too)</span>}{reference.test !== data.test && ` ${text(reference.test)}`}</> : "no reference run"}</span>
        <Out quiet url={data.links?.run}>Open</Out>
      </div>
      {data.reason && <div className={`qa-reason ${failed ? "qa-worse" : "qa-warning"}`}><Icon icon={failed ? "error" : "warning-sign"} size={14}/> <span>{text(data.reason)}</span>
        <Button onClick={() => ask(`Why ${failed ? "did run" : "does run"} ${runId(data.run_id)} (the test ${quoted(data.test)}) of ${quoted(data.project)} ${failed ? "fail" : "miss its targets"}? Use look_at_run, then its outputs.`)}>Ask why</Button></div>}
      {metrics.length > 0 && tab !== "metrics" && <div className="qa-stats">{metrics.map(m => { const c = changeOf(m, m.new, m.ref, m.verdict === "same"); return <button type="button" key={text(m.metric)} onClick={() => nav.patch({ tab: "metrics" })} title={directionHint(m)}>
        <span className="qa-muted qa-small">{text(m.label || m.metric)}</span><strong>{number(m.new, m.suffix, m.scale, allWhole(m.new, m.ref))}</strong>{c && c.verdict !== "same" && <span className={`qa-small ${c.verdict === "changed" ? "qa-info" : `qa-${c.verdict}`}`}>{c.text}</span>}</button>; })}</div>}
    </header>
    <Tabs label="Views of the run" value={tab} onChange={next => nav.patch({ tab: next })} tabs={[
      { id: "outputs", name: "Outputs", count: data.files_count ?? files.length }, { id: "metrics", name: "Metrics", count: list(data.metrics).length }, { id: "log", name: "Log" }, { id: "details", name: "Details" }, { id: "history", name: "Past runs" },
    ]}/>
    <div role="tabpanel" className="qa-panel" key={tab}>
      {tab === "outputs" && (data.files_deleted ? <Empty>This run&apos;s files were deleted.</Empty> : <Files data={{ ...data, ...pair, files }} nested first path={path} onPath={next => nav.patch({ path: next })}/>)}
      {tab === "metrics" && <Metrics data={data}/>}
      {tab === "log" && (data.files_deleted ? <Empty>This run&apos;s files were deleted.</Empty> : <Output run_id={data.run_id} file={LOG}/>)}
      {tab === "details" && <Details data={data}/>}
      {tab === "history" && <Past data={data}/>}
    </div>
  </>;
}

export default Run;
