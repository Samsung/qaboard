// `compare`: a commit's metrics next to its reference's, the tests that moved most, and their outputs
import { useMemo, useState } from "react";

import { ask, openLink, useLooking } from "./host";
import { allWhole, change, changeOf, delta, direction, directionHint, finite, list, number, plural, quoted, runId, text, verdictClass } from "./format";
import { DataTable } from "./DataTable";
import { useMemory, useNav } from "./nav";
import { TestOutputs } from "./outputs";
import { Button, Copy, Notes } from "./ui";

const count = value => Number(value) || 0;
const NONE = [];

// How the tests moved: better, worse, same, as a bar and in numbers
function Tests({ tests }) {
  const t = tests && { better: count(tests.better), worse: count(tests.worse), same: count(tests.same) };
  const total = t ? t.better + t.worse + t.same : 0;
  if (!total) return "–";
  return <><span className="qa-bar" title={`${t.better} better, ${t.worse} worse, ${t.same} same`}>
    {["better", "worse", "same"].map(way => t[way] > 0 && <span key={way} style={{ flexGrow: t[way] }} className={`qa-bar-${way}`}/>)}
  </span> <span className="qa-muted">{t.better}/{t.worse}/{t.same}</span></>;
}

const columns = [
  { key: "metric", name: "Metric", value: m => text(m.metric), render: m => <span title={[text(m.label), directionHint(m)].filter(Boolean).join(": ")}>{text(m.label || m.metric)} <span className="qa-muted">
    {direction(m) || "?"}{m.direction_guessed === true && "?"}{m.aggregation && m.aggregation !== "average" && ` ${text(m.aggregation)}`}</span></span> },
  { key: "ref", name: "Reference", numeric: true, highFirst: true, value: m => m.ref, render: m => number(m.ref, m.suffix, m.scale, allWhole(m.new, m.ref)) },
  { key: "new", name: "New", numeric: true, highFirst: true, value: m => m.new, render: m => <strong className={finite(m.target) && finite(m.new) && changeOf(m, m.new, m.target)?.verdict === "worse" ? "qa-missed" : undefined} title={finite(m.target) ? `target ${number(m.target, m.suffix, m.scale)}` : undefined}>{number(m.new, m.suffix, m.scale, allWhole(m.new, m.ref))}</strong> },
  { key: "change", name: "Change", title: "Between the averages of the runs, unless the metric says otherwise", numeric: true, highFirst: true, value: m => m.change === "absolute" ? m.delta : m.delta_relative,
    render: m => <span className={verdictClass(m.median)}>{m.change === "absolute" ? delta(m.delta, m) : change(m.delta_relative)}</span> },
  { key: "paired", name: "Per test", title: "The median of each test's change", numeric: true, highFirst: true, value: m => m.change === "absolute" ? m.paired_delta : m.paired_change, render: m => m.change === "absolute" ? delta(m.paired_delta, m) : change(m.paired_change) },
  { key: "tests", name: "Tests better / worse / same", highFirst: true, value: m => m.tests && `${text(m.tests.better)}/${text(m.tests.worse)}/${text(m.tests.same)}`, sort: m => m.tests && count(m.tests.worse) - count(m.tests.better), render: m => <Tests tests={m.tests}/> },
  { key: "consistency", name: "Tests moved", title: "A sign test: did tests move consistently one way?", value: m => text(m.consistency), render: m => {
    const said = text(m.consistency);
    return <span className={/better/.test(said) ? "qa-better" : /worse/.test(said) ? "qa-worse" : "qa-muted"} title={finite(m.sign_test_p) ? `sign test p=${m.sign_test_p.toPrecision(2)}` : ""}>{said}</span>;
  } },
];

// The tests that moved most on a metric: a click shows their outputs
function Movers({ mover, picked, onPick }) {
  const size = e => Math.abs(mover.change === "absolute" ? e.new - e.ref : e.delta_relative) || 0;
  const max = Math.max(...[...mover.regressions, ...mover.improvements].map(size), 1e-12);
  const side = (title, entries, verdict) => <div>
    <div className="qa-muted qa-small">{title}</div>
    {!entries.length ? <div className="qa-muted">None</div> : <div className="qa-scroll"><table className="qa-movers"><tbody>{entries.map((e, i) => <tr key={i} className="qa-clickable" aria-selected={picked === e} tabIndex={0}
      title={`Show the outputs of run ${runId(e.run_id)} next to the reference's`} onClick={() => onPick(e)} onKeyDown={event => event.key === "Enter" && onPick(e)}>
      <td className="qa-name">{text(e.test)}</td>
      <td className="qa-num qa-muted">{number(e.ref, "", mover.scale)} → {number(e.new, "", mover.scale)}</td>
      <td className={`qa-num qa-${verdict}`}>{mover.change === "absolute" ? delta(e.new - e.ref, mover) : change(e.delta_relative)}</td>
      <td className="qa-size" aria-hidden="true"><span className={`qa-bar-${verdict}`} style={{ width: `${Math.max(3, 100 * size(e) / max)}%` }}/></td>
    </tr>)}</tbody></table></div>}
  </div>;
  return <div className="qa-sides">{side("Worst regressions", mover.regressions, "worse")}{side("Best improvements", mover.improvements, "better")}</div>;
}

// nested: under the page of the commit, which has the title and the link
export function Compare({ data, nested = false }) {
  const nav = useNav();
  const [picked, setPicked] = useState(null);
  const commit = data.commit || {}, ref = data.reference || {};
  const ref_name = text(ref.name || data.reference_asked || text(ref.id).slice(0, 8) || "no reference");
  const label = text(commit.batch || "default");
  const metrics = useMemo(() => list(data.metrics), [data.metrics]);
  const movers = useMemo(() => list(data.movers).map(mover => ({ ...metrics.find(m => m.metric === mover.metric), ...mover, regressions: list(mover.regressions), improvements: list(mover.improvements) }))
    .filter(mover => mover.regressions.length || mover.improvements.length), [data.movers, metrics]);
  const [metric, setMetric] = useMemory("metric", null);
  const mover = movers.find(m => text(m.metric) === metric) ?? movers[0];
  const worst = movers.flatMap(m => m.regressions.slice(0, 1).map(r => ({ metric: m.metric, ...r })))[0];
  useLooking(0, nested ? "" : `the comparison of ${quoted(data.project)} ${quoted(text(commit.id).slice(0, 12))} (label ${quoted(label)}) with ${quoted(ref_name)}`);
  useLooking(1, nested && mover && metric ? `the tests that moved most on ${quoted(mover.metric)}` : "");
  const moved = m => movers.some(other => other.metric === m.metric);
  const pick = m => {
    if (moved(m)) { setMetric(text(m.metric)); setPicked(null); }
    else nav.patch({ tab: "runs" });
  };
  const summary = () => [`${text(data.project)} ${text(commit.id).slice(0, 8)} vs ${ref_name}`, ...metrics.map(m => `${text(m.metric)}: ${number(m.ref, m.suffix, m.scale)} → ${number(m.new, m.suffix, m.scale)} (${m.change === "absolute" ? delta(m.delta, m) : change(m.delta_relative)}), tests ${count(m.tests?.better)} better, ${count(m.tests?.worse)} worse`), text(data.links?.metrics_diff)].filter(Boolean).join("\n");
  return <>
    {!nested && <h2>{text(data.project)} {text(commit.id).slice(0, 8)} <span className="qa-muted">vs</span> {ref_name}</h2>}
    <div className="qa-sub">{!nested && <>{text(commit.message).split("\n")[0]} · label <code>{label}</code> · </>}{data.status !== "complete" && <span className="qa-badge qa-warning">{text(data.status)}</span>} {text(commit.runs?.total ?? "?")} runs
      {!!data.failed && <span className="qa-worse">, {text(data.failed)} failed{ref.id ? ` (${text(data.new_failures)} new)` : ""}</span>}
      {!!data.missed && <span className="qa-warning">, {text(data.missed)} {data.missed === 1 ? "misses its targets" : "miss their targets"}{ref.id ? ` (${text(data.new_misses)} new)` : ""}</span>}</div>
    <Notes notes={[data.chosen ? `Commit: ${text(data.chosen)}` : null, data.filter_ignored ? "The URL's filter isn't applied: the whole batch is compared." : null, ...(Array.isArray(data.messages) ? data.messages : [])].filter(Boolean)}/>
    <div className="qa-row qa-links">
      {!nested && <Button onClick={() => openLink(data.links?.metrics_diff)}>Open the Metrics diff</Button>}
      {worst && <Button onClick={() => ask(`Why did the metric ${quoted(worst.metric)} regress on the test ${quoted(worst.test)} (run ${runId(worst.run_id)} vs reference run ${runId(worst.reference_run_id)})? Look at its outputs with look_at_output.`)}>Ask about the worst regression</Button>}
      {!!data.failed && <Button onClick={() => ask(`Use failures to explain why runs failed in the project ${quoted(data.project)}, commit ${quoted(commit.id)}, label ${quoted(label)}.`)}>Why did {plural(Number(data.failed), "run")} fail?</Button>}
      {metrics.length > 0 && <Copy what="Copy a summary, for a message or a pull request" value={summary}>Summary</Copy>}
    </div>
    {metrics.length > 0 && <DataTable id="metrics" columns={columns} rows={metrics.length ? metrics : NONE} rowKey={m => text(m.metric)} unit="metric" plain={metrics.length <= 12}
      onOpen={nav.can("browse") || movers.length > 1 ? pick : undefined} opened={text(mover?.metric)}/>}
    {mover && <>
      <h3>{text(mover.label || mover.metric)}: tests that moved most <span className="qa-muted qa-small">click a test to see its outputs{movers.length > 1 ? ", a metric to see its tests" : ""}</span></h3>
      <Movers mover={mover} picked={picked} onPick={setPicked}/>
    </>}
    {picked && <div className="qa-peek" key={`${picked.run_id}`}><TestOutputs entry={picked}/></div>}
  </>;
}

export default Compare;
