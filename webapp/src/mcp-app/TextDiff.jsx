// The text viewer: a file next to the reference's as a diff, unified or side by side, the unchanged lines folded;
// or the file alone. Like the web app's text viewer, without its editor.
import { Fragment, useMemo, useRef, useState } from "react";

import { changedPart, diffLines, folded, paired } from "../utils/lineDiff";
import { useLooking } from "./host";

// Rows shown at once of a file without changes, or of a fold that's opened: pages stay light with files of 100k lines
const PAGE = 300;
// Rows of changes shown before asking
const MAX_ROWS = 4000;

// eslint-disable-next-line no-control-regex
const ANSI = /[\u001B\u009B][[\]()#;?]*(?:(?:(?:[a-zA-Z\d]*(?:;[a-zA-Z\d]*)*)?\u0007)|(?:(?:\d{1,4}(?:;\d{0,4})*)?[\dA-PR-TZcf-ntqry=><~]))/g;
const lines = text => text.replace(ANSI, "").replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n");

const Line = ({ text, part, side }) => {
  // the part of a changed line that differs from its pair
  if (!part || part.start + part.end >= text.length) return text || " ";
  const end = text.length - part.end;
  return <>{text.slice(0, part.start)}<mark className={`qa-text-${side}`}>{text.slice(part.start, end)}</mark>{text.slice(end)}</>;
};

export function TextDiff({ text, ref_text, labels, truncated, height }) {
  const [side_by_side, setSideBySide] = useState(false);
  const [wrap, setWrap] = useState(true);
  // how far folds are opened: { [first op]: { head, tail } }
  const [opened, setOpened] = useState({});
  const [all, setAll] = useState(false);
  const body = useRef(null);

  const has_reference = typeof ref_text === "string";
  const model = useMemo(() => {
    const new_lines = lines(text ?? ""), ref_lines = has_reference ? lines(ref_text) : new_lines;
    const ops = has_reference ? diffLines(ref_lines, new_lines) : new_lines.map((_, i) => ({ op: "same", ref: i, new: i }));
    const blocks = folded(ops);
    // the pair of each changed line, for what differs inside it
    const parts = new Map();
    for (const block of blocks)
      for (const { left, right } of block.rows ? paired(block.rows) : [])
        if (left && right && left !== right) {
          const part = changedPart(ref_lines[left.ref], new_lines[right.new]);
          // lines with nothing in common are just different
          if (part.start + part.end > 0) { parts.set(left, part); parts.set(right, part); }
        }
    const count = op => ops.reduce((n, o) => n + (o.op === op), 0);
    return { new_lines, ref_lines, ops, blocks, parts, added: count("added"), removed: count("removed") };
  }, [text, ref_text, has_reference]);
  const { new_lines, ref_lines, ops, blocks, parts, added, removed } = model;
  const identical = has_reference && !added && !removed;
  useLooking(3, !has_reference ? "" : identical ? "the same text as the reference's" : `a diff with the reference's (${added} lines added, ${removed} removed)`);

  const content = o => o.op === "added" ? new_lines[o.new] : ref_lines[o.ref];
  const sign = { same: " ", removed: "−", added: "+" };
  // hunk: the first row of a change, where "Next change" goes
  const unified = (o, key, hunk) => <tr key={key} className={`qa-text-${o.op}`} data-hunk={hunk || undefined}>
    {has_reference && <td className="qa-text-n">{o.ref !== null ? o.ref + 1 : ""}</td>}<td className="qa-text-n">{o.new !== null ? o.new + 1 : ""}</td>
    <td className="qa-text-sign">{sign[o.op]}</td>
    <td className="qa-text-line"><Line text={content(o)} part={parts.get(o)} side={o.op}/></td>
  </tr>;
  const half = (o, side) => o
    ? <><td className={`qa-text-n qa-text-${o.op}`}>{(side === "removed" ? o.ref : o.new) + 1}</td>
        <td className={`qa-text-line qa-text-${o.op}`}><Line text={side === "removed" ? ref_lines[o.ref] : new_lines[o.new]} part={parts.get(o)} side={o.op}/></td></>
    : <><td className="qa-text-n qa-text-none" aria-hidden="true"/><td className="qa-text-line qa-text-none" aria-hidden="true"/></>;
  const split = ({ left, right }, key, hunk) => <tr key={key} data-hunk={hunk || undefined}>{half(left, "removed")}{half(right, "added")}</tr>;
  const rows = (list, key, changes = false) => side_by_side && has_reference
    ? paired(list).map((pair, i) => split(pair, `${key}-${i}`, changes && i === 0))
    : list.map((o, i) => unified(o, `${key}-${i}`, changes && i === 0));

  // blocks, until MAX_ROWS rows are shown
  const shown = [];
  let budget = all ? Infinity : MAX_ROWS;
  for (const [index, block] of blocks.entries()) {
    if (budget <= 0) break;
    if (block.rows) {
      budget -= block.rows.length;
      shown.push(<Fragment key={index}>{rows(block.rows, index, true)}</Fragment>);
      continue;
    }
    const [first, last] = block.fold;
    const size = last - first + 1;
    // a file alone, or without changes, starts open; in a diff, folds start closed
    const alone = blocks.length === 1;
    const { head = alone ? PAGE : 0, tail = 0 } = opened[first] ?? {};
    const open = patch => setOpened(o => ({ ...o, [first]: { head, tail, ...patch } }));
    const hidden = Math.max(0, size - head - tail);
    budget -= size - hidden;
    shown.push(hidden === 0 ? <Fragment key={index}>{rows(ops.slice(first, last + 1), index)}</Fragment> : <Fragment key={index}>
      {rows(ops.slice(first, first + head), `${index}h`)}
      <tr className="qa-text-fold"><td colSpan={4}>
        <span>{hidden} {alone ? "more" : "unchanged"} line{hidden > 1 ? "s" : ""}</span>
        {(index > 0 || alone) && <button type="button" className="qa-button" onClick={() => open({ head: head + PAGE })}>↓ Show {Math.min(PAGE, hidden)}</button>}
        {index < blocks.length - 1 && <button type="button" className="qa-button" onClick={() => open({ tail: tail + PAGE })}>↑ Show {Math.min(PAGE, hidden)}</button>}
        {hidden <= 20 * PAGE && hidden > PAGE && <button type="button" className="qa-button" onClick={() => open({ head: size })}>Show all</button>}
      </td></tr>
      {rows(ops.slice(last + 1 - tail, last + 1), `${index}t`)}
    </Fragment>);
  }
  const cut = shown.length < blocks.length;

  // the next change below the top of what's in view, then back to the first
  const next = () => {
    const hunks = [...body.current.querySelectorAll("[data-hunk]")];
    const top = body.current.getBoundingClientRect().top;
    const target = hunks.find(row => row.getBoundingClientRect().top - top > 8) ?? hunks[0];
    // not scrollIntoView: it would scroll the host's page too
    if (target) body.current.scrollTop += target.getBoundingClientRect().top - top - 4;
  };

  return <div className={`qa-text${wrap ? " qa-text-wrap" : ""}`}>
    <div className="qa-row qa-text-bar">
      {has_reference && (identical
        ? <span className="qa-badge">Identical to {labels.reference}</span>
        : <span><span className="qa-better">+{added}</span> <span className="qa-worse">−{removed}</span> <span className="qa-muted">lines, {labels.reference} → {labels.new}</span></span>)}
      {has_reference && !identical && <span className="qa-row qa-group" role="group" aria-label="How the diff is shown">
        <button type="button" className="qa-button" aria-pressed={!side_by_side} onClick={() => setSideBySide(false)}>Unified</button>
        <button type="button" className="qa-button" aria-pressed={side_by_side} onClick={() => setSideBySide(true)}>Side by side</button>
      </span>}
      <button type="button" className="qa-button" aria-pressed={wrap} onClick={() => setWrap(!wrap)} title="Long lines wrap, or scroll">Wrap lines</button>
      {has_reference && !identical && blocks.length > 2 && <button type="button" className="qa-button" onClick={next}>Next change</button>}
      {truncated && <span className="qa-muted">Only the {has_reference ? "files' " : ""}first 4 MB (logs: the last).</span>}
    </div>
    {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- focusable: the keyboard scrolls it */}
    <div className="qa-text-body" ref={body} style={{ maxHeight: height }} tabIndex={0} role="region" aria-label="File content">
      <table className={side_by_side && has_reference ? "qa-text-split" : undefined}><tbody>
        {shown}
        {cut && <tr className="qa-text-fold"><td colSpan={4}><button type="button" className="qa-button" onClick={() => setAll(true)}>Show the rest of the diff</button></td></tr>}
      </tbody></table>
    </div>
  </div>;
}

export default TextDiff;
