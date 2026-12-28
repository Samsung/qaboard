// A run's output next to the reference's. Files the web app has a standalone viewer for (benchmarks, flame graphs,
// JUnit reports, conversations) and text open in it, from the files' content (the server's `read_output`, a tool for
// the app). The others, and those when it fails (too large, a host without tool calls): what `look_at_output` answers,
// like the model: images, or a table and curves.
// `compare_files` answers the same views for two files that aren't a run's: `data.compared` has what it was asked, for
// `read_files`, and `data.names` how to call them.
import { useEffect, useState } from "react";

import { BenchmarksReport } from "../viewers/benchmarks/BenchmarksReport";
import { FlameGraphReport } from "../viewers/flamegraph/FlameGraphReport";
import { JunitReport } from "../viewers/junit/JunitReport";
import { TranscriptReport } from "../viewers/transcript/TranscriptReport";
import { is_transcript } from "../viewers/fileTypes";

import { callTool, openLink, useHost, useLooking } from "./host";
import { images, quoted, runId, shortNames, text, texts } from "./format";
import { Curves } from "./charts";
import { Images } from "./images";
import { TextDiff } from "./TextDiff";

// The types of files (qaboard/evidence/outputs.py) that open in a viewer, from their content
const VIEWERS = ["benchmarks", "flame", "junit", "text"];
// ... and those look_at_output compares with the reference's
const COMPARED = ["image", "series", "plotly", "media", ...VIEWERS.filter(type => type !== "text")];

// The web app's colors of the new results and of the reference (src/design/sideColors.js)
const COLORS = {
  new: { css: "var(--qa-side-0)", hex: "#2d72d2", hex_dark: "#4c90f0", text: "#ffffff" },
  reference: { css: "var(--qa-side-1)", hex: "#9752fe", hex_dark: "#9c4bf5", text: "#ffffff" },
};

// { result } | { error } | {} while it loads
function useTool(name, args) {
  const key = args ? `${name} ${JSON.stringify(args)}` : null;
  const [answer, setAnswer] = useState({});
  useEffect(() => {
    if (!key) return;
    let current = true;
    const [tool, json] = [key.slice(0, key.indexOf(" ")), key.slice(key.indexOf(" ") + 1)];
    callTool(tool, JSON.parse(json)).then(result => current && setAnswer({ key, result }), error => current && setAnswer({ key, error }));
    return () => { current = false; };
  }, [key]);
  // the answer to what's asked now
  return answer.key === key ? answer : {};
}

// Inline, viewers take what they need, up to their usual height; fullscreen, what's left of the window
function useViewerHeight() {
  const fullscreen = useHost().context.displayMode === "fullscreen";
  const [height, setHeight] = useState(window.innerHeight);
  useEffect(() => {
    const resized = () => setHeight(window.innerHeight);
    window.addEventListener("resize", resized);
    return () => window.removeEventListener("resize", resized);
  }, []);
  return fullscreen ? Math.max(320, height - 190) : undefined;
}

const Links = ({ links, viewer = "the web app" }) => <div className="qa-row qa-links">
  {links?.run && <button type="button" className="qa-button" onClick={() => openLink(links.run)}>Open in {viewer}</button>}
  {links?.file && <button type="button" className="qa-button" onClick={() => openLink(links.file)}>Open the file</button>}
  {links?.reference_file && <button type="button" className="qa-button" onClick={() => openLink(links.reference_file)}>Open the reference</button>}
</div>;

function FilesTitle({ names }) {
  const short = shortNames(names);
  return <>
    <h2>{short.new} <span className="qa-muted">vs {short.reference}</span></h2>
    {(short.new !== names.new || short.reference !== names.reference) && <div className="qa-muted qa-small qa-places">{text(names.new)}<br/>{text(names.reference)}</div>}
  </>;
}

const Title = ({ data }) => data.names ? <FilesTitle names={data.names}/> : <h2>{text(data.path)} <span className="qa-muted">· run {text(data.run_id)}{data.reference_run_id ? ` vs ${text(data.reference_run_id)}` : ""}</span></h2>;

// The file in its viewer, from its content
export function Content({ data }) {
  const height = useViewerHeight();
  const labels = data.names ? { ...shortNames(data.names), colors: COLORS }
    : { new: `run ${text(data.run_id)}`, reference: data.reference_run_id ? `reference run ${text(data.reference_run_id)}` : "the reference", colors: COLORS };
  const path = text(data.path), declared = text(data.declared);
  const content = { text: text(data.new), ref_text: typeof data.reference === "string" ? data.reference : null };
  const as_text = <TextDiff {...content} labels={labels} truncated={!!data.truncated} height={height ?? 480}/>;
  // files named like a format that aren't in it: as text, like in the web app
  const fallback = message => <><div className="qa-sub">Not a file this viewer reads ({text(message)}): shown as text.</div>{as_text}</>;
  if (data.kind === "benchmarks")
    return <BenchmarksReport {...content} labels={labels} path={path} format={declared.split("/")[1]} height={height} fallback={fallback}/>;
  if (data.kind === "flame")
    // fullscreen, the graph takes the window's width
    return <FlameGraphReport text_new={content.text} text_ref={content.ref_text ?? undefined} labels={labels} path={path} max_width={height ? 4000 : undefined}/>;
  if (data.kind === "junit")
    return <JunitReport xml={content.text} ref_xml={content.ref_text} labels={labels} path={path} height={height}/>;
  if (declared.startsWith("transcript") || is_transcript(path))
    return <TranscriptReport {...content} labels={labels} path={path} height={height} fallback={fallback}/>;
  return as_text;
}

// summary: what to show meanwhile, and instead when the content can't be had (else `fallback`, rendered only then)
// compared: two files that aren't a run's, as `compare_files` was asked for them
function Viewer({ run_id, reference_run_id, path, compared, summary, fallback, title = true }) {
  const { result, error } = useTool(compared ? "read_files" : "read_output", compared ?? { run_id, path, ...(reference_run_id ? { reference_run_id } : {}) });
  const data = result?.structuredContent;
  if (error) return <>
    <div className="qa-sub">The viewer can't open this file ({error.message}): its summary instead.</div>
    {fallback ?? summary}
  </>;
  if (!data) return summary ?? <div className="qa-empty">Loading {text(path)}…</div>;
  return <>
    {title && <Title data={data}/>}
    <Links links={data.links}/>
    {(Array.isArray(data.notes) ? data.notes : []).map((note, i) => <div className="qa-sub" key={i}>{text(note)}</div>)}
    <Content data={data}/>
  </>;
}

// Outputs compared by their format: summary lines, a table, and curves of new and reference
// Inline code from the answers' Markdown
const inline = line => text(line).split(/`([^`]*)`/).map((part, i) => i % 2 ? <code key={i}>{part}</code> : part);
const MARKS = { better: "qa-better", worse: "qa-worse", changed: "qa-muted" };
function Table({ data }) {
  const rows = Array.isArray(data.rows) ? data.rows : [];
  const charts = Array.isArray(data.charts) ? data.charts.filter(chart => chart && typeof chart === "object") : [];
  return <>
    <h3>{inline(data.title)}</h3>
    {(Array.isArray(data.summary) ? data.summary : []).map((line, i) => <div className="qa-sub" key={i}>{inline(line)}</div>)}
    {rows.length > 0 && <div className="qa-scroll"><table>
      <thead><tr>{(Array.isArray(data.columns) ? data.columns : []).map((column, i) => <th key={i}>{text(column)}</th>)}</tr></thead>
      <tbody>{rows.map((row, i) => {
        const cells = Array.isArray(row?.cells) ? row.cells : [];
        return <tr key={i}>
          <td className="qa-name">{MARKS[row.verdict] && <span className={MARKS[row.verdict]} title={row.verdict}>● </span>}{text(cells[0])}</td>
          {cells.slice(1).map((cell, k) => <td key={k}>{text(cell)}</td>)}
        </tr>;
      })}</tbody>
    </table></div>}
    {Number(data.more) > 0 && <div className="qa-muted">… and {Number(data.more)} more: ask for them, or open the file.</div>}
    {charts.length > 0 && <div className="qa-charts">{charts.map((chart, i) => <Curves key={i} chart={chart}/>)}</div>}
  </>;
}

// What look_at_output answered, as the app shows it. nested: under another view, which has the title.
// plain: without the viewers, when they couldn't open the file
export function OutputResult({ result, nested = false, plain = false }) {
  const data = result.structuredContent || {};
  const said = texts(result);
  // nested: the view above said it
  useLooking(2, !data.path || nested ? "" : data.names ? `the file ${quoted(data.names.new)}, next to the reference ${quoted(data.names.reference)}` : `the file ${quoted(data.path)} of run ${runId(data.run_id)}${data.reference_run_id ? `, next to reference run ${runId(data.reference_run_id)}'s` : ""}`);
  if (result.isError) return <pre>{said.join("\n")}</pre>;
  if (data.view === "files") return <Files data={data} nested={nested}/>;
  const file = { run_id: data.run_id, reference_run_id: data.reference_run_id, path: data.path, compared: data.compared };
  if (data.view === "table") {
    const summary = <><Links links={data.links}/><Table data={data}/></>;
    return <>
      {!nested && <Title data={data}/>}
      {VIEWERS.includes(data.kind) && !plain ? <Viewer {...file} summary={summary} title={false}/> : summary}
    </>;
  }
  if (data.view === "images") return <>
    {!nested && <Title data={data}/>}
    <Links links={data.links} viewer="the image viewer"/>
    {data.names && (Array.isArray(data.notes) ? data.notes : []).map((note, i) => <div className="qa-sub" key={i}>{inline(note)}</div>)}
    {images(result).length ? <Images images={images(result)} data={data}/> : <pre>{said[0]}</pre>}
  </>;
  // text, and logs (read alone)
  const summary = <><pre>{said[0]}</pre><Links links={data.links}/></>;
  return data.view === "text" && data.path && !plain ? <Viewer {...file} summary={summary} title={!nested}/> : summary;
}

// A file of a run: in its viewer when it has one (asked for at once: no summary first), else what look_at_output
// says of it
export function Output({ run_id, reference_run_id, file, plain = false }) {
  const direct = VIEWERS.includes(file.type) && !plain;
  const { result, error } = useTool("look_at_output", direct ? null : { run_id, path: file.path, ...(reference_run_id ? { reference_run_id } : {}) });
  useLooking(2, `the file ${quoted(file.path)} of run ${runId(run_id)}${reference_run_id ? `, next to reference run ${runId(reference_run_id)}'s` : ""}`);
  if (direct) return <Viewer run_id={run_id} reference_run_id={reference_run_id} path={file.path} title={false}
    fallback={<Output run_id={run_id} reference_run_id={reference_run_id} file={file} plain/>}/>;
  if (error) return <pre>{error.message}</pre>;
  return result ? <OutputResult result={result} nested plain={plain}/> : <div className="qa-empty">Loading {text(file.path)}…</div>;
}

// A run's files: one opens under the list
export function Files({ data, nested = false, only_compared = false }) {
  const all = (Array.isArray(data.files) ? data.files : []).filter(file => file && typeof file.path === "string");
  // under a comparison: the files that say something next to the reference's, images first (they are what usually changes)
  const compared = only_compared ? all.filter(file => COMPARED.includes(file.type)).sort((a, b) => (a.type !== "image") - (b.type !== "image")).slice(0, 12) : [];
  const files = compared.length ? compared : all.slice(0, 200);
  const [opened, setOpened] = useState(compared[0]?.path ?? null);
  const file = files.find(f => f.path === opened);
  return <>
    {!nested && <h2>Files of run {text(data.run_id)}</h2>}
    <div className="qa-row">{files.map(f => <button type="button" className="qa-button" key={f.path} aria-pressed={f.path === opened} onClick={() => setOpened(f.path)}>
      {f.path}{f.type && !["text", "binary"].includes(f.type) && <span className="qa-muted"> {text(f.type)}</span>}
    </button>)}</div>
    {file && <div className="qa-output" key={file.path}><Output run_id={data.run_id} reference_run_id={data.reference_run_id} file={file}/></div>}
  </>;
}

// The outputs of a test picked in a comparison
export function TestOutputs({ entry }) {
  const { result, error } = useTool("look_at_output", { run_id: entry.run_id, ...(entry.reference_run_id ? { reference_run_id: entry.reference_run_id } : {}) });
  useLooking(1, `the outputs of the test ${quoted(entry.test)} (run ${runId(entry.run_id)}${entry.reference_run_id ? `, reference run ${runId(entry.reference_run_id)}` : ""})`);
  if (error) return <pre>{error.message}</pre>;
  if (!result) return <div className="qa-empty">Looking at run {text(entry.run_id)}…</div>;
  const data = result.structuredContent || {};
  return <>
    <h3>{text(entry.test)}: outputs</h3>
    {/* the reference of the comparison, not the one the files' listing found */}
    <Files data={{ ...data, run_id: entry.run_id, reference_run_id: entry.reference_run_id ?? data.reference_run_id }} nested only_compared/>
  </>;
}
