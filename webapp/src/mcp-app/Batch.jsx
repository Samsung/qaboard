// A commit's batch next to a reference's: what changed, its runs, their images, why some failed, what a tuning found
import { useState } from "react";
import { Icon, PopoverNext } from "@blueprintjs/core";

import { useHost, useLooking } from "./host";
import { useTool } from "./useTool";
import { batchArgs, useNav } from "./nav";
import { isCommit, known, labelName, list, quoted, sha, strings, text } from "./format";
import { BatchRuns } from "./runs";
import { Compare } from "./Compare";
import { ContactSheet } from "./ContactSheet";
import { Failures } from "./Failures";
import { Tuning, TryMore } from "./Tuning";
import { Ago, Button, Copy, Label, Loaded, Loading, Notes, Out, Search, Select, Sha, Tabs } from "./ui";

// What a page has: the answer it was opened with until people ask for what's new, else the tool's
export function useAnswer(name, args, given) {
  const { refreshed } = useHost();
  const [from] = useState(refreshed);
  const asked = !given || refreshed !== from;
  const answer = useTool(name, asked ? args : null, { keep: true });
  return asked ? (given && !answer.result && !answer.error ? { result: { structuredContent: given }, loading: true } : answer) : { result: { structuredContent: given }, loading: false };
}

// Pick what a batch is compared with: a branch, a milestone, a commit, or another batch of this commit
function Reference({ route, name, batches }) {
  const nav = useNav();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const { result, loading } = useTool("browse", open ? { page: "project", project: route.project } : null);
  const data = result?.structuredContent ?? {};
  const pick = (reference, reference_label) => { setOpen(false); nav.go({ ...route, given: undefined, reference, reference_label }); };
  const matches = value => text(value).toLowerCase().includes(typed.trim().toLowerCase());
  const groups = [
    ["Milestones", list(data.milestones).map(m => ({ id: text(m.name), name: text(m.label) || text(m.name), hint: sha(m.commit), label: text(m.batch) }))],
    ["Other batches of this commit", batches.filter(b => b.label !== route.label).map(b => ({ id: route.commit, name: labelName(b.label), hint: "", label: text(b.label) }))],
    ["Branches", strings(data.branches).map(b => ({ id: b, name: b, hint: b === data.reference_branch ? "the reference branch" : "" }))],
    ["Latest commits", list(data.commits).filter(c => c.commit !== route.commit).map(c => ({ id: text(c.commit), name: `${sha(c.commit)} ${text(c.message)}`, hint: text(c.branch) }))],
  ].map(([title, items]) => [title, items.filter(item => matches(`${item.name} ${item.id}`)).slice(0, 8)]).filter(([, items]) => items.length);
  return <PopoverNext isOpen={open} onInteraction={setOpen} placement="bottom-start" content={<div className="qa-menu qa-picker">
    {/* people open it to type. No <form>: hosts sandbox the app without `allow-forms` */}
    {/* oxlint-disable-next-line jsx-a11y/no-autofocus */}
    <Search autoFocus value={typed} onChange={setTyped} onKeyDown={event => event.key === "Enter" && typed.trim() && pick(typed.trim())} placeholder="A branch, milestone or commit"/>
    {route.reference && <Button className="qa-item" onClick={() => pick(undefined, undefined)}>The project&apos;s default</Button>}
    {loading && !result && <Loading what="what to compare with"/>}
    {groups.map(([title, items]) => <div key={title}><div className="qa-muted qa-small">{title}</div>{items.map((item, i) => <Button key={i} className="qa-item" onClick={() => pick(item.id, item.label && item.label !== route.label ? item.label : undefined)}><span className="qa-ellipsis">{item.name}</span> <span className="qa-muted qa-small">{item.hint}</span></Button>)}</div>)}
    {typed.trim() && <Button className="qa-item" onClick={() => pick(typed.trim())}>Compare with “{typed.trim()}”</Button>}
  </div>}>
    <Button title="Compare with something else">vs {name || "…"} <Icon icon="caret-down" size={12}/></Button>
  </PopoverNext>;
}

const Overview = ({ route }) => {
  const answer = useAnswer("compare", batchArgs(route), route.given?.compare);
  return <Loaded answer={answer} what="the comparison">{data => <Compare data={data} nested/>}</Loaded>;
};
const FailuresTab = ({ route }) => <Loaded answer={useAnswer("failures", batchArgs(route), route.given?.failures)} what="the failures">{data => <Failures data={data}/>}</Loaded>;
function TuningTab({ route }) {
  const answer = useAnswer("tuning_results", { ...batchArgs(route), top: 50 }, route.given?.tuning);
  // not a tuning: what can be tried (the rest of the message is about the model's tools)
  if (answer.error && !answer.result) return <><div className="qa-note"><Icon icon="info-sign" size={12}/> {answer.error.message.split(/(?<=\.) (?=`)/)[0].replaceAll("`", "")}</div><h3>Try values on this commit</h3><TryMore route={route} effects={[]}/></>;
  return <Loaded answer={answer} what="the tuning">{data => <Tuning data={data} route={route}/>}</Loaded>;
}

export function Batch({ route }) {
  const nav = useNav();
  const given = route.given ?? {};
  const its_runs = given.batch?.runs ? given.batch : null;  // (runs_table's answer has rows of cells)
  const compares = isCommit(route.commit);
  const tab = compares ? route.tab ?? "overview" : route.tab === "overview" || !route.tab ? "runs" : route.tab;
  // the comparison says enough of the commit for its own tab: the runs are asked for when they show
  const needs_runs = !given.compare || ["runs", "outputs"].includes(tab);
  const page = useAnswer("browse", needs_runs ? { page: "batch", ...batchArgs(route) } : null, its_runs);
  const data = page.result?.structuredContent;
  const compare = given.compare;
  const commit = data?.commit ?? compare?.commit ?? {};
  const reference = data ? data.reference : compare?.reference?.id ? compare.reference : null;
  const batches = list(data?.batches);
  const runs = list(data?.runs);
  const count = status => runs.filter(run => run.status === status).length;
  const failed = data ? count("failed") : compare?.failed;
  const missed = data ? count("missed") : compare?.missed;
  const total = data?.count ?? (typeof compare?.commit?.runs === "object" ? compare.commit.runs?.total : undefined);
  const name = text(reference?.name).length === 40 ? sha(reference.name) : text(reference?.name);
  useLooking(0, `${tab === "overview" ? "the comparison" : `the ${tab}`} of ${quoted(route.project)} ${quoted(text(route.commit).slice(0, 12))} (label ${quoted(route.label)})${name ? ` with ${quoted(name)}` : ""}`);
  const id = `batch ${route.label} ${route.reference ?? ""} ${route.reference_label ?? ""}`;
  const tabs = [
    ...(compares ? [{ id: "overview", name: "Overview" }] : []), { id: "runs", name: "Runs", count: total }, { id: "outputs", name: "Images" },
    { id: "failures", name: "Problems", count: Number(failed) + Number(missed) || undefined }, { id: "tuning", name: "Tuning" },
  ];
  return <>
    <header className="qa-header">
      <h2 className="qa-ellipsis" title={text(commit.message)}>{known(commit.message).split("\n")[0] || (compares ? `Commit ${sha(route.commit)}` : "Runs without a commit")}</h2>
      <div className="qa-row qa-meta">
        <span><Sha commit={route.commit}/><Copy what="Copy the commit's id" value={text(route.commit)}/></span>
        {known(commit.branch) && <span className="qa-muted"><Icon icon="git-branch" size={12}/> {known(commit.branch)}</span>}
        {(commit.committer || commit.committer_name) && <span className="qa-muted">{text(commit.committer || commit.committer_name)}</span>}
        {commit.date && <Ago date={commit.date}/>}
        {batches.length > 1 ? <Select label="Label" value={route.label} onChange={label => nav.go({ ...route, label, given: undefined, reference_label: undefined })}>
          {batches.map(b => <option key={text(b.label)} value={text(b.label)}>{labelName(b.label)} ({text(b.runs)})</option>)}</Select> : <Label label={route.label}/>}
        {compares && <Reference route={route} name={page.error ? "" : name || (data || compare ? "nothing" : "")} batches={batches}/>}
        <Out quiet url={data?.links?.metrics_diff ?? compare?.links?.metrics_diff ?? data?.links?.commit}>{reference ? "Open the Metrics diff" : "Open in the web app"}</Out>
      </div>
      {tab !== "overview" && <Notes notes={strings(data?.messages)}/>}
    </header>
    <Tabs label="Views of the commit" tabs={tabs} value={tab} onChange={next => nav.patch({ tab: next })}/>
    <div role="tabpanel" className="qa-panel" key={`${tab} ${id}`}>
      {tab === "overview" && <Overview route={route}/>}
      {tab === "runs" && <Loaded answer={page} what="the runs">{shown => <BatchRuns id={`${id} ${route.filter ?? ""}`} data={shown} filter={route.filter}/>}</Loaded>}
      {tab === "outputs" && <Loaded answer={page} what="the runs">{shown => <ContactSheet id={id} data={shown}/>}</Loaded>}
      {tab === "failures" && <FailuresTab route={route}/>}
      {tab === "tuning" && <TuningTab route={route}/>}
    </div>
  </>;
}

export default Batch;
