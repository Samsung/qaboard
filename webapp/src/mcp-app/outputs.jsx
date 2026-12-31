// A run's output next to the reference's. Files the web app has a standalone viewer for (benchmarks, flame graphs,
// JUnit reports, conversations, events), what we have viewers of our own for (series, tables, logged media, Plotly figures,
// sounds and videos) and text open in it, from the files' content (the server's `read_output`, a tool for the app). The
// others, and those when it fails (too large, a host without tool calls): what `look_at_output` answers, like the model:
// images, or a table and curves.
// `compare_files` answers the same views for two files that aren't a run's: `data.compared` has what it was asked, for
// `read_files`, and `data.names` how to call them.
import { useEffect, useMemo, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { FullAudioViewer } from "../viewers/audio/AudioViewer";
import { BenchmarksReport } from "../viewers/benchmarks/BenchmarksReport";
import { EventsList } from "../viewers/events/EventsList";
import { FlameGraphReport } from "../viewers/flamegraph/FlameGraphReport";
import { JunitReport } from "../viewers/junit/JunitReport";
import { TranscriptReport } from "../viewers/transcript/TranscriptReport";
import { is_audio, is_transcript, is_video } from "../viewers/fileTypes";

import { openLink, useHost, useLooking } from "./host";
import { useTool } from "./useTool";
import { images, list, quoted, runId, shortNames, text, texts } from "./format";
import { firstFile } from "./files";
import { useNav } from "./nav";
import { Curves } from "./charts";
import { CsvViewer } from "./CsvViewer";
import { BinaryViewer } from "./BinaryViewer";
import { FileBrowser } from "./FileBrowser";
import { Images } from "./images";
import { MediaViewer } from "./MediaViewer";
import { PlotlyViewer } from "./PlotlyViewer";
import { SeriesViewer } from "./SeriesViewer";
import { TextDiff } from "./TextDiff";
import { Loading } from "./ui";

// The types of files (qaboard/evidence/outputs.py) that open in a viewer, from their content
const VIEWERS = ["benchmarks", "flame", "junit", "series", "events", "media", "plotly", "text", "binary"];
const has_viewer = file => VIEWERS.includes(file.type) || is_audio(file.path) || is_video(file.path);

// The web app's colors of the new results and of the reference (src/design/sideColors.js)
const COLORS = {
  new: { css: "var(--qa-side-0)", hex: "#2d72d2", hex_dark: "#4c90f0", text: "#ffffff" },
  reference: { css: "var(--qa-side-1)", hex: "#9752fe", hex_dark: "#9c4bf5", text: "#ffffff" },
};

// Inline, viewers take what they need, up to their usual height; fullscreen, what's left of the window
function useViewerHeight() {
  const fullscreen = useHost().context.displayMode === "fullscreen";
  const [height, setHeight] = useState(window.innerHeight);
  useEffect(() => {
    const resized = () => setHeight(window.innerHeight);
    window.addEventListener("resize", resized);
    return () => window.removeEventListener("resize", resized);
  }, []);
  return fullscreen ? Math.max(320, height - 230) : undefined;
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

// Sounds and videos, as the data: URLs the server made of them: hosts let the app's frame play these
const played = (kind, url) => typeof url === "string" && url.startsWith(`data:${kind}/`) ? url : undefined;
function Videos({ data, labels }) {
  const sides = [["new", labels.new], ["reference", labels.reference]].filter(([side]) => played("video", data[side]));
  // both at the same moment
  const [videos] = useState(() => new Map());
  const follow = action => event => { for (const [side, video] of videos) if (video && video !== event.currentTarget && side) action(video, event.currentTarget); };
  return <div className="qa-media-sides">{sides.map(([side, name]) => <div className="qa-media-side" key={side}>
    <div className="qa-small"><span className={`qa-dot qa-dot-${side}`}/> {name}</div>
    {/* oxlint-disable-next-line jsx-a11y/media-has-caption -- a run's output: there are none */}
    <video controls loop muted playsInline src={played("video", data[side])} ref={video => { videos.set(side, video); }}
      onPlay={follow((other, video) => { if (Math.abs(other.currentTime - video.currentTime) > 0.1) other.currentTime = video.currentTime; if (other.paused) other.play().catch(() => {}); })}
      onPause={follow(other => other.pause())} onSeeked={follow((other, video) => { if (Math.abs(other.currentTime - video.currentTime) > 0.1) other.currentTime = video.currentTime; })}/>
  </div>)}</div>;
}

// The file in its viewer, from its content. onOpen(path): another file of the run. summary: what look_at_output says of it
export function Content({ data, onOpen = () => {}, summary }) {
  const height = useViewerHeight();
  const labels = data.names ? { ...shortNames(data.names), colors: COLORS }
    : { new: "this run", reference: "reference", colors: COLORS };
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
  if (data.kind === "series") return <SeriesViewer {...content} labels={labels} fallback={fallback}/>;
  if (data.kind === "events") return <EventsList {...content} labels={labels} height={height} fallback={fallback}/>;
  if (data.kind === "media") return <MediaViewer {...content} labels={labels} run_id={data.run_id} reference_run_id={data.reference_run_id} onOpen={onOpen} fallback={fallback}/>;
  if (data.kind === "plotly") return <PlotlyViewer {...content} labels={labels} origin={data.origin} path={path} fallback={summary ?? as_text} unreadable={fallback}/>;
  if (played("audio", data.new)) return <FullAudioViewer src={data.new} src_ref={played("audio", data.reference)} labels={labels}/>;
  if (played("video", data.new)) return <Videos data={data} labels={labels}/>;
  if (["csv", "text/csv"].includes(declared) || /\.(csv|tsv|xvg)(\.gz)?$/i.test(path))
    return <CsvViewer {...content} labels={labels} path={path} truncated={!!data.truncated} fallback={fallback}/>;
  return as_text;
}

// Binary files are read by parts, as people look at them
function Binary({ data, compared, layout }) {
  const height = useViewerHeight();
  const labels = data.names ? shortNames(data.names) : { new: "this run", reference: "reference" };
  return <BinaryViewer data={data} compared={compared} layout={layout} height={height} labels={{ first: labels.new, second: labels.reference, colors: { first: COLORS.new, second: COLORS.reference } }}/>;
}

// summary: what to show meanwhile, and instead when the content can't be had (else `fallback`, rendered only then)
// compared: two files that aren't a run's, as `compare_files` was asked for them
// layout: how the model read a binary file
function Viewer({ run_id, reference_run_id, path, compared, layout, summary, fallback, onOpen, title = true }) {
  const { result, error } = useTool(compared ? "read_files" : "read_output", compared ?? { run_id, path, ...(reference_run_id ? { reference_run_id } : {}) });
  const data = result?.structuredContent;
  if (error) return <>
    <div className="qa-sub">The viewer can't open this file ({error.message}): its summary instead.</div>
    {fallback ?? summary}
  </>;
  if (!data) return summary ?? <Loading what={text(path)}/>;
  return <>
    {title && <Title data={data}/>}
    <Links links={data.links}/>
    {(Array.isArray(data.notes) ? data.notes : []).map((note, i) => <div className="qa-sub" key={i}>{text(note)}</div>)}
    {data.kind === "binary" ? <Binary data={data} compared={compared} layout={layout}/> : <Content data={data} onOpen={onOpen} summary={fallback ?? summary}/>}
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
  if (data.view === "identical" && data.run_id) return <>
    {!nested && <Title data={data}/>}
    <div className="qa-sub"><Icon icon="equals" size={12}/> The same file as the reference's.</div>
    <Output run_id={data.run_id} file={{ path: text(data.path) }} alone/>
  </>;
  const file = { run_id: data.run_id, reference_run_id: data.reference_run_id, path: data.path, compared: data.compared };
  if (data.view === "table") {
    const summary = <><Links links={data.links}/><Table data={data}/></>;
    return <>
      {!nested && <Title data={data}/>}
      {VIEWERS.includes(data.kind) && !plain ? <Viewer {...file} summary={summary} title={false}/> : summary}
    </>;
  }
  // the model got a matrix as images: people get the numbers
  if (data.view === "binary" && data.path && !plain) return <Viewer {...file} layout={text(data.layout)} title={!nested}
    summary={<><Links links={data.links}/>{images(result).length ? <Images images={images(result)} data={data}/> : <pre>{said[0]}</pre>}</>}/>;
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
// says of it. alone: without a reference's
export function Output({ run_id, reference_run_id, file, onOpen, plain = false, alone = false }) {
  const direct = has_viewer(file) && !plain;
  const { result, error } = useTool("look_at_output", direct ? null : { run_id, path: file.path, ...(reference_run_id ? { reference_run_id } : {}), ...(alone ? { compare_with_reference: false } : {}) });
  useLooking(2, `the file ${quoted(file.path)} of run ${runId(run_id)}${reference_run_id ? `, next to reference run ${runId(reference_run_id)}'s` : ""}`);
  if (direct) return <Viewer run_id={run_id} reference_run_id={reference_run_id} path={file.path} title={false} onOpen={onOpen}
    fallback={<Output run_id={run_id} reference_run_id={reference_run_id} file={file} plain/>}/>;
  if (error) return <pre>{error.message}</pre>;
  return result ? <OutputResult result={result} nested plain={plain}/> : <Loading what={text(file.path)}/>;
}

// A run's files, one of them open. path, onPath: the one the page says; without them, our own.
// first: something opens before people choose
export function Files({ data, nested = false, first = false, path, onPath }) {
  const files = useMemo(() => list(data.files).filter(file => typeof file.path === "string"), [data.files]);
  const [chosen, setChosen] = useState(null);
  const by_default = useMemo(() => first ? firstFile(files)?.path : files.length === 1 ? files[0].path : null, [first, files]);
  const opened = path ?? chosen ?? by_default;
  const open = next => { setChosen(next); onPath?.(next); };
  // (a file that a viewer opens may not be in the list: it was cut, or is one of many logged)
  const file = opened ? files.find(f => f.path === opened) ?? { path: opened } : null;
  if (!files.length) return <div className="qa-empty">This run has no files.</div>;
  return <>
    {!nested && <h2>Files of run {text(data.run_id)}</h2>}
    <FileBrowser id={`run ${runId(data.run_id)}`} files={files} count={data.files_count} opened={opened} onOpen={f => open(f.path)}>
      {file && <div key={file.path}>
        <Output run_id={data.run_id} reference_run_id={file.change === "only in this run" ? undefined : data.reference_run_id} file={file} onOpen={open} alone={file.change === "only in this run"}/>
      </div>}
    </FileBrowser>
  </>;
}

// The outputs of a test picked in a comparison
export function TestOutputs({ entry }) {
  const nav = useNav();
  const { result, error } = useTool("look_at_output", { run_id: entry.run_id, ...(entry.reference_run_id ? { reference_run_id: entry.reference_run_id } : {}) });
  useLooking(1, `the outputs of the test ${quoted(entry.test)} (run ${runId(entry.run_id)}${entry.reference_run_id ? `, reference run ${runId(entry.reference_run_id)}` : ""})`);
  if (error) return <pre>{error.message}</pre>;
  if (!result) return <Loading what={`run ${text(entry.run_id)}`}/>;
  const data = result.structuredContent || {};
  return <>
    <div className="qa-row qa-spread"><h3>{text(entry.test)}: outputs</h3>
      {nav.can("browse") && <button type="button" className="qa-button" onClick={() => nav.go({ page: "run", run_id: entry.run_id, reference_run_id: entry.reference_run_id, ...nav.within() })}>Open the run</button>}</div>
    {/* the reference of the comparison, not the one the files' listing found */}
    <Files data={{ ...data, run_id: entry.run_id, reference_run_id: entry.reference_run_id ?? data.reference_run_id }} nested first/>
  </>;
}
