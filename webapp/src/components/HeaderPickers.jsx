// The commit page header's pickers: from a row, go to another batch or commit without leaving the page.
//
//   new  7e3b91c  [Denoise: lower the threshold · feature/denoise]  ·  [Lin Okafor, 2 hours ago]
//                  └ the commit part: the branch's recent commits       └ the person part: recent batches
//
// - The commit part lists the branch's latest commits with runs, and takes a commit id, a link to a commit page, a
//   branch or an author's name, checked against the server: typed or pasted in it.
// - The person part lists recent batches in the row's project: yours, those of the commit's author (theirs: of their
//   commits, or that they started) or everyone's, without the CI's unless asked, but for an author, whose commits
//   often only have those. Typing a name finds that person's. It says which batches are already on the page, as new
//   or as which reference.
// Both are comboboxes: ↑ ↓ Home End move, Esc closes. Enter (or a click) puts what's picked in the row they opened
// from; Shift+Enter (or the option's "as ref" / "as new" button) in the other row: from new, the reference compared;
// from a reference, new. From new, Alt+Enter also keeps what new showed, as the reference compared.
// When the other row is on another branch, the commit part also lists that branch's commits.
// The parts show a caret, and the Change menu (CommitNavbar.jsx) opens them too: openPicker().
// Logic: pickerLogic.js. The rows give their context with <PickerRow>: without it the parts are plain text.
import { createContext, useContext, useEffect, useId, useRef, useState } from "react";
import styled from "styled-components";
import { create } from "zustand";
import { queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";
import { Classes, Icon, InputGroup, PopoverNext, SegmentedControl, Spinner, Switch } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { http, errorMessage } from "../api/http";
import { branchesQuery, commitQuery, commitsQuery } from "../api/queries";
import { useUser } from "../hooks";
import { toaster } from "../toaster";
import { changeWithUndo } from "../selectionUndo";
import { batch_counts, commit_counts, filter_batches, is_batch_of, is_ci, is_user, next_index, parse_go, parse_person, places_of } from "./pickerLogic";
import { batch_name } from "../utils";
import { toRelative, formatDateTime } from '../utils/dates';
import { missed_text } from "../missed";


// Which picker is open: {row: 'new' or a reference's index, kind: 'commits' or 'batches', text: what was pasted}
export const usePickerStore = create(set => ({
  open: null,
  setOpen: open => set({ open }),
}));

// A row's context: {key, label, color, project, branch, commit_id, author (the commit's), batch, pick({project, commit_id, batch}), rows,
// other: the other row's key (null without one), pickKeeping(side): pick, and what the row showed goes to the other}
const PickerRowContext = createContext(null);
export const PickerRow = PickerRowContext.Provider;
export const usePickerRow = () => useContext(PickerRowContext);
// Open a row's picker from a menu: once the menu has closed (its popover's onClosed), else it takes the focus back.
// onClosed says if it opened one.
export const usePickerFromMenu = row_key => {
  const pending = useRef(null);
  return {
    open: kind => { pending.current = kind; },
    onClosed: () => {
      const kind = pending.current;
      pending.current = null;
      if (kind && row_key !== undefined && row_key !== null) usePickerStore.getState().setOpen({ row: row_key, kind });
      return !!kind;
    },
  };
};

const is_mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
const alt_key = is_mac ? '⌥' : 'Alt';
// Where a pick goes, from the keys held: 'here' (the row), 'other' (the other row), 'keep' (here, and what the row
// showed goes to the other)
export const pick_mode = (event, row) => {
  if (!row?.other_row) return 'here';
  if (event?.shiftKey) return 'other';
  if (event?.altKey && row.pickKeeping) return 'keep';
  return 'here';
};
// The functions that put results in rows, by mode. They only change what the page shows: with an Undo
const placer = (row, close) => (side, mode = 'here') => {
  close();
  const target = mode === 'other' && row.other_row ? row.other_row : row;
  const what = [short(side.commit_id), side.batch && side.batch !== 'default' ? side.batch : null].filter(Boolean).join(' · ');
  return changeWithUndo(() => {
    if (mode === 'other' && row.other_row) return row.other_row.pick(side);
    if (mode === 'keep' && row.pickKeeping) return row.pickKeeping(side);
    return row.pick(side);
  }, `${target.label ?? 'The row'} shows ${what || 'other results'} now`);
};


const ago = date => date ? toRelative(DateTime.fromISO(date, { zone: 'utc' })) : null;
const full_date = date => date ? formatDateTime(DateTime.fromISO(date, { zone: 'utc' }).toLocal(), DateTime.DATETIME_MED) : undefined;
const first_line = text => (text ?? '').split('\n')[0];
const short = id => (id ?? '').slice(0, 8);
const recent_limit = 30;
const commits_limit = 15;
// all of a branch's history: the server would else only look at its last days with commits
const since_ever = '2000-01-01T00:00:00.000Z';

// Under ['batches']: what refreshes batches (a redo, a deletion) refreshes these too. `scope`: 'mine', or everyone's.
// `person`: only theirs, by a part of their name.
// Always in the row's project: your batches elsewhere are rarely what you compare with.
const recentBatchesQuery = ({ viewer, project, scope, person, show_ci }) => queryOptions({
  queryKey: ['batches', 'header-picker', viewer, project, scope, person, show_ci],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/batches', {
      params: {
        ...(scope === 'mine' ? { scope: 'mine' } : {}),
        project,
        ...(person ? { person } : {}),
        // servers that don't know origins list them all: we filter again
        origin: show_ci ? undefined : 'webapp,local',
        limit: recent_limit,
      },
      signal,
      background: true,
    });
    return Array.isArray(data) ? data : [];
  },
  staleTime: 15 * 1000,
});

// Commits whose id starts with `prefix`: the server says they exist
const commitsByIdQuery = (project, prefix) => queryOptions({
  queryKey: ['commits', project, { header_picker: prefix }],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/commits', { params: { project, q: `id:${prefix}`, limit: 5 }, signal, background: true });
    return Array.isArray(data) ? data : [];
  },
  enabled: !!project && prefix.length >= 4,
  staleTime: 60 * 1000,
});

// Commits by authors whose name has this text, the latest first
const commitsByAuthorQuery = (project, name) => queryOptions({
  queryKey: ['commits', project, { header_picker_author: name }],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/commits', { params: { project, q: `author:"${name}"`, limit: 8 }, signal, background: true });
    return Array.isArray(data) ? data : [];
  },
  enabled: !!project && !!name,
  staleTime: 60 * 1000,
});

// What users type, once they pause
const useDebounced = (value, delay = 200) => {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
};


const Panel = styled.div`
  /* muted text, readable on the popover's background (and on the highlighted option) in both themes */
  --picker-muted: var(--qa-text-muted);
  .bp6-dark & {
    --picker-muted: var(--qa-text-secondary);
  }
  width: 540px;
  max-width: calc(100vw - 24px);
  display: flex;
  flex-direction: column;
  font-size: 13px;

  .qa-picker-head {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px 0;
    min-height: 32px;
  }
  .qa-picker-title {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: .04em;
    text-transform: uppercase;
    color: var(--picker-muted);
    margin-right: auto;
    white-space: nowrap;
  }
  .qa-picker-head .bp6-control {
    margin: 0;
    font-size: 12px;
    color: var(--picker-muted);
  }
  .qa-picker-head .bp6-segmented-control {
    min-width: 0;
  }
  .qa-picker-head .bp6-segmented-control .bp6-button {
    min-width: 0;
    max-width: 220px;
  }
  .qa-picker-head .bp6-segmented-control .bp6-button-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .qa-picker-input {
    padding: 8px 10px;
    border-bottom: 1px solid var(--qa-border-subtle);
  }
  .qa-picker-list {
    max-height: 352px;
    min-height: 96px;
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: 4px 0;
    scrollbar-width: thin;
  }
  .qa-picker-group-title {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 8px 12px 4px;
    font-size: 11px;
    font-weight: 600;
    color: var(--picker-muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .qa-option {
    display: grid;
    grid-template-columns: 16px minmax(0, 1fr) auto;
    &.has-alt {
      grid-template-columns: 16px minmax(0, 1fr) auto auto;
    }
    column-gap: 8px;
    align-items: center;
    height: 44px;
    margin: 0 4px;
    padding: 0 8px;
    border-radius: 3px;
    cursor: pointer;
    position: relative;
  }
  .qa-option.is-single {
    height: 32px;
  }
  .qa-option[aria-selected="true"] {
    background: color-mix(in srgb, var(--qa-intent-primary) 13%, transparent);
  }
  .qa-option.is-current::before {
    content: "";
    position: absolute;
    left: 0;
    top: 8px;
    bottom: 8px;
    width: 2px;
    border-radius: 1px;
    background: var(--row-color, var(--qa-intent-primary));
  }
  /* the option's other row: only on the option highlighted, its place kept on the others so they don't move */
  .qa-option-alt {
    visibility: hidden;
    font-size: 12px;
    min-height: 22px;
    padding: 0 6px;
    white-space: nowrap;
  }
  .qa-option[aria-selected="true"] .qa-option-alt {
    visibility: visible;
  }
  .qa-option-alt .qa-dot {
    display: inline-block;
    width: 7px;
    height: 7px;
    margin-right: 4px;
    border-radius: 50%;
    background: var(--alt-color);
  }
  .qa-option-icon {
    display: grid;
    place-items: center;
    color: var(--picker-muted);
  }
  .qa-option-main, .qa-option-side {
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 2px;
    min-width: 0;
  }
  .qa-option-side {
    align-items: flex-end;
  }
  .qa-line {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    white-space: nowrap;
    line-height: 18px;
  }
  .qa-line.is-muted {
    font-size: 12px;
    color: var(--picker-muted);
  }
  .qa-line.is-muted > * + *::before {
    content: "·";
    margin-right: 6px;
    opacity: .7;
  }
  .qa-ellipsis {
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }
  .qa-strong {
    font-weight: 600;
    color: var(--qa-text);
  }
  .qa-mono {
    font-family: var(--bp-typography-family-mono, monospace);
    font-size: 12px;
  }
  .qa-none {
    flex: none;
  }
  .qa-counts {
    display: flex;
    gap: 8px;
    font-size: 12px;
    color: var(--picker-muted);
    font-variant-numeric: tabular-nums;
  }
  .qa-counts .is-valid {
    color: var(--qa-text-success);
  }
  .qa-counts .is-missed {
    color: var(--qa-text-warning);
  }
  .qa-counts .is-failed {
    color: var(--qa-text-danger);
  }
  .qa-counts .bp6-icon {
    margin-right: 3px;
    vertical-align: -1px;
  }
  .qa-place {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 0 6px;
    border-radius: 9px;
    font-size: 11px;
    line-height: 16px;
    font-weight: 600;
    color: var(--qa-text);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--place-color) 60%, transparent);
    background: color-mix(in srgb, var(--place-color) 12%, transparent);
    max-width: 160px;
  }
  .qa-place::before {
    content: "";
    flex: none;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--place-color);
  }
  .qa-empty {
    padding: 24px 16px;
    text-align: center;
    text-wrap: balance;
    color: var(--picker-muted);
    line-height: 1.5;
  }
  .qa-picker-foot {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 14px;
    padding: 6px 12px;
    border-top: 1px solid var(--qa-border-subtle);
    font-size: 12px;
    color: var(--picker-muted);
    white-space: nowrap;
  }
  .qa-picker-foot .qa-target {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    min-width: 0;
    overflow: hidden;
  }
  .qa-picker-foot .qa-target b {
    color: var(--qa-text);
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 120px;
  }
  .qa-picker-foot .qa-dot {
    flex: none;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--dot-color, var(--row-color));
  }
  .qa-picker-foot kbd {
    font: inherit;
    font-size: 11px;
    padding: 0 4px;
    border-radius: 3px;
    box-shadow: inset 0 0 0 1px var(--qa-border);
  }
  .qa-keys {
    margin-left: auto;
    display: flex;
    gap: 10px;
  }
  .qa-skeleton-line {
    height: 10px;
    border-radius: 2px;
  }
`;


// A combobox: the input, then options (in groups). `groups`: [{id, label, title, options: [{id, render, onPick, single}]}].
// The option highlighted follows the keys and the mouse; Enter picks it: onPick(mode), see pick_mode. A new list
// highlights the row's `current` option, else the first. `loading`: skeleton options after those there are.
// `row`: the row they opened from. With another row, each option has a button that puts it there.
const Combobox = ({ input, groups, empty, label, current, row, loading = false }) => {
  const list_id = useId();
  const shown = groups.filter(group => group.options.length > 0);
  const options = shown.flatMap(group => group.options);
  const [chosen, setChosen] = useState(null);
  const fallback = Math.max(0, current ? options.findIndex(option => option.id === current) : 0);
  const found = chosen === null ? -1 : options.findIndex(option => option.id === chosen);
  const active = options.length ? (found >= 0 ? found : fallback) : -1;
  const setActive = index => setChosen(options[index]?.id ?? null);
  const list = useRef(null);
  const option_id = index => index >= 0 && options[index] ? `${list_id}-${index}` : undefined;
  useEffect(() => {
    const id = option_id(active);
    if (id) list.current?.querySelector(`[id="${CSS.escape(id)}"]`)?.scrollIntoView?.({ block: 'nearest' });
  });
  const onKeyDown = event => {
    if (event.key === 'Enter') {
      if (event.nativeEvent?.isComposing) return;
      event.preventDefault();
      options[active]?.onPick(pick_mode(event, row));
      return;
    }
    // Home and End move in the text field, Ctrl+Home and Ctrl+End in the list
    if (['Home', 'End'].includes(event.key) && !event.ctrlKey) return;
    if (!['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    setActive(next_index(event.key, active, options.length));
  };
  // each group's first option's index
  const starts = shown.map((_, g) => shown.slice(0, g).reduce((n, group) => n + group.options.length, 0));
  const other = row?.other_row;
  const alt = other && <OtherRowButton row={row} other={other}/>;
  return <>
    <div className="qa-picker-input">
      {input({
        role: 'combobox',
        'aria-expanded': true,
        'aria-controls': list_id,
        'aria-autocomplete': 'list',
        'aria-activedescendant': option_id(active),
        onKeyDown,
      })}
    </div>
    <div className="qa-picker-list" ref={list} id={list_id} role="listbox" aria-label={label} aria-busy={loading || undefined}>
      {options.length === 0 && !loading && empty}
      {shown.map((group, g) => <div key={group.id} role="group" aria-label={group.label ?? group.id}>
        {group.title && <div className="qa-picker-group-title" aria-hidden="true">{group.title}</div>}
        {group.options.map((option, o) => {
          const i = starts[g] + o;
          return <div
            key={option.id}
            id={option_id(i)}
            role="option"
            tabIndex={-1}
            aria-selected={i === active}
            aria-current={option.id === current || undefined}
            className={`qa-option ${option.single ? 'is-single' : ''} ${option.id === current ? 'is-current' : ''} ${alt ? 'has-alt' : ''}`}
            onMouseMove={() => i !== active && setActive(i)}
            // the input keeps the focus
            onMouseDown={event => event.preventDefault()}
            onClick={event => option.onPick(event.target.closest?.('.qa-option-alt') ? 'other' : pick_mode(event, row))}
            onKeyDown={event => event.key === 'Enter' && option.onPick(pick_mode(event, row))}
          >{option.render}{alt}</div>;
        })}
      </div>)}
      {loading && <LoadingOptions n={options.length ? 6 : 7}/>}
    </div>
  </>;
};

// Skeleton options while they load: the same height as the options, the list doesn't jump
const LoadingOptions = ({ n = 6 }) => <div aria-hidden="true">
  {Array.from({ length: n }, (_, i) => <div key={i} className="qa-option" style={{ cursor: 'default' }}>
    <span/>
    <span className="qa-option-main">
      <span className={`qa-skeleton-line ${Classes.SKELETON}`} style={{ width: `${55 + (i * 17) % 30}%` }}/>
      <span className={`qa-skeleton-line ${Classes.SKELETON}`} style={{ width: `${35 + (i * 23) % 40}%` }}/>
    </span>
    <span/>
  </div>)}
</div>;

const Counts = ({ counts }) => {
  const { valid, failed, missed, pending } = counts;
  if (!valid && !failed && !pending) return <span className="qa-counts">no runs</span>;
  return <span className="qa-counts">
    {pending > 0 && <span title={`${pending} waiting or running`}><Icon icon="time" size={11}/>{pending}</span>}
    {valid > 0 && <span className="is-valid" title={`${valid} ended well`}><Icon icon="tick-circle" size={11}/>{valid}</span>}
    {missed > 0 && <span className="is-missed" title={missed_text(missed)}><Icon icon="warning-sign" size={11}/>{missed}</span>}
    {failed > 0 && <span className="is-failed" title={`${failed} failed`}><Icon icon="error" size={11}/>{failed}</span>}
  </span>;
};

const status_icon = counts => counts.pending > 0
  ? <Icon icon="time" size={14} style={{ color: 'var(--qa-intent-primary)' }} title="Runs wait or run"/>
  : counts.failed > 0
    ? <Icon icon="error" size={14} style={{ color: 'var(--qa-text-danger)' }} title="Some runs failed"/>
    : counts.missed > 0
    ? <Icon icon="warning-sign" size={14} style={{ color: 'var(--qa-text-warning)' }} title="Some runs miss their targets"/>
    : counts.valid > 0
      ? <Icon icon="tick-circle" size={14} style={{ color: 'var(--qa-text-success)' }} title="All runs ended well"/>
      : <Icon icon="circle" size={14} title="No runs"/>;

// "new", or "reference · main": where the results already are on the page
const Place = ({ place }) => {
  const text = place.key === 'new' ? 'new' : `reference · ${place.label}`;
  return <span className="qa-place qa-none" style={{ '--place-color': place.color }} title={`Already on the page as ${place.key === 'new' ? 'new' : `the reference ${place.label}`}`}>
    <span className="qa-ellipsis">{text}</span>
  </span>;
};

// On the option highlighted: put it in the other row instead. The option's click picks, by where it was.
const OtherRowButton = ({ row, other }) => <span
  className={`qa-option-alt ${Classes.BUTTON} ${Classes.SMALL} ${Classes.MINIMAL}`}
  style={{ '--alt-color': other.color }}
  aria-hidden="true"
  title={`Put it in ${other.key === 'new' ? 'new' : `the reference ${other.label}`} instead of ${row.key === 'new' ? 'new' : row.label} (Shift+Enter, or Shift+click)`}
>
  <span className="qa-dot"/>as {other.key === 'new' ? 'new' : 'ref'}
</span>;

const RowName = ({ row }) => <><span className="qa-dot" style={{ '--dot-color': row.color }}/><b>{row.label}</b></>;
// Where picks go, by key: the row's name in its color, the other row's, and Esc
const Footer = ({ row }) => {
  const other = row.other_row;
  return <div className="qa-picker-foot">
    <span className="qa-target"><kbd>Enter</kbd> into <RowName row={row}/></span>
    {!!other && <span className="qa-target"><kbd>⇧ Enter</kbd> into <RowName row={other}/></span>}
    {!!other && !!row.pickKeeping && <span className="qa-target" title={`What ${row.label} shows now goes in ${other.label}: compare what you pick with it`}>
      <kbd>{alt_key} Enter</kbd> into <RowName row={row}/> and keep the current one as <RowName row={other}/>
    </span>}
    <span className="qa-keys" aria-hidden="true">
      <span><kbd>Esc</kbd> close</span>
    </span>
  </div>;
};


// The person part: recent batches
export const BatchesPanel = ({ row, close }) => {
  const user = useUser();
  // signed out, or while we learn who they are: everyone's
  const [chosen_scope, setScope] = useState('mine');
  // the commit's author, unless it's you
  const author = row.author && !is_user(row.author, user) ? row.author : null;
  const scope = chosen_scope === 'author' && author ? 'author' : user.is_logged && chosen_scope !== 'project' ? 'mine' : 'project';
  // an author's commits often only have the CI's batches
  const [chosen_show_ci, setShowCi] = useState(null);
  const show_ci = chosen_show_ci ?? (scope === 'author');
  const [text, setText] = useState('');
  const viewer = user.user_id ?? null;
  const query = useQuery(recentBatchesQuery({ viewer, project: row.project, scope, person: scope === 'author' ? author : undefined, show_ci }));
  const batches = filter_batches(query.data, { text, show_ci });
  // a name: that person's batches too, beyond those listed, the CI's included (of their commits)
  const typed = useDebounced(text);
  const typed_person = parse_person(typed)?.name;
  const person_query = useQuery({ ...recentBatchesQuery({ viewer, project: row.project, scope: 'project', person: typed_person, show_ci: true }), enabled: !!typed_person });
  const listed = new Set(batches.map(batch => batch.id));
  const persons_batches = typed_person && text.trim() ? (person_query.data ?? []).filter(batch => !listed.has(batch.id) && is_batch_of(batch, typed_person)) : [];
  const hidden_ci = show_ci ? 0 : (query.data ?? []).filter(is_ci).length;
  const current = (query.data ?? []).find(batch => places_of(batch, [row]).length > 0);
  const put = placer(row, close);
  const pick = (batch, mode) => put({ project: batch.project, commit_id: batch.commit.id, batch: batch.label }, mode);
  const batch_option = batch => {
    const counts = batch_counts(batch);
    const places = places_of(batch, row.rows);
    const commit = batch.commit ?? {};
    const name = batch_name(batch);
    return {
      id: String(batch.id),
      onPick: mode => pick(batch, mode),
      render: <>
        <span className="qa-option-icon">{status_icon(counts)}</span>
        <span className="qa-option-main">
          <span className="qa-line">
            <span className="qa-strong qa-ellipsis" title={batch.label}>{name}</span>
            {is_ci(batch) && <span className="qa-place qa-none" style={{ '--place-color': 'var(--qa-side-other)' }}>CI</span>}
            {(scope !== 'mine' || !listed.has(batch.id)) && batch.user_name && !is_ci(batch) && <span className={`qa-none ${Classes.TEXT_MUTED}`} style={{ fontSize: 12 }}>{batch.user_name}</span>}
          </span>
          <span className="qa-line is-muted">
            {!!commit.branch && <span className="qa-none"><Icon icon="git-branch" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{commit.branch}</span>}
            <span className="qa-mono qa-none">{short(commit.id)}</span>
            {(scope !== 'mine' || !listed.has(batch.id)) && !!commit.committer_name && <span className="qa-none" title="The commit's author">{commit.committer_name}</span>}
            <span className="qa-ellipsis" title={commit.message}>{first_line(commit.message)}</span>
          </span>
        </span>
        <span className="qa-option-side">
          <span className="qa-line">
            {places.map(place => <Place key={place.key} place={place}/>)}
            <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }} title={full_date(batch.latest_output_datetime)}>{ago(batch.latest_output_datetime)}</span>
          </span>
          <Counts counts={counts}/>
        </span>
      </>,
    };
  };
  const empty = query.error
      ? <div className="qa-empty">Could not load the batches: {errorMessage(query.error)}</div>
      : <div className="qa-empty">
        {text ? <>No batch matches <b>{text}</b>.</> : scope === 'mine' ? 'You have no recent batches in this project.' : scope === 'author' ? <>No recent batches of <b>{author}</b> in this project.</> : 'No recent batches in this project.'}
        {hidden_ci > 0 && <><br/>{hidden_ci} CI batch{hidden_ci === 1 ? ' is' : 'es are'} hidden: switch on <b>CI batches</b> to see {hidden_ci === 1 ? 'it' : 'them'}.</>}
      </div>;
  return <Panel className="qa-picker" style={{ '--row-color': row.color }}>
    <div className="qa-picker-head">
      <span className="qa-picker-title">Recent batches</span>
      <Switch
        checked={show_ci}
        label="CI batches"
        onChange={() => setShowCi(!show_ci)}
        // the combobox keeps the keys: the switch is for the mouse, and Tab
      />
      {(user.is_logged || !!author) && <SegmentedControl
        size="small"
        value={scope}
        onValueChange={setScope}
        options={[
          ...(user.is_logged ? [{ label: 'Yours', value: 'mine' }] : []),
          ...(author ? [{ label: `${author}’s`, value: 'author' }] : []),
          { label: 'Everyone’s', value: 'project' },
        ]}
        aria-label="Whose batches"
      />}
    </div>
    <Combobox
      row={row}
      label={scope === 'mine' ? 'Your recent batches in this project' : scope === 'author' ? `Recent batches of ${author} in this project` : 'Recent batches in this project'}
      loading={query.isPending || (batches.length === 0 && !!text.trim() && (text !== typed || (!!typed_person && person_query.isPending)))}
      current={current ? String(current.id) : undefined}
      groups={[
        { id: 'batches', label: 'Batches', options: batches.map(batch_option) },
        { id: 'person', label: `Batches of people named ${typed_person}`, title: <><Icon icon="person" size={11}/>Commits by or batches started by “{typed_person}”</>, options: persons_batches.map(batch_option) },
      ]}
      empty={empty}
      input={props => <InputGroup
        autoFocus
        size="small"
        leftIcon="search"
        placeholder={scope === 'mine' ? 'Filter your batches, or type someone’s name…' : 'Filter batches: person, label, branch, message…'}
        aria-label="Filter the batches"
        value={text}
        onChange={event => setText(event.target.value)}
        rightElement={query.isFetching && !query.isPending ? <Spinner size={14} style={{ margin: 5 }}/> : undefined}
        {...props}
      />}
    />
    <Footer row={row}/>
  </Panel>;
};


// The commit part: the branch's commits with runs, and what users type or paste
export const CommitsPanel = ({ row, close, initial_text = '' }) => {
  const queryClient = useQueryClient();
  const [text, setText] = useState(initial_text);
  const typed = useDebounced(text);
  // an author's name, e.g. "ada" or "author:ada": looked up next to branches, unless they said it's an author
  const person = parse_person(typed);
  const go = person?.is_explicit ? null : parse_go(typed);
  const searching = !!text.trim();
  // the other row's branch too, when it's another one of the project
  const other = row.other_row;
  const other_branch = other && other.project === row.project && other.branch && other.branch !== row.branch ? other.branch : null;
  const [chosen_branch, setBranch] = useState(row.branch);
  const branch = chosen_branch === other_branch || chosen_branch === row.branch ? chosen_branch : row.branch;
  const commits = useQuery({ ...commitsQuery({ project: row.project, branch, from: since_ever, limit: commits_limit }), enabled: !!row.project && !!branch && !searching });
  const go_project = go?.project ?? row.project;
  const by_id = useQuery(commitsByIdQuery(go_project, go?.sha ?? ''));
  const branches = useQuery({ ...branchesQuery(row.project, go?.branch ?? go?.sha ?? ''), enabled: !!row.project && !!(go?.branch || (go?.sha && !go.project)) });

  const by_author = useQuery(commitsByAuthorQuery(row.project, person?.name ?? ''));

  const put = placer(row, close);
  const row_project = row.project;
  const pickCommit = (commit_id, project = row_project, mode) => put({ project, commit_id }, mode);
  // the branch's latest commit, as when clicking a branch elsewhere in the header
  const pickBranch = async (name, mode) => {
    close();
    try {
      const commit = await queryClient.fetchQuery(commitQuery({ project: row.project, branch: name }));
      queryClient.setQueryData(commitQuery({ project: row.project, id: commit.id }).queryKey, commit);
      put({ project: row.project, commit_id: commit.id }, mode);
    } catch (error) {
      toaster.show({ message: `Could not find the latest commit on ${name}: ${errorMessage(error)}`, intent: 'danger' });
    }
  };

  const commit_option = (commit, project = row_project) => {
    const counts = commit_counts(commit);
    const places = places_of_commit(commit, project, row.rows);
    const n_batches = Object.keys(commit.batches ?? {}).length;
    return {
      id: `commit-${project}-${commit.id}`,
      onPick: mode => pickCommit(commit.id, project, mode),
      render: <>
        <span className="qa-option-icon">{status_icon(counts)}</span>
        <span className="qa-option-main">
          <span className="qa-line">
            <span className={`qa-mono qa-none ${Classes.TEXT_MUTED}`}>{short(commit.id)}</span>
            <span className="qa-ellipsis" title={commit.message}>{first_line(commit.message)}</span>
          </span>
          <span className="qa-line is-muted">
            {project !== row.project && <span className="qa-ellipsis" style={{ flex: '0 1 auto' }}><Icon icon="git-repo" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{project}</span>}
            {!!commit.committer_name && <span className="qa-none">{commit.committer_name}</span>}
            {searching && !!commit.branch && <span className="qa-ellipsis"><Icon icon="git-branch" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{commit.branch.replace(/^origin\//, '')}</span>}
            <span className="qa-none">{n_batches} batch{n_batches === 1 ? '' : 'es'}</span>
          </span>
        </span>
        <span className="qa-option-side">
          <span className="qa-line">
            {places.map(place => <Place key={place.key} place={place}/>)}
            <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }} title={full_date(commit.authored_datetime)}>{ago(commit.authored_datetime)}</span>
          </span>
          <Counts counts={counts}/>
        </span>
      </>,
    };
  };
  const branch_option = (name, { latest = false } = {}) => ({
    id: `branch-${name}`,
    single: true,
    onPick: mode => pickBranch(name, mode),
    render: <>
      <span className="qa-option-icon"><Icon icon={latest ? 'double-chevron-up' : 'git-branch'} size={14}/></span>
      <span className="qa-option-main">
        <span className="qa-line">
          {latest ? <span>Latest on <b>{name}</b></span> : <span className="qa-ellipsis">{name}</span>}
        </span>
      </span>
      <span className="qa-option-side">{!latest && <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>its latest commit</span>}</span>
    </>,
  });

  let groups, empty, current, label, loading = false;
  if (!searching) {
    label = branch ? `Recent commits on ${branch}` : 'Commits';
    const list = commits.data ?? [];
    current = list.some(commit => commit.id === row.commit_id) ? `commit-${row.project}-${row.commit_id}` : undefined;
    groups = branch ? [
      { id: 'latest', label: 'Latest', options: [branch_option(branch, { latest: true })] },
      { id: 'commits', label: `Commits with runs on ${branch}`, title: <><Icon icon="git-branch" size={11}/>Commits with runs on {branch}</>, options: list.map(commit => commit_option(commit)) },
    ] : [];
    loading = !!branch && commits.isPending;
    empty = !branch
      ? <div className="qa-empty">This commit has no branch: paste a commit id or type a branch above.</div>
      : null;
  } else {
    label = 'Matching commits, branches and authors';
    const commit_options = go?.sha ? (by_id.data ?? []).filter(commit => commit.id.startsWith(go.sha)).map(commit => commit_option(commit, go_project)) : [];
    const author_options = person ? (by_author.data ?? [])
      .filter(commit => (commit.committer_name ?? '').toLowerCase().includes(person.name.toLowerCase()) && !(go?.sha && commit.id.startsWith(go.sha)))
      .map(commit => commit_option(commit)) : [];
    const branch_options = !go ? [] : (branches.data ?? []).slice(0, 8).map(name => branch_option(name));
    groups = [
      { id: 'commits', label: 'Commits', title: go?.project && go.project !== row.project ? `Commits of ${go.project}` : 'Commits', options: commit_options },
      { id: 'branches', label: 'Branches', title: 'Branches: their latest commit', options: branch_options },
      { id: 'author', label: `Commits by ${person?.name}`, title: <><Icon icon="person" size={11}/>Latest commits by “{person?.name}”</>, options: author_options },
    ];
    loading = text !== typed || (!!person && by_author.isLoading) || (!!go?.sha && by_id.isFetching) || (!!(go?.branch || (go?.sha && !go.project)) && branches.isFetching);
    empty = <div className="qa-empty">
        {!go
          ? person
            ? <>No commit of <b>{row.project}</b> is by <b>{person.name}</b>.</>
            : <>Type a commit id, a link to a commit page, a branch or an author.</>
          : go.sha
            ? <>No commit of <b>{go_project}</b> starts with <code>{go.sha}</code>{go.project ? '' : ' (nor a branch name)'}.<br/>If its runs are in another project, paste a link to its page.</>
            : <>No branch{person ? ' or author' : ''} of <b>{row.project}</b> matches <b>{go.branch}</b>.</>}
      </div>;
  }
  // the other's branch says whose it is, unless the row is named after it (e.g. "main")
  const other_name = other?.key === 'new' ? 'new' : other?.label;
  const branch_label = name => name === other_branch && other_name !== name ? `${name} · ${other_name}` : name;
  return <Panel className="qa-picker" style={{ '--row-color': row.color }}>
    {!!other_branch && !searching && <div className="qa-picker-head">
      <span className="qa-picker-title">Branch</span>
      <SegmentedControl
        size="small"
        value={branch}
        onValueChange={setBranch}
        options={[row.branch, other_branch].map(name => ({ label: branch_label(name), value: name }))}
        aria-label="Whose branch"
      />
    </div>}
    <Combobox
      row={row}
      label={label}
      loading={loading}
      current={current}
      groups={groups}
      empty={empty}
      input={props => <InputGroup
        autoFocus
        size="small"
        leftIcon="git-commit"
        inputClassName={go?.sha ? Classes.MONOSPACE_TEXT : undefined}
        placeholder="Paste a commit id or a link, or type a branch or an author…"
        aria-label="A commit id, a link to a commit page, a branch or an author"
        value={text}
        onChange={event => setText(event.target.value)}
        rightElement={searching ? undefined : commits.isFetching && !commits.isPending ? <Spinner size={14} style={{ margin: 5 }}/> : undefined}
        {...props}
      />}
    />
    <Footer row={row}/>
  </Panel>;
};

// Where a commit already is on the page, whatever the batch
const places_of_commit = (commit, project, rows) => rows.filter(row => row.project === project && !!row.commit_id && commit.id.startsWith(row.commit_id));


// A part of a row that opens a picker: its text, with a caret that says it's a button. about: said first in its tooltip
const Picker = ({ kind, children, label, about, className = '' }) => {
  const row = useContext(PickerRowContext);
  const open = usePickerStore(state => state.open);
  const setOpen = usePickerStore(state => state.setOpen);
  if (!row) return children;
  const is_open = open?.row === row.key && open?.kind === kind;
  const close = () => setOpen(null);
  return <PopoverNext
    isOpen={is_open}
    // (Blueprint may say it opens again while it is open: what was pasted stays)
    onInteraction={next => setOpen(next ? { ...(is_open ? open : {}), row: row.key, kind } : null)}
    placement="bottom-start"
    autoFocus={false}
    lazy
    content={kind === 'commits'
      ? <CommitsPanel row={row} close={close} initial_text={open?.text ?? ''} key={open?.text ?? ''}/>
      : <BatchesPanel row={row} close={close}/>}
    renderTarget={({ isOpen, ref, ...props }) => <button
      type="button"
      ref={ref}
      {...props}
      className={`qa-pick ${className} ${isOpen ? 'is-open' : ''}`}
      aria-haspopup="dialog"
      title={`${about ? `${about}\n` : ''}${kind === 'commits' ? (row.branch ? `Other commits on ${row.branch}` : 'Other commits') : 'Recent batches in this project: yours, the author\'s or everyone\'s'}`}
    >
      {children}
      <Icon icon="caret-down" size={12} className="qa-pick-caret"/>
      <span className="qa-visually-hidden">{label}</span>
    </button>}
  />;
};

// The commit part of a row: what the row says about its commit
export const CommitPick = ({ children }) => <Picker kind="commits" label=": other commits" className="qa-pick-commit">{children}</Picker>;
// The person part: who and when
export const BatchesPick = ({ children, about }) => <Picker kind="batches" label=": recent batches" about={about} className="qa-pick-batches">{children}</Picker>;
