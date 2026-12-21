// /signup/choose-name: the first sign-in with a public provider (GitHub, Google...) chooses its user name, which also
// names their projects (<user>/<project>). The server keeps who signed in for a few minutes
// (backend/sign_in/pending_signup.py), suggests a name (never their email), checks names as they're typed, and creates
// the account with the one they choose. Then on to the page they were signing in to, e.g. `qa auth login`'s.
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card, Classes, FormGroup, InputGroup, Intent, Spinner } from "@blueprintjs/core";
import styled from "styled-components";

import { history, Link } from "../router";
import { errorMessage } from "../api/http";
import { useAppName } from "../hooks";
import { toaster } from "../toaster";
import { PageShell } from "../components/PageShell";
import { pendingSignUpQuery, userNameCheckQuery, createPendingSignUp, goTo, loginUrl } from "./api";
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

// What the server would refuse anyway, said as they type
export const userNameHint = name => {
  if (/\s/.test(name)) return "User names can't have spaces.";
  if (name.includes('@')) return "User names can't have @: they name your projects, which others see. Don't use your email.";
  if (/[[\]/]/.test(name)) return "User names can't have [, ] or /.";
  if (name === '.' || name === '..') return "Choose another user name.";
  if (/[^A-Za-z0-9._-]/.test(name)) return "User names only have letters (a-z), digits, -, _ and .";
  return null;
};

// waits for people to stop typing
const useDebounced = (value, ms = 300) => {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return debounced;
};

const continueTo = next => {
  if (next && /^\/(api|s|pgadmin4|flower)\//.test(next)) goTo(next);
  else history.replace(next ?? '/');
};


const ChooseNameForm = ({ pending }) => {
  const queryClient = useQueryClient();
  const [name, setName] = useState(pending.suggestion ?? '');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const trimmed = name.trim();
  const hint = trimmed ? userNameHint(trimmed) : null;
  const checked = useDebounced(hint ? '' : trimmed);
  const { data: check } = useQuery(userNameCheckQuery(checked));
  const known = check?.user_name === trimmed ? check : null;
  const field_error = error?.field ? error.message : hint ?? (known && !known.available ? known.error : null);

  const submit = event => {
    event.preventDefault();
    if (!trimmed) return setError({ field: 'user_name', message: "Choose a user name." });
    if (hint) return;
    setBusy(true);
    setError(null);
    createPendingSignUp(queryClient, trimmed)
      .then(data => {
        if (data?.status !== 'pending') toaster.show({ message: `Welcome, ${data?.user_name}`, intent: Intent.SUCCESS, timeout: 3000 });
        continueTo(data?.next);
      })
      .catch(error => {
        const data = error.response?.data;
        setError({ field: data?.field === 'user_name' ? 'user_name' : null, reason: data?.reason, message: data?.error ?? errorMessage(error) });
        setBusy(false);
      });
  };

  const gone = ['no_pending_signup', 'pending_signup_expired'].includes(error?.reason);
  return <Card>
    <form onSubmit={submit} aria-label="Choose your user name">
      <p>
        You signed in with <strong>{pending.provider?.name}</strong>{pending.full_name && <> as {pending.full_name}</>}
        {pending.email && <> ({pending.email})</>}. Choose your user name to create your account.
      </p>
      {error && !error.field && <Callout intent={Intent.DANGER} icon={null} style={{ marginBottom: 12 }} role="alert">
        {error.message}
        {gone && <> <Link to={loginUrl(pending.next)}>Sign in again</Link></>}
      </Callout>}
      <FormGroup
        label="User name"
        labelFor="choose-user-name"
        intent={field_error ? Intent.DANGER : undefined}
        helperText={field_error
          ? <span role="alert">{field_error}</span>
          : known?.available ? `Available. Your projects will be like ${trimmed}/my-project.` : "It names your projects too, like your-name/my-project. Others see it: not your email."}
      >
        <InputGroup id="choose-user-name" name="user_name" value={name} onChange={e => { setName(e.target.value); setError(null); }}
                    autoFocus autoComplete="username" spellCheck={false} size="large" intent={field_error ? Intent.DANGER : undefined}/>
      </FormGroup>
      <Button type="submit" size="large" intent={Intent.PRIMARY} fill loading={busy} disabled={!!hint || (known && !known.available)} text="Create my account"/>
    </form>
    <p style={{ margin: '16px 0 0', textAlign: 'center' }}>
      <Link to={loginUrl(pending.next)} className={Classes.TEXT_MUTED}>Cancel</Link>
    </p>
  </Card>;
};


export const ChooseNamePage = () => {
  const app_name = useAppName();
  const { data: pending, isPending, error } = useQuery(pendingSignUpQuery);
  let content;
  if (isPending)
    content = <Card><Spinner size={24} aria-label="Loading your sign-in"/></Card>;
  else if (error)
    content = <Callout intent={Intent.WARNING} icon="time" title="Sign in again" role="alert">
      <p>{error.response?.data?.error ?? errorMessage(error)}</p>
      <Link to="/login" className={`${Classes.BUTTON} ${Classes.INTENT_PRIMARY}`}>Sign in</Link>
    </Callout>;
  else
    content = <ChooseNameForm pending={pending}/>;
  return <PageShell account={false} tab_title="Choose your user name">
    <Column>
      <Heading look={2} level={1} style={{ margin: 0 }}>Create your {app_name} account</Heading>
      {content}
    </Column>
  </PageShell>;
};

export default ChooseNamePage;
