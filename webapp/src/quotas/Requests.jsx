// Requests for a bigger quota, for those who decide: a project's owners for its members, admins for the rest
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button, Card, Classes, InputGroup, Intent, Tag } from "@blueprintjs/core";

import { Time } from "../settings/format";
import { formatBytes } from "../storage/format";
import { decideRequest } from "./api";
import { showError } from "./dialogs";
import { SizeInput, toBytes, toSize } from "./Meter";
import { Heading } from "../components/headings";
import { showSuccess } from "../utils/toasts";


const who = request => request.user?.full_name ? `${request.user.full_name} (${request.user.user_name})` : request.user?.user_name ?? 'Someone';

const PendingRequest = ({ request }) => {
  const queryClient = useQueryClient();
  const [size, setSize] = useState(() => toSize(request.requested));
  const [answer, setAnswer] = useState('');
  const [busy, setBusy] = useState(null);
  const name = who(request);
  const bytes = toBytes(size);
  const decide = decision => {
    setBusy(decision);
    decideRequest(queryClient, request.id, { decision, limit: decision === 'approve' ? bytes : undefined, answer })
      .then(() => showSuccess(decision === 'approve' ? `${request.about}: ${formatBytes(bytes)}` : `Denied ${name}'s request`))
      .catch(showError)
      .finally(() => setBusy(null));
  };
  return <Card compact data-testid={`quota-request-${request.id}`}>
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
      <div style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
        <div><strong>{name}</strong> asks for <strong>{formatBytes(request.requested)}</strong> for {request.about}</div>
        <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>
          {request.now && <>Now {formatBytes(request.now.limit)}, {formatBytes(request.now.used)} used · </>}<Time iso={request.created_at}/>
        </div>
        {request.message && <blockquote className={Classes.BLOCKQUOTE} style={{ margin: '8px 0 0', whiteSpace: 'pre-wrap' }}>{request.message}</blockquote>}
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
        <SizeInput size={size} onChange={setSize} label={`Limit for ${name}`} disabled={!!busy}/>
        <Button icon="tick" intent={Intent.SUCCESS} text="Approve" aria-label={`Approve ${name}`} loading={busy === 'approve'} disabled={!!busy || bytes === null} onClick={() => decide('approve')}/>
        <Button icon="cross" intent={Intent.DANGER} variant="outlined" text="Deny" aria-label={`Deny ${name}`} loading={busy === 'deny'} disabled={!!busy} onClick={() => decide('deny')}/>
      </div>
    </div>
    <InputGroup value={answer} onChange={e => setAnswer(e.target.value)} placeholder="A word for them (optional)" aria-label={`Answer to ${name}`} maxLength={2000} style={{ marginTop: 8 }} disabled={!!busy}/>
  </Card>;
};

// `requests`: those the viewer decides
export const QuotaRequests = ({ requests, title = "Requests for more storage" }) => {
  const pending = requests.filter(request => request.status === 'pending');
  if (pending.length === 0) return null;
  return <section aria-label={title}>
    <Heading look={5} level={3}>{title} <Tag minimal round intent={Intent.WARNING}>{pending.length}</Tag></Heading>
    <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 8px' }}>Approve what was asked or another size. They get an email when you decide, if this server sends emails.</p>
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {pending.map(request => <PendingRequest key={request.id} request={request}/>)}
    </div>
  </section>;
};
