// Tables of runs: a batch's next to the reference's, and a project's across commits
import { useMemo } from "react";
import { Icon } from "@blueprintjs/core";

import { useMemory, useNav } from "./nav";
import { allWhole, badness, changeOf, delta, direction, directionHint, duration, finite, list, number, plural, runName, strings, text } from "./format";
import { DataTable } from "./DataTable";
import { Ago, Button, Choice, Label, Sha, Status, statusName } from "./ui";

const metricHead = metric => <><span className="qa-head-name">{text(metric.label || metric.metric)}</span> <span aria-hidden="true">{direction(metric)}</span></>;
const metricTitle = metric => [text(metric.metric), directionHint(metric), finite(metric.target) && `target ${number(metric.target, metric.suffix, metric.scale)}`].filter(Boolean).join(" · ");
const VERDICTS = { better: "qa-better", worse: "qa-worse", changed: "qa-info", same: "qa-muted" };

// What prev and next walk through on a run's page: the runs of the table it was opened from, as it was sorted
const siblingsOf = rows => rows.slice(0, 5000).map(run => ({ run_id: run.run_id, reference_run_id: run.reference_run_id, name: runName(run) }));

export function useOpenRun() {
  const nav = useNav();
  return (run, rows, more) => nav.go({ page: "run", run_id: run.run_id, reference_run_id: run.reference_run_id, name: runName(run), siblings: rows ? siblingsOf(rows) : undefined, ...nav.within(), ...more });
}

const settings = run => strings(run.configs).join(" · ");
const inputColumn = { key: "input", name: "Input", value: run => text(run.input), render: run => <span className="qa-ellipsis qa-input" title={text(run.input)}>{text(run.label) || text(run.input)}</span> };
const statusColumn = { key: "status", name: "Status", value: run => text(run.status), render: run => <Status status={run.status} reason={run.reason}/> };
const timeColumn = { key: "duration", name: "Time", numeric: true, highFirst: true, value: run => run.seconds, render: run => <span className="qa-muted">{duration(run.seconds)}</span> };
const paramColumns = names => names.map(name => ({ key: name, name, value: run => run.params?.[name], numeric: false, sort: run => run.params?.[name], render: run => <span className="qa-ellipsis">{text(run.params?.[name])}</span> }));

// How runs are filtered besides the text: by what needs attention. counts are of all the runs
const worseOn = (run, metrics) => metrics.some((metric, m) => changeOf(metric, run.new?.[m], run.ref?.[m], Array.isArray(run.same) && run.same.includes(m))?.verdict === "worse");
export function useShown(id, runs, metrics) {
  const [show, setShow] = useMemory(`${id} show`, "all");
  const groups = useMemo(() => {
    const by = { all: runs };
    for (const status of ["failed", "missed", "running", "pending"]) by[status] = runs.filter(run => run.status === status);
    if (metrics) by.worse = runs.filter(run => worseOn(run, metrics));
    return by;
  }, [runs, metrics]);
  const options = [["all", "All"], ["failed", "Failed"], ["missed", "Below target"], ["worse", "Worse"], ["running", "Running"], ["pending", "Pending"]].filter(([key]) => key === "all" || groups[key]?.length);
  const chosen = groups[show]?.length ? show : "all";
  return [groups[chosen], options.length > 1 && <Choice key="show" label="Which runs" value={chosen} onChange={setShow}
    options={options.map(([key, name]) => [key, key === "all" ? name : `${name} ${groups[key].length}`, key === "worse" ? "One of the metrics shown is worse than the reference's" : key === "all" ? undefined : statusName(key)])}/>];
}

// data: `browse`'s batch page
// filter: what its rows start filtered by, e.g. a tuning's combination
export function BatchRuns({ id, data, filter: starts_with }) {
  const open = useOpenRun();
  const metrics = useMemo(() => list(data.metrics), [data.metrics]);
  const all = useMemo(() => list(data.runs), [data.runs]);
  const has_reference = all.some(run => run.reference_run_id !== undefined && run.reference_run_id !== null);
  const [shown, filter] = useShown(id, all, has_reference ? metrics : null);
  const [as, setAs] = useMemory(`${id} as`, "values");
  const columns = useMemo(() => {
    const params = strings(data.params);
    return [
      inputColumn,
      ...(data.configs_vary || all.some(run => run.label) ? [{ key: "config", name: "Configuration", value: settings, render: run => <span className="qa-ellipsis" title={settings(run)}>{settings(run)}</span> }] : []),
      ...paramColumns(params),
      statusColumn,
      ...metrics.map((metric, m) => {
        const any_change = all.some(run => (changeOf(metric, run.new?.[m], run.ref?.[m], Array.isArray(run.same) && run.same.includes(m))?.verdict ?? "same") !== "same");
        const whole = all.every(run => allWhole(run.new?.[m], run.ref?.[m]));
        const change = run => changeOf(metric, run.new?.[m], run.ref?.[m], Array.isArray(run.same) && run.same.includes(m));
        const changes = as === "changes" && has_reference;
        return {
          key: metric.metric, name: text(metric.label || metric.metric), head: metricHead(metric), title: metricTitle(metric), numeric: true, highFirst: true, hidden: m >= 8,
          value: run => changes ? change(run)?.relative : run.new?.[m],
          // the worst first
          sort: changes ? run => { const c = change(run); return c && badness(metric, c); } : undefined,
          render: run => {
            const value = run.new?.[m], ref = run.ref?.[m], c = change(run);
            const missed = finite(metric.target) && finite(value) && (metric.smaller_is_better === true ? value > metric.target : metric.smaller_is_better === false && value < metric.target);
            if (changes) return c ? <span className={VERDICTS[c.verdict]} title={`${number(ref, metric.suffix, metric.scale)} → ${number(value, metric.suffix, metric.scale)}`}>{c.text}</span> : <span className="qa-muted">{finite(value) ? "new" : "–"}</span>;
            return <span title={c ? `reference: ${number(ref, metric.suffix, metric.scale)}, ${delta(value - ref, metric)}` : undefined}>
              <span className={missed ? "qa-missed" : undefined}>{number(value, "", metric.scale, whole)}</span>
              {any_change && <span className={`qa-delta ${VERDICTS[c?.verdict] ?? ""}`}>{c && c.verdict !== "same" ? c.text : ""}</span>}
            </span>;
          },
        };
      }),
      timeColumn,
      { key: "platform", name: "Platform", value: run => text(run.platform), hidden: true },
      { key: "run_id", name: "Run", value: run => text(run.run_id), hidden: true },
    ];
  }, [data.params, data.configs_vary, all, metrics, as, has_reference]);
  return <DataTable id={id} columns={columns} rows={shown} rowKey={run => run.run_id} onOpen={(run, rows) => open(run, rows)} unit="run" filter={starts_with}
    empty="This batch has no runs yet"
    bar={<>{filter}{has_reference && metrics.length > 0 && <Choice label="What metrics show" value={as} onChange={setAs} options={[["values", "Values", "With the change next to them"], ["changes", "Changes", "Versus the reference; sorting puts the worst first"]]}/>}</>}/>;
}

// data: `browse`'s runs page, or find_runs. search={false}: the page has a search of its own, that the server does
export function RunsAcross({ id, data, project, search }) {
  const open = useOpenRun();
  const nav = useNav();
  const metrics = useMemo(() => list(data.metrics), [data.metrics]);
  const runs = useMemo(() => list(data.runs), [data.runs]);
  const columns = useMemo(() => {
    const params = [...new Set(runs.flatMap(run => Object.keys(run.params ?? {})))].filter(name => new Set(runs.map(run => text(run.params?.[name]))).size > 1);
    const date = { key: "date", name: "When", highFirst: true, value: run => text(run.date), render: run => <Ago date={run.date}/> };
    // the runs of one input: known by their date
    const one_input = runs.length > 1 && runs.every(run => run.input === runs[0].input);
    return [
      one_input ? date : inputColumn,
      { key: "config", name: "Configuration", value: settings, render: run => <span className="qa-ellipsis" title={settings(run)}>{settings(run)}</span> },
      statusColumn,
      ...metrics.map((metric, m) => {
        const whole = runs.every(run => allWhole(run.metrics?.[metric.metric]));
        return { key: metric.metric, name: text(metric.label || metric.metric), head: metricHead(metric), title: metricTitle(metric), numeric: true, highFirst: true, hidden: m >= 5,
          value: run => run.metrics?.[metric.metric], render: run => number(run.metrics?.[metric.metric], "", metric.scale, whole) };
      }),
      timeColumn,
      ...(one_input ? [] : [date]),
      { key: "commit", name: "Commit", value: run => text(run.commit), render: run => <Button className="qa-quiet" title={text(run.message)}
        onClick={event => { event.stopPropagation(); nav.go({ page: "batch", project, commit: text(run.commit), label: text(run.batch) || "default", tab: "overview" }); }}><Sha commit={run.commit}/></Button> },
      { key: "batch", name: "Label", value: run => text(run.batch), render: run => <Label label={run.batch}/> },
      { key: "branch", name: "Branch", value: run => text(run.branch), hidden: true },
      { key: "user", name: "Who", value: run => text(run.user), hidden: true },
      ...paramColumns(params.slice(0, 30)).map((column, i) => ({ ...column, hidden: i >= 3 })),
    ];
  }, [metrics, runs, project, nav]);
  return <DataTable id={id} columns={columns} rows={runs} rowKey={run => run.run_id} unit="run" search={search}
    onOpen={(run, rows) => open(run, rows, { project, commit: text(run.commit), label: text(run.batch) })} empty="No run matches: look further back, or change the filters"/>;
}

// "18 runs · 3 failed"
export const Tally = ({ runs }) => {
  const count = status => runs.filter(run => run.status === status).length;
  return <span className="qa-row">
    <span>{plural(runs.length, "run")}</span>
    {["failed", "missed", "running", "pending"].filter(count).map(status => <span key={status} className="qa-tally">{count(status)} <Status status={status}/></span>)}
    {runs.length > 0 && !["failed", "missed", "running", "pending"].some(count) && <span className="qa-muted"><Icon icon="tick" size={12}/> all finished</span>}
  </span>;
};
