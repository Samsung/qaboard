// Run Tests / Tuning: which tests to run. One field holds the batches to run: typing finds them among those people
// can run on the commit. What they hold (their tests, where they are defined) stays a line, opened on demand, and
// QA-Board's batch files (Available Tests) are edited without leaving the form.
import { lazy, Suspense, useId, useMemo, useRef, useState } from "react";
import styled from "styled-components";
import { useQuery, useQueryClient, keepPreviousData } from "@tanstack/react-query";
import { stringify } from "yaml";
import { Button, Classes, Drawer, Icon, InputGroup, Intent, PopoverNext, Spinner, Tag, Tooltip } from "@blueprintjs/core";

import { http, errorMessage } from "../../api/http";
import { toaster } from "../../toaster";
import { BatchDefinitions, BatchWarnings } from "./BatchReport";
import { openInAvailableTests } from "./availableTests";
import { is_pattern, pattern_matches, match_name, highlight_parts, closest_name } from "./batchSearch";

// Monaco and the YAML checks: only when people edit batches
const BatchesEditor = lazy(() => import("./BatchesEditor").then(module => ({ default: module.BatchesEditor })));


/** "ci, night-*" => ["ci", "night-*"]: the batches to run are remembered as text, like people would type them */
export const parse_selection = text => String(text ?? '').split(',').map(name => name.trim()).filter(Boolean);
export const format_selection = names => names.join(', ');

const MAX_TESTS_SHOWN = 300;
const MAX_NAMES_SHOWN = 12;

const Layout = styled.div`
  position: relative;
  margin-bottom: 10px;
  .qa-batches-name { font-family: var(--bp-font-family-monospace, monospace); font-size: 13px; overflow-wrap: anywhere; }

  /* the field: the chosen batches, then where to type */
  .qa-batches-field {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
    min-height: 44px; padding: 6px 8px 6px 12px;
    border: 1px solid var(--qa-border); border-radius: 8px; background: var(--qa-surface);
    cursor: text; transition: border-color 0.12s, box-shadow 0.12s;
  }
  .qa-batches-field:hover { border-color: color-mix(in srgb, var(--qa-text-muted) 60%, transparent); }
  .qa-batches-field:focus-within { border-color: var(--qa-intent-primary); box-shadow: 0 0 0 3px color-mix(in srgb, var(--qa-intent-primary) 22%, transparent); }
  .qa-batches-field[data-missing="true"] { border-color: var(--qa-text-danger); }
  .qa-batches-field > .bp6-icon { flex: none; color: var(--qa-text-muted); margin-right: 2px; }
  .qa-batches-input {
    flex: 1 1 180px; min-width: 120px; height: 28px; padding: 0; border: 0; outline: 0; background: none;
    font: inherit; color: var(--qa-text);
  }
  .qa-batches-input::placeholder { color: var(--qa-text-muted); }
  .qa-batches-field-end { display: inline-flex; align-items: center; gap: 2px; margin-left: auto; flex: none; }

  .qa-batches-chip {
    display: inline-flex; align-items: stretch; max-width: 100%; height: 28px;
    border-radius: 6px; background: color-mix(in srgb, var(--qa-intent-primary) 11%, transparent);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--qa-intent-primary) 28%, transparent);
  }
  .qa-batches-chip[data-state="unknown"], .qa-batches-chip[data-state="changed"] {
    background: color-mix(in srgb, #c87619 13%, transparent); box-shadow: inset 0 0 0 1px color-mix(in srgb, #c87619 40%, transparent);
  }
  .qa-batches-chip button { border: 0; background: none; font: inherit; color: inherit; cursor: pointer; display: inline-flex; align-items: center; }
  .qa-batches-chip button:focus-visible { outline: 2px solid var(--qa-intent-primary); outline-offset: 1px; border-radius: 6px; }
  .qa-batches-chip button.qa-batches-chip-main { align-items: baseline; gap: 7px; padding: 0 4px 0 9px; min-width: 0; border-radius: 6px 0 0 6px; line-height: 28px; }
  .qa-batches-chip-main .bp6-tag { align-self: center; }
  .qa-batches-chip-main .qa-batches-name { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .qa-batches-chip-meta { font-size: 12px; color: var(--qa-text-muted); white-space: nowrap; }
  .qa-batches-chip-remove { padding: 0 7px 0 4px; border-radius: 0 6px 6px 0; color: var(--qa-text-muted); }
  .qa-batches-chip-main:hover, .qa-batches-chip-remove:hover { background: color-mix(in srgb, var(--qa-text) 9%, transparent); color: var(--qa-text); }

  /* what typing finds */
  .qa-batches-menu {
    position: absolute; z-index: 20; left: 0; width: min(100%, 680px); margin-top: 6px;
    border: 1px solid var(--qa-border); border-radius: 10px; background: var(--qa-surface);
    box-shadow: 0 10px 30px -6px rgba(0, 0, 0, 0.28), 0 2px 6px rgba(0, 0, 0, 0.1);
    overflow: hidden;
  }
  .qa-batches-options { max-height: min(340px, 50vh); overflow-y: auto; padding: 4px 6px 6px; scroll-padding: 30px 0 6px; }
  .qa-batches-group {
    position: sticky; top: -4px; z-index: 1; display: flex; align-items: baseline; gap: 8px;
    padding: 10px 8px 4px; background: var(--qa-surface);
    font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.05em; color: var(--qa-text-muted);
  }
  .qa-batches-group small { font-size: 12px; font-weight: 400; text-transform: none; letter-spacing: 0; opacity: 0.85; }
  .qa-batches-option { display: flex; align-items: center; gap: 10px; min-height: 32px; padding: 4px 10px 4px 8px; border-radius: 6px; cursor: pointer; }
  .qa-batches-option[data-active="true"] { background: var(--qa-hover); box-shadow: inset 2px 0 0 var(--qa-intent-primary); }
  .qa-batches-check { flex: none; width: 16px; color: var(--qa-intent-primary); }
  .qa-batches-option .qa-batches-name { flex: 1; min-width: 0; }
  .qa-batches-option[aria-selected="true"] .qa-batches-name { font-weight: 600; }
  .qa-batches-option mark { background: none; color: var(--qa-intent-primary); font-weight: 700; }
  .qa-batches-meta { flex: none; font-size: 12px; white-space: nowrap; color: var(--qa-text-muted); font-variant-numeric: tabular-nums; }
  .qa-batches-source { flex: none; font-size: 12px; color: var(--qa-text-muted); }
  .qa-batches-option-hint { flex: none; font-size: 11px; color: var(--qa-text-muted); visibility: hidden; }
  .qa-batches-option[data-active="true"] .qa-batches-option-hint { visibility: visible; }
  .qa-batches-empty { padding: 18px 12px; color: var(--qa-text-muted); }
  .qa-batches-keys {
    display: flex; flex-wrap: wrap; gap: 4px 16px; padding: 7px 14px; border-top: 1px solid var(--qa-border);
    background: var(--qa-surface-alt); font-size: 12px; color: var(--qa-text-muted);
  }
  .qa-batches-keys kbd {
    display: inline-block; min-width: 18px; padding: 0 4px; margin-right: 4px; border-radius: 4px; text-align: center;
    border: 1px solid var(--qa-border); background: var(--qa-surface); font: inherit; font-size: 11px; line-height: 16px;
  }

  /* what the chosen batches run, in a line */
  .qa-batches-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; min-height: 30px; margin-top: 8px; font-size: 13px; }
  .qa-batches-toggle {
    display: inline-flex; align-items: center; gap: 6px; margin-left: -6px; padding: 3px 8px 3px 6px;
    border: 0; border-radius: 6px; background: none; font: inherit; font-size: 14px; color: var(--qa-text); cursor: pointer;
  }
  .qa-batches-toggle:hover { background: var(--qa-hover); }
  .qa-batches-toggle:focus-visible { outline: 2px solid var(--qa-intent-primary); outline-offset: 1px; }
  .qa-batches-toggle .bp6-icon { color: var(--qa-text-muted); transition: transform 0.12s; }
  .qa-batches-toggle[aria-expanded="true"] .bp6-icon { transform: rotate(90deg); }
  .qa-batches-toggle span { color: var(--qa-text-muted); font-size: 13px; }
  .qa-batches-summary-actions { display: inline-flex; flex-wrap: wrap; gap: 2px; margin-left: auto; }

  .qa-batches-tests { margin-top: 8px; border: 1px solid var(--qa-border); border-radius: 8px; overflow: hidden; }
  .qa-batches-tests-head { display: flex; align-items: center; gap: 8px; padding: 6px 8px 6px 12px; border-bottom: 1px solid var(--qa-border); background: var(--qa-surface-alt); font-size: 12px; color: var(--qa-text-muted); }
  .qa-batches-tests-list { max-height: 320px; overflow-y: auto; }
  .qa-batches-test { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: baseline; padding: 4px 12px; font-size: 13px; }
  .qa-batches-test:nth-child(even) { background: color-mix(in srgb, var(--qa-hover) 50%, transparent); }
  .qa-batches-test-input { overflow-wrap: anywhere; margin-right: 4px; }
`;

const plural = (n, word, words = `${word}s`) => `${n} ${n === 1 ? word : words}`;

// The batches people can run on the commit: {batches, files, warnings}
// `run_on`: an agent runs it ('agent', 'agent:<name>'), where the server runs batches too: the batches are the commit's then
export const useBatches = ({ project, commit_id, files, enabled, run_on }) => useQuery({
  queryKey: ['tests-batches', project, commit_id ?? null, files, run_on ?? null],
  queryFn: async ({ signal }) => (await http.post('/api/v1/tests/batches', { groups: files, ...(run_on ? { run_on } : {}) }, { params: { project, commit: commit_id }, signal, background: true })).data,
  enabled,
  placeholderData: keepPreviousData,
  staleTime: 60 * 1000,
});

// "This commit", "Shared", "Yours", "Groups": where a batch comes from says who can change it
const sections = [
  { id: 'user', title: 'Yours', tag: 'yours', note: 'only you see them', one: 'One of your batches: only you see it.', help: 'Your own batches: only you see them.' },
  { id: 'shared', title: 'Shared', tag: 'shared', note: 'everyone can edit them', one: 'A shared batch: everyone can edit it.', help: "The project's shared batches: everyone can edit them here." },
  { id: 'commit', title: "From the code", tag: 'from the code', note: 'defined in the repository', one: 'Defined in the repository.', help: "Defined in the repository, in the files listed by qaboard.yaml's inputs.batches." },
  { id: 'alias', title: 'Groups of batches', tag: 'group', note: 'a name for several batches', one: 'A name for several batches:', help: 'Names that stand for several batches (aliases).' },
];
const section_of = (batch, { shared, user }) => {
  if (batch.kind === 'alias') return 'alias';
  const file = batch.files?.at(-1);
  if (batch.sources?.at(-1) === 'commit') return 'commit';
  if (user && file === `${user}.yml`) return 'user';
  if (shared && file === `${shared}.yml`) return 'shared';
  return 'shared';
};
// The option that uses what was typed as it is: not a name a batch can have
const TYPED = ' typed';

const describe = batch => batch.kind === 'alias'
  ? plural(batch.batches?.length ?? 0, 'batch', 'batches')
  : [
      batch.inputs !== undefined && plural(batch.inputs, 'input'),
      batch.configurations > 1 && `${batch.configurations} configs`,
    ].filter(Boolean).join(' · ');

const format_configuration = c => typeof c === 'string' ? c : JSON.stringify(c);

// "30 inputs × 3 configurations", when the tests are every input with every configuration
const describe_tests = listed => {
  const inputs = new Set(listed.map(t => t.input_path)).size;
  if (inputs === 0 || inputs === listed.length) return '';
  const each = listed.length / inputs;
  return Number.isInteger(each) ? `${plural(inputs, 'input')} × ${each} configurations` : plural(inputs, 'input');
};

// a, b, c and 4 more
const Names = ({ names }) => <span className="qa-batches-name" style={{ fontSize: 12 }}>
  {names.slice(0, MAX_NAMES_SHOWN).join(', ')}{names.length > MAX_NAMES_SHOWN && <span className={Classes.TEXT_MUTED}> and {names.length - MAX_NAMES_SHOWN} more</span>}
</span>;

const Highlighted = ({ name, ranges }) => <span className="qa-batches-name">
  {highlight_parts(name, ranges).map((part, index) => part.matched ? <mark key={index}>{part.text}</mark> : part.text)}
</span>;

// What a chosen batch is, and what people can do with it: opened from its chip
const ChipDetails = ({ item, onEdit, onCopy, copying, onRemove, onChangeForThisRun }) => {
  const { batch, name, state } = item;
  return <div style={{ padding: 12, width: 'min(340px, 86vw)' }} data-testid={`batch-details-${name}`}>
    <div className="qa-batches-name" style={{ fontWeight: 600, fontSize: 14, fontFamily: 'var(--bp-font-family-monospace, monospace)', overflowWrap: 'anywhere' }}>{name}</div>
    <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '2px 0 8px' }}>
      {item.section?.one ?? (state === 'pattern' ? 'A pattern: it runs every batch whose name matches.' : 'Not in the batch files of this commit: check its name.')}
      {batch && batch.kind !== 'alias' && describe(batch) && <> It lists {describe(batch)}.</>}
    </div>
    {item.names?.length > 0 && <div style={{ marginBottom: 8, fontFamily: 'var(--bp-font-family-monospace, monospace)', overflowWrap: 'anywhere' }}>
      <Names names={item.names}/>
    </div>}
    {state === 'pattern' && item.names?.length === 0 && <div className={Classes.TEXT_MUTED} style={{ marginBottom: 8 }}>No batch of the list matches it.</div>}
    {item.changed && <div style={{ marginBottom: 8 }}><Tag minimal intent={Intent.WARNING} icon="edit">Changed for this run</Tag></div>}
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, margin: '0 -6px -4px' }}>
      {onEdit && <Button variant="minimal" size="small" icon="edit" text="Edit" aria-label={`Edit ${name}`} onClick={onEdit}/>}
      {onCopy && <Tooltip content="It's defined in the code. Copy it to your batches to change its inputs or configurations" compact hoverOpenDelay={300}>
        <Button variant="minimal" size="small" icon="duplicate" text="Copy to my batches" aria-label={`Copy ${name} to your batches`} loading={copying} onClick={onCopy}/>
      </Tooltip>}
      {onChangeForThisRun && <Button variant="minimal" size="small" icon="annotation" text="Change for this run" onClick={onChangeForThisRun}/>}
      <Button variant="minimal" size="small" icon="cross" text="Remove" onClick={onRemove} style={{ marginLeft: 'auto' }}/>
    </div>
  </div>;
};


/**
 * Chooses the batches to run, and shows their tests.
 * `value`: the chosen names, as text ("ci, night-*"). `tests`: what the server lists for them, {group_info, loading, error}.
 */
// `changed`: the names of the batches changed for this run (sent with the request, see BatchesForThisRun.jsx), and
// `onChangeForThisRun` opens their editor.
export const BatchPicker = ({ project, commit, value, onChange, tests, available_tests_files, repo_file_url, is_logged, editor_props, missing = false, changed = [], onChangeForThisRun, run_on }) => {
  const queryClient = useQueryClient();
  const id = useId();
  const input = useRef(null);
  const [search, setSearch] = useState('');
  const [open, setOpen] = useState(false);
  // the option the keyboard is on: a name, or null for the best match
  const [active, setActive] = useState(null);
  const [shows_tests, setShowsTests] = useState(false);
  const [tests_filter, setTestsFilter] = useState('');
  // the selection when the editor opened: "Run this batch" in the editor chooses a batch, and comes back here
  const [editing, setEditing] = useState(null);
  const [copying, setCopying] = useState(null);
  const shared = available_tests_files?.gr;
  const user = available_tests_files?.usr;
  const files = useMemo(() => Object.values(available_tests_files ?? {}).filter(Boolean), [available_tests_files]);
  const { data, isFetching, error: list_error } = useBatches({ project, commit_id: commit?.id, files, enabled: is_logged, run_on });
  const batches = useMemo(() => Array.isArray(data?.batches) ? data.batches : [], [data]);
  const selected = useMemo(() => parse_selection(value), [value]);
  const { group_info, loading, error } = tests;
  const listed = group_info.tests ?? [];

  if (editing !== null && editing !== value) setEditing(null);
  const is_editing = editing !== null;
  // the editor may have changed the batches
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['tests-batches', project] });
    queryClient.invalidateQueries({ queryKey: ['tests-group', project] });
  };

  const toggle = name => onChange(format_selection(selected.includes(name) ? selected.filter(n => n !== name) : [...selected, name]));
  const edit = request => {
    if (request) openInAvailableTests({ ...request, navigate: false });
    setEditing(value);
  };

  // A copy of a batch in the user's own file, to change what runs without touching the original
  const copy = async batch => {
    setCopying(batch.name);
    try {
      const { hasUnsavedDraft } = await import("./BatchesEditor");
      if (hasUnsavedDraft(project, user)) {
        toaster.show({ message: 'Your batches have unsaved changes: save or discard them first.', intent: Intent.WARNING, icon: 'warning-sign' });
        edit({ file: user });
        return;
      }
      const { data: described } = await http.post('/api/v1/tests/batches', { groups: files }, { params: { project, commit: commit?.id, definition: batch.name } });
      if (!described?.definition) throw new Error(`QA-Board could not read the definition of ${batch.name}`);
      const names = new Set((described.batches ?? []).map(b => b.name));
      let name = `${batch.name}-copy`;
      for (let i = 2; names.has(name); i++) name = `${batch.name}-copy-${i}`;
      const text = String((await http.get('/api/v1/tests/groups', { params: { project, name: user }, responseType: 'text' })).data ?? '');
      const separator = text.length === 0 || text.endsWith('\n\n') ? '' : text.endsWith('\n') ? '\n' : '\n\n';
      const content = `${text}${separator}# A copy of ${batch.name}\n${stringify({ [name]: described.definition }, { lineWidth: 0 })}`;
      await http.post('/api/v1/tests/groups', { project, groups: content }, { params: { project, name: user } });
      await queryClient.invalidateQueries({ queryKey: ['tests-batches', project] });
      const next = format_selection(selected.includes(batch.name) ? selected.map(n => n === batch.name ? name : n) : [...selected, name]);
      onChange(next);
      openInAvailableTests({ file: user, batch: name, navigate: false });
      setEditing(next);
      toaster.show({ message: `Copied ${batch.name} to your batches as ${name}: edit it, save, and close to come back.`, intent: Intent.SUCCESS, icon: 'duplicate' });
    } catch (e) {
      toaster.show({ message: `Could not copy ${batch.name}: ${errorMessage(e)}`, intent: Intent.DANGER });
    } finally {
      setCopying(null);
    }
  };

  const all_names = batches.filter(b => b.kind !== 'alias').map(b => b.name);
  // the chosen batches, with what the list knows about them
  const chips = selected.map(name => {
    const batch = batches.find(b => b.name === name);
    const is_changed = changed.includes(name);
    if (batch) {
      const section = sections.find(s => s.id === section_of(batch, { shared, user }));
      return { name, batch, section, changed: is_changed, state: is_changed ? 'changed' : 'known', meta: describe(batch), names: batch.kind === 'alias' ? batch.batches : undefined };
    }
    if (is_pattern(name)) {
      const names = pattern_matches(name, all_names);
      return { name, state: 'pattern', changed: is_changed, names, meta: data ? plural(names.length, 'batch', 'batches') : 'pattern' };
    }
    // until the list is there, we don't say the chosen batch is unknown
    // nor with agents (`data.agents`): they read the commit's batch files, which the server doesn't have
    const listed = !!data && !data.agents;
    return { name, changed: is_changed, state: is_changed ? 'changed' : listed ? 'unknown' : 'known', meta: is_changed || !listed ? '' : 'not in the batch files' };
  });
  // a typo: the name people likely meant
  const guesses = chips.filter(item => item.state === 'unknown')
    .map(item => ({ name: item.name, guess: closest_name(item.name, batches.map(b => b.name).filter(name => !selected.includes(name))) }))
    .filter(item => item.guess);

  // what typing finds: the sections people know, the best matches first in each
  const typed = search.trim();
  const found = batches.map(batch => ({ batch, match: match_name(batch.name, typed) })).filter(b => b.match);
  const by_section = sections
    .map(section => ({ ...section, options: found.filter(b => section_of(b.batch, { shared, user }) === section.id).map(b => ({ ...b, section })) }))
    .filter(section => section.options.length > 0);
  // nothing typed: the sections people know. Typing: the best matches first, each with where it comes from
  const grouped = typed
    ? [{ id: 'found', options: by_section.flatMap(section => section.options).sort((a, b) => b.match.score - a.match.score) }].filter(section => section.options.length > 0)
    : by_section;
  const options = grouped.flatMap(section => section.options);
  const known = new Set([...batches.map(b => b.name), ...changed]);
  const can_add_typed = !!typed && !typed.includes(',') && !known.has(typed) && !selected.includes(typed);
  const typed_matches = can_add_typed && is_pattern(typed) ? pattern_matches(typed, all_names) : null;
  const best = typed && options.length > 0 ? options[0].batch.name : null;
  const order = [...options.map(o => o.batch.name), ...(can_add_typed ? [TYPED] : [])];
  // a pattern is what people typed it for: it comes before the names that happen to match its letters
  const current = order.includes(active) ? active : (can_add_typed && (typed_matches || !best)) ? TYPED : (best ?? order[0] ?? null);
  const option_id = name => `${id}-option-${order.indexOf(name)}`;

  const choose = name => {
    toggle(name === TYPED ? typed : name);
    setSearch('');
    setActive(null);
  };
  // "ci, night-*" pasted or typed with commas: every name at once
  const add_names = text => {
    const names = parse_selection(text.replace(/\s+/g, ',')).filter(name => !selected.includes(name));
    if (names.length > 0) onChange(format_selection([...selected, ...new Set(names)]));
    setSearch('');
    setActive(null);
  };
  const move = step => {
    setOpen(true);
    if (order.length === 0) return;
    const next = order[(order.indexOf(current) + step + order.length) % order.length];
    setActive(next);
    // jsdom has no scrollIntoView
    requestAnimationFrame(() => document.getElementById(option_id(next))?.scrollIntoView?.({ block: 'nearest' }));
  };
  const onKeyDown = e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); move(open ? 1 : 0); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      if (typed.includes(',')) { add_names(typed); setOpen(false); }
      // the list closes, to show what the choice runs: typing the next name opens it again. Clicks keep it open, to browse
      else if (current && (open || typed)) { choose(current); setOpen(false); }
      else setOpen(true);
    }
    else if (e.key === 'Escape' && (open || search)) { e.preventDefault(); e.stopPropagation(); if (open) setOpen(false); else setSearch(''); }
    else if (e.key === 'Backspace' && !search && selected.length > 0) onChange(format_selection(selected.slice(0, -1)));
  };
  const onSearch = e => {
    const text = e.target.value;
    // a comma ends a name
    if (/,\s*$/.test(text) && text.replace(/[,\s]/g, '')) return add_names(text);
    setSearch(text);
    setActive(null);
    setOpen(true);
  };
  const onPaste = e => {
    const text = e.clipboardData?.getData('text') ?? '';
    if (!/[,\n]/.test(text.trim())) return;
    e.preventDefault();
    add_names(`${search} ${text}`);
  };

  const filter = tests_filter.trim().toLowerCase();
  const filtered = filter
    ? listed.filter(t => String(t.input_path).toLowerCase().includes(filter) || (t.configurations ?? []).some(c => format_configuration(c).toLowerCase().includes(filter)))
    : listed;
  const files_context = { shared, user, repoFileUrl: repo_file_url, onOpen: edit };
  const has_tests = selected.length > 0 && !error && listed.length > 0;
  const placeholder = selected.length > 0 ? 'Add a batch…'
    : batches.length > 0 ? `Search ${plural(batches.length, 'batch', 'batches')}, or type a pattern like night-*`
    : 'Type a batch name, or a pattern like night-*';

  return <div data-testid="batch-picker">
    <Layout>
      {/* a click anywhere in the field types in it: the chips and buttons keep their own clicks */}
      {/* oxlint-disable-next-line jsx-a11y/no-static-element-interactions */}
      <div className="qa-batches-field" data-missing={missing} onMouseDown={e => { if (e.target === e.currentTarget) { e.preventDefault(); input.current?.focus(); setOpen(true); } }}>
        <Icon icon="search" size={14}/>
        {chips.map(item => {
          const editable = item.batch?.kind === 'batch' && item.batch.sources?.at(-1) === 'qaboard';
          const can_change = item.batch?.kind === 'batch' && !!user;
          return <span className="qa-batches-chip" key={item.name} data-state={item.state} data-testid={`batch-chip-${item.name}`}>
            <PopoverNext
              placement="bottom-start"
              content={<ChipDetails
                item={item}
                copying={copying === item.name}
                onEdit={can_change && editable ? () => edit({ file: item.batch.files.at(-1).replace(/\.yml$/, ''), batch: item.name }) : undefined}
                onCopy={can_change && !editable ? () => copy(item.batch) : undefined}
                onChangeForThisRun={onChangeForThisRun && is_logged ? onChangeForThisRun : undefined}
                onRemove={() => toggle(item.name)}
              />}
            >
              <button type="button" className="qa-batches-chip-main" aria-label={`${item.name}: details`}>
                <span className="qa-batches-name">{item.name}</span>
                {item.changed
                  ? <Tag minimal round intent={Intent.WARNING} icon="edit">for this run</Tag>
                  : item.meta && <span className="qa-batches-chip-meta">{item.meta}</span>}
              </button>
            </PopoverNext>
            <button type="button" className="qa-batches-chip-remove" aria-label={`Remove ${item.name}`} onClick={() => { toggle(item.name); input.current?.focus(); }}>
              <Icon icon="small-cross" size={14}/>
            </button>
          </span>;
        })}
        <input
          ref={input}
          className="qa-batches-input"
          role="combobox"
          aria-label="Find a batch, or type a name"
          aria-expanded={open}
          aria-controls={`${id}-options`}
          aria-autocomplete="list"
          aria-activedescendant={open && current ? option_id(current) : undefined}
          autoComplete="off"
          spellCheck={false}
          placeholder={placeholder}
          value={search}
          onChange={onSearch}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          onFocus={() => setOpen(true)}
          // clicks in the list don't take the focus: it closes when people go elsewhere, a chosen batch's details included
          onBlur={() => setOpen(false)}
          onMouseDown={() => setOpen(true)}
        />
        <span className="qa-batches-field-end">
          {isFetching && <Spinner size={14} style={{ margin: '0 6px' }} aria-label="Listing the batches"/>}
          {selected.length > 0 && <Button variant="minimal" size="small" text="Clear" className={Classes.TEXT_MUTED} onClick={() => { onChange(''); input.current?.focus(); }}/>}
        </span>
      </div>

      {/* oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- clicks in the list keep the focus in the field */}
      {open && <div className="qa-batches-menu" data-testid="batch-options" onMouseDown={e => e.preventDefault()}>
        <div className="qa-batches-options" id={`${id}-options`} role="listbox" aria-label="Batches to run" aria-multiselectable="true">
          {grouped.map(section => <div key={section.id} role="group" aria-label={section.title ?? 'Matches'}>
            {section.title && <div className="qa-batches-group" title={section.help}>{section.title}<small>{section.note}</small></div>}
            {section.options.map(({ batch, match, section: source }) => {
              const checked = selected.includes(batch.name);
              // the field keeps the focus: the keyboard moves through the options from there (aria-activedescendant)
              // oxlint-disable-next-line jsx-a11y/click-events-have-key-events
              return <div
                className="qa-batches-option"
                key={`${batch.kind}:${batch.name}`}
                id={option_id(batch.name)}
                role="option"
                tabIndex={-1}
                aria-selected={checked}
                data-active={current === batch.name}
                data-testid={`batch-${batch.name}`}
                onMouseMove={() => { if (current !== batch.name) setActive(batch.name); }}
                onClick={() => choose(batch.name)}
              >
                <span className="qa-batches-check">{checked && <Icon icon="tick" size={14}/>}</span>
                <Highlighted name={batch.name} ranges={match.ranges}/>
                <span className="qa-batches-option-hint">{checked ? 'Enter removes it' : ''}</span>
                {typed && <span className="qa-batches-source">{source.tag}</span>}
                {batch.kind === 'alias'
                  ? <span className="qa-batches-meta" title={(batch.batches ?? []).join(', ')}>{describe(batch)}</span>
                  : <span className="qa-batches-meta" title={batch.inputs !== undefined ? 'As listed in the batch file: a folder or a glob counts once, and may hold many inputs. Choose the batch to see its tests.' : undefined}>{describe(batch)}</span>}
              </div>;
            })}
          </div>)}
          {/* oxlint-disable-next-line jsx-a11y/click-events-have-key-events -- like the other options */}
          {can_add_typed && <div
            className="qa-batches-option"
            id={option_id(TYPED)}
            role="option"
            tabIndex={-1}
            aria-selected={false}
            data-active={current === TYPED}
            data-testid="batch-use-typed"
            style={grouped.length > 0 ? { marginTop: 6 } : undefined}
            onMouseMove={() => { if (current !== TYPED) setActive(TYPED); }}
            onClick={() => choose(TYPED)}
          >
            <span className="qa-batches-check"><Icon icon={typed_matches ? 'asterisk' : 'plus'} size={12}/></span>
            <span style={{ flex: 1, minWidth: 0 }}>
              Use <span className="qa-batches-name" style={{ fontWeight: 600 }}>{typed}</span>
              {typed_matches?.length > 0 && <span className={Classes.TEXT_MUTED}> — <Names names={typed_matches}/></span>}
            </span>
            <span className="qa-batches-meta">
              {typed_matches ? (data ? plural(typed_matches.length, 'batch matches', 'batches match') : 'every batch it matches') : 'a name the list doesn’t have'}
            </span>
          </div>}
          {order.length === 0 && <div className="qa-batches-empty">
            {!is_logged ? 'Sign in to list the batches.'
              : list_error ? `Could not list the batches: ${errorMessage(list_error)}. You can still type a name.`
              : isFetching ? 'Listing the batches…'
              : typed ? `${typed} is already chosen.`
              : 'No batch is defined yet. Create one: a batch is a list of inputs, and the configurations to run them with.'}
          </div>}
        </div>
        <div className="qa-batches-keys" aria-hidden="true">
          <span><kbd>↑</kbd><kbd>↓</kbd>move</span>
          <span><kbd>↵</kbd>add or remove</span>
          <span><kbd>,</kbd>several at once</span>
          <span style={{ marginLeft: 'auto' }}><kbd>*</kbd>night-* runs every match</span>
        </div>
      </div>}

      <div data-testid="batch-tests">
        <div className="qa-batches-summary">
          {selected.length === 0
            ? <span className={Classes.TEXT_MUTED}>{missing ? 'Choose a batch: ' : ''}A batch is a list of inputs, and the configurations to run them with.</span>
            : loading && listed.length === 0 ? <span className={Classes.TEXT_MUTED} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}><Spinner size={14} aria-label="Listing the tests"/>Listing the tests…</span>
            : has_tests ? <>
              <button type="button" className="qa-batches-toggle" aria-expanded={shows_tests} aria-controls={`${id}-tests`} title={shows_tests ? 'Hide the tests' : 'Show the tests'} onClick={() => setShowsTests(!shows_tests)} data-testid="batch-tests-toggle">
                <Icon icon="chevron-right" size={14}/>
                <strong>{plural(listed.length, 'test')}</strong>
                <span>{describe_tests(listed)}</span>
              </button>
              {loading && <Spinner size={14} aria-label="Listing the tests"/>}
              <BatchDefinitions definitions={group_info.definitions} context={files_context}/>
            </>
            : !error && <strong>{group_info.unlisted ? 'Tests found when the batch runs' : 'No tests'}</strong>}
          {guesses.map(({ name, guess }) => <span key={name} data-testid="batch-guess">
            <span className={Classes.TEXT_MUTED}>Did you mean</span>{' '}
            <Button variant="minimal" size="small" intent={Intent.PRIMARY} onClick={() => onChange(format_selection(selected.map(n => n === name ? guess : n)))}><span className="qa-batches-name">{guess}</span>?</Button>
          </span>)}
          {/* with agents (`data.agents`), batches are the commit's own: nothing to edit or send from here */}
          {!data?.agents && <span className="qa-batches-summary-actions">
            {onChangeForThisRun && selected.length > 0 && <Tooltip content="Change the inputs or configurations of the chosen batches for this run only: the batch files stay as they are" hoverOpenDelay={300}>
              <Button variant="minimal" size="small" icon="annotation" text="Change for this run" disabled={!is_logged} onClick={onChangeForThisRun} data-testid="batch-change-for-this-run" style={{ whiteSpace: "nowrap" }}/>
            </Tooltip>}
            <Button variant="minimal" size="small" icon="edit" text="Edit batch files" disabled={!is_logged} onClick={() => edit()} data-testid="batch-edit" style={{ whiteSpace: "nowrap" }}/>
          </span>}
        </div>

        {selected.length > 0 && error && <Tag icon="warning-sign" intent={Intent.DANGER} multiline style={{ marginTop: 6 }}>{error}</Tag>}
        {selected.length > 0 && !error && listed.length === 0 && !loading && <div style={{ marginTop: 6 }}>
          {group_info.unlisted && <p className={Classes.TEXT_MUTED} style={{ marginTop: 0 }}>{data?.agents
            ? "An agent of the project runs the batch from its own copy of the repository: type the names of batches defined in the commit's batch files. The tests are found when it runs."
            : "QA-Board can't list these tests here: they are found by the project's code when the batch runs."}</p>}
          {/* why, where people look for the tests */}
          <BatchWarnings warnings={group_info.warnings} title={group_info.unlisted ? 'Check the batch files' : 'Why the batch has no tests'}/>
          {!group_info.unlisted && <BatchDefinitions definitions={group_info.definitions} context={files_context} style={{ marginTop: 8 }}/>}
        </div>}

        {has_tests && shows_tests && <div className="qa-batches-tests" id={`${id}-tests`}>
          <div className="qa-batches-tests-head">
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={selected.join(', ')}>
              in {selected.map((name, index) => <span key={name}>{index > 0 && ', '}<span className="qa-batches-name" style={{ fontSize: 12 }}>{name}</span></span>)}
            </span>
            {listed.length > 8 && <div style={{ width: 200, marginLeft: 'auto', flex: 'none' }}>
              <InputGroup small fill leftIcon="filter" aria-label="Filter the tests" placeholder="Filter the tests" value={tests_filter} onChange={e => setTestsFilter(e.target.value)}/>
            </div>}
          </div>
          <div className="qa-batches-tests-list">
            {filtered.slice(0, MAX_TESTS_SHOWN).map((test, index) => <div className="qa-batches-test" key={index}>
              <span className="qa-batches-test-input">{test.input_path}</span>
              {(test.configurations ?? []).map((c, c_index) => <Tag key={c_index} minimal round intent={Intent.PRIMARY}>{format_configuration(c)}</Tag>)}
            </div>)}
            {filter && filtered.length === 0 && <div className="qa-batches-empty">No test matches “{tests_filter.trim()}”.</div>}
            {filtered.length > MAX_TESTS_SHOWN && <div className="qa-batches-empty">
              <Icon icon="more" size={12}/> and {filtered.length - MAX_TESTS_SHOWN} more: filter to find them.
            </div>}
          </div>
        </div>}
      </div>
    </Layout>

    {has_tests && !loading && <BatchWarnings warnings={group_info.warnings} title="Check the batch files" style={{ marginBottom: 10 }}/>}
    {(data?.warnings?.length > 0 && selected.length === 0) && <BatchWarnings warnings={data.warnings} title="Check the batch files" style={{ marginBottom: 10 }}/>}

    <Drawer
      isOpen={is_editing}
      onClose={() => setEditing(null)}
      onClosed={refresh}
      size="min(1500px, 94vw)"
      icon="edit"
      title="Edit batches"
    >
      <div className={Classes.DRAWER_BODY} style={{ padding: 16 }}>
        <p className={Classes.TEXT_MUTED} style={{ marginTop: 0 }}>
          Save your changes, then close this panel to come back to the form: the list of batches and their tests update.
        </p>
        {is_editing && <Suspense fallback={<Spinner size={20} aria-label="Loading the editor"/>}>
          <BatchesEditor project={project} commit={commit} available_tests_files={available_tests_files} {...editor_props}/>
        </Suspense>}
      </div>
    </Drawer>
  </div>;
};

export default BatchPicker;
