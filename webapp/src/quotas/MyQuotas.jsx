// Storage usage → Quotas: the limits on the signed-in user's storage, how full they are, and asking for more.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card, Classes, HTMLTable, Intent, Tag } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { path_segment } from "../routing/selection";
import { Loading, QueryError, NonIdealState } from "../components/states";
import { Time } from "../settings/format";
import { formatBytes } from "../storage/format";
import { decideRequest, myQuotasQuery } from "./api";
import { AskDialog, showError } from "./dialogs";
import { QuotaMeter, percent, place_names } from "./Meter";
import { RunsThisMonth } from "./RunsThisMonth";
import { Callout, Heading } from "../components/headings";
import { showSuccess } from "../utils/toasts";


const limited = meter => meter && meter.limit !== null && meter.limit !== undefined;
const tight = meter => meter && (meter.state === 'warning' || meter.state === 'over');

// Every limit that applies to the user, with what it is about in words
export const myMeters = data => [
  ...(limited(data.user) ? [{ meter: data.user, text: 'Your storage quota, all projects together,' }] : []),
  ...data.projects.flatMap(block => [
    ...Object.values(block.member).filter(limited).map(meter => ({ meter, project: block.project, text: `Your storage quota in ${block.project}${meter.place === 'bucket' ? ' (its bucket)' : ''}` })),
    ...Object.values(block.limits).filter(limited).map(meter => ({ meter, project: block.project, everyone: true, text: `The storage quota of ${block.project}${meter.place === 'bucket' ? ' (its bucket)' : ''}` })),
    ...block.groups.filter(limited).map(meter => ({ meter, everyone: true, text: meter.id === '*' ? 'The storage quota of all projects together' : `The storage quota of the projects of ${meter.id}` })),
  ]),
];

// On the Storage usage page: only when a limit is nearly reached
export const QuotaBanner = ({ project, quotasUrl }) => {
  const { data } = useQuery(myQuotasQuery(project));
  if (!data) return null;
  const worst = myMeters(data).filter(({ meter }) => tight(meter)).sort((a, b) => b.meter.ratio - a.meter.ratio)[0];
  if (!worst) return null;
  const over = worst.meter.state === 'over';
  return <Callout intent={over ? Intent.DANGER : Intent.WARNING} icon={over ? 'error' : 'warning-sign'} compact style={{ marginBottom: 16 }} data-testid="quota-banner"
    title={over ? `${worst.text} is full` : `${worst.text} is ${percent(worst.meter)} full`}>
    {formatBytes(worst.meter.used)} of {formatBytes(worst.meter.limit)}.{' '}
    {over && data.mode === 'enforce' ? "QA-Board refuses the files of new runs there. " : over ? "Nothing is refused yet: the server only reports. " : ''}
    Delete runs you don't need below, or <Link to={quotasUrl} style={{ textDecoration: 'underline' }}>ask for more</Link>.
  </Callout>;
};

const status_tags = { pending: Intent.WARNING, approved: Intent.SUCCESS, denied: Intent.DANGER, cancelled: Intent.NONE };

const MyRequests = ({ requests }) => {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(null);
  if (requests.length === 0) return null;
  const cancel = request => {
    setBusy(request.id);
    decideRequest(queryClient, request.id, { decision: 'cancel' }).then(() => showSuccess('Request cancelled')).catch(showError).finally(() => setBusy(null));
  };
  return <section aria-label="Your requests" style={{ marginTop: 24 }}>
    <Heading look={5}>Your requests</Heading>
    <div style={{ overflowX: 'auto' }}>
      <HTMLTable compact style={{ width: '100%' }} aria-label="Your requests">
        <thead><tr><th>For</th><th>Asked</th><th>Status</th><th>Answer</th><th>When</th><th><span className="qa-sr-only">Actions</span></th></tr></thead>
        <tbody>
          {requests.map(request => <tr key={request.id}>
            <td style={{ overflowWrap: 'anywhere' }}>{request.about}</td>
            <td style={{ whiteSpace: 'nowrap' }}>{formatBytes(request.requested)}</td>
            <td>
              <Tag minimal intent={status_tags[request.status]}>{request.status}</Tag>
              {request.status === 'approved' && request.granted !== request.requested && <span className={Classes.TEXT_MUTED}> {formatBytes(request.granted)}</span>}
            </td>
            <td style={{ overflowWrap: 'anywhere' }}>{request.answer || (request.status === 'pending' ? <span className={Classes.TEXT_MUTED}>{request.decided_by_owners ? "The project's owners decide" : 'The administrators decide'}</span> : '')}</td>
            <td style={{ whiteSpace: 'nowrap' }}><Time iso={request.decided_at ?? request.created_at}/></td>
            <td style={{ textAlign: 'right' }}>{request.status === 'pending' && <Button size="small" variant="minimal" text="Cancel" aria-label={`Cancel the request for ${request.about}`} loading={busy === request.id} onClick={() => cancel(request)}/>}</td>
          </tr>)}
        </tbody>
      </HTMLTable>
    </div>
  </section>;
};

const Row = ({ title, hint, meter, action }) => <div style={{ display: 'grid', gridTemplateColumns: 'minmax(140px, 1fr) minmax(180px, 2fr) auto', alignItems: 'center', gap: 16, padding: '8px 0' }}>
  <div style={{ minWidth: 0 }}>
    <div style={{ overflowWrap: 'anywhere' }}>{title}</div>
    {hint && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>{hint}</div>}
  </div>
  <QuotaMeter meter={meter} label={typeof title === 'string' ? title : undefined}/>
  <div style={{ minWidth: 110, textAlign: 'right' }}>{action}</div>
</div>;

export const MyQuotas = ({ project, storageUrl }) => {
  const { data, isPending, error, refetch } = useQuery(myQuotasQuery(project));
  const [asking, setAsking] = useState(null);
  if (isPending) return <Loading label="Loading your storage quotas"/>;
  if (!data) return <QueryError error={error} refetch={refetch} what="your storage quotas"/>;
  const meters = myMeters(data);
  const pending = request => data.requests.some(r => r.status === 'pending' && r.subject === request.subject && r.scope === (request.scope ?? '') && r.place === (request.place ?? 'server'));
  const ask = (target, about, meter, decides) => pending(target)
    ? <Tag minimal intent={Intent.WARNING}>Asked</Tag>
    : <Button size="small" icon="envelope" text="Ask for more" aria-label={`Ask for more: ${about}`} onClick={() => setAsking({ target, about, meter, decides })}/>;
  if (meters.length === 0) return <>
    <RunsThisMonth/>
    <NonIdealState icon="dashboard" title="No storage quota limits you"
      description={data.limited ? "The limits set on this server are about other projects or people." : "This server sets no limit on what projects and people store."}/>
    <MyRequests requests={data.requests}/>
  </>;
  return <>
    <RunsThisMonth/>
    {data.mode === 'report' && <Callout compact icon="eye-open" style={{ marginBottom: 12 }}>
      This server only reports quotas for now: nothing is refused when one is full.
    </Callout>}
    <p className={Classes.TEXT_MUTED} style={{ maxWidth: 760 }}>
      What you can store: the files of your runs, and what deleted runs left. {data.mode === 'enforce' ? 'When a limit is full, QA-Board refuses the files of new runs until there is room: delete' : 'To make room, delete'}{' '}
      runs you don't need, or ask for more.
    </p>
    {limited(data.user) && <Card compact style={{ marginBottom: 12 }} data-testid="quota-user">
      <Row title={<strong>You, all projects together</strong>} hint="Set by QA-Board's administrators" meter={data.user}
        action={ask({ subject: 'user' }, 'You, all projects together', data.user, "QA-Board's administrators")}/>
    </Card>}
    {data.projects.filter(block => [...Object.values(block.member), ...Object.values(block.limits), ...block.groups].some(limited)).map(block => <Card compact key={block.project} style={{ marginBottom: 12 }} data-testid="quota-project">
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', justifyContent: 'space-between', gap: 8 }}>
        <Heading look={5} style={{ margin: 0, overflowWrap: 'anywhere' }}>{block.project}</Heading>
        <span>
          <Link to={storageUrl('batches', { project: block.project })}>Your runs there</Link>
          {block.can_manage && <> · <Link to={`/${path_segment(block.project)}/admin/storage`}>Manage its quotas</Link></>}
        </span>
      </div>
      {Object.entries(block.member).filter(([, meter]) => limited(meter)).map(([place, meter]) => <Row key={`member-${place}`}
        title="You" hint={`${place_names[place]} · ${meter.source?.default ? 'the default for everyone there' : "set for you by the project's owners"}`} meter={meter}
        action={ask({ subject: 'member', scope: block.project, place }, `You in ${block.project}`, meter, "the project's owners")}/>)}
      {Object.entries(block.limits).filter(([, meter]) => limited(meter)).map(([place, meter]) => <Row key={`project-${place}`}
        title="Everyone in the project" hint={`${place_names[place]} · ${place === 'bucket' ? "set by the project's owners" : "set by QA-Board's administrators"}`} meter={meter}
        action={block.can_manage && place === 'server' ? ask({ subject: 'project', scope: block.project, place }, block.project, meter, "QA-Board's administrators") : null}/>)}
      {block.groups.filter(limited).map(meter => <Row key={`group-${meter.id}`}
        title={meter.id === '*' ? 'All projects together' : `The projects of ${meter.id}, together`} hint="Set by QA-Board's administrators" meter={meter}/>)}
    </Card>)}
    <MyRequests requests={data.requests}/>
    {asking && <AskDialog {...asking} onClose={() => setAsking(null)}/>}
  </>;
};

export default MyQuotas;
