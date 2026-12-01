// The app of `qa mcp`: what a tool answered, as a view. The result's `structuredContent.view` says which
// (qaboard/evidence.py): compare, history, and look_at_output's (images, table, text, files).
import { Component, useEffect } from "react";

import { canFullscreen, openLink, setDisplayMode, useHost, useLooking } from "./host";
import { quoted, text, texts } from "./format";
import { History } from "./charts";
import { Compare } from "./Compare";
import { OutputResult } from "./outputs";

function HistoryView({ data }) {
  const points = Array.isArray(data.points) ? data.points.filter(p => p && typeof p === "object") : [];
  const series = Array.isArray(data.series) ? data.series.filter(s => s && typeof s === "object") : [];
  useLooking(0, `the metrics ${series.map(s => quoted(s.metric)).join(", ")} of ${quoted(data.project)} over ${points.length} commits (label ${quoted(data.label)})`);
  if (!points.length) return <div className="qa-empty">No results with the label {text(data.label)}.</div>;
  return <>
    <h2>{text(data.project)} <span className="qa-muted">· {text(data.branch || "all branches")} · label {text(data.label)} · {points.length} commits</span></h2>
    <div className="qa-row qa-links"><button type="button" className="qa-button" onClick={() => openLink(data.links?.history)}>Open the History page</button></div>
    <div className="qa-charts">{series.map((s, i) => <History key={i} series={s} points={points} data={data}/>)}</div>
  </>;
}

function Result({ result }) {
  const data = result.structuredContent || {};
  if (result.isError) return <pre>{texts(result).join("\n")}</pre>;
  if (data.view === "compare") return <Compare data={data}/>;
  if (data.view === "history") return <HistoryView data={data}/>;
  if (["images", "table", "text", "files"].includes(data.view)) return <OutputResult result={result}/>;
  // answers without a view of their own: their text, and their links
  return <>
    <pre>{texts(result)[0]}</pre>
    <div className="qa-row">{Object.entries(data.links || {}).map(([name, url]) =>
      <button type="button" className="qa-button" key={name} onClick={() => openLink(url)}>Open {name.replace(/_/g, " ")}</button>)}</div>
  </>;
}

// Results are data of any shape: one a view doesn't expect is shown as its text
class Boundary extends Component {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error) { console.warn("QA-Board: can't show this result", error); }
  render() { return this.state.failed ? <pre>{texts(this.props.result).join("\n")}</pre> : this.props.children; }
}

export function App() {
  const { context, result, received, cancelled } = useHost();
  const fullscreen = context.displayMode === "fullscreen";
  // the host's theme and its CSS variables (styles.css reads them); `bp6-dark` is the standalone viewers' dark theme
  useEffect(() => {
    const root = document.documentElement;
    for (const [name, value] of Object.entries(context.styles?.variables || {})) if (value) root.style.setProperty(name, value);
    const dark = context.theme ? context.theme === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "dark" : "light";
    root.classList.toggle("bp6-dark", dark);
    root.classList.toggle("qa-fullscreen", fullscreen);
  }, [context, fullscreen]);
  if (cancelled) return <div className="qa-empty">Cancelled.</div>;
  if (!result) return <div className="qa-empty">Waiting for QA-Board…</div>;
  return <>
    {canFullscreen(context) && <button type="button" className="qa-button qa-fullscreen-toggle" onClick={() => setDisplayMode(fullscreen ? "inline" : "fullscreen")}
      title={fullscreen ? "Back in the conversation" : "More room for the viewers"}>{fullscreen ? "Exit fullscreen" : "Fullscreen"}</button>}
    {/* a new result is a new page: nothing of the last one's state stays */}
    <Boundary key={received} result={result}><Result result={result}/></Boundary>
  </>;
}

export default App;
