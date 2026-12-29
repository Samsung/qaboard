// Small pieces the pages share
import { useEffect, useRef, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { copy, openLink } from "./host";
import { ago, labelName, moment, plural, sha, text } from "./format";

export const Button = ({ className = "", ...props }) => <button type="button" className={`qa-button ${className}`} {...props}/>;

// A choice between a few values: buttons that touch. options: [[value, what it's called, hint?]]
export const Choice = ({ label, options, value, onChange }) => <span className="qa-group" role="group" aria-label={label}>
  {options.map(([option, name, hint]) => <Button key={option} aria-pressed={value === option} title={hint} onClick={() => onChange(option)}>{name}</Button>)}
</span>;

// tabs: [{ id, name, count? }]
export function Tabs({ label, tabs, value, onChange }) {
  const element = useRef(null);
  const move = event => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const next = (tabs.findIndex(tab => tab.id === value) + step + tabs.length) % tabs.length;
    onChange(tabs[next].id);
    element.current.children[next].focus();
  };
  // the tab that shows has the focus, not their list
  // oxlint-disable-next-line jsx-a11y/interactive-supports-focus
  return <div className="qa-tabs" role="tablist" aria-label={label} ref={element} onKeyDown={move}>
    {tabs.map(tab => <button type="button" key={tab.id} role="tab" aria-selected={tab.id === value} tabIndex={tab.id === value ? 0 : -1} onClick={() => onChange(tab.id)}>
      {tab.name}{tab.count !== undefined && <span className="qa-count">{Number(tab.count).toLocaleString("en")}</span>}
    </button>)}
  </div>;
}

export const Search = ({ value, onChange, placeholder, label = placeholder, ...props }) => <label className="qa-search">
  <Icon icon="search" size={12}/>
  <input type="search" value={value} placeholder={placeholder} aria-label={label} onChange={event => onChange(event.target.value)} {...props}/>
</label>;

// A search the server does: sent when people stop typing
export function ServerSearch({ value, onChange, ...props }) {
  const [typed, setTyped] = useState(value ?? "");
  const [from, setFrom] = useState(value);
  // the page was given another search
  if (from !== value) { setFrom(value); if ((value ?? "") !== typed.trim()) setTyped(value ?? ""); }
  const changed = useRef(onChange);
  useEffect(() => { changed.current = onChange; });
  useEffect(() => {
    if (typed.trim() === (value ?? "")) return undefined;
    const timer = setTimeout(() => changed.current(typed.trim() || undefined), 350);
    return () => clearTimeout(timer);
  }, [typed, value]);
  return <Search value={typed} onChange={setTyped} {...props}/>;
}

export const Select = ({ label, value, onChange, children, ...props }) => <label className="qa-select">
  <span className="qa-muted">{label}</span>
  <select value={value ?? ""} onChange={event => onChange(event.target.value || undefined)} {...props}>{children}</select>
</label>;

// Statuses are said by their icon and name, not only by a color (status_of in qaboard/evidence/runs.py)
const STATUSES = {
  finished: { icon: "tick", name: "finished", className: "qa-muted" },
  missed: { icon: "warning-sign", name: "misses targets", className: "qa-warning" },
  failed: { icon: "error", name: "failed", className: "qa-worse" },
  running: { icon: "refresh", name: "running", className: "qa-info" },
  pending: { icon: "time", name: "pending", className: "qa-muted" },
};
export const Status = ({ status, short = false, reason }) => {
  const { icon, name, className } = STATUSES[status] ?? { icon: "help", name: text(status) || "unknown", className: "qa-muted" };
  return <span className={`qa-status ${className}`} title={[name, text(reason)].filter(Boolean).join(": ")}><Icon icon={icon} size={12} title={short ? name : undefined}/>{!short && ` ${name}`}</span>;
};
export const statusName = status => STATUSES[status]?.name ?? text(status);

// A batch's runs: "18 runs", and what needs attention
export const RunCounts = ({ batch }) => <>
  {plural(Number(batch.runs) || 0, "run")}
  {!!batch.failed && <span className="qa-worse">, {text(batch.failed)} failed</span>}
  {!!batch.missed && <span className="qa-warning">, {text(batch.missed)} below target</span>}
  {!!batch.unfinished && <span className="qa-info">, {text(batch.unfinished)} unfinished</span>}
</>;

export const Ago = ({ date }) => <span className="qa-muted" title={moment(date)}>{ago(date)}</span>;
export const Label = ({ label }) => <span className="qa-badge" title={`The batch's label: ${text(label)}`}>{labelName(label)}</span>;

export function Copy({ value, what = "Copy", children }) {
  const [copied, setCopied] = useState(null);
  useEffect(() => {
    if (copied === null) return undefined;
    const timer = setTimeout(() => setCopied(null), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  return <Button className="qa-quiet" title={what} aria-label={what} onClick={async () => setCopied(await copy(typeof value === "function" ? value() : value))}>
    <Icon icon={copied === null ? "duplicate" : copied ? "tick" : "cross"} size={12}/>{children && <> {children}</>}
    <span className="qa-hidden" role="status">{copied === null ? "" : copied ? "Copied" : "This client doesn't let the app copy"}</span>
  </Button>;
}
export const Sha = ({ commit }) => <code title={text(commit)}>{sha(commit)}</code>;

export const Out = ({ url, children, quiet = false }) => typeof url === "string" && url
  ? <Button className={quiet ? "qa-quiet" : ""} onClick={() => openLink(url)} title="Opens in your browser">{children} <Icon icon="share" size={11}/></Button> : null;

// (what they say of the tools' arguments, "To compare..., pass `reference`.", is for the model)
export const Notes = ({ notes }) => (Array.isArray(notes) ? notes : []).map(note => text(note).split(/(?<=\.) (?=[A-Z])/).filter(sentence => !/\b(pass|call) `/.test(sentence)).join(" "))
  .filter(Boolean).map((note, i) => <div className="qa-note" key={i}><Icon icon="info-sign" size={12}/> {note.replaceAll("`", "")}</div>);

// What a page shows until its data is there, and instead when it can't be
export function Loaded({ answer, what, children }) {
  const { result, error, loading } = answer;
  if (error && !result) return <div className="qa-empty" role="alert"><p>QA-Board can't show {what}:</p><pre>{error.message}</pre></div>;
  if (!result) return <Loading what={what}/>;
  return <div className={loading ? "qa-loading" : undefined} aria-busy={loading || undefined}>{children(result.structuredContent ?? {}, result)}</div>;
}
export const Loading = ({ what }) => <div className="qa-empty" role="status"><span className="qa-spinner"/> Loading {what}…</div>;
export const Empty = ({ children }) => <div className="qa-empty">{children}</div>;
