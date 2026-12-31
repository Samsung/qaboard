// Admin → Storage → Storage quotas: the defaults for every project and person, every limit, who is close to theirs,
// and the requests admins decide (projects', and users' for all their projects).
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Card, Classes, FormGroup, HTMLSelect, HTMLTable, InputGroup, Intent, Tab, Tabs, Tag } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { path_segment } from "../routing/selection";
import { useSiteConfig } from "../hooks/server";
import { Loading } from "../components/states";
import { AdminError } from "../admin/states";
import { docsUrl } from "../admin/settings/SettingRow";
import { formatBytes } from "../storage/format";
import { adminQuotasQuery } from "./api";
import { LimitDialog } from "./dialogs";
import { QuotaMeter, formatCost, limitText } from "./Meter";
import { QuotaRequests } from "./Requests";
import { Callout, Heading } from "../components/headings";


const DOCS = '/docs/backend-admin/storage-quotas';

const defaults = [
  { key: 'project', label: 'Each project', hint: "What a project stores in QA-Board's storage, unless it has a limit of its own.", target: { subject: 'project', scope: '*' }, about: 'each project' },
  { key: 'member', label: 'Each person, in each project', hint: "Projects' owners can change it for their project, and for each of their people.", target: { subject: 'member', scope: '*', user_name: '*' }, about: 'each person in each project' },
  { key: 'user', label: 'Each person, all projects together', hint: 'Only administrators raise it for someone.', target: { subject: 'user', user_name: '*' }, about: 'each person, all projects together' },
];

const subjects = [
  { value: 'project', label: 'A project' },
  { value: 'project-default', label: 'Each project of a group' },
  { value: 'group', label: 'A group of projects, together' },
  { value: 'user', label: 'A person, all projects together' },
  { value: 'member-default', label: 'Each person in each project of a group' },
  { value: 'member', label: 'A person in a project' },
];

// Which limit to add: then LimitDialog asks how much
const AddLimit = ({ onChosen }) => {
  const [kind, setKind] = useState('project');
  const [scope, setScope] = useState('');
  const [user, setUser] = useState('');
  const group = kind === 'group' || kind.endsWith('-default');
  const needs_scope = kind !== 'user';
  const needs_user = kind === 'user' || kind === 'member';
  const clean = scope.trim().replace(/^\/+|\/+$/g, '');
  const ready = (!needs_scope || clean || scope.trim() === '*') && (!needs_user || user.trim());
  const submit = event => {
    event.preventDefault();
    if (!ready) return;
    const subject = kind.replace('-default', '');
    const target_scope = !needs_scope ? '' : scope.trim() === '*' ? '*' : group ? `${clean}/` : clean;
    const target = { subject, scope: target_scope, user_name: needs_user ? user.trim() : kind === 'member-default' ? '*' : '' };
    const about = { project: clean, 'project-default': `each project of ${target_scope}`, group: `the projects of ${target_scope}, together`,
      user: `${user.trim()}, all projects together`, 'member-default': `each person in each project of ${target_scope}`, member: `${user.trim()} in ${clean}` }[kind];
    onChosen({ title: 'Add a storage limit', about, target, current: null });
  };
  return <form onSubmit={submit} aria-label="Add a limit" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-end', gap: 12, marginTop: 12 }}>
    <FormGroup label="A limit for" labelFor="quota-kind" style={{ margin: 0 }}>
      <HTMLSelect id="quota-kind" value={kind} onChange={e => setKind(e.target.value)} options={subjects}/>
    </FormGroup>
    {needs_scope && <FormGroup label={group ? 'Group' : 'Project'} labelFor="quota-scope" style={{ margin: 0 }}>
      <InputGroup id="quota-scope" value={scope} onChange={e => setScope(e.target.value)} placeholder={group ? 'team-a' : 'team-a/project'} className={Classes.MONOSPACE_TEXT} spellCheck={false} style={{ width: 220 }}/>
    </FormGroup>}
    {needs_user && <FormGroup label="User name" labelFor="quota-user" style={{ margin: 0 }}>
      <InputGroup id="quota-user" value={user} onChange={e => setUser(e.target.value)} placeholder="alice" style={{ width: 160 }}/>
    </FormGroup>}
    <Button type="submit" icon="plus" text="Add…" disabled={!ready}/>
  </form>;
};

const own = meter => !!meter.source && !meter.source.default;
const current_of = meter => ({ limit: meter.limit, own: own(meter), note: own(meter) ? meter.source.note : '' });

export const AdminQuotas = () => {
  const [typed, setTyped] = useState('');
  // asked to the server a moment after admins stop typing
  const [search, setSearch] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setSearch(typed.trim()), 300);
    return () => clearTimeout(timer);
  }, [typed]);
  const { data, isPending, error, refetch } = useQuery(adminQuotasQuery(search));
  const { docs_root = '/' } = useSiteConfig();
  const [editing, setEditing] = useState(null);
  const [tab, setTab] = useState('projects');
  const heading = <Heading look={4}>Storage quotas</Heading>;
  if (isPending) return <section aria-label="Storage quotas" style={{ marginBottom: 32 }}>{heading}<Loading label="Loading the storage quotas"/></section>;
  if (!data) return <section aria-label="Storage quotas" style={{ marginBottom: 32 }}>{heading}<AdminError error={error} refetch={refetch}/></section>;
  const default_text = key => data.defaults[key] ? limitText(data.defaults[key]) : 'No limit';
  const search_input = label => <div style={{ width: 300, maxWidth: '100%', marginBottom: 12 }}>
    <InputGroup
      leftIcon="search"
      placeholder={`${label}…`}
      aria-label={label}
      value={typed}
      onChange={e => setTyped(e.target.value)}
      rightElement={typed ? <Button variant="minimal" icon="cross" aria-label="Clear the search" onClick={() => { setTyped(''); setSearch(''); }}/> : undefined}
    />
  </div>;
  const cost = formatCost(data.server.monthly, data.currency);
  return <section aria-label="Storage quotas" style={{ marginBottom: 32 }}>
    {heading}
    <p style={{ margin: '0 0 12px', maxWidth: 820 }}>
      Limit what projects and people store in the storage this server provides. You give projects their share; their owners split it
      among their people, and decide their requests for more.{data.mode === 'enforce' && ' Files over a limit are refused before they are sent.'}{' '}
      <a href={docsUrl(docs_root, DOCS)} target="_blank" rel="noopener noreferrer">Storage quotas docs</a>
    </p>
    {data.mode === 'report' && <Callout compact icon="eye-open" intent={Intent.PRIMARY} style={{ marginBottom: 12, maxWidth: 820 }}>
      Quotas are only reported: nothing is refused. Enforce them in <Link to="/admin/settings?q=quota" style={{ textDecoration: 'underline' }}>Settings → Storage quotas</Link> once the limits look right.
    </Callout>}
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12, marginBottom: 16 }}>
      <Card compact data-testid="quota-server">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8, marginBottom: 6 }}>
          <strong>All projects together</strong>
          <Button size="small" variant="minimal" icon="edit" text={data.server.source ? 'Change' : 'Set a limit'} aria-label={`${data.server.source ? 'Change' : 'Set a limit'}: all projects together`}
            onClick={() => setEditing({ title: 'Storage limit of all projects together', about: 'all projects together', used: data.server.used,
              target: { subject: 'group', scope: '*' }, current: data.server.source ? { limit: data.server.limit, own: true, note: data.server.source.note } : null })}/>
        </div>
        <QuotaMeter meter={data.server} label="All projects together"/>
        <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 6 }}>
          What runs keep in the storage this server provides.
          {cost ? <> {cost} at {data.price_per_tb_month} {data.currency} per TB.</> : <> Set a price per TB in <Link to="/admin/settings?q=price" style={{ textDecoration: 'underline' }}>Settings</Link> to show what it costs.</>}
        </div>
      </Card>
      {defaults.map(item => <Card compact key={item.key} data-testid={`quota-default-${item.key}`}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8, marginBottom: 6 }}>
          <strong>{item.label}</strong>
          <Button size="small" variant="minimal" icon="edit" text="Change" aria-label={`Change the default: ${item.label}`}
            onClick={() => setEditing({ title: `Default: ${item.label.toLowerCase()}`, about: item.about, target: item.target,
              current: data.defaults[item.key] ? { limit: data.defaults[item.key].limit, own: true } : null })}/>
        </div>
        <div style={{ fontSize: 20, fontWeight: 600 }}>{default_text(item.key)}</div>
        <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 6 }}>{item.hint}</div>
      </Card>)}
    </div>

    <QuotaRequests requests={data.requests.filter(r => !r.decided_by_owners)}/>

    <Tabs id="admin-quotas" selectedTabId={tab} onChange={setTab} renderActiveTabPanelOnly>
      <Tab disabled={false} id="projects" title="Projects" panel={<>
        {search_input('Search projects')}
        <div style={{ overflowX: 'auto' }}>
        {data.projects.length === 0 ? <p className={Classes.TEXT_MUTED}>{search ? `No project that stores something matches "${search}".` : 'No project stores anything yet.'}</p> : <HTMLTable compact style={{ width: '100%' }} aria-label="Projects' quotas">
          <thead><tr><th>Project</th><th style={{ width: '35%' }}>In QA-Board's storage</th><th>Limit</th><th>In its own bucket</th><th><span className="qa-sr-only">Actions</span></th></tr></thead>
          <tbody>
            {data.projects.map(({ project, server, bucket_used }) => <tr key={project} data-testid="quota-project-row">
              <td style={{ overflowWrap: 'anywhere' }}><Link to={`/${path_segment(project)}/admin/storage`}>{project}</Link></td>
              <td><QuotaMeter meter={server} label={`${project}'s storage`}/></td>
              <td style={{ whiteSpace: 'nowrap' }}>{limitText(server)} {server.source && (own(server) ? <Tag minimal intent={Intent.PRIMARY}>its own</Tag> : <Tag minimal>default</Tag>)}</td>
              <td style={{ whiteSpace: 'nowrap' }}>{bucket_used ? formatBytes(bucket_used) : <span className={Classes.TEXT_MUTED}>—</span>}</td>
              <td style={{ textAlign: 'right' }}><Button size="small" variant="minimal" icon="edit" text="Change" aria-label={`Change the limit of ${project}`}
                onClick={() => setEditing({ title: 'Storage limit of the project', about: project, used: server.used, target: { subject: 'project', scope: project },
                  current: current_of(server), fallback: server.source?.default ? formatBytes(server.limit) : default_text('project').toLowerCase() })}/></td>
            </tr>)}
          </tbody>
        </HTMLTable>}
        </div>
      </>}/>
      <Tab disabled={false} id="users" title="People" panel={<>
        {search_input('Search user names')}
        <div style={{ overflowX: 'auto' }}>
        {data.users.length === 0 ? <p className={Classes.TEXT_MUTED}>{search ? `Nobody who stores something matches "${search}".` : 'Nobody stores anything yet.'}</p> : <HTMLTable compact style={{ width: '100%' }} aria-label="People's quotas">
          <thead><tr><th>User</th><th style={{ width: '40%' }}>In QA-Board's storage, all projects together</th><th>Limit</th><th><span className="qa-sr-only">Actions</span></th></tr></thead>
          <tbody>
            {data.users.map(user => <tr key={user.user_name} data-testid="quota-user-row">
              <td style={{ overflowWrap: 'anywhere' }}><Link to={`/storage/batches?scope=user&user=${encodeURIComponent(user.user_name)}`}>{user.user_name}</Link></td>
              <td><QuotaMeter meter={user} label={`${user.user_name}'s storage`}/></td>
              <td style={{ whiteSpace: 'nowrap' }}>{limitText(user)} {user.source && (own(user) ? <Tag minimal intent={Intent.PRIMARY}>their own</Tag> : <Tag minimal>default</Tag>)}</td>
              <td style={{ textAlign: 'right' }}><Button size="small" variant="minimal" icon="edit" text="Change" aria-label={`Change the limit of ${user.user_name}`}
                onClick={() => setEditing({ title: `Storage limit of ${user.user_name}`, about: `${user.user_name}, all projects together`, used: user.used,
                  target: { subject: 'user', user_name: user.user_name }, current: current_of(user), fallback: default_text('user').toLowerCase() })}/></td>
            </tr>)}
          </tbody>
        </HTMLTable>}
        </div>
      </>}/>
      <Tab disabled={false} id="limits" title={<>Every limit <Tag minimal round>{data.rows.length}</Tag></>} panel={<>
        <div style={{ overflowX: 'auto' }}>
          {data.rows.length === 0 ? <p className={Classes.TEXT_MUTED}>No limit is set: projects and people store what the storage takes.</p> : <HTMLTable compact style={{ width: '100%' }} aria-label="Every limit">
            <thead><tr><th>For</th><th>Limit</th><th>Used</th><th>Note</th><th>Set by</th><th><span className="qa-sr-only">Actions</span></th></tr></thead>
            <tbody>
              {data.rows.map(row => <tr key={row.id} data-testid="quota-row">
                <td style={{ overflowWrap: 'anywhere' }}>{row.about} {row.default && <Tag minimal>default</Tag>}</td>
                <td style={{ whiteSpace: 'nowrap' }}>{limitText(row)}</td>
                <td style={{ whiteSpace: 'nowrap' }}>{row.used === null ? <span className={Classes.TEXT_MUTED}>—</span> : formatBytes(row.used)}</td>
                <td style={{ overflowWrap: 'anywhere' }}>{row.note}</td>
                <td>{row.updated_by}</td>
                <td style={{ textAlign: 'right' }}><Button size="small" variant="minimal" icon="edit" text="Change" aria-label={`Change the limit of ${row.about}`}
                  onClick={() => setEditing({ title: 'Change a storage limit', about: row.about, used: row.used, fallback: 'what applies without it',
                    target: { subject: row.subject, scope: row.scope, user_name: row.user_name, place: row.place }, current: { limit: row.limit, own: true, note: row.note } })}/></td>
              </tr>)}
            </tbody>
          </HTMLTable>}
        </div>
        <AddLimit onChosen={setEditing}/>
      </>}/>
    </Tabs>
    {editing && <LimitDialog {...editing} onClose={() => setEditing(null)}/>}
  </section>;
};

export default AdminQuotas;
