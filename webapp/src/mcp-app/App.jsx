// The app of `qa mcp`: QA-Board in the conversation. It starts on what a tool answered (the result's
// `structuredContent.view` says what: qaboard/evidence/answers.py), and people go on from there: `browse`, a tool for the app,
// gives the pages. With a `qa` that has no `browse`, or a host without tool calls, it shows the answer alone.
import { Component, useEffect, useMemo, useReducer, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { isDark, openLink, useHost, useLooking } from "./host";
import { list, plural, quoted, strings, text, texts } from "./format";
import { NavContext, canBrowse, pageKey, reduce, routeOf } from "./nav";
import { Batch } from "./Batch";
import { Compare } from "./Compare";
import { Failures } from "./Failures";
import { Home } from "./Home";
import { HistoryCharts, Project } from "./Project";
import { OutputResult } from "./outputs";
import { Run } from "./Run";
import { FullscreenToggle, Shell } from "./Shell";
import { Button } from "./ui";

function HistoryView({ data }) {
  useLooking(0, `the metrics ${list(data.series).map(s => quoted(s.metric)).join(", ")} of ${quoted(data.project)}`);
  return <>
    <h2>{text(data.project)} <span className="qa-muted">· {text(data.branch || "all branches")} · label {text(data.label)} · {plural(list(data.points).length, "commit")}</span></h2>
    <div className="qa-row qa-links"><Button onClick={() => openLink(data.links?.history)}>Open the History page</Button></div>
    <HistoryCharts data={data}/>
  </>;
}

// prepare_tuning's: people check the form and start it there
function LinkView({ data }) {
  const parameters = list([data.prefill?.parameters ?? data.prefill?.parameter_search].flat());
  useLooking(0, `a link to start a tuning of ${quoted(data.project)}`);
  return <div className="qa-card">
    <h2><Icon icon="settings" size={14}/> Tests to run, ready to check and start</h2>
    <dl className="qa-facts">
      <div><dt>Commit</dt><dd>{text(data.project)} <code>{text(data.commit).slice(0, 8)}</code></dd></div>
      {strings([data.prefill?.batches].flat()).length > 0 && <div><dt>Batches</dt><dd>{strings([data.prefill.batches].flat()).join(", ")}</dd></div>}
      {data.prefill?.label && <div><dt>Label</dt><dd>{text(data.prefill.label)}</dd></div>}
      {parameters.flatMap((set, i) => Object.entries(set).map(([name, values]) => <div key={`${i} ${name}`}><dt>{name}</dt><dd>{[values].flat().map(text).join(", ")}</dd></div>))}
      {data.tests > 0 && <div><dt>Tests</dt><dd>{text(data.tests)}</dd></div>}
    </dl>
    <Button className="qa-primary" onClick={() => openLink(data.url)}>Open the form, filled in <Icon icon="share" size={11}/></Button>
  </div>;
}

function Result({ result }) {
  const data = result.structuredContent || {};
  if (result.isError) return <pre>{texts(result).join("\n")}</pre>;
  if (data.view === "compare") return <Compare data={data}/>;
  if (data.view === "history") return <HistoryView data={data}/>;
  if (data.view === "failures") return <Failures data={data}/>;
  if (data.view === "link") return <LinkView data={data}/>;
  if (["images", "table", "text", "binary", "files", "identical"].includes(data.view)) return <OutputResult result={result}/>;
  // answers without a view of their own: their text, and their links
  return <>
    <pre>{texts(result)[0]}</pre>
    <div className="qa-row">{Object.entries(data.links || {}).map(([name, url]) =>
      <Button key={name} onClick={() => openLink(url)}>Open {name.replace(/_/g, " ")}</Button>)}</div>
  </>;
}

// Results are data of any shape: one a view doesn't expect is shown as its text
class Boundary extends Component {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error) { console.warn("QA-Board: can't show this result", error); }
  render() { return this.state.failed ? this.props.fallback : this.props.children; }
}

const PAGES = { home: Home, project: Project, batch: Batch, run: Run };

function Browser({ result }) {
  const data = result.structuredContent;
  const [state, dispatch] = useReducer(reduce, null, () => ({ stack: [routeOf(data) ?? { page: "result" }], at: 0 }));
  const [memory] = useState(() => new Map());
  const { stack, at } = state;
  const route = stack[at];
  const key = pageKey(route);
  const nav = useMemo(() => ({
    route, key, memory,
    canBack: at > 0, canForward: at < stack.length - 1,
    can: what => strings(data.can).includes(what),
    go: next => { dispatch({ type: "go", route: next }); window.scrollTo?.(0, 0); },
    patch: patch => dispatch({ type: "patch", patch }),
    replace: next => dispatch({ type: "patch", patch: next }),
    back: () => dispatch({ type: "back" }), forward: () => dispatch({ type: "forward" }),
    // whose the run or the file is, for the pages under this one
    within: () => { const { project, commit, label, reference, reference_label } = route; return { project, commit, label, reference, reference_label }; },
  }), [route, key, memory, at, stack.length, data]);
  const Page = PAGES[route.page];
  const failed = <div className="qa-empty">The app can&apos;t show this page.{route.given && at === 0 && <pre>{texts(result).join("\n")}</pre>}</div>;
  // a page keeps its state while its tabs and filters change; another commit, another reference is another page
  const page = `${at} ${key} ${route.page === "batch" ? `${route.reference ?? ""} ${route.reference_label ?? ""}` : ""}`;
  return <NavContext value={nav}>
    <Shell data={data}/>
    <main>{Page ? <Boundary key={page} fallback={failed}><Page route={route}/></Boundary> : <Result result={result}/>}</main>
  </NavContext>;
}

export function App() {
  const { context, capabilities, result, received, cancelled } = useHost();
  const fullscreen = context.displayMode === "fullscreen";
  // the host's theme and its CSS variables (styles.css reads them); `bp6-dark` is the standalone viewers' dark theme
  useEffect(() => {
    const root = document.documentElement;
    for (const [name, value] of Object.entries(context.styles?.variables || {})) if (value) root.style.setProperty(name, value);
    const dark = isDark(context);
    root.dataset.theme = dark ? "dark" : "light";
    root.classList.toggle("bp6-dark", dark);
    root.classList.toggle("qa-fullscreen", fullscreen);
  }, [context, fullscreen]);
  if (cancelled) return <div className="qa-empty">Cancelled.</div>;
  if (!result) return <div className="qa-empty">Waiting for QA-Board…</div>;
  // a new result is a new page: nothing of the last one's state stays
  return <Boundary key={received} fallback={<pre>{texts(result).join("\n")}</pre>}>
    {!result.isError && canBrowse(capabilities, result.structuredContent) ? <Browser result={result}/>
      : <><FullscreenToggle className="qa-fullscreen-toggle"/><Result result={result}/></>}
  </Boundary>;
}

export default App;
