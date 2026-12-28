// /reset-password?token=<token>: the link we email to reset a local account's password (backend/sign_in/password_reset.py,
// "Forgot your password?" on the sign-in page). Checks the link first, then asks for the new password. The link works
// once, for an hour; every browser of the account is signed out, and people sign in with the new password.
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card, Classes, FormGroup, InputGroup, Intent, Spinner } from "@blueprintjs/core";
import { useLocation } from "react-router";
import styled from "styled-components";

import { Link } from "../routing/router";
import { errorMessage } from "../api/http";
import { useAppName } from "../hooks/server";
import { PageShell } from "../components/PageShell";
import { checkPasswordReset, resetPassword, providersQuery } from "./api";
import { Callout, Heading } from "../components/headings";


const Column = styled.div`
  box-sizing: border-box;
  width: 100%;
  max-width: 440px;
  margin: 4vh auto 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
`;

const sign_in = <Link to="/login" className={`${Classes.BUTTON} ${Classes.INTENT_PRIMARY}`}>Sign in</Link>;
const new_link = <Link to="/login" className={Classes.BUTTON}>Ask for a new link</Link>;


const NewPasswordForm = ({ token, user_name, onDone, onLinkError }) => {
  const queryClient = useQueryClient();
  // the rules sign-up shows; older servers don't say
  const { data: options } = useQuery(providersQuery());
  const min_length = options?.min_password_length ?? null;
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = event => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.target));
    if (!form.password) return setError({ field: 'password', message: "Choose a password." });
    if (min_length && form.password.length < min_length) return setError({ field: 'password', message: `Passwords need at least ${min_length} characters.` });
    if (form.password !== form.password_again) return setError({ field: 'password_again', message: "The passwords don't match." });
    setBusy(true);
    setError(null);
    resetPassword(queryClient, { token, password: form.password })
      .then(onDone)
      .catch(error => {
        const data = error.response?.data;
        if (data?.reason?.startsWith('link_') || data?.reason === 'user_disabled') return onLinkError(data.error);
        setError({ field: data?.field === 'password' ? 'password' : null, message: errorMessage(error) });
      })
      .finally(() => setBusy(false));
  };
  const fieldError = field => error?.field === field ? { intent: Intent.DANGER, helperText: <span role="alert">{error.message}</span> } : {};

  return <Card>
    <form onSubmit={submit} aria-label="Choose a new password">
      <p style={{ marginTop: 0 }}>Choose a new password for <strong>{user_name}</strong>. Your browsers will be signed out.</p>
      {error && !error.field && <Callout intent={Intent.DANGER} icon={null} style={{ marginBottom: 12 }} role="alert">{error.message}</Callout>}
      {/* password managers save the new password for this account */}
      <input type="text" name="username" autoComplete="username" value={user_name} readOnly hidden/>
      <FormGroup label="New password" labelFor="new-password"
                 helperText={min_length ? `At least ${min_length} characters.` : undefined} {...fieldError('password')}>
        <InputGroup id="new-password" name="password" type="password" autoComplete="new-password" autoFocus required size="large" intent={fieldError('password').intent}/>
      </FormGroup>
      <FormGroup label="New password, again" labelFor="new-password-again" {...fieldError('password_again')}>
        <InputGroup id="new-password-again" name="password_again" type="password" autoComplete="new-password" required size="large" intent={fieldError('password_again').intent}/>
      </FormGroup>
      <Button type="submit" size="large" intent={Intent.PRIMARY} fill loading={busy} text="Change my password"/>
    </form>
  </Card>;
};


export const ResetPasswordPage = () => {
  const app_name = useAppName();
  const token = new URLSearchParams(useLocation().search).get('token');
  const [state, setState] = useState(token ? { busy: true } : { error: "This link has no token: copy the whole link from the email." });

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    checkPasswordReset(token)
      .then(data => { if (!cancelled) setState({ user_name: data?.user_name }); })
      .catch(error => { if (!cancelled) setState({ error: errorMessage(error) }); });
    return () => { cancelled = true; };
  }, [token]);

  let content;
  if (state.busy)
    content = <Card><Spinner size={24} aria-label="Checking the link"/></Card>;
  else if (state.error)
    content = <Callout intent={Intent.DANGER} icon="error" title="This link doesn't work" role="alert">
      <p>{state.error}</p>
      {new_link}
    </Callout>;
  else if (state.done)
    content = <Callout intent={Intent.SUCCESS} icon="tick-circle" title="Your password is changed" role="status">
      <p>Sign in as <strong>{state.done.user_name}</strong> with your new password.
        {state.done.signed_out > 0 && <> We signed you out of every browser.</>}</p>
      {sign_in}
    </Callout>;
  else
    content = <NewPasswordForm token={token} user_name={state.user_name}
                               onDone={data => setState({ done: data })} onLinkError={error => setState({ error })}/>;

  return <PageShell account={false} tab_title="Reset your password">
    <Column>
      <Heading look={2} level={1} style={{ margin: 0 }}>Reset your password for {app_name}</Heading>
      {content}
    </Column>
  </PageShell>;
};

export default ResetPasswordPage;
