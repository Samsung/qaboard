// Admin → Users → a user: who they are, their tokens, what they did, and what admins can do about it
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Callout, Classes, Dialog, DialogBody, DialogFooter, HTMLTable, Intent, NonIdealState, Tooltip } from "@blueprintjs/core";

import { Link } from "../router";
import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { UserAvatar } from "../components/avatars";
import { Time, loginTypeLabel, profileLine } from "../settings/format";
import { Loading } from "../components/states";
import { TokensTable } from "../settings/tokens";
import { AuditEvents } from "../settings/AuditEvents";
import { AdminError } from "./states";
import { UserTags } from "./Users";
import { RequestMessage } from "./AccessRequests";
import { adminUserQuery, usageUserQuery, updateUser, revokeUserTokens, revokeUserSessions, adminRevokeToken, resetPassword } from "./api";
import { PasswordToGive } from "./CreateUserDialog";
import { UsageCard } from "./UsageCard";
import { UserLimits } from "./UserLimits";


// The actions that need a confirmation
const confirmations = {
  disable: {
    text: user => <p>Disable <strong>{user.user_name}</strong>? They are signed out, and their tokens stop working at their next request, until you enable the account again.</p>,
    button: 'Disable',
  },
  deny: {
    text: user => <p>Deny <strong>{user.user_name}</strong>'s account? It is disabled: they can't sign in. You can enable it later.</p>,
    button: 'Deny',
  },
  revoke_sessions: {
    text: user => <p>Sign <strong>{user.user_name}</strong> out of every browser? They need to sign in again. Their tokens and CLI sign-ins keep working.</p>,
    button: 'Sign out everywhere',
    icon: 'log-out',
  },
  revoke_tokens: {
    text: user => <p>Revoke all the tokens of <strong>{user.user_name}</strong>, CLI sign-ins included? Their scripts and CI jobs will stop working. This can't be undone.</p>,
    button: 'Revoke all',
  },
  make_admin: {
    text: user => <p>Make <strong>{user.user_name}</strong> an admin? They will manage users, tokens and the server's settings.</p>,
    button: 'Make admin',
    intent: Intent.PRIMARY,
    icon: 'shield',
  },
  remove_admin: {
    text: user => <p>Remove the admin role of <strong>{user.user_name}</strong>?</p>,
    button: 'Remove admin',
  },
  reset_password: {
    text: user => <p>Give <strong>{user.user_name}</strong> a new password? QA-Board generates it, you give it to them. Their current password stops working, and they're signed out of every browser. Their tokens keep working.</p>,
    button: 'Reset the password',
    icon: 'lock',
  },
};

// Only local accounts have a password QA-Board knows
const isLocal = user => user.kind !== 'service' && (user.login_type ?? '').toUpperCase() === 'LOCAL';

const Actions = ({ user, me }) => {
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(null);
  const [busy, setBusy] = useState(null);
  // the password "Reset password" generated, shown once
  const [new_password, setNewPassword] = useState(null);
  const is_me = String(user.id) === String(me.user_id);

  const run = (action, call, success) => {
    setBusy(action);
    return call()
      .then(result => toaster.show({ message: success(result), intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 }))
      // e.g. "You can't disable yourself." (400)
      .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => {
        setBusy(null);
        setConfirming(null);
      });
  };
  const actions = {
    disable: () => run('disable', () => updateUser(queryClient, user.id, { status: 'disabled' }), () => `Disabled ${user.user_name}`),
    enable: () => run('enable', () => updateUser(queryClient, user.id, { status: 'active' }), () => `Enabled ${user.user_name}`),
    approve: () => run('approve', () => updateUser(queryClient, user.id, { status: 'active' }), () => `Approved ${user.user_name}: they can sign in`),
    deny: () => run('deny', () => updateUser(queryClient, user.id, { status: 'disabled' }), () => `Denied ${user.user_name}'s account`),
    make_admin: () => run('make_admin', () => updateUser(queryClient, user.id, { is_admin: true }), () => `${user.user_name} is now an admin`),
    remove_admin: () => run('remove_admin', () => updateUser(queryClient, user.id, { is_admin: false }), () => `${user.user_name} isn't an admin anymore`),
    revoke_sessions: () => run('revoke_sessions', () => revokeUserSessions(queryClient, user.id), result => {
      const n = result?.revoked ?? 0;
      return n === 0 ? `${user.user_name} wasn't signed in anywhere` : `Signed ${user.user_name} out of ${n} session${n === 1 ? '' : 's'}`;
    }),
    reset_password: () => run('reset_password', () => resetPassword(queryClient, user.id).then(result => {
      setNewPassword(result?.password ?? null);
      return result;
    }), () => `${user.user_name} has a new password`),
    revoke_tokens: () => run('revoke_tokens', () => revokeUserTokens(queryClient, user.id), result => {
      const n = result?.revoked ?? 0;
      return n === 0 ? `${user.user_name} had no active tokens` : `Revoked ${n} token${n === 1 ? '' : 's'} of ${user.user_name}`;
    }),
  };

  const admin_button = user.is_admin
    ? <Button
      icon="shield"
      text="Remove admin"
      disabled={user.is_admin_from_env || is_me}
      loading={busy === 'remove_admin'}
      onClick={() => setConfirming('remove_admin')}
    />
    : <Button icon="shield" text="Make admin" loading={busy === 'make_admin'} onClick={() => setConfirming('make_admin')}/>;
  const admin_tooltip = user.is_admin_from_env
    ? "Admin from QABOARD_ADMINS, in the server's environment: change it there."
    : is_me && user.is_admin ? "You can't remove your own admin role." : null;

  return <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
    {user.status === 'pending' && <>
      <Button icon="tick" intent={Intent.PRIMARY} text="Approve" loading={busy === 'approve'} onClick={actions.approve}/>
      <Button icon="cross" intent={Intent.DANGER} variant="outlined" text="Deny" loading={busy === 'deny'} onClick={() => setConfirming('deny')}/>
    </>}
    {/* local sign-ups that didn't open the link we emailed: admins vouch for them */}
    {user.status === 'unverified' && <Tooltip content="They signed up but didn't confirm their email. Activating them lets them sign in; their email stays unconfirmed.">
      <Button icon="tick" text="Activate" loading={busy === 'enable'} onClick={actions.enable}/>
    </Tooltip>}
    {user.status === 'disabled'
      ? <Button icon="unlock" intent={Intent.SUCCESS} text="Enable" loading={busy === 'enable'} onClick={actions.enable}/>
      : user.status !== 'pending' && <Tooltip content="You can't disable yourself." disabled={!is_me}>
        <Button icon="disable" intent={Intent.DANGER} variant="outlined" text="Disable" disabled={is_me} loading={busy === 'disable'} onClick={() => setConfirming('disable')}/>
      </Tooltip>}
    {admin_tooltip ? <Tooltip content={admin_tooltip}>{admin_button}</Tooltip> : admin_button}
    <Tooltip content="Except this browser: sign out from your menu." disabled={!is_me}>
      <Button icon="log-out" text="Sign out everywhere" intent={Intent.DANGER} variant="outlined" loading={busy === 'revoke_sessions'} onClick={() => setConfirming('revoke_sessions')}/>
    </Tooltip>
    {isLocal(user) && <Tooltip content="Change your own password in Settings → Sign-in methods." disabled={!is_me}>
      <Button icon="lock" text="Reset password" disabled={is_me} loading={busy === 'reset_password'} onClick={() => setConfirming('reset_password')}/>
    </Tooltip>}
    <Button icon="key" text="Revoke all tokens" intent={Intent.DANGER} variant="outlined" disabled={!user.active_tokens} loading={busy === 'revoke_tokens'} onClick={() => setConfirming('revoke_tokens')}/>
    <Alert
      isOpen={!!confirming}
      intent={confirmations[confirming]?.intent ?? Intent.DANGER}
      icon={confirmations[confirming]?.icon ?? "warning-sign"}
      cancelButtonText="Cancel"
      confirmButtonText={confirmations[confirming]?.button}
      loading={!!busy}
      onCancel={() => setConfirming(null)}
      onConfirm={() => actions[confirming]()}
      canEscapeKeyCancel
    >
      {confirming && confirmations[confirming].text(user)}
    </Alert>
    <Dialog isOpen={!!new_password} onClose={() => setNewPassword(null)} title={`${user.user_name}'s new password`} icon="lock" canOutsideClickClose={false}>
      <DialogBody>{new_password && <PasswordToGive user_name={user.user_name} password={new_password} label="Their new password"/>}</DialogBody>
      <DialogFooter actions={<Button intent={Intent.PRIMARY} text="Done" onClick={() => setNewPassword(null)}/>}/>
    </Dialog>
  </div>;
};


// Why a pending user needs access
const PendingRequest = ({ request }) => {
  if (request?.status !== 'pending') return null;
  return <Callout intent={Intent.WARNING} icon="time" title="Waiting for an admin" style={{ marginBottom: 16, maxWidth: 720 }}>
    <span className={Classes.TEXT_MUTED}>Asked <Time iso={request.created_at}/></span>
    <RequestMessage message={request.message}/>
  </Callout>;
};


export const UserDetail = ({ id, me }) => {
  const queryClient = useQueryClient();
  const { data, isPending, error, refetch } = useQuery(adminUserQuery(id));
  if (isPending) return <Loading label="Loading the user"/>;
  if (error?.response?.status === 404)
    return <NonIdealState icon="person" title="No such user" description="It may have been deleted." action={<Link to="/admin/users">All users</Link>}/>;
  if (error) return <AdminError error={error} refetch={refetch} what="the user"/>;
  const { user, tokens, audit, access_request } = data;
  return <section aria-label={`User ${user.user_name}`}>
    <p style={{ marginTop: 0 }}><Link to="/admin/users">← All users</Link></p>
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'flex-start', justifyContent: 'space-between', gap: 16, marginBottom: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
        <UserAvatar user={user} size="48px" alt=""/>
        <div style={{ minWidth: 0 }}>
          <h3 className={Classes.HEADING} style={{ marginBottom: 6 }}>{user.full_name || user.user_name}</h3>
          {profileLine(user.profile) && <div style={{ marginBottom: 6 }}>{profileLine(user.profile)}</div>}
          <UserTags user={user}/>
        </div>
      </div>
      <Actions user={user} me={me}/>
    </div>
    {user.status === 'pending' && <PendingRequest request={access_request}/>}
    <HTMLTable compact style={{ marginBottom: 24 }}>
      <tbody>
        <tr><th scope="row">User name</th><td><code>{user.user_name}</code></td></tr>
        <tr><th scope="row">Email</th><td>{user.email || <span className={Classes.TEXT_MUTED}>Not set</span>}</td></tr>
        <tr><th scope="row">Sign-in</th><td>{loginTypeLabel(user.login_type) ?? '—'}</td></tr>
        <tr><th scope="row">Last sign-in</th><td><Time iso={user.last_login_at}/></td></tr>
        <tr><th scope="row">Created</th><td><Time iso={user.created_date}/></td></tr>
      </tbody>
    </HTMLTable>

    <UsageCard query={usageUserQuery(user.id)} note={<>What they did in the web app and with the CLI. Everyone's numbers are in <Link to="/admin/usage">Usage</Link>.</>}/>

    <UserLimits id={user.id} user_name={user.user_name}/>

    <h4 className={Classes.HEADING}>Tokens</h4>
    {tokens.length === 0
      ? <p className={Classes.TEXT_MUTED}>No tokens.</p>
      : <TokensTable tokens={tokens} onRevoke={token => adminRevokeToken(queryClient, token.id)}/>}

    <h4 className={Classes.HEADING} style={{ marginTop: 24 }}>Activity</h4>
    {audit.length === 0
      ? <p className={Classes.TEXT_MUTED}>Nothing yet.</p>
      : <>
        <AuditEvents events={audit}/>
        <p style={{ marginTop: 8 }}><Link to={`/admin/audit?actor=${encodeURIComponent(user.user_name)}`}>See all their actions in the audit log</Link></p>
      </>}
  </section>;
};

export default UserDetail;
