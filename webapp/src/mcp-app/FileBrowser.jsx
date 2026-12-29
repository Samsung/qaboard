// A run's files: a list on the side, by folder, to search and to walk with the arrows; the one that's open next to it,
// with the reference's
import { useMemo, useRef } from "react";
import { Icon } from "@blueprintjs/core";

import { bytes, plural, text } from "./format";
import { byFolder, differs, isGone, kindOf, matching, nameOf } from "./files";
import { useMemory } from "./nav";
import { Button, Choice, Empty, Search } from "./ui";

// Rows in the page at once: people search in longer lists
const MAX_ROWS = 400;
const ICONS = {
  image: "media", plotly: "timeline-line-chart", series: "timeline-line-chart", media: "layers", benchmarks: "stopwatch", junit: "endorsed", events: "timeline-events",
  video: "video", audio: "volume-up", table: "th", flame: "flame", trajectory: "route", text: "document",
};
const CHANGES = { changed: ["changed", "qa-info"], "only in this run": ["new", "qa-better"], "only in the reference": ["gone", "qa-worse"] };

// It has the name of the file that's open. files: [{ path, type?, size?, change?, declared? }]. count: how many there are, when the list was cut
export function FileBrowser({ id, files, count, opened, onOpen, children }) {
  const [query, setQuery] = useMemory(`${id} files`, "");
  const changed = useMemo(() => files.filter(file => differs(file) || isGone(file)).length, [files]);
  const [only, setOnly] = useMemory(`${id} only`, "all");
  const [closed, setClosed] = useMemory(`${id} closed`, []);
  // for all the runs: people who want the room want it on the next one too
  const [hidden, setHidden] = useMemory("files hidden", false);
  const side = useRef(null);
  const found = useMemo(() => matching(files, { query, only }), [files, query, only]);
  const total = found.length;
  // the folders' rows, until there are too many
  const shown = useMemo(() => {
    const folders = [];
    let left = MAX_ROWS;
    for (const { folder, files: of } of byFolder(found)) {
      const is_closed = !query && closed.includes(folder);
      const rows = is_closed ? [] : of.slice(0, left);
      left -= rows.length;
      folders.push({ folder, count: of.length, is_closed, rows });
    }
    return folders;
  }, [found, closed, query]);
  const keys = event => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step || !event.target.matches("[data-file]")) return;
    event.preventDefault();
    const all = [...side.current.querySelectorAll("[data-file]:not(:disabled)")];
    const next = all[all.indexOf(event.target) + step];
    if (next) { next.focus(); next.click(); }
  };
  // one file needs no list
  if (files.length === 1 && files[0].path === opened) return <div className="qa-output"><div className="qa-file-name"><code>{opened}</code></div>{children}</div>;
  return <div className={`qa-files${hidden && opened ? " qa-files-alone" : ""}`}>
    {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions */}
    {!(hidden && opened) && <nav className="qa-files-side" aria-label="Files" ref={side} onKeyDown={keys}>
      {files.length > 8 && <Search value={query} onChange={setQuery} placeholder={`Search ${plural(count ?? files.length, "file")}`}/>}
      {changed > 0 && changed < files.length && <Choice label="Files shown" value={only} onChange={setOnly} options={[["all", `All ${files.length}`], ["changed", `Changed ${changed}`, "Different from the reference's, new or gone"]]}/>}
      <div className="qa-files-list">
        {shown.map(({ folder, count: nb, is_closed, rows }) => <div key={folder}>
            {folder && <button type="button" className="qa-folder" aria-expanded={!is_closed} title={folder} onClick={() => setClosed(is_closed ? closed.filter(f => f !== folder) : [...closed, folder])}>
              <Icon icon={is_closed ? "chevron-right" : "chevron-down"} size={12}/> <span className="qa-ellipsis qa-from-end"><bdi>{folder}</bdi></span> <span className="qa-count">{nb}</span></button>}
            {rows.map(file => {
              const [change, className] = CHANGES[file.change] ?? [];
              return <button type="button" key={file.path} data-file aria-pressed={file.path === opened} disabled={isGone(file)} onClick={() => onOpen(file)}
                className={`qa-file${folder ? " qa-file-in" : ""}`} title={[file.path, bytes(file.size), file.change && `${file.change}${change === "changed" ? " from the reference's" : ""}`].filter(Boolean).join(" · ")}>
                <Icon icon={ICONS[kindOf(file)] ?? "document"} size={12} title={kindOf(file) || undefined}/>
                <span className="qa-ellipsis">{nameOf(file.path)}</span>
                {change && <span className={`qa-small ${className}`}>{change}</span>}
              </button>;
            })}
          </div>)}
        {total === 0 && <Empty>No file matches. <Button onClick={() => { setQuery(""); setOnly("all"); }}>Show all</Button></Empty>}
        {total > MAX_ROWS && <div className="qa-muted qa-small">{(total - MAX_ROWS).toLocaleString("en")} more: search for them.</div>}
        {count > files.length && <div className="qa-muted qa-small">{text(count - files.length)} more in QA-Board.</div>}
      </div>
    </nav>}
    <div className="qa-output">{!opened ? <Empty>Pick a file</Empty> : <>
      <div className="qa-row qa-file-name"><Button className="qa-quiet" aria-pressed={!hidden} aria-label="List of files" title={hidden ? "Show the list of files" : "Hide the list of files"} onClick={() => setHidden(!hidden)}><Icon icon={hidden ? "menu-open" : "menu-closed"} size={14}/></Button><code>{opened}</code></div>
      {children}</>}</div>
  </div>;
}

export default FileBrowser;
