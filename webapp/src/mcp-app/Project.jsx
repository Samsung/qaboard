// A project: its commits and their batches, its metrics over time, its runs across commits, its inputs and milestones
import { useMemo, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { useLooking } from "./host";
import { useTool } from "./useTool";
import { useMemory, useNav } from "./nav";
import { changeOf, direction, finite, known, labelName, list, number, quoted, sha, strings, text } from "./format";
import { useAnswer } from "./Batch";
import { History } from "./charts";
import { DataTable } from "./DataTable";
import { RunsAcross } from "./runs";
import { Ago, Button, Choice, Empty, Label, Loaded, Out, RunCounts, Select, ServerSearch, Sha, Tabs } from "./ui";

const TABS = [{ id: "commits", name: "Commits" }, { id: "history", name: "History" }, { id: "runs", name: "Runs" }, { id: "inputs", name: "Inputs" }, { id: "milestones", name: "Milestones" }];

// ----------------------------------------------------------------- commits

function Commit({ commit, before, metrics, project }) {
  const nav = useNav();
  const batches = list(commit.batches);
  const open = (label, tab = "overview") => nav.go({ page: "batch", project, commit: text(commit.commit), label: text(label) || "default", tab });
  const main = batches.find(b => b.label === "default") ?? batches[0];
  const last = main && list(before?.batches).find(b => b.label === main.label);
  return <li className="qa-commit">
    <div className="qa-grow">
      <button type="button" className="qa-commit-title" onClick={() => open(main?.label)} disabled={!main}>{known(commit.message).split("\n")[0] || sha(commit.commit)}</button>
      <div className="qa-row qa-meta"><Sha commit={commit.commit}/><span className="qa-muted">{text(commit.committer)}</span><Ago date={commit.date}/>{known(commit.branch) && <span className="qa-muted"><Icon icon="git-branch" size={11}/> {known(commit.branch)}</span>}</div>
      <div className="qa-row qa-chips">{batches.slice(0, 8).map(b => <Button key={text(b.label)} onClick={() => open(b.label, b.failed && !b.unfinished ? "failures" : "overview")} title={[b.user, b.origin].map(text).filter(Boolean).join(", ")}>
        {batches.length > 1 || b.label !== "default" ? <strong>{labelName(b.label)}</strong> : null} <RunCounts batch={b}/></Button>)}{batches.length > 8 && <span className="qa-muted">{batches.length - 8} more</span>}</div>
    </div>
    {main && <div className="qa-stats qa-stats-right">{metrics.filter(m => finite(main.metrics?.[m.metric])).map(m => {
      const c = changeOf(m, main.metrics[m.metric], last?.metrics?.[m.metric]);
      return <span key={text(m.metric)} title={c ? `${c.text} from the commit before in this list` : undefined}><span className="qa-muted qa-small">{text(m.label)} {direction(m)}</span><strong>{number(main.metrics[m.metric], m.suffix, m.scale)}</strong>
        {c && Math.abs(c.relative) > 0.001 && <span className={`qa-small ${c.verdict === "changed" ? "qa-info" : `qa-${c.verdict}`}`}>{c.text}</span>}</span>;
    })}</div>}
  </li>;
}

function Commits({ route, first }) {
  const nav = useNav();
  const project = route.project;
  const [offsets, setOffsets] = useState(0);
  const query = { page: "project", project, ...(route.branch ? { branch: route.branch } : {}), ...(route.search ? { search: route.search } : {}) };
  const data = first.result?.structuredContent ?? {};
  const branches = strings(data.branches);
  const metrics = useMemo(() => { const of = list(data.metrics); return strings(data.shown_metrics).map(name => of.find(m => m.metric === name)).filter(Boolean).slice(0, 3); }, [data.metrics, data.shown_metrics]);
  const filter = patch => { setOffsets(0); nav.patch({ ...patch, given: undefined }); };
  return <>
    <div className="qa-row qa-table-bar">
      <ServerSearch value={route.search} onChange={search => filter({ search })} placeholder="Search commits" title="Messages, authors; branch:release, id:abc12"/>
      <Select label="Branch" value={route.branch} onChange={branch => filter({ branch })}>
        <option value="">all</option>
        {[...new Set([route.branch, text(data.reference_branch), ...branches].filter(Boolean))].map(branch => <option key={branch} value={branch}>{branch}</option>)}
      </Select>
    </div>
    <Loaded answer={first} what="the commits">{shown => {
      const commits = list(shown.commits);
      if (!commits.length) return <Empty>{route.search || route.branch ? <>No commit with results matches. <Button onClick={() => filter({ search: undefined, branch: undefined })}>Show all</Button></> : "No results yet."}</Empty>;
      return <>
        <ul className="qa-commits qa-tall">
          {commits.map((commit, i) => <Commit key={text(commit.commit)} commit={commit} before={commits[i + 1]} metrics={metrics} project={project}/>)}
          {Array.from({ length: offsets }, (_, i) => <More key={i} query={{ ...query, offset: (i + 1) * commits.length }} metrics={metrics} project={project} last={i === offsets - 1} onMore={() => setOffsets(offsets + 1)}/>)}
          {offsets === 0 && shown.more && <li className="qa-row qa-center"><Button onClick={() => setOffsets(1)}>Older commits</Button></li>}
        </ul>
      </>;
    }}</Loaded>
  </>;
}
const More = ({ query, metrics, project, last, onMore }) => <li><Loaded answer={useTool("browse", query)} what="older commits">{data => {
  const commits = list(data.commits);
  return <ul className="qa-commits">{commits.map((commit, i) => <Commit key={text(commit.commit)} commit={commit} before={commits[i + 1]} metrics={metrics} project={project}/>)}
    {last && data.more && <li className="qa-row qa-center"><Button onClick={onMore}>Older commits</Button></li>}
    {last && !data.more && <li className="qa-empty">That&apos;s all.</li>}</ul>;
}}</Loaded></li>;

// ----------------------------------------------------------------- metrics over commits

const PERIODS = [["30", "1 month"], ["90", "3 months"], ["365", "1 year"]];
export function HistoryCharts({ data }) {
  const points = list(data.points), series = list(data.series);
  useLooking(1, `the metrics ${series.map(s => quoted(s.metric)).join(", ")} of ${quoted(data.project)} over ${points.length} commits (label ${quoted(data.label)})`);
  if (!points.length) return <Empty>No results with the label {text(data.label)}{data.branch ? ` on ${text(data.branch)}` : ""} in this period.</Empty>;
  return <div className="qa-charts">{series.map((s, i) => <History key={i} series={s} points={points} data={data}/>)}</div>;
}
// The label to start from: `default`, the CI's, unless the last commits only have others (a nightly's)
export function usualLabel(commits) {
  const counts = new Map();
  for (const batch of list(commits).flatMap(c => list(c.batches))) counts.set(text(batch.label), (counts.get(text(batch.label)) ?? 0) + 1);
  return !counts.size || counts.has("default") ? "default" : [...counts].reduce((best, one) => one[1] > best[1] ? one : best)[0];
}
function HistoryTab({ route, project }) {
  const nav = useNav();
  const given = route.given?.history;
  const asked = route.history ?? {};
  const known = project.result?.structuredContent ?? {};
  // which label depends on the project's commits: we wait for them, unless someone chose
  const ready = asked.label || given || project.result || project.error;
  const label = asked.label ?? (text(given?.label) || usualLabel(known.commits));
  const answer = useAnswer("metric_history", !ready ? null : { project: route.project, label, limit: 200, days: Number(asked.days ?? 90), ...(asked.branch ? { branch: asked.branch } : {}), ...(asked.metrics?.length ? { metrics: asked.metrics } : {}) }, route.history ? undefined : given);
  const data = answer.result?.structuredContent ?? {};
  const branch = asked.branch ?? (text(data.branch) || text(known.reference_branch));
  const change = patch => nav.patch({ history: { label, branch: branch || undefined, ...asked, ...patch } });
  const labels = [...new Set(["default", label, ...list(known.commits).flatMap(c => list(c.batches).map(b => text(b.label)))].filter(Boolean))];
  const shown = list(data.series).map(s => text(s.metric));
  const metrics = [...new Set([...shown, ...list(known.metrics).map(m => text(m.metric))])];
  return <>
    <div className="qa-row qa-table-bar">
      <Choice label="Period" value={String(asked.days ?? 90)} onChange={days => change({ days })} options={PERIODS}/>
      <Select label="Label" value={label} onChange={next => change({ label: next })}>{labels.map(one => <option key={one} value={one}>{labelName(one)}</option>)}</Select>
      <Select label="Branch" value={branch} onChange={next => change({ branch: next })}>{[...new Set([branch, ...strings(known.branches)])].filter(Boolean).map(one => <option key={one} value={one}>{one}</option>)}</Select>
      {metrics.length > shown.length && <Select label="Add" value="" onChange={metric => metric && change({ metrics: [metric, ...(asked.metrics ?? shown)].slice(0, 8) })}><option value="">a metric…</option>{metrics.filter(m => !shown.includes(m)).map(m => <option key={m} value={m}>{m}</option>)}</Select>}
      {asked.metrics && <Button className="qa-quiet" onClick={() => change({ metrics: undefined })}>Main metrics</Button>}
      <Out quiet url={data.links?.history}>Open the History page</Out>
    </div>
    <Loaded answer={answer} what="the metrics">{found => <HistoryCharts data={found}/>}</Loaded>
  </>;
}

// ----------------------------------------------------------------- runs across commits

const STATUS_OPTIONS = [["", "any"], ["failed", "failed"], ["missed", "below target"], ["finished", "finished"], ["running,pending", "unfinished"]];
function RunsTab({ route }) {
  const nav = useNav();
  const given = route.given?.runs;
  const query = route.runs ?? given?.query ?? {};
  const args = { page: "runs", project: route.project, limit: 200 };
  for (const key of ["search", "input", "label", "status", "sort_by", "days"]) if (query[key]) args[key] = key === "days" ? Number(query[key]) : query[key];
  if (query.sort_by && query.worst_first) args.worst_first = true;
  const answer = useAnswer("browse", args, route.runs ? undefined : given);
  const data = answer.result?.structuredContent ?? {};
  const change = patch => nav.patch({ runs: { ...query, ...patch } });
  const order = query.sort_by ? `${query.sort_by}${query.worst_first ? " worst" : ""}` : "";
  return <>
    <div className="qa-row qa-table-bar">
      <ServerSearch value={query.search ?? undefined} onChange={search => change({ search })} placeholder="Search runs" title="Words of inputs and configurations, -word, denoise=2, psnr>30"/>
      {query.input && <Button aria-pressed onClick={() => change({ input: undefined })} title="Any input">{text(query.input)} <Icon icon="cross" size={11}/></Button>}
      <Select label="Status" value={query.status} onChange={status => change({ status })}>{STATUS_OPTIONS.map(([value, name]) => <option key={value} value={value}>{name}</option>)}</Select>
      <Select label="Label" value={query.label} onChange={label => change({ label })}><option value="">any</option>{[...new Set([query.label, "default", ...strings(data.labels)].filter(Boolean))].map(label => <option key={label} value={label}>{label}</option>)}</Select>
      <Select label="First" value={order} onChange={value => { const worst = !!value?.endsWith(" worst"); change({ sort_by: value?.replace(/ worst$/, ""), worst_first: worst }); }}>
        <option value="">latest</option>
        {list(data.metrics).flatMap(m => [<option key={text(m.metric)} value={text(m.metric)}>best {text(m.label)}</option>, <option key={`${text(m.metric)} worst`} value={`${text(m.metric)} worst`}>worst {text(m.label)}</option>])}
        <option value="duration worst">slowest</option></Select>
      <Select label="Last" value={String(query.days ?? 30)} onChange={days => change({ days })}>{[...new Set([7, 30, 90, 365, Number(query.days) || 30])].toSorted((a, b) => a - b).map(days => <option key={days} value={days}>{days} days</option>)}</Select>
      <Out quiet url={data.links?.runs}>Open the Runs page</Out>
    </div>
    <Loaded answer={answer} what="the runs">{found => <>
      <RunsAcross id={`runs ${JSON.stringify(query)}`} search={false} data={found} project={route.project}/>
      {found.more && <div className="qa-muted qa-small">The first {list(found.runs).length}: narrow the search to see others.</div>}
    </>}</Loaded>
  </>;
}

// ----------------------------------------------------------------- inputs, milestones

function InputsTab({ route }) {
  const nav = useNav();
  const [offset, setOffset] = useMemory("inputs offset", 0);
  const [search, setSearch] = useMemory("inputs search", undefined);
  const LIMIT = 200;
  const answer = useAnswer("browse", { page: "inputs", project: route.project, limit: LIMIT, ...(search ? { search } : {}), ...(offset ? { offset } : {}) }, search || offset ? undefined : route.given?.inputs);
  const data = answer.result?.structuredContent ?? {};
  const inputs = useMemo(() => list(data.inputs), [data.inputs]);
  const columns = useMemo(() => {
    const names = [...new Set(inputs.flatMap(input => Object.keys(input.metadata ?? {})))].slice(0, 30);
    return [
      { key: "path", name: "Input", value: i => text(i.path), render: i => <span className="qa-ellipsis qa-input" title={[i.database, i.path].map(text).filter(Boolean).join("/")}>{text(i.name) || text(i.path)}{i.missing && <span className="qa-warning"> missing</span>}</span> },
      { key: "runs", name: "Runs", numeric: true, highFirst: true, value: i => i.runs },
      { key: "last", name: "Last run", highFirst: true, value: i => text(i.last_run), render: i => <Ago date={i.last_run}/> },
      { key: "database", name: "Database", value: i => text(i.database), hidden: true },
      ...names.map((name, k) => ({ key: `m ${name}`, name, value: i => i.metadata?.[name], render: i => <span className="qa-ellipsis">{text(i.metadata?.[name])}</span>, hidden: k >= 5 })),
    ];
  }, [inputs]);
  return <>
    <div className="qa-row qa-table-bar"><ServerSearch value={search} onChange={next => { setOffset(0); setSearch(next); }} placeholder="Search all the inputs"/><Out quiet url={data.links?.inputs}>Open the Inputs page</Out></div>
    <Loaded answer={answer} what="the inputs">{found => <>
      <DataTable id="inputs" search={false} columns={columns} rows={inputs} rowKey={i => text(i.id ?? i.path)} unit="input" onOpen={input => nav.go({ page: "project", project: route.project, tab: "runs", runs: { input: text(input.path), days: 365 } })}/>
      {(offset > 0 || found.more) && <div className="qa-row qa-center"><Button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - LIMIT))}>Before</Button>
        <span className="qa-muted">{offset + 1}–{offset + inputs.length} of {Number(found.count).toLocaleString("en")}</span><Button disabled={!found.more} onClick={() => setOffset(offset + LIMIT)}>Next</Button></div>}
    </>}</Loaded>
  </>;
}

function Milestones({ data, project }) {
  const nav = useNav();
  const milestones = list(data.milestones);
  const latest = list(data.commits).find(c => !data.reference_branch || c.branch === data.reference_branch);
  if (!milestones.length) return <Empty>No milestones. People save them from a commit&apos;s page in the web app: a release, a good result to compare with.</Empty>;
  return <ul className="qa-commits">{milestones.map((m, i) => <li className="qa-commit" key={i}><div className="qa-grow">
    <button type="button" className="qa-commit-title" onClick={() => nav.go({ page: "batch", project, commit: text(m.commit), label: text(m.batch) || "default", tab: "overview" })}><Icon icon="star" size={12}/> {text(m.label) || text(m.name)}</button>
    <div className="qa-row qa-meta"><Sha commit={m.commit}/><Label label={m.batch}/><span className="qa-muted">{text(m.owner)}</span><Ago date={m.date}/>{m.shared === false && <span className="qa-badge">only you</span>}</div>
    {m.notes && <div className="qa-muted">{text(m.notes)}</div>}</div>
    {latest && latest.commit !== m.commit && <Button onClick={() => nav.go({ page: "batch", project, commit: text(latest.commit), label: usualLabel([latest]), tab: "overview", reference: text(m.name) })}>Compare the latest with it</Button>}
  </li>)}</ul>;
}

export function Project({ route }) {
  const nav = useNav();
  const tab = route.tab ?? "commits";
  // find_results' commits: without the branches, the metrics...: enough until people ask for more
  const given = route.given?.project ?? null;
  const first = useAnswer("browse", { page: "project", project: route.project, ...(route.branch ? { branch: route.branch } : {}), ...(route.search ? { search: route.search } : {}) }, given);
  const partial = !first.result && route.given?.commits ? { result: { structuredContent: route.given.commits }, loading: true } : first;
  const data = partial.result?.structuredContent ?? {};
  useLooking(0, `the project ${quoted(route.project)}, its ${tab === "history" ? "metrics over time" : tab}`);
  return <>
    <header className="qa-header"><h2>{route.project}</h2>
      {data.description && <div className="qa-muted">{text(data.description)}</div>}</header>
    <Tabs label="Views of the project" tabs={TABS.map(t => t.id === "milestones" && list(data.milestones).length ? { ...t, count: data.milestones.length } : t)} value={tab} onChange={next => nav.patch({ tab: next })}/>
    <div role="tabpanel" className="qa-panel" key={tab}>
      {tab === "commits" && <Commits key={`${route.branch} ${route.search}`} route={route} first={partial}/>}
      {tab === "history" && <HistoryTab route={route} project={first}/>}
      {tab === "runs" && <RunsTab route={route}/>}
      {tab === "inputs" && <InputsTab route={route}/>}
      {tab === "milestones" && <Loaded answer={first} what="the milestones">{found => <Milestones data={found} project={route.project}/>}</Loaded>}
    </div>
  </>;
}

export default Project;
