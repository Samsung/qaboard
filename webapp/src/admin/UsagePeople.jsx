// Admin → Usage → People: who did what in the period, to ask them how it went. An activity (tuning, automated
// tuning, qa batch, comparisons... or any event: backend/usage.py ACTIVITIES) lists the people who did it, the latest
// first, with their email; "Everyone" is the most active people. The activity is in the URL (?activity=).
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AnchorButton, Button, Classes, HTMLTable, Intent, Tag, Tooltip } from "@blueprintjs/core";
import styled from "styled-components";

import { Link } from "../routing/router";
import { Loading } from "../components/states";
import { UserAvatar } from "../components/avatars";
import { Time } from "../settings/format";
import { formatNumber } from "../activity/format";
import { project_url } from "../routing/selection";
import { copyWithToast } from "../utils/clipboard";
import { AdminError } from "./states";
import { usageActivitiesQuery, usagePeopleQuery, usageUsersQuery, usageCsvUrl } from "./api";
import { SortHeader, sortRows, useSort } from "../components/sortable";
import { Heading } from "../components/headings";


export const activity_groups = [
  { id: 'doing', title: 'Doing' },
  { id: 'looking', title: 'Looking' },
  { id: 'cli', title: 'From a terminal' },
  { id: 'events', title: 'Other events' },
];

// Rows shown before "Show all"
const SHOWN = 50;
// Mail clients and browsers cut long mailto: links
const MAX_MAILTO = 1800;

export const Projects = ({ ids }) => <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 4 }}>
  {(ids ?? []).map(id => <Tag key={id} minimal><Link to={project_url(id)} style={{ color: 'inherit' }}>{id}</Link></Tag>)}
</span>;


const Facets = styled.div`
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 8px 16px;
  align-items: baseline;
  margin-bottom: 20px;
  .facet-title {
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: var(--qa-text-muted);
  }
  .facet-chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .event-name { font-family: var(--qa-font-mono, monospace); font-size: 12px; }
  @media (max-width: 640px) {
    grid-template-columns: minmax(0, 1fr);
    gap: 4px;
    .facet-chips { margin-bottom: 8px; }
  }
`;

const Chip = ({ active, onClick, children, people, title, muted }) => <Button
  size="small"
  variant={active ? undefined : 'outlined'}
  intent={active ? Intent.PRIMARY : undefined}
  active={active}
  aria-pressed={active}
  onClick={onClick}
  title={title}
  className={muted && !active ? Classes.TEXT_MUTED : undefined}
  text={<>{children}{typeof people === 'number' && <Tag minimal={!active} round style={{ marginLeft: 6 }} aria-label={`${people} ${people === 1 ? 'person' : 'people'}`}>{formatNumber(people)}</Tag>}</>}
/>;

// The activities as chips, by group, with how many people did each
const ActivityPicker = ({ activities, selected, onSelect }) => <Facets role="group" aria-label="Who">
  <span className="facet-title">Who</span>
  <span className="facet-chips"><Chip active={!selected} onClick={() => onSelect('')} title="The most active people">Everyone</Chip></span>
  {activity_groups.map(group => {
    const items = activities.filter(activity => activity.group === group.id);
    if (!items.length) return null;
    return [
      <span key={`${group.id}-title`} className="facet-title">{group.title}</span>,
      <span key={`${group.id}-chips`} className="facet-chips">
        {items.map(activity => <Chip
          key={activity.id}
          active={selected === activity.id}
          onClick={() => onSelect(activity.id)}
          people={activity.people}
          title={`${activity.description}: ${formatNumber(activity.events)} time${activity.events === 1 ? '' : 's'}`}
          muted={!activity.people}
        >
          {group.id === 'events' ? <span className="event-name">{activity.label}</span> : activity.label}
        </Chip>)}
      </span>,
    ];
  })}
</Facets>;


const Person = ({ row }) => {
  const name = row.full_name || row.user_name;
  return <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 180 }}>
    <UserAvatar user={row} size="28px" alt=""/>
    <div style={{ minWidth: 0 }}>
      <div>
        {row.user_id ? <Link to={`/admin/users/${row.user_id}`}>{name}</Link> : name}
        {row.verified === false && <Tooltip content="Only seen from the CLI, without signing in: the user name is what their machine says"><Tag minimal style={{ marginLeft: 6 }}>unverified</Tag></Tooltip>}
      </div>
      <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, overflowWrap: 'anywhere' }}>
        {row.full_name && row.user_name !== row.full_name && <>{row.user_name}{row.email ? ' · ' : ''}</>}
        {row.email && <a href={`mailto:${row.email}`} className={Classes.TEXT_MUTED}>{row.email}</a>}
      </div>
    </div>
  </div>;
};

// How often, as a bar against the most frequent, and the number
const Times = ({ value, max }) => <div style={{ display: 'flex', alignItems: 'center', gap: 8, justifyContent: 'flex-end' }}>
  <span aria-hidden style={{ width: 60, height: 6, borderRadius: 3, background: 'var(--qa-border-subtle)', overflow: 'hidden', flex: 'none' }}>
    <span style={{ display: 'block', height: '100%', width: `${max ? Math.max(4, Math.round(100 * value / max)) : 0}%`, background: 'var(--qa-intent-primary)' }}/>
  </span>
  <span style={{ fontVariantNumeric: 'tabular-nums', minWidth: '3ch', textAlign: 'right' }}>{formatNumber(value)}</span>
</div>;

const Num = ({ value }) => <td style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{formatNumber(value)}</td>;

// `sortBy`: what a column sorts by, `first`: its first direction (default: descending for numbers, else ascending)
const activity_columns = max => [
  { label: 'Times', numeric: true, render: row => <Times value={row.times} max={max}/>, sortBy: row => row.times },
  { label: 'Last time', render: row => <Time iso={row.last_at}/>, sortBy: row => row.last_at, first: 'desc' },
  { label: 'First time', render: row => <Time iso={row.first_at}/>, sortBy: row => row.first_at, first: 'desc' },
  { label: 'Projects', render: row => <Projects ids={row.projects}/>, sortBy: row => row.projects?.[0] },
];
const everyone_columns = [
  { label: 'Active days', key: 'active_days', numeric: true },
  { label: 'Commits looked at', key: 'commits_viewed', numeric: true },
  { label: 'Batches started', key: 'batches_started', numeric: true },
  { label: 'qa commands', key: 'cli_commands', numeric: true },
  { label: 'Last seen', render: row => <Time iso={row.last_seen_at}/>, sortBy: row => row.last_seen_at, first: 'desc' },
  { label: 'Projects', render: row => <Projects ids={row.projects}/>, sortBy: row => row.projects?.[0] },
];
const personName = row => row.full_name || row.user_name;

// Admins write to them: the emails, to paste in a mail, or in a mail they start here (Bcc: they don't see each other)
export const emailsOf = people => [...new Set(people.map(person => person.email).filter(Boolean))];
export const mailtoUrl = (emails, subject) => `mailto:?bcc=${emails.map(encodeURIComponent).join(',')}&subject=${encodeURIComponent(subject)}`;

const Contact = ({ people, subject }) => {
  const emails = emailsOf(people);
  const missing = people.length - people.filter(person => person.email).length;
  const mailto = emails.length ? mailtoUrl(emails, subject) : null;
  const too_long = !!mailto && mailto.length > MAX_MAILTO;
  return <span style={{ display: 'inline-flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
    <Button
      size="small"
      icon="duplicate"
      text={`Copy ${emails.length} email${emails.length === 1 ? '' : 's'}`}
      disabled={!emails.length}
      onClick={() => copyWithToast(emails.join(', '), { what: `${emails.length} email${emails.length === 1 ? '' : 's'}` })}
    />
    <Tooltip content={too_long ? 'Too many for an email link: copy them instead' : 'In Bcc: they don\'t see each other\'s address'} disabled={!mailto} hoverOpenDelay={300}>
      <AnchorButton size="small" icon="envelope" text="Write to them" href={mailto && !too_long ? mailto : undefined} disabled={!mailto || too_long}/>
    </Tooltip>
    {missing > 0 && <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>{formatNumber(missing)} without an email</span>}
  </span>;
};

const PeopleTable = ({ rows, columns, label }) => {
  const [all, setAll] = useState(false);
  const [sort, onSort] = useSort();
  const by_label = Object.fromEntries(columns.map(c => [c.label, c]));
  const sorted = sortRows(rows, sort, (row, key) => key === 'Person' ? personName(row) : by_label[key].sortBy ? by_label[key].sortBy(row) : row[by_label[key].key]);
  const shown = all ? sorted : sorted.slice(0, SHOWN);
  return <>
    <div style={{ overflowX: 'auto' }}>
      <HTMLTable compact striped style={{ width: '100%' }} aria-label={label}>
        <thead><tr>
          <SortHeader column="Person" sort={sort} onSort={onSort}>Person</SortHeader>
          {columns.map(c => <SortHeader key={c.label} column={c.label} sort={sort} onSort={onSort} numeric={c.numeric} first={c.first}>{c.label}</SortHeader>)}
        </tr></thead>
        <tbody>
          {shown.map(row => <tr key={row.user_id ?? `name:${row.user_name}`}>
            <td style={{ verticalAlign: 'middle' }}><Person row={row}/></td>
            {columns.map(c => c.key ? <Num key={c.label} value={row[c.key]}/> : <td key={c.label} style={{ verticalAlign: 'middle' }}>{c.render(row)}</td>)}
          </tr>)}
        </tbody>
      </HTMLTable>
    </div>
    {rows.length > SHOWN && <Button
      variant="minimal"
      style={{ marginTop: 8 }}
      icon={all ? 'chevron-up' : 'chevron-down'}
      text={all ? `Show the first ${SHOWN}` : `Show all ${formatNumber(rows.length)}`}
      onClick={() => setAll(!all)}
    />}
  </>;
};

const Header = ({ title, description, count, contact, csv }) => <div style={{ display: 'flex', alignItems: 'center', gap: '8px 12px', flexWrap: 'wrap', marginBottom: 12 }}>
  <div style={{ minWidth: 0 }}>
    <Heading look={4} style={{ margin: 0 }}>{title} {typeof count === 'number' && <span className={Classes.TEXT_MUTED} style={{ fontWeight: 'normal', fontSize: 14 }}>{formatNumber(count)} {count === 1 ? 'person' : 'people'}</span>}</Heading>
    {description && <div className={Classes.TEXT_MUTED}>{description}</div>}
  </div>
  <span style={{ marginLeft: 'auto', display: 'inline-flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
    {contact}
    <AnchorButton size="small" variant="minimal" icon="download" text="CSV" href={csv} download/>
  </span>
</div>;

const ActivityPeople = ({ params, activity }) => {
  const { data, isPending, error, refetch } = useQuery(usagePeopleQuery(params, activity.id));
  const people = data?.people ?? [];
  const max = Math.max(0, ...people.map(person => person.times));
  return <section aria-label={activity.label}>
    <Header
      title={activity.label}
      description={activity.description}
      count={data ? people.length : undefined}
      contact={data && people.length > 0 && <Contact people={people} subject={`QA-Board: how was ${activity.group === 'events' ? 'it' : activity.label.toLowerCase()}?`}/>}
      csv={usageCsvUrl('people', params, { activity: activity.id })}
    />
    {isPending && <Loading label="Loading who did it"/>}
    {error && <AdminError error={error} refetch={refetch} what="who did it"/>}
    {data && (people.length === 0
      ? <p className={Classes.TEXT_MUTED}>Nobody did it in this period: try a longer one.</p>
      : <PeopleTable rows={people} columns={activity_columns(max)} label={`Who: ${activity.label}`}/>)}
  </section>;
};

const Everyone = ({ params }) => {
  const { data, isPending, error, refetch } = useQuery(usageUsersQuery(params));
  const users = data?.users ?? [];
  return <section aria-label="Everyone">
    <Header
      title="Everyone"
      description="The most active people first"
      count={data ? users.length : undefined}
      contact={data && users.length > 0 && <Contact people={users} subject="QA-Board: how is it going?"/>}
      csv={usageCsvUrl('users', params)}
    />
    {isPending && <Loading label="Loading the users"/>}
    {error && <AdminError error={error} refetch={refetch} what="the users"/>}
    {data && (users.length === 0
      ? <p className={Classes.TEXT_MUTED}>Nobody used QA-Board in this period.</p>
      : <PeopleTable rows={users} columns={everyone_columns} label="Users"/>)}
  </section>;
};

// `activity`: the selected activity's id, '' for everyone
export const UsagePeople = ({ params, activity: selected, onSelect }) => {
  const { data, error, refetch } = useQuery(usageActivitiesQuery(params));
  const activities = data?.activities ?? [];
  // an activity the period doesn't have is still shown: the URL may come from a link
  const activity = selected ? activities.find(a => a.id === selected) ?? fallback(selected) : null;
  return <>
    {error && <AdminError error={error} refetch={refetch} what="the activities"/>}
    {data ? <ActivityPicker activities={activities} selected={selected} onSelect={onSelect}/> : !error && <Loading label="Loading the activities"/>}
    {activity ? <ActivityPeople params={params} activity={activity}/> : <Everyone params={params}/>}
  </>;
};

const fallback = id => id.startsWith('event:')
  ? { id, label: id.slice('event:'.length), description: `Sent the ${id.slice('event:'.length)} event`, group: 'events' }
  : { id, label: id, description: '', group: 'doing' };

export default UsagePeople;
