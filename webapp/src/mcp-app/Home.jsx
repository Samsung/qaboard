// Where people start: what they ran lately, and the projects
import { useMemo } from "react";
import { Icon } from "@blueprintjs/core";

import { useLooking } from "./host";
import { useNav } from "./nav";
import { known, labelName, list, quoted, sha, text } from "./format";
import { useAnswer } from "./Batch";
import { Activity } from "./charts";
import { DataTable } from "./DataTable";
import { Ago, Button, Empty, Label, Loaded, Out } from "./ui";

function Work({ batches, milestones, person }) {
  const nav = useNav();
  if (!batches.length && !milestones.length) return <Empty>{person ? "Nothing" : "Nothing yet: your batches and tunings"} from the web app or a terminal show here.</Empty>;
  return <>
    <ul className="qa-commits qa-work">{batches.map((b, i) => <li className="qa-commit" key={i}><div className="qa-grow">
      <button type="button" className="qa-commit-title" onClick={() => nav.go({ page: "batch", project: text(b.project), commit: text(b.commit), label: text(b.label) || "default", tab: b.tuning ? "tuning" : "overview" })}>
        {b.tuning && <Icon icon="settings" size={12} title="A tuning"/>} {labelName(b.label)} <span className="qa-muted">{known(b.message)}</span></button>
      <div className="qa-row qa-meta"><Button className="qa-link" onClick={() => nav.go({ page: "project", project: text(b.project), tab: "commits" })}>{text(b.project)}</Button>
        <code>{sha(b.commit)}</code>{known(b.branch) && <span className="qa-muted">{known(b.branch)}</span>}<Ago date={b.date}/>
        <span className={b.failed ? "qa-worse" : b.missed ? "qa-warning" : b.unfinished ? "qa-info" : "qa-muted"}>{text(b.runs)}</span></div>
      {b.tuning && <div className="qa-muted qa-small">Tried {text(b.tuning).replaceAll("`", "")}</div>}
    </div></li>)}</ul>
    {milestones.length > 0 && <div className="qa-row qa-chips"><span className="qa-muted">Milestones:</span>{milestones.map((m, i) => <Button key={i} onClick={() => nav.go({ page: "batch", project: text(m.project), commit: text(m.commit), label: text(m.batch) || "default", tab: "overview" })}><Icon icon="star" size={11}/> {text(m.label)}</Button>)}</div>}
  </>;
}

const columns = [
  { key: "project", name: "Project", value: p => text(p.project), render: p => <span className="qa-ellipsis qa-input" title={text(p.description)}><strong>{text(p.project)}</strong> <span className="qa-muted">{text(p.description)}</span></span> },
  { key: "activity", name: "Activity", title: "Runs per day", highFirst: true, value: p => (Array.isArray(p.activity) ? p.activity : []).reduce((sum, v) => sum + (Number(v) || 0), 0), render: p => <Activity days={p.activity}/> },
  { key: "commits", name: "Commits", numeric: true, highFirst: true, value: p => p.commits, render: p => p.commits === null || p.commits === undefined ? "" : Number(p.commits).toLocaleString("en") },
  { key: "latest", name: "Latest results", highFirst: true, value: p => text(p.latest), render: p => <Ago date={p.latest}/> },
];

export function Home({ route }) {
  const nav = useNav();
  // find_results' projects, my_work: a part of the page
  const { home, projects: found, my_work } = route.given ?? {};
  const answer = useAnswer("browse", { page: "home" }, home ?? found ?? my_work);
  useLooking(0, my_work ? `${my_work.user ? `the work of ${quoted(my_work.user)}` : "their work"}` : "their projects and recent work");
  return <Loaded answer={answer} what="QA-Board">{data => <Page data={data} person={data.view === "my_work" ? data.user : null} everything={() => nav.go({ page: "home" })}/>}</Loaded>;
}

function Page({ data, person, everything }) {
  const nav = useNav();
  const projects = useMemo(() => list(data.projects), [data.projects]);
  const has_work = Array.isArray(data.batches);
  return <>
    {has_work && <><div className="qa-row qa-spread"><h2>{data.view === "my_work" ? `Work of ${text(person)}, the last ${text(data.days)} days` : `Your work${data.user?.full_name ? `, ${text(data.user.full_name)}` : ""}`}</h2>{data.view !== "home" && <Button onClick={everything}>All of QA-Board</Button>}</div>
      <Work batches={list(data.batches)} milestones={list(data.milestones)} person={person}/></>}
    {Array.isArray(data.ci) && data.ci.length > 0 && <><h3>The CI&apos;s results on their commits</h3><ul className="qa-list">{list(data.ci).map((c, i) => <li key={i}><Out quiet url={c.url}><code>{sha(c.commit)}</code> {text(c.message)}</Out> <Label label={c.label}/> <span className="qa-muted">{text(c.runs)}</span></li>)}</ul></>}
    {Array.isArray(data.projects) && <><div className="qa-row qa-spread qa-part"><h2>Projects</h2>{data.view === "projects" && <Button onClick={everything}>All of QA-Board</Button>}</div>
      <DataTable id="projects" columns={columns} rows={projects} rowKey={p => text(p.project)} unit="project" onOpen={p => nav.go({ page: "project", project: text(p.project), tab: "commits" })} empty="No projects yet"/></>}
  </>;
}

export default Home;
