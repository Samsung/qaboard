// The events of a run (collisions, planner's errors, timeouts...) against the reference's: what is new and what is gone,
// by time, with the errors that aren't the same ones; what both have is folded under them. Clicking an event picks its moment of the run.
// Standalone, like the test reports' viewer: it imports only third-party packages and its own files. events-viewer.jsx is its
// adapter in QA-Board.
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Button, Icon, Switch, Tag } from "@blueprintjs/core";

import { HOUR, SEVERITIES, compare_events, format_duration, format_time, group_by, is_changed, parse_events, with_repeats_folded, words_of } from "./events";
import "./events.css";

// each has its shape: severity isn't said by the color alone
const SEVERITY = {
  error: { icon: 'error', label: 'Error' },
  warning: { icon: 'warning-sign', label: 'Warning' },
  info: { icon: 'dot', label: 'Info' },
};
// Rows are in the page, not only those in view (find in page works): not more than people can read
const MAX_ROWS = 1000;
// Closer than this, a pair's times are the same to people
const MOVED = 1;

const number = n => n.toLocaleString('en');
const plural = (n, one) => `${number(n)} ${one}${n === 1 ? '' : 's'}`;
const Dot = ({ color }) => <span className="qa-events-dot" style={{ background: color?.css }}/>;

// "with pallet_3", or for events folded together what they say, without repeating what only differs by its numbers
const text_of = events => [...group_by(events.filter(event => event.text), words_of).values()].slice(0, 20).map(([event]) => event.text).join(' · ');

const Row = ({ row, open, marked, inside, with_hours, labels, focusable, onClick, onKeyDown }) => {
  const { event, change, was, rows } = row;
  const { icon, label } = SEVERITY[event.severity];
  const count = rows ? rows.reduce((total, { event }) => total + (event.count ?? 1), 0) : event.count;
  const facts = [
    count > 1 && `×${number(count)}`,
    rows ? `until ${format_time(rows.at(-1).event.time, with_hours)}` : event.duration && format_duration(event.duration),
    was && change !== 'changed' && Math.abs(was.time - event.time) >= MOVED && `was at ${format_time(was.time, with_hours)}`,
  ].filter(Boolean);
  const text = text_of((rows ?? [row]).map(row => row.event));
  const text_was = change === 'changed' && text_of((rows ?? [row]).map(row => row.was));
  return <li className="qa-events-item">
    <button
      type="button" onClick={onClick} onKeyDown={onKeyDown} tabIndex={focusable ? 0 : -1} data-row
      aria-pressed={rows ? undefined : marked} aria-expanded={rows ? open : undefined}
      className={`qa-events-row qa-events-${event.severity}${marked ? ' qa-events-marked' : ''}${inside ? ' qa-events-inside' : ''}${change === 'gone' ? ' qa-events-gone' : ''}`}
    >
      <span className="qa-events-time">{format_time(event.time, with_hours)}</span>
      <Icon icon={icon} size={14} title={label} className="qa-events-severity"/>
      <span className="qa-events-name" title={event.name}>{event.name}</span>
      <span className="qa-events-what">
        <span className="qa-events-text" title={marked ? undefined : text}>{text}</span>
        {facts.length > 0 && <span className="qa-events-facts">{facts.join(' · ')}</span>}
        {rows && <Icon icon={open ? 'chevron-up' : 'chevron-down'} size={14} className="qa-events-caret"/>}
      </span>
      {change === 'changed' && <span className="qa-events-was" title={marked ? undefined : text_was}>
        was{!rows && ` at ${format_time(was.time, with_hours)}`}{text_was ? `: ${text_was}` : ', without a text'}
      </span>}
      {change && !inside && <Tag minimal className="qa-events-change">
        {change !== 'gone' && <Dot color={labels?.colors?.new}/>}{change !== 'new' && <Dot color={labels?.colors?.reference}/>}{change}
      </Tag>}
    </button>
  </li>;
};

// labels: what the new and reference results are called, and their colors: { new, reference, colors: { new, reference } }
// ref_text: the reference's file, null when there is nothing to compare with. missing_reference: say that it has no such file
// moment: the time picked, in seconds. onMoment(time, side): when people pick another one, or none (undefined). side: whose
// time it is, 'reference' for what is gone. can_return: picking it again goes back there, instead of forgetting it
// fallback(message): what to show when it isn't a file of events
export function EventsList({ text, ref_text, labels, moment, onMoment, missing_reference = false, can_return = false, height = 440, fallback }) {
  const events = useMemo(() => parse_events(text), [text]);
  const events_ref = useMemo(() => typeof ref_text === 'string' ? parse_events(ref_text) : null, [ref_text]);
  const compared = useMemo(() => events && events_ref ? compare_events(events, events_ref) : null, [events, events_ref]);

  const rows = useMemo(() => {
    if (!compared) return { shown: (events ?? []).map(event => ({ event })), both: [] };
    const pairs = compared.pairs.map(([event, was]) => is_changed(event, was) ? { event, was, change: 'changed' } : { event, was });
    return {
      // what is new, what is gone and the errors that changed, together, by time
      shown: [...compared.new.map(event => ({ event, change: 'new' })), ...compared.gone.map(event => ({ event, change: 'gone' })), ...pairs.filter(row => row.change)]
        .sort((a, b) => a.event.time - b.event.time),
      both: pairs.filter(row => !row.change),
    };
  }, [events, compared]);

  // Until people choose, a link to an event shows it, wherever it is. Logs have several at the same time ("goal failed", and a
  // warning that says it's aborting): one is marked, the one people clicked, else the most serious
  const [clicked, setClicked] = useState(null);
  const at_moment = [...rows.shown, ...rows.both].filter(row => row.event.time === moment);
  const marked_row = at_moment.find(row => row.event === clicked) ?? SEVERITIES.map(severity => at_moment.find(row => row.event.severity === severity)).find(Boolean);
  const is_marked = row => row.event === marked_row?.event;
  const is_warning = row => row.event.severity === 'warning';
  const [warnings_choice, setWarnings] = useState(null);
  const [both_choice, setBoth] = useState(null);
  const [opened, setOpened] = useState({});
  const with_warnings = warnings_choice ?? (!!marked_row && is_warning(marked_row));
  const with_both = both_choice ?? (!!marked_row && rows.both.includes(marked_row));

  const list = useRef(null);
  const [active, setActive] = useState(null);
  // the marked event in the list's view, not the page: links open where they opened
  useLayoutEffect(() => {
    const row = list.current?.querySelector('[aria-pressed="true"]');
    if (row) list.current.scrollTop = Math.max(0, row.offsetTop - list.current.clientHeight / 2);
  }, []);

  if (!events) return fallback('none of its lines has a time and a name');

  const kept = list => with_warnings ? list : list.filter(row => !is_warning(row));
  const [shown, both] = [kept(rows.shown), kept(rows.both)];
  const warnings = events.filter(event => event.severity === 'warning').length;
  const warnings_gone = compared ? compared.gone.filter(event => event.severity === 'warning').length : 0;
  const warnings_new = compared ? compared.new.filter(event => event.severity === 'warning').length : 0;
  const count_of = change => shown.filter(row => row.change === change).length;
  const [nb_new, nb_gone, nb_other] = [count_of('new'), count_of('gone'), count_of('changed')];
  // "Nothing new" alone would say that all is well
  const errors_in_both = both.filter(row => row.event.severity === 'error').length;
  const with_hours = [...events, ...(events_ref ?? [])].some(event => Math.abs(event.time) >= HOUR);

  // the lines of the list, in their order, with those of the groups that are open
  const lines = [];
  const add = (section, list) => {
    for (const row of with_repeats_folded(list)) {
      const key = `${section}-${row.change}-${row.event.severity}-${row.event.name}`;
      const open = row.rows ? opened[key] ?? row.rows.some(is_marked) : false;
      lines.push({ row, open, toggle: row.rows ? () => setOpened({ ...opened, [key]: !open }) : undefined });
      if (open) lines.push(...row.rows.map(row => ({ row, inside: true })));
    }
  };
  add('changed', shown);
  const nb_changed = lines.length;
  if (with_both) add('both', both);
  const cut = lines.length - MAX_ROWS;
  const visible = cut > 0 ? lines.slice(0, MAX_ROWS) : lines;
  const active_index = Math.min(active ?? Math.max(0, visible.findIndex(({ row }) => !row.rows && is_marked(row))), visible.length - 1);

  const onKeyDown = event => {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    const target = { ArrowDown: active_index + 1, ArrowUp: active_index - 1, Home: 0, End: visible.length - 1 }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    event.stopPropagation();
    const index = Math.max(0, Math.min(visible.length - 1, target));
    setActive(index);
    list.current.querySelectorAll('[data-row]')[index]?.focus();
  };

  const row_of = ({ row, open, toggle, inside }, index) => <Row
    key={index} row={row} open={open} inside={inside} marked={!row.rows && is_marked(row)} with_hours={with_hours} labels={labels}
    focusable={index === active_index} onKeyDown={onKeyDown}
    onClick={() => {
      setActive(index);
      if (toggle) return toggle();
      if (is_marked(row) && !can_return) return onMoment?.(undefined);
      setClicked(row.event);
      onMoment?.(row.event.time, row.change === 'gone' ? 'reference' : 'new');
    }}
  />;

  const reference = <span className="qa-events-side"><Dot color={labels?.colors?.reference}/>{labels?.reference ?? 'the reference'}</span>;
  const nb_quiet = shown.length;
  return <div className="qa-events">
    <div className="qa-events-header">
      <span>
        {compared && events.length + events_ref.length === 0 ? <><strong>No events</strong><span className="qa-events-muted">, like {reference}</span></>
        : compared ? <>
          <strong>{nb_new > 0 ? plural(nb_new, 'new event') : 'Nothing new'}</strong>
          {nb_other > 0 && <>, <strong>{number(nb_other)} changed</strong></>}
          {nb_gone > 0 && <>, <strong>{number(nb_gone)} gone</strong></>}
          {' '}<span className="qa-events-muted">vs {reference}{errors_in_both > 0 && `, ${plural(errors_in_both, 'error')} in both`}</span>
        </> : <>
          <strong>{nb_quiet > 0 ? plural(nb_quiet, 'event') : events.length > 0 ? 'Only warnings' : 'No events'}</strong>
          {missing_reference && <span className="qa-events-muted">, nothing to compare with in {reference}</span>}
        </>}
      </span>
      {warnings + warnings_gone > 0 && <Switch
        className="qa-events-warnings" checked={with_warnings} onChange={event => setWarnings(event.target.checked)}
        label={`Warnings (${number(warnings)}${warnings_new > 0 ? `, ${number(warnings_new)} new` : ''})`}
      />}
    </div>
    {(visible.length > 0 || both.length > 0) && <div ref={list} className="qa-events-list" style={{ maxHeight: height }}>
      {nb_changed > 0 && <ul aria-label={compared ? 'New, changed and gone events' : 'Events'}>{visible.slice(0, nb_changed).map(row_of)}</ul>}
      {both.length > 0 && <Button
        size="small" variant="minimal" className="qa-events-both" icon={with_both ? 'chevron-down' : 'chevron-right'} aria-expanded={with_both}
        onClick={() => setBoth(!with_both)}
      >{number(both.length)} in both</Button>}
      {with_both && <ul aria-label="Events in both">{visible.slice(nb_changed).map((line, index) => row_of(line, nb_changed + index))}</ul>}
    </div>}
    {cut > 0 && <div className="qa-events-muted">The first {number(MAX_ROWS)} of {number(lines.length)}.</div>}
  </div>;
}

export default EventsList;
