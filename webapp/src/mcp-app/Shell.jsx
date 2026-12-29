// The bar above the pages: back and forward, where we are, going elsewhere by name or link
import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { callTool, canFullscreen, refresh, setDisplayMode, useHost } from "./host";
import { useTool } from "./useTool";
import { labelName, list, runName, sha, text } from "./format";
import { routeOf, useNav } from "./nav";
import { Button } from "./ui";

const is_link = typed => /^https?:\/\/\S+$/i.test(typed);
const is_commit = typed => /^[0-9a-f]{7,40}$/i.test(typed);

function GoTo() {
  const nav = useNav();
  const { route } = nav;
  const [typed, setTyped] = useState("");
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const [state, setState] = useState({});
  const input = useRef(null);
  const { result } = useTool("browse", open ? { page: "home" } : null);
  const projects = useMemo(() => list(result?.structuredContent?.projects).map(p => text(p.project)), [result]);
  const query = typed.trim();

  const ask = async (args, what) => {
    setState({ loading: true });
    try {
      const { structuredContent: data } = await callTool("browse", args);
      const next = routeOf(data);
      if (!next) throw new Error(`the app has no page for ${what}`);
      close();
      nav.go(next);
    } catch (error) { setState({ error }); }
  };
  const close = () => { setOpen(false); setTyped(""); setState({}); if (document.activeElement?.closest?.(".qa-goto")) document.activeElement.blur(); };
  const to = next => () => { close(); nav.go(next); };
  const items = [
    ...(is_link(query) ? [{ icon: "link", name: "Open this link", go: () => ask({ page: "open", url: query }, "this link") }] : []),
    ...(is_commit(query) && route.project ? [{ icon: "git-commit", name: `Commit ${sha(query)}`, hint: route.project, go: () => ask({ page: "batch", project: route.project, commit: query }, "this commit") }] : []),
    ...(!is_link(query) ? projects.filter(p => query.toLowerCase().split(/\s+/).every(word => p.toLowerCase().includes(word))).slice(0, 8).map(p => ({ icon: "projects", name: p, go: to({ page: "project", project: p, tab: "commits" }) })) : []),
    ...(query && !is_link(query) && route.project ? [
      { icon: "git-commit", name: `Commits like “${query}”`, hint: route.project, go: to({ page: "project", project: route.project, tab: "commits", search: query }) },
      { icon: "th-list", name: `Runs like “${query}”`, hint: route.project, go: to({ page: "project", project: route.project, tab: "runs", runs: { search: query } }) },
    ] : []),
  ];
  const chosen = Math.min(at, items.length - 1);
  // "/" from anywhere but a text
  useEffect(() => {
    const slash = event => { if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.target.closest?.("input, textarea, select, [contenteditable]")) { event.preventDefault(); input.current?.focus(); } };
    window.addEventListener("keydown", slash);
    return () => window.removeEventListener("keydown", slash);
  }, []);
  return <div className="qa-goto" onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}>
    <label className="qa-search"><Icon icon="search" size={12}/><input ref={input} type="search" value={typed} placeholder="Go to a project, a commit, or paste a link" aria-label="Go to" role="combobox" aria-expanded={open && items.length > 0} aria-controls="qa-goto"
      aria-activedescendant={open && items.length ? `qa-goto-${chosen}` : undefined}
      onFocus={() => setOpen(true)} onChange={event => { setTyped(event.target.value); setAt(0); setOpen(true); setState({}); }}
      onKeyDown={event => {
        if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); setAt(Math.max(0, Math.min(items.length - 1, chosen + (event.key === "ArrowDown" ? 1 : -1)))); }
        else if (event.key === "Enter") items[chosen]?.go();
        else if (event.key === "Escape") close();
      }}/></label>
    {open && (items.length > 0 || query || state.loading) && <div className="qa-goto-list" id="qa-goto" role="listbox" tabIndex={-1}>
      {state.loading ? <div className="qa-muted"><span className="qa-spinner"/> Opening…</div> : items.map((item, i) => <button type="button" role="option" id={`qa-goto-${i}`} key={i} aria-selected={i === chosen} tabIndex={-1} onClick={item.go} onPointerMove={() => setAt(i)}>
        <Icon icon={item.icon} size={12}/> <span className="qa-ellipsis">{item.name}</span> {item.hint && <span className="qa-muted qa-small">{item.hint}</span>}</button>)}
      {!state.loading && !items.length && <div className="qa-muted">Nothing by this name</div>}
      {state.error && <div className="qa-worse" role="alert">{state.error.message}</div>}
    </div>}
  </div>;
}

export function FullscreenToggle({ className = "" }) {
  const { context } = useHost();
  if (!canFullscreen(context)) return null;
  const fullscreen = context.displayMode === "fullscreen";
  return <Button className={className} onClick={() => setDisplayMode(fullscreen ? "inline" : "fullscreen")} aria-label={fullscreen ? "Exit fullscreen" : "Fullscreen"} title={fullscreen ? "Back in the conversation" : "More room"}>
    <Icon icon={fullscreen ? "minimize" : "maximize"} size={12}/> <span className="qa-wide">{fullscreen ? "Exit fullscreen" : "Fullscreen"}</span></Button>;
}

// Where we are: from QA-Board down to the run
export function crumbsOf(route, data = {}) {
  const project = route.project ?? data.project, commit = route.commit ?? (typeof data.commit === "string" ? data.commit : undefined);
  const crumbs = [{ name: "QA-Board", route: { page: "home" } }];
  if (project) crumbs.push({ name: project, route: { page: "project", project, tab: "commits" } });
  if (project && commit) {
    const label = route.label ?? data.batch ?? data.label ?? "default";
    const { reference, reference_label } = route;
    crumbs.push({ name: `${sha(commit)}${label !== "default" ? ` · ${labelName(label)}` : ""}`, route: { page: "batch", project, commit, label: text(label), tab: route.page === "run" ? "runs" : "overview", reference, reference_label } });
  }
  const run_id = route.run_id ?? data.run_id;
  if (run_id !== undefined && run_id !== null) crumbs.push({ name: route.name || (data.test ? text(data.test) : data.input ? runName(data) : `run ${text(run_id)}`), route: { page: "run", project, commit, label: route.label, run_id, reference_run_id: route.reference_run_id ?? data.reference_run_id ?? undefined } });
  return crumbs;
}

export function Shell({ data }) {
  const nav = useNav();
  // a page that shows a tool's answer as it is: its run's page is one click away
  const crumbs = crumbsOf(nav.route, nav.route.page === "result" ? data : nav.route.given?.[Object.keys(nav.route.given)[0]]);
  return <div className="qa-bar-top">
    <Button className="qa-quiet" aria-label="Back" title="Back" disabled={!nav.canBack} onClick={nav.back}><Icon icon="arrow-left" size={14}/></Button>
    <Button className="qa-quiet" aria-label="Forward" title="Forward" disabled={!nav.canForward} onClick={nav.forward}><Icon icon="arrow-right" size={14}/></Button>
    <nav aria-label="Where you are" className="qa-crumbs"><ol>{crumbs.map((crumb, i) => {
      const here = i === crumbs.length - 1 && crumb.route.page === nav.route.page;
      return <li key={i}>{i > 0 && <span className="qa-muted" aria-hidden="true">/</span>}<Button className="qa-quiet" aria-current={here ? "page" : undefined} disabled={here && !nav.route.reference && nav.route.page !== "project"} title={crumb.name} onClick={() => nav.go(crumb.route)}><span className="qa-ellipsis">{crumb.name}</span></Button></li>;
    })}</ol></nav>
    <GoTo/>
    {nav.route.page !== "result" && <Button className="qa-quiet" aria-label="Refresh" title="Ask QA-Board again" onClick={refresh}><Icon icon="refresh" size={14}/></Button>}
    <FullscreenToggle className="qa-quiet"/>
  </div>;
}

export default Shell;
