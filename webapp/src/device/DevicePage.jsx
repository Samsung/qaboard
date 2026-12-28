// /device: users approve here the sign-ins `qa auth login` starts on their computers (OAuth device flow, RFC 8628).
// The CLI prints a code, e.g. WDJB-MJHT, and a link to /device?code=WDJB-MJHT.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card, Classes, FormGroup, Icon, InputGroup, Intent } from "@blueprintjs/core";
import { useLocation } from "react-router";

import { http, errorMessage } from "../api/http";
import { history, Link } from "../routing/router";
import { PageShell, RequireLogin } from "../components/PageShell";
import { Loading } from "../components/states";
import { ScopeTags, Time } from "../settings/format";
import { Callout, Heading } from "../components/headings";


// Codes are 8 letters, shown in two groups. Users may type them in lower case, without the dash, with spaces...
export const normalizeCode = text => {
  const letters = (text ?? '').toUpperCase().replace(/[^A-Z0-9]/g, '');
  return letters.length === 8 ? `${letters.slice(0, 4)}-${letters.slice(4)}` : letters;
};

export const deviceQuery = code => ({
  queryKey: ['device', code],
  queryFn: async ({ signal }) => (await http.get('/api/v1/auth/device', { params: { code }, signal })).data,
  enabled: !!code,
  // the request expires, or another tab approves it
  staleTime: 0,
  retry: false,
});

const scope_sentences = {
  read: 'see projects and runs',
  ingest: 'save runs',
  act: 'redo, delete and tune runs',
  admin: "change the server's settings, users and storage (the admin API)",
};

// The form, the request and its answer are cards of the same width, aligned with the page's title
const card_style = { maxWidth: 560 };
const what_it_can_do = scopes => {
  const phrases = (scopes ?? []).map(scope => scope_sentences[scope] ?? scope);
  if (phrases.length <= 1) return phrases.join('');
  return `${phrases.slice(0, -1).join(', ')} and ${phrases.at(-1)}`;
};


const CodeForm = ({ initial = '', error }) => {
  const [text, setText] = useState(initial);
  const submit = event => {
    event.preventDefault();
    const code = normalizeCode(text);
    if (code) history.replace(`/device?code=${encodeURIComponent(code)}`);
  };
  return <Card style={card_style}>
    <form onSubmit={submit}>
      <p>Type the code that <code>qa auth login</code> shows in your terminal.</p>
      {error && <Callout intent={Intent.DANGER} style={{ marginBottom: 12 }} role="alert">{error}</Callout>}
      <FormGroup label="Code" labelFor="device-code">
        <InputGroup
          id="device-code"
          value={text}
          onChange={e => setText(e.target.value)}
          placeholder="WDJB-MJHT"
          size="large"
          autoFocus
          autoComplete="off"
          spellCheck={false}
          className={Classes.MONOSPACE_TEXT}
          style={{ textTransform: 'uppercase', letterSpacing: 2 }}
        />
      </FormGroup>
      <Button type="submit" intent={Intent.PRIMARY} text="Continue" disabled={!normalizeCode(text)}/>
    </form>
  </Card>;
};


const Result = ({ icon, intent, title, children, action }) => <Card style={card_style}>
  <Heading look={4} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
    <Icon icon={icon} intent={intent} size={20}/>{title}
  </Heading>
  {children}
  {action && <div style={{ marginTop: 12 }}>{action}</div>}
</Card>;

// `answered`: whether users just answered here, else the request was answered before (e.g. in another tab)
const Done = ({ status, device, answered }) => {
  const where = device?.hostname ? <strong>{device.hostname}</strong> : 'your computer';
  const another_code = <Button text="Type another code" onClick={() => history.replace('/device')}/>;
  if (status === 'approved' && answered)
    return <Result icon="tick-circle" intent={Intent.SUCCESS} title="You're signed in">
      <p>Go back to your terminal: <code>qa</code> can now work as you on {where}.</p>
    </Result>;
  if (status === 'approved')
    return <Result icon="tick-circle" intent={Intent.SUCCESS} title="This sign-in was already approved" action={another_code}>
      <p>Nothing else to do: <code>qa</code> works as you on {where}. To sign in on another computer, run <code>qa auth login</code> there.</p>
    </Result>;
  if (status === 'denied')
    return <Result icon="disable" intent={Intent.DANGER} title="Sign-in denied" action={answered ? undefined : another_code}>
      <p>Nothing was shared with {where}. If you didn't start this sign-in, you're all set.</p>
    </Result>;
  // e.g. while they signed up and confirmed their email: qa shows a new code meanwhile
  return <>
    <Result icon="time" intent={Intent.WARNING} title="This code expired">
      <p>
        Codes work for 15 minutes. If <code>qa auth login</code> is still waiting in your terminal, it shows a new code:
        type it below. Otherwise, run <code>qa auth login</code> again.
      </p>
    </Result>
    <div style={{ marginTop: 16 }}><CodeForm/></div>
  </>;
};


const Approve = ({ code, user }) => {
  const queryClient = useQueryClient();
  const { data: device, isPending, error } = useQuery(deviceQuery(code));
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(null);
  const [answer_error, setAnswerError] = useState(null);

  if (isPending) return <Loading label="Looking for the sign-in request"/>;
  if (error)
    return <CodeForm
      initial={code}
      error={error.response?.status === 404
        ? "This code doesn't match any sign-in request. Check it in your terminal, or run qa auth login again."
        : errorMessage(error)}
    />;
  const status = result ?? device?.status ?? 'pending';
  if (status !== 'pending') return <Done status={status} device={device} answered={!!result}/>;

  const answer = approve => {
    setBusy(approve ? 'approve' : 'deny');
    setAnswerError(null);
    http.post('/api/v1/auth/device', { code, approve })
      .then(({ data }) => {
        setResult(data?.status ?? (approve ? 'approved' : 'denied'));
        queryClient.invalidateQueries({ queryKey: ['tokens'] });
      })
      // it expired while they read it
      .catch(error => error.response?.data?.status === 'expired' ? setResult('expired') : setAnswerError(errorMessage(error)))
      .finally(() => setBusy(null));
  };

  const client = device?.client_name || 'qa CLI';
  // `qa auth login --scope admin`: for scripts and coding agents that set up the server. The server refuses it to others
  const asks_admin = (device?.scopes ?? []).includes('admin');
  const can_approve = !asks_admin || !!user.is_admin;
  return <Card style={card_style}>
    <Heading look={4}>Authorize {client}{device?.hostname && !client.includes(device.hostname) ? ` on ${device.hostname}` : ''}?</Heading>
    <p>
      It will be able to {what_it_can_do(device?.scopes) || 'use QA-Board'} as <strong>{user.user_name}</strong>, until you revoke it
      in <Link to="/settings/cli">Settings → CLI sign-ins</Link>.
    </p>
    <table className={Classes.TEXT_MUTED} style={{ marginBottom: 12, borderSpacing: '12px 4px', marginLeft: -12 }}>
      <tbody>
        <tr><td>Code</td><td><code>{code}</code></td></tr>
        {device?.hostname && <tr><td>Computer</td><td>{device.hostname}</td></tr>}
        {/* where the request came from: a code someone sent you would come from elsewhere */}
        {device?.ip && <tr><td>From</td><td><code>{device.ip}</code></td></tr>}
        <tr><td>Scopes</td><td><ScopeTags scopes={device?.scopes}/></td></tr>
        {device?.created_at && <tr><td>Requested</td><td><Time iso={device.created_at}/></td></tr>}
        {device?.expires_at && <tr><td>Expires</td><td><Time iso={device.expires_at}/></td></tr>}
      </tbody>
    </table>
    {asks_admin && <Callout intent={Intent.DANGER} icon="key" style={{ marginBottom: 12 }} title="Admin access">
      {can_approve
        ? <>This sign-in asks for the <strong>admin</strong> scope: whoever runs it, a script or a coding agent, can do
          everything you can in the admin pages, until it expires (after a day by default). Approve it only for a
          setup you are running now.</>
        : <>This sign-in asks for the <strong>admin</strong> scope: only QA-Board admins can approve it. Run{' '}
          <code>qa auth login</code> without <code>--scope admin</code>, or ask an admin.</>}
    </Callout>}
    <Callout intent={Intent.WARNING} icon="warning-sign" style={{ marginBottom: 16 }}>
      Only approve if you just ran <code>qa auth login</code> yourself and the code matches your terminal.
      Never approve a code someone sent you.
    </Callout>
    {answer_error && <Callout intent={Intent.DANGER} style={{ marginBottom: 12 }} role="alert">{answer_error}</Callout>}
    <div style={{ display: 'flex', gap: 8 }}>
      <Button intent={Intent.PRIMARY} icon="tick" text="Approve" loading={busy === 'approve'} disabled={!!busy || !can_approve} onClick={() => answer(true)}/>
      <Button icon="cross" text="Deny" loading={busy === 'deny'} disabled={!!busy} onClick={() => answer(false)}/>
    </div>
  </Card>;
};


// Pending accounts can't approve sign-ins yet: what to do once they can
const PendingNote = ({ code }) => <p className={Classes.TEXT_MUTED} style={{ maxWidth: 560, marginTop: 16 }}>
  Once your account is approved, come back here to approve the sign-in of <code>qa</code>{code && <> (code <code>{code}</code>)</>}.
  Codes expire after 15 minutes: if it did, run <code>qa auth login</code> again.
</p>;

export const DevicePage = () => {
  const location = useLocation();
  const code = normalizeCode(new URLSearchParams(location.search).get('code'));
  return <PageShell title="Device sign-in" description={<>Approve here the sign-ins you start from the command line with <code>qa auth login</code>.</>}>
    <RequireLogin what="approve this sign-in" account_note={<PendingNote code={code}/>}>
      {user => code ? <Approve key={code} code={code} user={user}/> : <CodeForm/>}
    </RequireLogin>
  </PageShell>;
};

export default DevicePage;
