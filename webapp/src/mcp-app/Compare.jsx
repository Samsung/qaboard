// `compare`: a commit's metrics next to its reference's, the tests that moved most, and their outputs
import { useState } from "react";

import { ask, openLink, useLooking } from "./host";
import { change, delta, number, quoted, runId, text, verdictClass } from "./format";
import { TestOutputs } from "./outputs";

const list = value => Array.isArray(value) ? value.filter(item => item && typeof item === "object") : [];

function Metric({ m }) {
  const t = m.tests && { better: Number(m.tests.better) || 0, worse: Number(m.tests.worse) || 0, same: Number(m.tests.same) || 0 };
  const total = t ? t.better + t.worse + t.same : 0;
  const consistency = text(m.consistency);
  return <tr>
    <td className="qa-name" title={text(m.label)}>{text(m.metric)} <span className="qa-muted" title={`better when ${m.smaller_is_better ? "lower" : "higher"}${m.direction_guessed === true ? ": a guess from its name" : ""}`}>
      {m.smaller_is_better === true ? "↓" : m.smaller_is_better === false ? "↑" : "?"}{m.direction_guessed === true && "?"}{m.aggregation && m.aggregation !== "average" && ` ${text(m.aggregation)}`}</span></td>
    <td className="qa-num">{number(m.ref, m.suffix, m.scale)}</td><td className="qa-num">{number(m.new, m.suffix, m.scale)}</td>
    <td className={`qa-num ${verdictClass(m.median)}`}>{m.change === "absolute" ? delta(m.delta, m) : change(m.delta_relative)}</td>
    <td className="qa-num">{m.change === "absolute" ? delta(m.paired_delta, m) : change(m.paired_change)}</td>
    <td>{total ? <>
      <span className="qa-bar" title={`${t.better} better, ${t.worse} worse, ${t.same} same`}>
        <span style={{ width: `${100 * t.better / total}%`, background: "var(--qa-better)" }}/>
        <span style={{ width: `${100 * t.worse / total}%`, background: "var(--qa-worse)" }}/>
        <span style={{ width: `${100 * t.same / total}%`, background: "var(--qa-border)" }}/>
      </span> <span className="qa-muted">{t.better}/{t.worse}/{t.same}</span></> : "–"}</td>
    <td className={/better/.test(consistency) ? "qa-better" : /worse/.test(consistency) ? "qa-worse" : "qa-muted"}
      title={typeof m.sign_test_p === "number" ? `sign test p=${m.sign_test_p.toPrecision(2)}` : ""}>{consistency}</td>
  </tr>;
}

export function Compare({ data }) {
  const [picked, setPicked] = useState(null);
  const commit = data.commit || {}, ref = data.reference || {};
  const ref_name = text(ref.name || data.reference_asked || text(ref.id).slice(0, 8) || "no reference");
  const label = text(commit.batch || "default");
  const movers = list(data.movers).map(mover => ({ ...mover, regressions: list(mover.regressions), improvements: list(mover.improvements) }));
  const worst = movers.flatMap(m => m.regressions.slice(0, 1).map(r => ({ metric: m.metric, ...r })))[0];
  useLooking(0, `the comparison of ${quoted(data.project)} ${quoted(text(commit.id).slice(0, 12))} (label ${quoted(label)}) with ${quoted(ref_name)}`);
  const moved = (title, entries, cls, metric) => entries.length > 0 && <>
    <tr><th colSpan={4}>{title}</th></tr>
    {entries.map((e, i) => <tr key={i} className="qa-clickable" aria-selected={picked === e} tabIndex={0}
      title={`Show the outputs of run ${runId(e.run_id)} next to the reference's`}
      onClick={() => setPicked(e)} onKeyDown={event => event.key === "Enter" && setPicked(e)}>
      <td className="qa-name">{text(e.test)}</td><td className="qa-num">{number(e.ref)}</td><td className="qa-num">{number(e.new)}</td>
      <td className={`qa-num ${cls}`}>{metric.change === "absolute" ? delta(e.new - e.ref, metric) : change(e.delta_relative)}</td>
    </tr>)}
  </>;
  return <>
    <h2>{text(data.project)} {text(commit.id).slice(0, 8)} <span className="qa-muted">vs</span> {ref_name} {data.status !== "complete" && <span className="qa-badge qa-worse">{text(data.status)}</span>}</h2>
    <div className="qa-sub">{text(commit.message).split("\n")[0]} · label <code>{label}</code> · {text(commit.runs?.total ?? "?")} runs
      {!!data.failed && <span className="qa-worse">, {text(data.failed)} failed{ref.id ? ` (${text(data.new_failures)} new)` : ""}</span>}
      {!!data.missed && <span className="qa-warning">, {text(data.missed)} {data.missed === 1 ? "misses its targets" : "miss their targets"}{ref.id ? ` (${text(data.new_misses)} new)` : ""}</span>}</div>
    {data.chosen && <div className="qa-muted">Commit: {text(data.chosen)}</div>}
    {data.filter_ignored && <div className="qa-muted">The URL's filter isn't applied: the whole batch is compared.</div>}
    {(Array.isArray(data.messages) ? data.messages : []).map((message, i) => <div className="qa-muted" key={i}>• {text(message)}</div>)}
    <div className="qa-row qa-links">
      <button type="button" className="qa-button" onClick={() => openLink(data.links?.metrics_diff)}>Open the Metrics diff</button>
      {worst && <button type="button" className="qa-button" onClick={() => ask(`Why did the metric ${quoted(worst.metric)} regress on the test ${quoted(worst.test)} (run ${runId(worst.run_id)} vs reference run ${runId(worst.reference_run_id)})? Look at its outputs with look_at_output.`)}>Ask about the worst regression</button>}
      {!!data.failed && <button type="button" className="qa-button" onClick={() => ask(`Use failures to explain why runs failed in the project ${quoted(data.project)}, commit ${quoted(commit.id)}, label ${quoted(label)}.`)}>Why did {Number(data.failed)} run(s) fail?</button>}
    </div>
    <div className="qa-scroll"><table>
      <thead><tr><th>metric</th><th className="qa-num">reference</th><th className="qa-num">new</th><th className="qa-num">change</th><th className="qa-num">per test</th>
        <th>tests better/worse/same</th><th title="a sign test: did tests move consistently one way?">tests moved</th></tr></thead>
      <tbody>{list(data.metrics).slice(0, 15).map((m, i) => <Metric key={i} m={m}/>)}</tbody>
    </table></div>
    <div className="qa-muted qa-small">"change" compares the averages of the runs, unless the metric says otherwise; "per test" is the median of each test's change.</div>
    {movers.filter(mover => mover.regressions.length || mover.improvements.length).map((mover, i) => <div key={i}>
      <h3>{text(mover.metric)}: tests that moved most <span className="qa-muted qa-small">· click a test to see its outputs</span></h3>
      <div className="qa-scroll"><table>
        <thead><tr><th>test</th><th className="qa-num">reference</th><th className="qa-num">new</th><th className="qa-num">change</th></tr></thead>
        <tbody>
          {moved("Worst regressions", mover.regressions, "qa-worse", mover)}
          {moved("Best improvements", mover.improvements, "qa-better", mover)}
        </tbody>
      </table></div>
    </div>)}
    {picked && <div className="qa-output" key={`${picked.run_id}`}><TestOutputs entry={picked}/></div>}
  </>;
}

export default Compare;
