// Why a batch's runs failed: grouped by their error, with the end of a log; and the runs that work but miss their targets
import { Icon } from "@blueprintjs/core";

import { ask, useLooking } from "./host";
import { list, plural, quoted, text } from "./format";
import { useOpenRun } from "./runs";
import { Button, Copy, Empty } from "./ui";

export function Failures({ data }) {
  const open = useOpenRun();
  const groups = list(data.groups), misses = list(data.misses);
  useLooking(1, `why ${Number(data.failed) || 0} runs failed`);
  if (!groups.length && !misses.length) return <Empty><Icon icon="tick-circle"/> No failed runs{data.runs ? ` among ${plural(Number(data.runs), "run")}` : ""}, none below target.</Empty>;
  const show = (run, all, tab) => open({ run_id: run.run_id, input: run.test }, all.map(r => ({ run_id: r.run_id, input: r.test })), { tab });
  return <>
    {groups.length > 0 && <div className="qa-row qa-spread"><span className="qa-sub">{plural(Number(data.failed) || 0, "failed run")}, {plural(groups.length, "cause")}</span>
      <Button onClick={() => ask(`Why did runs fail in the project ${quoted(data.project)}, commit ${quoted(data.commit)}, label ${quoted(data.label)}? Use failures, then suggest a fix.`)}>Ask why</Button></div>}
    {groups.map((group, i) => {
      const runs = list(group.runs), fresh = runs.filter(run => run.reference_failed === false).length;
      return <section className="qa-card" key={i}>
        <div className="qa-row qa-spread"><strong className="qa-worse"><Icon icon="error" size={14}/> {plural(runs.length, "run")}</strong>
          <span className="qa-muted">{data.reference ? fresh === runs.length ? "new: they worked in the reference" : fresh ? `${fresh} new, ${runs.length - fresh} failed in the reference too` : "they failed in the reference too" : ""}</span></div>
        <div className="qa-row"><code className="qa-signature">{text(group.signature)}</code><Copy what="Copy the error" value={text(group.signature)}/></div>
        <div className="qa-row qa-chips">{runs.map(run => <Button key={run.run_id} onClick={() => show(run, runs, "log")} title={run.attempts > 1 ? `after ${text(run.attempts)} attempts` : "Its log"}>{text(run.test)}{run.reference_failed === false && <span className="qa-worse"> new</span>}</Button>)}</div>
        {group.excerpt && <details open={i === 0}><summary>End of the log of run {text(group.excerpt_run)}</summary><pre>{text(group.excerpt)}</pre></details>}
      </section>;
    })}
    {misses.length > 0 && <section className="qa-card">
      <strong className="qa-warning"><Icon icon="warning-sign" size={14}/> {plural(Number(data.missed) || misses.length, "run")} below target</strong> <span className="qa-muted">They worked, their results aren&apos;t good enough</span>
      <ul className="qa-list">{misses.map(run => <li key={run.run_id}><Button className="qa-link" onClick={() => show(run, misses, "metrics")}>{text(run.test)}</Button> {text(run.reason)}</li>)}</ul>
    </section>}
  </>;
}

export default Failures;
