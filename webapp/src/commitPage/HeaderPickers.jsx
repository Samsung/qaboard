// The commit page header's picker: from a row, show other results in it without leaving the page.
//
//   ● main  [Latest on main · Merge "AWB: faster"   ▾]  Noa, 5 hr. ago  a3f9c21 ...
//            └ the row's field: it opens the picker
//
// One picker per row, whatever people look for. Its tabs are where results come from:
// - Commits: a branch's latest commits with runs: the row's branch, the other rows', the project's reference branch.
// - Recent batches, in the row's project: yours, those of the commit's author (of their commits, or that they started)
//   or everyone's, without the CI's unless asked, but for an author, whose commits often only have those.
// - Milestones: your favorites, yours, the project's, and the references of qaboard.yaml.
// The box above finds in all of them, the open tab's first: a commit id, a link to a commit page, a branch, a person,
// a batch or a milestone. Ids come first when that's what was typed. The tab is remembered, for new and for references.
// Options say when they are already on the page, as new or as which reference.
// It's a combobox: ↑ ↓ Home End move, Esc closes. Enter (or a click) puts what's picked in the row it opened from;
// Shift+Enter (or the option's "as ref" / "as new" button) in the other row: from new, the reference compared; from a
// reference, new. From new, Alt+Enter also keeps what new showed, as the reference compared. Ctrl+Enter (⌘ on a Mac) adds
// it to the references, like "+ Reference", and leaves the picker open to add others.
// Another project's runs of the row's commit: from the row's ⋯ menu (RowMenu.jsx), the same picker lists projects (ProjectsPanel).
// "+ Reference" (AddReferencePick) opens the same picker: what's picked is added to the references.
// Phones don't have room for "+ Reference": the reference's ⋯ menu opens its picker (usePickerFromMenu).
// Logic: pickerLogic.js. The rows give their context with <PickerRow>: without it the field is plain text.
import { createContext, useContext, useEffect, useEffectEvent, useId, useRef, useState } from "react";
import styled from "styled-components";
import { create } from "zustand";
import { queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, Icon, InputGroup, PopoverNext, SegmentedControl, Switch } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { http, errorMessage } from "../api/http";
import { branchesQuery, commitProjectsQuery, commitQuery, commitsQuery, sameInputsQuery } from "../api/queries";
import { nb_inputs } from "../comparison/sameInputs";
import { useSiteConfig, useUser } from "../hooks/server";
import { useProjects } from "../hooks/projects";
import { fuzzy_match, rank_projects } from "../palette/logic";
import { toaster } from "../toaster";
import { changeWithUndo } from "../routing/selectionUndo";
import { usePrefsStore } from "../stores/prefs";
import { is_milestone_side, milestone_name, milestone_search_text, milestone_side, owner_name, prefetch_milestone, results_project, runs_count_text } from "../milestones/api";
import { useMilestones } from "../milestones/hooks";
import { openManageMilestones } from "../milestones/ManageMilestones";
import { batch_counts, branches_of, commit_counts, filter_batches, is_batch_of, is_ci, is_user, next_index, parse_go, parse_person, picker_groups, places_of } from "./pickerLogic";
import { batch_name, pretty_label } from "../utils/batchName";
import { match_query } from "../utils/runFilters";
import { formatDateTime, time_ago } from '../utils/dates';
import { missed_text } from "../metrics/missed";
import { useDebounced } from "../utils/useDebounced";


// Whose picker is open: 'new', a reference's index, 'add' ("+ Reference"), or null
// `view`: what it lists ({text, chosen, branch, scope, show_ci}, or {projects_of}: a commit's projects), until it opens again. Not in the components: Ctrl+Enter adds
// references without closing it, and "+ Reference" goes to the last row then
export const usePickerStore = create(set => ({
  open: null,
  view: {},
  // closing keeps it: what it lists doesn't change while it fades out
  setOpen: (open, view = {}) => set(open === null ? { open } : { open, view }),
  setView: changes => set(state => ({ view: { ...state.view, ...changes } })),
}));
export const openAddReference = () => usePickerStore.getState().setOpen('add');

// When a row's ⋯ menu has closed (PopoverNext's onClosed, with shouldReturnFocusOnClose={false}). It fades out for 300 ms:
// its button takes the focus back only if the menu still has it. Else a name field opened meanwhile, e.g. right after
// "Add as another reference", would lose the focus and close.
export const focus_after_menu = (node, button) => {
  const focused = document.activeElement;
  if (!focused || focused === document.body || node?.contains(focused)) button?.focus();
};

// A row's context: {key, label, color, project, branch, commit_id, author (the commit's), batch, filter, pick(side), rows,
// other: the other row's key (null without one), pickKeeping(side): pick, and what the row showed goes to the other, pickAdding(side): one more reference,
// page_project, reference_branch, yaml_milestones: the project's}. "+ Reference" has one too: it `adds`, and shows nothing yet.
// side: {project, commit_id, batch, filter, milestone}: batch and filter only when they were picked too
const PickerRowContext = createContext(null);
export const PickerRow = PickerRowContext.Provider;
export const usePickerRow = () => useContext(PickerRowContext);
// For a row's batch selector: adds another batch of its commit to the references
export const add_batch = row => row?.pickAdding ? batch => row.pickAdding({ project: row.project, commit_id: row.commit_id, batch }) : undefined;
// ...or puts it in the other row, like the picker's "as ref" and "as new"
export const other_row_batch = row => row?.other_row ? {
  key: row.other_row.key, label: row.other_row.label, color: row.other_row.color,
  pick: batch => placer(row, () => {})({ project: row.project, commit_id: row.commit_id, batch }, 'other'),
} : undefined;
// ...and those of its commit that are compared already: {label of the batch: {label, color} of its row}
export const batches_shown = row => Object.fromEntries((row?.rows ?? [])
  .filter(other => other.key !== row.key && other.project === row.project && other.commit_id === row.commit_id && !other.filter)
  .map(({ batch, label, color }) => [batch, { label, color }]));
// Open a picker from a menu: once the menu has closed (its popover's onClosed), else it takes the focus back.
// onClosed says if it opened one.
export const usePickerFromMenu = () => {
  const pending = useRef(null);
  return {
    open: (key, view) => { pending.current = { key, view }; },
    onClosed: () => {
      if (!pending.current) return false;
      const { key, view } = pending.current;
      pending.current = null;
      usePickerStore.getState().setOpen(key, view);
      return true;
    },
  };
};

const is_mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
const alt_key = is_mac ? '⌥' : 'Alt';
const ctrl_key = is_mac ? '⌘' : 'Ctrl';
// Where a pick goes, from the keys held: 'here' (the row), 'other' (the other row), 'keep' (here, and what the row
// showed goes to the other), 'add' (one more reference)
export const pick_mode = (event, row) => {
  if ((event?.ctrlKey || event?.metaKey) && row?.pickAdding) return 'add';
  if (!row?.other_row) return 'here';
  if (event?.shiftKey) return 'other';
  if (event?.altKey && row.pickKeeping) return 'keep';
  return 'here';
};
// The functions that put results in rows, by mode. They only change what the page shows: with an Undo
// Adding with Ctrl+Enter leaves the picker open, to add several.
const placer = (row, close) => (side, mode = 'here') => {
  if (mode === 'add' && row.pickAdding) return row.pickAdding(side);
  close();
  // the new row says it, and can be removed
  if (row.adds) return row.pick(side);
  const target = mode === 'other' && row.other_row ? row.other_row : row;
  const what = side.milestone ? milestone_name(side.milestone) : [short(side.commit_id), side.batch && side.batch !== 'default' ? side.batch : null, side.project && side.project !== row.project ? `from ${side.project}` : null].filter(Boolean).join(' · ');
  return changeWithUndo(() => {
    if (mode === 'other' && row.other_row) return row.other_row.pick(side);
    if (mode === 'keep' && row.pickKeeping) return row.pickKeeping(side);
    return row.pick(side);
  }, target.key === 'new' ? `${target.label} shows ${what || 'other results'} now`
    : target.replaces ? `Replaced ${target.label} with ${what || 'other results'}`
    : `Compared with ${what || 'other results'} now, instead of ${target.label ?? 'the reference'}`);
};


const full_date = date => date ? formatDateTime(DateTime.fromISO(date, { zone: 'utc' }).toLocal(), DateTime.DATETIME_MED) : undefined;
const first_line = text => (text ?? '').split('\n')[0];
const short = id => (id ?? '').slice(0, 8);
const recent_limit = 30;
const commits_limit = 15;
// how many of each kind while searching: the others are a word away. Milestones are listed at once, the latest first
const found_limit = 6;
const milestones_limit = 40;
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

  .qa-picker-title {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 8px 12px 0;
    font-weight: 600;
    white-space: nowrap;
  }
  .qa-picker-title b {
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .qa-picker-title .qa-dot {
    flex: none;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--row-color);
  }
  .qa-picker-title > :last-child {
    margin-left: auto;
    font-size: 12px;
    font-weight: 400;
    color: var(--picker-muted);
  }
  .qa-picker-tabs {
    padding: 0 10px 8px;
    border-bottom: 1px solid var(--qa-border-subtle);
  }
  /* phones: the tabs' names need the room */
  @media (max-height: 480px) {
    .qa-picker-title {
      display: none;
    }
  }
  @media (max-width: 640px) {
    /* the row's name says more than the hint */
    .qa-picker-title > .qa-picker-hint {
      display: none;
    }
    .qa-picker-tabs .bp6-icon {
      display: none;
    }
  }
  .qa-picker-head {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px 0;
    min-height: 32px;
  }
  .qa-picker-head-label {
    font-size: 12px;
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
  }
  .qa-picker-list {
    /* in short windows (a laptop zoomed to 200%), what's highlighted stays on screen */
    max-height: min(352px, max(110px, calc(100dvh - 270px)));
    min-height: 96px;
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: 4px 0;
    scrollbar-width: thin;
  }
  .qa-picker-list.is-empty {
    min-height: 0;
    padding: 0;
  }
  .qa-visually-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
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
  .qa-option[aria-disabled] {
    cursor: default;
    color: var(--picker-muted);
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
  .qa-option-alts {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
  }
  .qa-option-alts .qa-option-alt {
    min-height: 20px;
  }
  .qa-option.is-single .qa-option-alts {
    flex-direction: row;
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
  /* touch screens: no keys */
  @media (max-width: 640px) {
    .qa-picker-foot {
      display: none;
    }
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
  .qa-skeleton-line {
    height: 10px;
    border-radius: 2px;
  }
`;


// A combobox: the input, then options (in groups). `groups`: [{id, label, title, options: [{id, render, onPick, single}]}].
// Without `onPick`, an option only says something, e.g. a project without runs of the commit.
// The option highlighted follows the keys and the mouse; Enter picks it: onPick(mode), see pick_mode. A new list
// highlights the row's `current` option, else the first. `loading`: skeleton options after those there are.
// `row`: the row they opened from. With another row, each option has a button that puts it there.
// `text`: what's searched, if anything. Enter waits for its results: pasting an id then Enter picks that commit, not
// what was listed first meanwhile. `children`: between the input and the options.
const Combobox = ({ input, groups, empty, label, current, row, text = '', loading = false, children }) => {
  const list_id = useId();
  const shown = groups.filter(group => group.options.length > 0);
  const options = shown.flatMap(group => group.options);
  const chosen = usePickerStore(state => state.view.chosen) ?? null;
  const setView = usePickerStore(state => state.setView);
  const fallback = Math.max(0, current ? options.findIndex(option => option.id === current) : 0);
  const found = chosen === null ? -1 : options.findIndex(option => option.id === chosen);
  const active = options.length ? (found >= 0 ? found : fallback) : -1;
  const setActive = index => setView({ chosen: options[index]?.id ?? null });
  // Enter was pressed before the results came: {text, mode}. Any other key cancels it
  const [waiting, setWaiting] = useState(null);
  const pickWaiting = useEffectEvent(() => {
    if (waiting?.text === text) options[active]?.onPick?.(waiting.mode);
  });
  useEffect(() => {
    if (!loading) pickWaiting();
  }, [loading]);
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
      if (loading && text && found < 0) setWaiting({ text, mode: pick_mode(event, row) });
      else options[active]?.onPick?.(pick_mode(event, row));
      return;
    }
    if (waiting) setWaiting(null);
    // Home and End move in the text field, Ctrl+Home and Ctrl+End in the list
    if (['Home', 'End'].includes(event.key) && !event.ctrlKey) return;
    if (!['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    setActive(next_index(event.key, active, options.length));
  };
  // each group's first option's index
  const starts = shown.map((_, g) => shown.slice(0, g).reduce((n, group) => n + group.options.length, 0));
  const other = row?.other_row;
  const alt = (other || row?.pickAdding) && <span className="qa-option-alts">
    {!!other && <OtherRowButton row={row} other={other}/>}
    {!!row.pickAdding && <AddButton/>}
  </span>;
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
    {children}
    {/* said when it comes, e.g. when nothing matches */}
    <div role="status">{options.length === 0 && !loading && empty}</div>
    <div className={`qa-picker-list ${options.length === 0 && !loading ? 'is-empty' : ''}`} ref={list} id={list_id} role="listbox" aria-label={label} aria-busy={loading || undefined}>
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
            aria-disabled={!option.onPick || undefined}
            className={`qa-option ${option.single ? 'is-single' : ''} ${option.id === current ? 'is-current' : ''} ${alt ? 'has-alt' : ''}`}
            onMouseMove={() => i !== active && setActive(i)}
            onMouseEnter={option.onHover}
            onMouseLeave={option.onLeave}
            // the input keeps the focus
            onMouseDown={event => event.preventDefault()}
            onClick={event => option.onPick?.(event.target.closest?.('.qa-option-add') ? 'add' : event.target.closest?.('.qa-option-alt') ? 'other' : pick_mode(event, row))}
            onKeyDown={event => event.key === 'Enter' && option.onPick?.(pick_mode(event, row))}
          >{option.render}{!!option.onPick && alt}</div>;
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
    {pending > 0 && <span title={`${pending} waiting or running`}><Icon icon="time" size={11}/>{pending}<span className="qa-visually-hidden"> waiting or running</span></span>}
    {valid > 0 && <span className="is-valid" title={`${valid} ended well`}><Icon icon="tick-circle" size={11}/>{valid}<span className="qa-visually-hidden"> ended well</span></span>}
    {missed > 0 && <span className="is-missed" title={missed_text(missed)}><Icon icon="warning-sign" size={11}/>{missed}<span className="qa-visually-hidden"> missed targets</span></span>}
    {failed > 0 && <span className="is-failed" title={`${failed} failed`}><Icon icon="error" size={11}/>{failed}<span className="qa-visually-hidden"> failed</span></span>}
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

// ...or add it to the references. The picker stays open: people often add several
const AddButton = () => <span
  className={`qa-option-alt qa-option-add ${Classes.BUTTON} ${Classes.SMALL} ${Classes.MINIMAL}`}
  aria-hidden="true"
  title={`Add it to the references, and stay here to add others (${ctrl_key}+Enter, or ${ctrl_key}+click)`}
>
  + ref
</span>;

const RowName = ({ row }) => <><span className="qa-dot" style={{ '--dot-color': row.color }}/><b>{row.label}</b></>;
// Where picks go, by key: the row's name in its color, the other row's
const Footer = ({ row }) => {
  const other = row.other_row;
  return <div className="qa-picker-foot">
    <span className="qa-target"><kbd>Enter</kbd> {row.adds ? 'adds a reference' : <>replaces <RowName row={row}/></>}</span>
    {!!other && <span className="qa-target"><kbd>⇧ Enter</kbd> replaces <RowName row={other}/></span>}
    {!!row.pickAdding && <span className="qa-target" title="Add several references: the picker stays open"><kbd>{ctrl_key} Enter</kbd> {row.adds ? 'adds it and stays open' : 'adds a reference'}</span>}
    {!!other && !!row.pickKeeping && <span className="qa-target" title={`What ${row.label} shows now goes in ${other.label}: compare what you pick with it`}>
      <kbd>{alt_key} Enter</kbd> replaces <RowName row={row}/>, the current one goes to <RowName row={other}/>
    </span>}
  </div>;
};


// The picker's sources. Each hook returns:
// - browse: {label, groups, current, loading, empty}: what its tab lists, and `controls`, what narrows it
// - found: {groups, loading}: what matches the search, when there is one
// `search`: {text, typed (once they pause), go, person} or null. `active`: its tab is open: else it asks for nothing

const useCommitOptions = ({ row, put, close, search, active }) => {
  const queryClient = useQueryClient();
  const { go, person } = search ?? {};
  const row_project = row.project;
  const branches_listed = branches_of(row);
  const chosen_branch = usePickerStore(state => state.view.branch);
  const setView = usePickerStore(state => state.setView);
  const branch = branches_listed.some(({ name }) => name === chosen_branch) ? chosen_branch : branches_listed[0]?.name;
  const commits = useQuery({ ...commitsQuery({ project: row_project, branch, from: since_ever, limit: commits_limit }), enabled: active && !!row_project && !!branch && !search });
  const go_project = go?.project ?? row_project;
  const by_id = useQuery(commitsByIdQuery(go_project, go?.sha ?? ''));
  const branches = useQuery({ ...branchesQuery(row_project, go?.branch ?? go?.sha ?? ''), enabled: !!row_project && !!(go?.branch || (go?.sha && !go.project)) });
  const by_author = useQuery(commitsByAuthorQuery(row_project, person?.name ?? ''));

  // the branch's latest commit, as when clicking a branch elsewhere in the header
  const pickBranch = async (name, mode, project = row_project) => {
    if (mode !== 'add') close();
    try {
      const commit = await queryClient.fetchQuery(commitQuery({ project, branch: name }));
      queryClient.setQueryData(commitQuery({ project, id: commit.id }).queryKey, commit);
      put({ project, commit_id: commit.id }, mode);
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
      onPick: mode => put({ project, commit_id: commit.id }, mode),
      render: <>
        <span className="qa-option-icon">{status_icon(counts)}</span>
        <span className="qa-option-main">
          <span className="qa-line">
            <span className={`qa-mono qa-none ${Classes.TEXT_MUTED}`}>{short(commit.id)}</span>
            <span className="qa-ellipsis" title={commit.message}>{first_line(commit.message)}</span>
          </span>
          <span className="qa-line is-muted">
            {project !== row_project && <span className="qa-ellipsis" style={{ flex: '0 1 auto' }}><Icon icon="git-repo" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{project}</span>}
            {!!commit.committer_name && <span className="qa-none">{commit.committer_name}</span>}
            {!!search && !!commit.branch && <span className="qa-ellipsis"><Icon icon="git-branch" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{commit.branch.replace(/^origin\//, '')}</span>}
            <span className="qa-none">{n_batches} batch{n_batches === 1 ? '' : 'es'}</span>
          </span>
        </span>
        <span className="qa-option-side">
          <span className="qa-line">
            {places.map(place => <Place key={place.key} place={place}/>)}
            <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }} title={full_date(commit.authored_datetime)}>{time_ago(commit.authored_datetime)}</span>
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
          {latest ? <span className="qa-ellipsis">Latest on <b>{name}</b></span> : <span className="qa-ellipsis">{name}</span>}
        </span>
      </span>
      <span className="qa-option-side">{!latest && <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>its latest commit</span>}</span>
    </>,
  });

  const list = commits.data ?? [];
  // the other rows' branches say whose they are, unless the row is named after it (e.g. "main")
  const branch_label = ({ name, of }) => of && of.label !== name && name !== row.reference_branch ? `${name} · ${of.label}` : name;
  // the reference branch's latest is what people compare with the most: always there
  const latest = [...new Set([branch, row.project === row.page_project ? row.reference_branch : null])].filter(Boolean);
  const by_id_options = go?.sha ? (by_id.data ?? []).filter(commit => commit.id.startsWith(go.sha)).map(commit => commit_option(commit, go_project)) : [];
  const by_author_options = person ? (by_author.data ?? [])
    .filter(commit => (commit.committer_name ?? '').toLowerCase().includes(person.name.toLowerCase()) && !(go?.sha && commit.id.startsWith(go.sha)))
    .map(commit => commit_option(commit)) : [];
  return {
    pickBranch,
    browse: {
      label: branch ? `Recent commits on ${branch}` : 'Commits',
      groups: [
        { id: 'latest', label: 'Latest', options: latest.map(name => branch_option(name, { latest: true })) },
        { id: 'commits', label: `Commits with runs on ${branch}`, title: <><Icon icon="git-branch" size={11}/>Commits with runs on {branch}</>, options: list.map(commit => commit_option(commit)) },
      ],
      current: !row.adds && list.some(commit => commit.id === row.commit_id) ? `commit-${row_project}-${row.commit_id}` : undefined,
      loading: !!branch && commits.isPending,
      empty: <div className="qa-empty">This commit has no branch: paste a commit id or type a branch above.</div>,
      controls: branches_listed.length > 1 && <>
        <span className="qa-picker-head-label">Branch</span>
        <SegmentedControl
          size="small"
          value={branch}
          onValueChange={branch => setView({ branch })}
          options={branches_listed.map(option => ({ label: branch_label(option), value: option.name }))}
          aria-label="Whose branch"
        />
      </>,
    },
    found: {
      groups: [
        { id: 'commits', label: 'Commits', title: go?.project && go.project !== row_project ? `Commits of ${go.project}` : 'Commits', options: by_id_options },
        { id: 'branches', label: 'Branches', title: 'Branches: their latest commit', options: go ? (branches.data ?? []).slice(0, found_limit).map(name => branch_option(name)) : [] },
        { id: 'author', label: `Commits by ${person?.name}`, title: <><Icon icon="person" size={11}/>Latest commits by “{person?.name}”</>, options: by_author_options },
      ],
      loading: (!!person && by_author.isLoading) || (!!go?.sha && by_id.isLoading) || (!!(go?.branch || (go?.sha && !go.project)) && branches.isLoading),
    },
  };
};

// inputs: how many of the new results' inputs it ran, { shared, total }
const batch_options = ({ row, put }) => (batch, { show_who, inputs = null }) => {
  const counts = batch_counts(batch);
  const places = places_of(batch, row.rows);
  const commit = batch.commit ?? {};
  return {
    id: `batch-${batch.id}`,
    onPick: mode => put({ project: batch.project, commit_id: batch.commit.id, batch: batch.label }, mode),
    render: <>
      <span className="qa-option-icon">{status_icon(counts)}</span>
      <span className="qa-option-main">
        <span className="qa-line">
          <span className="qa-strong qa-ellipsis" title={batch.label}>{batch_name(batch)}</span>
          {is_ci(batch) && <span className="qa-place qa-none" style={{ '--place-color': 'var(--qa-side-other)' }}>CI</span>}
          {show_who && batch.user_name && !is_ci(batch) && <span className={`qa-none ${Classes.TEXT_MUTED}`} style={{ fontSize: 12 }}>{batch.user_name}</span>}
        </span>
        <span className="qa-line is-muted">
          {!!commit.branch && <span className="qa-none"><Icon icon="git-branch" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{commit.branch}</span>}
          <span className="qa-mono qa-none">{short(commit.id)}</span>
          {show_who && !!commit.committer_name && <span className="qa-none" title="The commit's author">{commit.committer_name}</span>}
          <span className="qa-ellipsis" title={commit.message}>{first_line(commit.message)}</span>
        </span>
      </span>
      <span className="qa-option-side">
        <span className="qa-line">
          {places.map(place => <Place key={place.key} place={place}/>)}
          <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }} title={full_date(batch.latest_output_datetime)}>{time_ago(batch.latest_output_datetime)}</span>
        </span>
        {inputs
          ? <span className="qa-counts" title={`It ran ${inputs.shared} of the ${nb_inputs(inputs.total)} of the new results`}>{inputs.shared}/{inputs.total} inputs</span>
          : <Counts counts={counts}/>}
      </span>
    </>,
  };
};

// First in a reference's picker, whichever the tab: the batches that ran the inputs of the new results. The others are often
// about something else, and their names don't say it
const max_same_inputs = 5;
const useSameInputs = ({ row, put, active }) => {
  const { data, isPending, failureCount } = useQuery({ ...sameInputsQuery({ project: row.new_project, batch_id: row.new_batch_id }), enabled: active && !!row.new_batch_id });
  const batches = (data ?? []).slice(0, max_same_inputs);
  const batch_option = batch_options({ row, put });
  const option_id = batch => `same-inputs-${batch.id}`;
  const current = row.adds ? undefined : batches.find(batch => places_of(batch, [row]).length > 0);
  return {
    group: {
      id: 'same-inputs', label: 'Same inputs', title: <><Icon icon="link" size={11}/>Same inputs</>,
      options: batches.map(batch => ({ ...batch_option(batch, { show_who: true, inputs: batch.same_inputs }), id: option_id(batch) })),
    },
    current: current && option_id(current),
    // the list waits for them: they would push what people are about to click
    loading: active && !!row.new_batch_id && isPending && failureCount === 0,
  };
};

const useBatchOptions = ({ row, put, search, active }) => {
  const user = useUser();
  // signed out, or while we learn who they are: everyone's
  const setView = usePickerStore(state => state.setView);
  const saved_scope = usePrefsStore(state => state.pickerBatches);
  const setSavedScope = usePrefsStore(state => state.setPickerBatches);
  const chosen_scope = usePickerStore(state => state.view.scope) ?? saved_scope;
  // whose batches is remembered, but an author's: it's another person on the next row
  const setScope = scope => {
    setView({ scope });
    if (scope !== 'author') setSavedScope(scope);
  };
  // the commit's author, unless it's you
  const author = row.author && !is_user(row.author, user) ? row.author : null;
  const scope = chosen_scope === 'author' && author ? 'author' : user.is_logged && chosen_scope !== 'project' ? 'mine' : 'project';
  // an author's commits often only have the CI's batches
  const chosen_show_ci = usePickerStore(state => state.view.show_ci) ?? null;
  const setShowCi = show_ci => setView({ show_ci });
  const show_ci = chosen_show_ci ?? (scope === 'author');
  const recent = { viewer: user.user_id ?? null, project: row.project };
  const query = useQuery({ ...recentBatchesQuery({ ...recent, scope, person: scope === 'author' ? author : undefined, show_ci }), enabled: active && !search });
  // searching: in yours, then everyone's. A name finds that person's, the CI's of their commits included
  const mine = useQuery({ ...recentBatchesQuery({ ...recent, scope: 'mine', show_ci: false }), enabled: !!search && !!user.is_logged });
  const everyone = useQuery({ ...recentBatchesQuery({ ...recent, scope: 'project', show_ci: false }), enabled: !!search });
  const person = search?.person?.name;
  const persons = useQuery({ ...recentBatchesQuery({ ...recent, scope: 'project', person, show_ci: true }), enabled: !!person });

  const batch_option = batch_options({ row, put });
  const batches = filter_batches(query.data, { show_ci });
  const current = row.adds ? undefined : batches.find(batch => places_of(batch, [row]).length > 0);
  const known = new Set();
  const once = batch => !known.has(batch.id) && !!known.add(batch.id);
  const matching = search ? filter_batches([...(mine.data ?? []), ...(everyone.data ?? [])], { text: search.typed }).filter(once).slice(0, found_limit) : [];
  const persons_batches = person ? (persons.data ?? []).filter(batch => is_batch_of(batch, person)).filter(once).slice(0, found_limit) : [];
  return {
    browse: {
      label: scope === 'mine' ? 'Your recent batches in this project' : scope === 'author' ? `Recent batches of ${author} in this project` : 'Recent batches in this project',
      groups: [{ id: 'batches', label: 'Batches', options: batches.map(batch => batch_option(batch, { show_who: scope !== 'mine' })) }],
      current: current ? `batch-${current.id}` : undefined,
      loading: query.isPending,
      empty: query.error
        ? <div className="qa-empty">Could not load the batches: {errorMessage(query.error)}</div>
        : <div className="qa-empty">
          {scope === 'mine' ? 'You have no recent batches in this project.' : scope === 'author' ? <>No recent batches of <b>{author}</b> in this project.</> : 'No recent batches in this project.'}
          {/* the server doesn't say if there are some */}
          {!show_ci && <><br/>The CI’s aren’t listed. <Button size="small" variant="outlined" text="Show CI batches" style={{ marginLeft: 4 }} onMouseDown={event => event.preventDefault()} onClick={() => setShowCi(true)}/></>}
        </div>,
      controls: <>
        <span className="qa-picker-head-label">
          <Switch checked={show_ci} label="CI batches" onChange={() => setShowCi(!show_ci)}/>
        </span>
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
      </>,
    },
    found: {
      groups: [
        { id: 'batches', label: 'Recent batches', title: 'Recent batches', options: matching.map(batch => batch_option(batch, { show_who: true })) },
        { id: 'person', label: `Batches of people named ${person}`, title: <><Icon icon="person" size={11}/>Commits by or batches started by “{person}”</>, options: persons_batches.map(batch => batch_option(batch, { show_who: true })) },
      ],
      loading: mine.isLoading || everyone.isLoading || persons.isLoading,
    },
  };
};

const by_date = (a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? '');
const useMilestoneOptions = ({ row, put, close, pickBranch, search }) => {
  const queryClient = useQueryClient();
  const user = useUser();
  const { docs_root = '/' } = useSiteConfig();
  const { list, isPending, error } = useMilestones(row.page_project);
  const hover = useRef(null);
  useEffect(() => () => clearTimeout(hover.current), []);

  const milestone_option = m => {
    const owner = owner_name(m);
    const runs = runs_count_text(m.runs);
    const places = row.rows.filter(other => is_milestone_side(m, other));
    const text = first_line(m.notes?.trim() || m.message);
    return {
      id: `milestone-${m.id}`,
      onPick: mode => {
        // the page asks for the commit once it re-rendered for the new URL: we start now
        prefetch_milestone(queryClient, m);
        put({ ...milestone_side(m), milestone: m }, mode);
      },
      // ...or before they pick it
      onHover: () => {
        clearTimeout(hover.current);
        hover.current = setTimeout(() => prefetch_milestone(queryClient, m, { hover: true }), 150);
      },
      onLeave: () => clearTimeout(hover.current),
      render: <>
        <span className="qa-option-icon"><Icon icon={m.shared ? 'crown' : 'star'} size={14} style={{ color: 'var(--qa-export-settings)' }} title={m.shared ? 'Shared with the project' : 'Personal'}/></span>
        <span className="qa-option-main">
          <span className="qa-line">
            <span className="qa-strong qa-ellipsis" title={m.notes ?? undefined}>{milestone_name(m)}</span>
            {!!m.group && <span className={`qa-ellipsis ${Classes.TEXT_MUTED}`} style={{ fontSize: 12 }} title="Its group">{m.group}</span>}
          </span>
          <span className="qa-line is-muted">
            {results_project(m) !== row.page_project && <span className="qa-ellipsis"><Icon icon="git-repo" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{results_project(m)}</span>}
            {!!m.branch && <span className="qa-none"><Icon icon="git-branch" size={11} style={{ marginRight: 3, verticalAlign: -1 }}/>{m.branch}</span>}
            <span className="qa-mono qa-none">{short(m.commit)}</span>
            {!!m.batch && m.batch !== 'default' && <span className="qa-none">{pretty_label({ label: m.batch })}</span>}
            {!!m.filter && <span className="qa-ellipsis" title="Its filter"><Icon icon="filter" size={10} style={{ marginRight: 3 }}/>{m.filter}</span>}
            {!!text && <span className="qa-ellipsis" title={m.notes || m.message}>{text}</span>}
          </span>
        </span>
        <span className="qa-option-side">
          <span className="qa-line">
            {places.map(place => <Place key={place.key} place={place}/>)}
            <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }} title={full_date(m.updated_at)}>{time_ago(m.updated_at)}</span>
          </span>
          <span className="qa-counts">{[!m.is_mine && owner, runs].filter(Boolean).join(' · ')}</span>
        </span>
      </>,
    };
  };
  // qaboard.yaml's are only a branch, tag or commit
  const yaml_option = name => ({
    id: `yaml-${name}`,
    single: true,
    // this page's project lists it, whatever the row shows
    onPick: mode => pickBranch(name, mode, row.page_project),
    render: <>
      <span className="qa-option-icon"><Icon icon="git-branch" size={14}/></span>
      <span className="qa-option-main"><span className="qa-line"><span className="qa-ellipsis">{name}</span></span></span>
      <span className="qa-option-side"><span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>its latest commit</span></span>
    </>,
  });

  const sorted = [...list].sort(by_date);
  const favorites = sorted.filter(m => m.is_favorite);
  const others = sorted.filter(m => !m.is_favorite);
  const yaml = row.yaml_milestones ?? [];
  const section = (id, title, milestones) => {
    const more = milestones.length - milestones_limit;
    return { id, label: title, title: more > 0 ? `${title}: the latest ${milestones_limit} of ${milestones.length}, search for the others` : title, options: milestones.slice(0, milestones_limit).map(milestone_option) };
  };
  const matcher = match_query(search?.typed ?? '');
  const current = row.adds ? undefined : sorted.find(m => is_milestone_side(m, row));
  return {
    browse: {
      label: 'Milestones',
      groups: [
        section('favorites', 'Favorites', favorites),
        section('mine', 'Yours', others.filter(m => m.is_mine)),
        section('shared', 'Shared with the project', others.filter(m => !m.is_mine && m.shared)),
        { id: 'yaml', label: 'From qaboard.yaml', title: 'From qaboard.yaml', options: yaml.map(yaml_option) },
      ],
      current: current ? `milestone-${current.id}` : undefined,
      loading: isPending && !error,
      empty: error
        ? <div className="qa-empty">Could not load the milestones: {errorMessage(error)}</div>
        : <div className="qa-empty">
          Milestones are results worth comparing with: a release, a benchmark, your best tuning.<br/>
          {user.is_logged ? <>Save a row's results with its <Icon icon="star-empty" size={12} title="star"/>, or its ⋯ menu, and find them here.</> : 'Sign in to save your own.'}
          {' '}<a style={{ textDecoration: 'underline' }} href={`${docs_root}docs/user-guide/milestones`} target="_blank" rel="noopener noreferrer">Learn more</a>
        </div>,
      controls: list.length > 0 && <>
        <span className="qa-picker-head-label">Results worth comparing with</span>
        <Button size="small" variant="minimal" text="Manage…" title="Sort, edit, delete, move or share milestones" onClick={() => {
          close();
          openManageMilestones({ project: row.page_project });
        }}/>
      </>,
    },
    found: {
      groups: !search ? [] : [
        { id: 'milestones', label: 'Milestones', title: 'Milestones', options: [
          ...[...favorites, ...others].filter(m => matcher(milestone_search_text(m))).slice(0, found_limit).map(milestone_option),
          ...yaml.filter(name => matcher(name)).slice(0, found_limit).map(yaml_option),
        ] },
      ],
      loading: isPending && !error,
    },
  };
};


// "Show runs of this commit from another project…", in the rows' ⋯ menu: the projects of a repository, and its forks, share
// their commits. First the projects with runs of it. The search finds the others too, among those people can see: they say they have none
const ProjectsPanel = ({ row, close, commit_id }) => {
  const user = useUser();
  const text = usePickerStore(state => state.view.text) ?? '';
  const setView = usePickerStore(state => state.setView);
  const favorites = usePrefsStore(state => state.favorites);
  const with_runs = useQuery(commitProjectsQuery(commit_id));
  const projects = useProjects();
  const put = placer(row, close);
  const searching = !!text.trim();
  const known = with_runs.data ?? [];
  const id = <span className="qa-mono">{short(commit_id)}</span>;
  // the row shows this one already
  const listed = known.filter(({ project }) => (row.adds || project !== row.project) && fuzzy_match(text, project));
  const others = searching && with_runs.data
    ? rank_projects(projects.data, text, { favorites }).filter(({ project }) => !known.some(other => other.project === project))
    : [];
  const name = project => <span className="qa-ellipsis" title={project}>{project.slice(0, project.lastIndexOf('/') + 1)}<b>{project.slice(project.lastIndexOf('/') + 1)}</b></span>;
  const project_option = ({ project, commit, batches, latest_output_datetime }) => ({
    id: `project-${project}-${commit}`,
    // the same batch: when they don't have it, the page shows the CI's. An added row has the same filter too
    onPick: mode => put({ project, commit_id: commit, ...(row.adds || !row.batch ? {} : { batch: row.batch }), ...(mode === 'add' && row.filter ? { filter: row.filter } : {}) }, mode),
    render: <>
      <span className="qa-option-icon"><Icon icon="git-repo" size={14}/></span>
      <span className="qa-option-main">
        <span className="qa-line">{name(project)}</span>
        <span className="qa-line is-muted"><span className="qa-none">{batches === 0 ? 'its runs were deleted' : `${batches} batch${batches === 1 ? '' : 'es'}`}</span></span>
      </span>
      <span className="qa-option-side">
        <span className="qa-line">
          {row.rows.filter(other => other.project === project && other.commit_id === commit).map(place => <Place key={place.key} place={place}/>)}
          {!!latest_output_datetime && <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }} title={full_date(latest_output_datetime)}>{time_ago(latest_output_datetime)}</span>}
        </span>
      </span>
    </>,
  });
  const other_option = ({ project }) => ({
    id: `project-${project}`,
    single: true,
    render: <>
      <span className="qa-option-icon"><Icon icon="git-repo" size={14}/></span>
      <span className="qa-option-main"><span className="qa-line">{name(project)}</span></span>
      <span className="qa-option-side" style={{ fontSize: 12 }}>no runs of this commit</span>
    </>,
  });
  const error = with_runs.error ?? (searching ? projects.error : null);
  return <Picker
    row={row}
    label={`Other projects with runs of ${short(commit_id)}`}
    title={row.adds ? <span>Also compare with {id} from…</span> : <InsteadOf row={row}>{row.key === 'new' ? ', look at ' : ', compare with '}{id} from…</InsteadOf>}
    text={text}
    loading={with_runs.isPending || (searching && projects.isPending)}
    groups={[
      { id: 'projects', label: 'With runs of this commit', title: 'With runs of this commit', options: listed.map(project_option) },
      { id: 'other-projects', label: 'Other projects', title: 'Other projects', options: others.map(other_option) },
    ]}
    empty={<div className="qa-empty">
      {error ? <>Could not load the projects: {errorMessage(error)}</>
        : searching ? <>No project you can see matches <b>{text.trim()}</b>.</>
        : <>No other project you can see has runs of {id}.<br/>Projects of the same repository, and its forks, share their commits.</>}
      {!error && !user.is_logged && <><br/>Sign in to see yours.</>}
    </div>}
    input={props => <InputGroup
      autoFocus
      size="small"
      leftIcon="search"
      placeholder="Find a project…"
      aria-label="Find a project"
      value={text}
      onChange={event => setView({ text: event.target.value, chosen: null })}
      {...props}
    />}
  />;
};

// "Instead of ● main, compare with…"
const InsteadOf = ({ row, children }) => <><span>Instead of</span><span className="qa-dot"/><b>{row.label}</b><span className="qa-none" style={{ marginLeft: -6, whiteSpace: 'pre' }}>{children}</span></>;

// What the row's panels share: whose row it is, a box, a list, where picks go. children: between the box and the list
const Picker = ({ row, title, label, children, ...list }) => <Panel className="qa-picker" style={{ '--row-color': row.color }} role="dialog" aria-label={row.adds ? 'Compare with another reference too' : `Show other results in ${row.label}`}>
  <div className="qa-picker-title">
    {title}
    <span className="qa-picker-hint">Only changes what you see</span>
  </div>
  <Combobox row={row} label={label} {...list}>{children}</Combobox>
  <Footer row={row}/>
</Panel>;

const tabs = [
  // the icons they have in the commits list and the sidebar
  { value: 'commits', label: 'Commits', icon: 'git-commit' },
  { value: 'batches', label: 'Recent batches', icon: 'layers' },
  { value: 'milestones', label: 'Milestones', icon: 'star' },
];

const ResultsPanel = ({ row, close }) => {
  // new and references don't come from the same places: each has its tab
  const side = row.key === 'new' ? 'new' : 'reference';
  const saved_tab = usePrefsStore(state => state.pickerTab?.[side]);
  const setPickerTab = usePrefsStore(state => state.setPickerTab);
  const tab = tabs.some(({ value }) => value === saved_tab) ? saved_tab : 'commits';
  const text = usePickerStore(state => state.view.text) ?? '';
  const setView = usePickerStore(state => state.setView);
  const typed = useDebounced(text, 200);
  const searching = !!text.trim();
  // an author's name, e.g. "ada" or "author:ada": looked up next to branches, unless they said it's an author
  const person = parse_person(typed);
  const go = person?.is_explicit ? null : parse_go(typed);
  const search = searching && typed.trim() ? { typed, person, go } : null;

  const put = placer(row, close);
  const commits = useCommitOptions({ row, put, close, search, active: tab === 'commits' });
  const batches = useBatchOptions({ row, put, search, active: tab === 'batches' });
  const milestones = useMilestoneOptions({ row, put, close, pickBranch: commits.pickBranch, search });
  const sources = { commits, batches, milestones };
  const same_inputs = useSameInputs({ row, put, active: side === 'reference' && !searching });
  const { browse: tab_browse } = sources[tab];
  // the milestones are what people chose to keep: a short list, on its own
  const browse = side === 'reference' && tab !== 'milestones' ? {
    ...tab_browse,
    // under them, the first group needs a title: else it looks like more of the same
    groups: same_inputs.loading ? [] : same_inputs.group.options.length === 0 ? tab_browse.groups
      : [same_inputs.group, ...tab_browse.groups.map(group => ({ ...group, title: group.title ?? group.label }))],
    current: same_inputs.current ?? tab_browse.current,
    loading: tab_browse.loading || same_inputs.loading,
  } : tab_browse;
  const shown = !searching ? browse : {
    label: 'Matching commits, batches and milestones',
    groups: search ? picker_groups(
      Object.fromEntries(Object.entries(sources).map(([name, { found }]) => [name, found.groups])),
      tab,
      { is_id: !!go?.project || (!!go?.sha && /\d/.test(go.sha)) },
    ) : [],
    loading: text !== typed || Object.values(sources).some(({ found }) => found.loading),
    empty: <div className="qa-empty">
      {go?.sha
        ? <>No commit of <b>{go.project ?? row.project}</b> starts with <code>{go.sha}</code>{go.project ? '' : ', and nothing else matches'}.{!go.project && <>
          <br/>Its runs may be in another project. {go.sha.length >= 7 && <Button size="small" variant="outlined" text="Look in other projects" onMouseDown={event => event.preventDefault()} onClick={() => usePickerStore.setState({ view: { projects_of: go.sha } })}/>}
        </>}</>
        : <>No commit, branch, person, batch or milestone of <b>{row.project}</b> matches <b>{typed.trim()}</b>.</>}
    </div>,
  };
  return <Picker
    row={row}
    title={row.adds ? <span>Also compare with…</span> : <InsteadOf row={row}>{row.key === 'new' ? ', look at…' : ', compare with…'}</InsteadOf>}
    text={text}
    label={shown.label}
    loading={shown.loading}
    current={shown.current}
    groups={shown.groups}
    empty={shown.empty}
    input={props => <InputGroup
      autoFocus
      size="small"
      leftIcon="search"
      inputClassName={go?.sha && searching ? Classes.MONOSPACE_TEXT : undefined}
      placeholder="Find a commit id, branch, person, batch or milestone, or paste a link…"
      aria-label="Find a commit, a branch, a person, a batch or a milestone"
      value={text}
      onChange={event => setView({ text: event.target.value, chosen: null })}
      {...props}
    />}
  >
    {/* clicks on the tabs, and on what narrows the list, leave the focus in the box: people can type right after */}
    <div className="qa-picker-tabs" role="presentation" onMouseDown={event => event.preventDefault()}>
      <SegmentedControl fill size="small" value={tab} onValueChange={value => setPickerTab(side, value)} options={tabs} aria-label="Where to look"/>
    </div>
    {!searching && !!browse.controls && <div className="qa-picker-head" role="presentation" onMouseDown={event => event.preventDefault()}>{browse.controls}</div>}
  </Picker>;
};

// Where a commit already is on the page, whatever the batch
const places_of_commit = (commit, project, rows) => rows.filter(row => row.project === project && !!row.commit_id && commit.id.startsWith(row.commit_id));


// The picker, on what opens it: renderTarget, like PopoverNext's
const ResultsPicker = ({ row, placement = 'bottom-start', renderTarget }) => {
  const is_open = usePickerStore(state => state.open === row.key);
  const setOpen = usePickerStore(state => state.setOpen);
  const projects_of = usePickerStore(state => state.view.projects_of);
  const close = () => setOpen(null);
  // after a pick, the focus goes back to what opened it, unless people moved on: else the keyboard starts from the page's top
  const id = useId();
  const onClosed = node => {
    const focused = document.activeElement;
    if (!focused || focused === document.body || node?.contains(focused)) document.getElementById(id)?.focus({ preventScroll: true });
  };
  return <PopoverNext
    isOpen={is_open}
    // it also says "open" when a menu has just opened it: what it lists stays
    onInteraction={next => { if (!next) close(); else if (!is_open) setOpen(row.key); }}
    placement={placement}
    autoFocus={false}
    lazy
    content={projects_of ? <ProjectsPanel row={row} close={close} commit_id={projects_of}/> : <ResultsPanel row={row} close={close}/>}
    onClosed={onClosed}
    renderTarget={props => renderTarget({ ...props, id })}
  />;
};

// A row's field: what it shows (children), with a caret that says it opens a list. It's always there, also while its
// commit loads or when it can't: it's how people choose another
export const ResultsPick = ({ children }) => {
  const row = useContext(PickerRowContext);
  if (!row) return children;
  return <ResultsPicker
    row={row}
    renderTarget={({ isOpen, ref, ...props }) => <button
      type="button"
      ref={ref}
      {...props}
      className={`qa-pick ${isOpen ? 'is-open' : ''}`}
      aria-haspopup="dialog"
      title="Show other results in this row: another commit, a recent batch, a milestone…"
    >
      {children}
      <Icon icon="caret-down" size={12} className="qa-pick-caret"/>
      <span className="qa-visually-hidden">: show other results in {row.label}</span>
    </button>}
  />;
};

// "+ Reference"
export const AddReferencePick = ({ row }) => <ResultsPicker
  row={row}
  placement="bottom-end"
  renderTarget={({ isOpen, ref, ...props }) => <Button
    ref={ref}
    {...props}
    active={isOpen}
    size="small"
    variant="outlined"
    icon="plus"
    text="Reference"
    className="qa-add-reference"
    aria-haspopup="dialog"
    aria-label="Compare with another reference"
    title="Compare with another reference too: a commit, a recent batch, a milestone…"
  />}
/>;
