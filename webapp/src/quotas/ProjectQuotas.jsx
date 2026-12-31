// A project's Admin → Storage → Quotas: how full the project is, what each of its people can store, and their
// requests for more. Owners set their members' limits and the limit of the bucket they connected; what QA-Board's
// storage gives the project is the administrators' (owners ask them for more).
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Card, Classes, HTMLTable, InputGroup, Intent, SegmentedControl, Tag } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { useSiteConfig } from "../hooks/server";
import { Loading, QueryError } from "../components/states";
import { docsUrl } from "../admin/settings/SettingRow";
import { formatBytes } from "../storage/format";
import { projectQuotasQuery } from "./api";
import { AskDialog, LimitDialog } from "./dialogs";
import { QuotaMeter, formatCost, limitText, place_names } from "./Meter";
import { QuotaRequests } from "./Requests";
import { Callout, Heading } from "../components/headings";


const DOCS = '/docs/user-guide/storage-quotas';
const limited = meter => meter.limit !== null && meter.limit !== undefined;

const LimitTag = ({ meter }) => !meter.source
  ? <span className={Classes.TEXT_MUTED}>No limit</span>
  : <span style={{ whiteSpace: 'nowrap' }}>{limitText(meter)} {meter.source.default ? <Tag minimal>default</Tag> : <Tag minimal intent={Intent.PRIMARY}>their own</Tag>}</span>;

export const ProjectQuotas = ({ project }) => {
  const { data, isPending, error, refetch } = useQuery(projectQuotasQuery(project));
  const { docs_root = '/' } = useSiteConfig();
  const [place, setPlace] = useState('server');
  const [editing, setEditing] = useState(null);
  const [asking, setAsking] = useState(null);
  const [name, setName] = useState('');
  if (isPending) return <section aria-label="Quotas"><Heading look={4}>Quotas</Heading><Loading label="Loading the project's quotas"/></section>;
  if (!data) return <section aria-label="Quotas"><Heading look={4}>Quotas</Heading><QueryError error={error} refetch={refetch} what="the project's quotas"/></section>;
  const shown = data.places.includes(place) ? place : 'server';
  const fallback = data.member_default[shown];
  const fallback_text = fallback ? formatBytes(fallback.limit) : 'no limit';
  const asked = data.requests.some(r => r.status === 'pending' && r.subject === 'project');
  const editMember = member => setEditing({
    title: `Storage limit of ${member.user_name}`, about: `${member.user_name} in ${project}`, used: member[shown].used,
    target: { subject: 'member', scope: project, user_name: member.user_name, place: shown },
    current: member[shown].source && !member[shown].source.default ? { limit: member[shown].limit, own: true, note: member[shown].source.note } : { limit: member[shown].limit, own: false },
    fallback: fallback_text,
  });
  const someone = name.trim();
  return <section aria-label="Quotas">
    <Heading look={4}>Quotas</Heading>
    <p style={{ margin: '0 0 12px', maxWidth: 760 }}>
      How much the project and each of its people can store.{data.mode === 'enforce' && ' When a limit is full, QA-Board refuses the files of new runs until there is room.'} <a href={docsUrl(docs_root, DOCS)} target="_blank" rel="noopener noreferrer">Storage quotas docs</a>
    </p>
    {data.mode === 'report' && <Callout compact icon="eye-open" style={{ marginBottom: 12, maxWidth: 760 }}>
      This server only reports quotas for now: nothing is refused when one is full.
    </Callout>}
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12, marginBottom: 16 }}>
      {data.places.map(p => {
        const meter = data.limits[p];
        const cost = data.costs[p] && formatCost(data.costs[p].monthly, data.currency);
        const mine = p === 'bucket' || data.is_admin;
        return <Card compact key={p} data-testid={`quota-${p}`}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8, marginBottom: 6 }}>
            <strong>{place_names[p]}</strong>
            {data.can_manage && (mine
              ? <Button size="small" variant="minimal" icon="edit" text={limited(meter) ? 'Change' : 'Set a limit'} aria-label={`${limited(meter) ? 'Change' : 'Set a limit'}: the project in ${place_names[p]}`}
                onClick={() => setEditing({
                  title: `Storage limit of the project`, about: `${project}${p === 'bucket' ? ' (its bucket)' : ''}`, used: meter.used,
                  target: { subject: 'project', scope: project, place: p },
                  current: meter.source && !meter.source.default ? { limit: meter.limit, own: true, note: meter.source.note } : { limit: meter.limit, own: false },
                  fallback: meter.source?.default ? formatBytes(meter.limit) : 'no limit',
                })}/>
              : limited(meter) && (asked
                ? <Tag minimal intent={Intent.WARNING}>Asked the administrators</Tag>
                : <Button size="small" variant="minimal" icon="envelope" text="Ask for more" aria-label="Ask for more for the project"
                  onClick={() => setAsking({ target: { subject: 'project', scope: project, place: p }, about: project, meter, decides: "QA-Board's administrators" })}/>))}
          </div>
          <QuotaMeter meter={meter} label={`The project in ${place_names[p]}`}/>
          <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 6 }}>
            {p === 'bucket' ? "The bucket the project connected: its owners' limit." : limited(meter) ? "Set by QA-Board's administrators." : "The administrators set no limit."}
            {cost && <> {cost} at {data.costs[p].price_per_tb_month} {data.currency} per TB: an estimate, of storage alone.</>}
          </div>
        </Card>;
      })}
      {data.groups.map(meter => <Card compact key={meter.id} data-testid="quota-group">
        <div style={{ marginBottom: 6 }}><strong>{meter.id === '*' ? 'All projects together' : `The projects of ${meter.id}, together`}</strong></div>
        <QuotaMeter meter={meter}/>
        <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 6 }}>Shared with the other projects there. Set by QA-Board's administrators.</div>
      </Card>)}
    </div>

    {data.can_manage && <QuotaRequests requests={data.requests.filter(r => r.subject === 'member')} title="Your people ask for more"/>}

    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 12, margin: '16px 0 8px' }}>
      <Heading look={5} level={3} style={{ margin: 0 }}>What each person can store</Heading>
      {data.places.length > 1 && <SegmentedControl size="small" aria-label="Where" value={shown} onValueChange={setPlace}
        options={data.places.map(p => ({ value: p, label: place_names[p] }))}/>}
    </div>
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginBottom: 8 }} data-testid="member-default">
      <span>Everyone without a limit of their own: <strong>{fallback_text}</strong>{fallback && !fallback.own && <span className={Classes.TEXT_MUTED}> (the server's default)</span>}</span>
      {data.can_manage && <Button size="small" icon="edit" text="Change the default" onClick={() => setEditing({
        title: "Default limit of the project's people", about: `each person in ${project}`,
        target: { subject: 'member', scope: project, user_name: '*', place: shown },
        current: fallback ? { limit: fallback.limit, own: fallback.own } : null,
        fallback: fallback && !fallback.own ? formatBytes(fallback.limit) : "the server's default",
      })}/>}
    </div>
    {!data.sees_members && <p className={Classes.TEXT_MUTED}>Only the project's members see what others use.</p>}
    {data.members.length > 0 && <div style={{ overflowX: 'auto' }}>
      <HTMLTable compact style={{ width: '100%' }} aria-label="People's quotas">
        <thead><tr><th>User</th><th style={{ width: '40%' }}>Used</th><th>Limit</th><th><span className="qa-sr-only">Actions</span></th></tr></thead>
        <tbody>
          {data.members.map(member => <tr key={member.user_name} data-testid="quota-member">
            <td style={{ overflowWrap: 'anywhere' }}><strong>{member.user_name}</strong></td>
            <td><QuotaMeter meter={member[shown]} label={`${member.user_name}'s storage`}/></td>
            <td><LimitTag meter={member[shown]}/></td>
            <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
              {data.can_manage && <Button size="small" variant="minimal" icon="edit" text="Change" aria-label={`Change the limit of ${member.user_name}`} onClick={() => editMember(member)}/>}
            </td>
          </tr>)}
        </tbody>
      </HTMLTable>
    </div>}
    {data.unknown && data.unknown[shown] > 0 && <p className={Classes.TEXT_MUTED} style={{ marginTop: 8 }}>
      {formatBytes(data.unknown[shown])} more are from runs that don't say who sent them: they count for the project only.
    </p>}
    {data.can_manage && <form style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginTop: 12 }} aria-label="Set someone's limit"
      onSubmit={event => {
        event.preventDefault();
        if (!someone) return;
        const member = data.members.find(m => m.user_name === someone) ?? { user_name: someone, [shown]: { used: 0, limit: fallback?.limit ?? null, source: fallback ? { default: true } : null } };
        editMember(member);
        setName('');
      }}>
      <InputGroup leftIcon="person" placeholder="Someone who stored nothing yet: their user name" aria-label="User name" value={name} onChange={e => setName(e.target.value)} style={{ width: 320 }}/>
      <Button type="submit" text="Set their limit…" disabled={!someone}/>
    </form>}
    <p className={Classes.TEXT_MUTED} style={{ marginTop: 12, maxWidth: 760 }}>
      People see their quotas in <Link to={`/storage/quotas?project=${encodeURIComponent(project)}`} style={{ textDecoration: 'underline' }}>Storage usage → Quotas</Link>, and ask you for more from there.
    </p>
    {editing && <LimitDialog {...editing} onClose={() => setEditing(null)}/>}
    {asking && <AskDialog {...asking} onClose={() => setAsking(null)}/>}
  </section>;
};

export default ProjectQuotas;
