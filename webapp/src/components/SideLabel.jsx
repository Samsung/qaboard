// What we call one side of the comparison, in its color: "● new", "● ref", or what users renamed it.
// Click it to rename it: the name goes in the URL, and viewers use it. Milestones are called by their name, unless
// users rename them on the page.
import { useEffect, useRef, useState } from "react";
import styled from "styled-components";
import { Classes, Icon, Tooltip } from "@blueprintjs/core";

import { name_ends, reference_words } from "../comparison/names";
import { milestone_name } from "../milestones/api";


const Pill = styled.span`
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 22px;
  max-width: 180px;
  padding: 0 7px 0 6px;
  border-radius: 11px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.2px;
  color: var(--qa-text);
  /* the side's color, tinted: it reads in both themes */
  background: color-mix(in srgb, var(--side-color) 12%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--side-color) 35%, transparent);
  white-space: nowrap;

  .qa-side-dot {
    flex: none;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--side-color);
  }
  .qa-side-text {
    display: flex;
    min-width: 0;
    white-space: pre;
    overflow: hidden;
    border-radius: 3px;
  }
  /* long names are cut in the middle (name_ends): their end says what tells them apart */
  .qa-side-start {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .qa-side-end {
    flex: none;
  }
  /* its name isn't known yet: the room of "main", what most pages compare with */
  .qa-side-text.is-pending {
    display: inline-block;
    width: 32px;
    max-width: 100%;
    height: 12px;
  }
  /* we had to change its name: it shows, once */
  .qa-side-text.is-new-name {
    animation: qa-new-name 2.5s ease-out;
  }
  @keyframes qa-new-name {
    from { background: color-mix(in srgb, var(--side-color) 45%, transparent); }
  }
  @media (prefers-reduced-motion: reduce) {
    .qa-side-text.is-new-name {
      animation: none;
    }
  }
  .qa-side-edit {
    flex: none;
    opacity: 0;
    color: var(--qa-text-muted);
    transition: opacity 120ms ease;
  }
  &[role="button"] {
    cursor: text;
  }
  &[role="button"]:hover, &[role="button"]:focus-visible {
    background: color-mix(in srgb, var(--side-color) 20%, transparent);
  }
  &[role="button"]:hover .qa-side-edit, &[role="button"]:focus-visible .qa-side-edit {
    opacity: 1;
  }
  &:focus-visible {
    outline: 2px solid var(--side-color);
    outline-offset: 1px;
  }
  input {
    width: ${props => props.$width}ch;
    min-width: 4ch;
    max-width: 150px;
    padding: 0;
    border: none;
    outline: none;
    background: transparent;
    color: inherit;
    font: inherit;
  }
`;

// color: a CSS color. label: what users called it ('' if nothing). fallback: its default name, e.g. "new".
// onRename(label): '' resets it.
// pending: we don't know its default name yet. id: whose name it is: when it changes for the same results without people
// renaming them, it's highlighted for a moment.
export const SideLabel = ({ color, label, fallback, id, pending = false, editable = true, onRename, tooltip, className }) => {
  const [draft, setDraft] = useState(null);
  // Enter and Escape give the focus back to the name: the row's keys (F2, Delete, Alt+↑) still work
  const pill_ref = useRef(null);
  const refocus = useRef(false);
  useEffect(() => {
    if (draft !== null || !refocus.current) return;
    refocus.current = false;
    pill_ref.current?.focus({ preventScroll: true });
  }, [draft]);
  const text = label || fallback;
  pending = pending && !label;
  const [named, setNamed] = useState({ id, label, text: pending ? null : text, changes: 0 });
  if (!pending && (named.id !== id || named.label !== label || named.text !== text)) {
    const renamed_by_us = id !== undefined && named.id === id && named.label === label && named.text !== null;
    setNamed({ id, label, text, changes: renamed_by_us ? named.changes + 1 : 0 });
  }
  const [start, end] = name_ends(text ?? '');
  const style = { '--side-color': color };
  if (draft !== null) {
    const done = () => {
      const value = draft.trim();
      setDraft(null);
      if (value !== (label ?? '')) onRename(value === fallback ? '' : value);
    };
    return <Pill className={className} style={style} $width={Math.max(draft.length, 3) + 1}>
      <span className="qa-side-dot"/>
      <input
        autoFocus
        value={draft}
        aria-label={`Name instead of “${fallback}”`}
        placeholder={fallback}
        maxLength={60}
        onChange={e => setDraft(e.target.value)}
        onFocus={e => e.target.select()}
        onBlur={done}
        onKeyDown={e => {
          if (e.key === 'Enter' || e.key === 'Escape') refocus.current = true;
          if (e.key === 'Enter') done();
          if (e.key === 'Escape') {
            e.stopPropagation();
            setDraft(null);
          }
        }}
      />
    </Pill>;
  }
  const pill = <Pill
    ref={pill_ref}
    className={className}
    style={style}
    {...(editable ? {
      role: 'button',
      tabIndex: 0,
      'aria-label': pending ? 'Its name is loading: rename' : `${text}: rename`,
      onClick: () => setDraft(label || ''),
      onKeyDown: e => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), setDraft(label || '')),
    } : {})}
  >
    <span className="qa-side-dot"/>
    {pending
      ? <span className={`qa-side-text is-pending ${Classes.SKELETON}`}/>
      : <span key={named.changes} className={`qa-side-text ${named.changes > 0 ? 'is-new-name' : ''}`}>
        <span className="qa-side-start">{start}</span>{!!end && <span className="qa-side-end">{end}</span>}
      </span>}
    {editable && <Icon className="qa-side-edit" icon="edit" size={11}/>}
  </Pill>;
  return tooltip ? <Tooltip content={tooltip} hoverOpenDelay={400} targetProps={{ style: { flex: 'none', alignSelf: 'center', minWidth: 0, marginRight: 8 } }}>{pill}</Tooltip> : pill;
};

// For the tooltip of a reference that isn't a milestone: its whole name, and what it is
export const reference_hint = (reference, name, page_project) => reference.milestone
  ? milestone_label_hint(milestone_name(reference.milestone), name === milestone_name(reference.milestone) ? '' : name)
  : <div style={{ maxWidth: 360 }}>
    <strong>{name}</strong>
    {reference_words(reference, { page_project }).map(line => <div key={line}>{line}</div>)}
    <div className={Classes.TEXT_MUTED}>Click to rename it: viewers use its name.</div>
  </div>;

// For tooltips: why a milestone's name can't change
// name: the milestone's, renamed: what users called it on this page, if they did
export const milestone_label_hint = (name, renamed) => renamed
  ? <span>
      The milestone <strong>{name}</strong>, called “{renamed}” on this page.{' '}
      <span className={Classes.TEXT_MUTED}>Click to rename it, clear the name to use the milestone's.</span>
    </span>
  : <span>
      Named after its milestone, <strong>{name}</strong>.{' '}
      <span className={Classes.TEXT_MUTED}>Click to call it something else on this page; rename the milestone to change it for everyone.</span>
    </span>;
