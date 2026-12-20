// /login?next=<page>: single sign-on buttons first (in the order admins chose), then "or", then one user name and
// password form (LDAP or local accounts). Everything that needs users to sign in comes here (see
// components/authentication/login.jsx), and the server sends failed single sign-ons back with ?error=<code>&ref=<id>.
// With auth.sso_auto_redirect the page goes straight to the only single sign-on, unless there is an error (no loops);
// /login?local=1 shows the password form, for break-glass admins. Below it, "Forgot your password?" (ForgotPassword.jsx).
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnchorButton, Button, Card, Classes, FormGroup, Icon, InputGroup, Intent, Spinner } from "@blueprintjs/core";
import { useLocation } from "react-router";
import styled from "styled-components";

import { history, Link } from "../router";
import { errorMessage, reason_messages } from "../api/http";
import { userQuery, logged_out_user } from "../api/queries";
import { useAppName, useSiteConfig } from "../hooks";
import { toaster } from "../toaster";
import { PageShell } from "../components/PageShell";
import { QueryError } from "../components/states";
import { SignInError } from "./SignInError";
import { PendingAccount } from "./PendingAccount";
import { ProviderLogo } from "./ProviderLogo";
import { Captcha } from "./Captcha";
import { ForgotPasswordForm, ForgotPasswordLink } from "./ForgotPassword";
import { providersQuery, redirectProviders, safeNext, loginUrl, goTo, signIn, signUp, resendVerificationEmail, continueSignUp } from "./api";
import { Callout, Heading, HeadingLevel } from "../components/headings";


const Column = styled.div`
  box-sizing: border-box;
  width: 100%;
  max-width: 400px;
  margin: 4vh auto 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
`;

// ——— or ———
const Or = styled.div`
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 20px 0;
  color: var(--qa-text-muted);
  &::before, &::after {
    content: "";
    flex: 1;
    border-top: 1px solid var(--qa-border);
  }
`;

const warning = {
  rightElement: <Icon icon="warning-sign" intent={Intent.DANGER} style={{ margin: 12 }}/>,
  intent: Intent.DANGER,
};

// After signing in. The server's own pages (e.g. shared files under /s/, pgAdmin, Flower) aren't the app's.
const continueTo = next => {
  if (next && /^\/(api|s|pgadmin4|flower)\//.test(next)) goTo(next);
  else history.replace(next ?? '/');
};

// Signed-out users are checked again each time, like in PrivateContent
const refetchOnMount = query => query.state.data?.is_logged ? true : 'always';


// What older servers answer when signing in fails, shown next to the fields
const field_errors = ["invalid-username", "invalid-password"];
const account_reasons = ["user_disabled", "user_pending"];

// `primary`: when it's the page's main action (no single sign-on). `next`: where to go once signed in
const PasswordForm = ({ primary, next, onSignedIn }) => {
  const queryClient = useQueryClient();
  // the site's advice to users who can't sign in (QABOARD_LOGIN_HINT), e.g. which credentials to use
  const { login_hint } = useSiteConfig();
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const submit = event => {
    event.preventDefault();
    const form = new FormData(event.target);
    setBusy(true);
    signIn(queryClient, { username: form.get('username'), password: form.get('password') })
      .then(data => {
        setError(null);
        onSignedIn(data);
      })
      .catch(error => {
        const data = error.response?.data;
        // Older servers answer with codes, shown next to their field
        if (field_errors.includes(data?.error)) return setError({ code: data.error });
        // the right password, but the email isn't confirmed yet: they can ask for the link again
        if (data?.reason === 'email_unverified') return setError({ code: data.reason, message: data.error, email: data.email, username: form.get('username'), password: form.get('password') });
        // Newer ones with a sentence for people, and its code: {error: "Wrong user name or password.", reason: "invalid_credentials"}
        if (typeof data?.error === 'string' && data.error) return setError({ code: data.reason ?? null, message: data.error });
        setError({ message: `Could not sign in: ${errorMessage(error)}` });
      })
      .finally(() => setBusy(false));
  };

  const code = error?.code;
  const password_error = code === "invalid-password" || code === "invalid_credentials";
  const account = account_reasons.includes(code);
  const other_error = !!error?.message && !password_error;
  return <form onSubmit={submit} aria-label="Sign in with a user name and password">
    {code === 'email_unverified'
      ? <ConfirmYourEmail email={error.email} credentials={{ username: error.username, password: error.password }} next={next}/>
      : other_error && <Callout intent={account && code === 'user_pending' ? Intent.WARNING : Intent.DANGER} icon={null} style={{ marginBottom: 12 }} role="alert">
      {error.message}
    </Callout>}
    <FormGroup
      label="User name"
      labelFor="username"
      intent={code === "invalid-username" ? Intent.DANGER : undefined}
      helperText={code === "invalid-username" ? <>This user name does not match any account.{login_hint && <> {login_hint}</>}</> : undefined}
    >
      <InputGroup id="username" name="username" type="text" autoComplete="username" autoFocus={primary} size="large" {...(code === "invalid-username" && warning)}/>
    </FormGroup>
    <FormGroup
      label="Password"
      labelFor="password"
      intent={password_error ? Intent.DANGER : undefined}
      helperText={password_error ? <>{code === "invalid-password" ? "The password is incorrect." : error.message}{login_hint && <> {login_hint}</>}</> : undefined}
    >
      <InputGroup id="password" name="password" type="password" autoComplete="current-password" size="large" {...(password_error && warning)}/>
    </FormGroup>
    <Button type="submit" size="large" intent={primary ? Intent.PRIMARY : undefined} variant={primary ? undefined : 'outlined'} fill loading={busy} text="Sign in"/>
  </form>;
};


// How often the page that signed up asks whether the email is confirmed, while it's shown
const CONFIRMED_POLL_MS = 4000;

// The browser that signed up continues signed in once the email is confirmed, here or on another device (a phone's mail
// app): it asks the server while the page is shown, and when it comes back to the front. Stops once there's no sign-up
// waiting for this browser: it signed up long ago, or another tab opened the link and signed in.
const useContinueSignUp = onSignedIn => {
  const queryClient = useQueryClient();
  const signed_in = useRef(onSignedIn);
  useEffect(() => { signed_in.current = onSignedIn; });
  const waiting = !!onSignedIn;
  useEffect(() => {
    if (!waiting) return;
    let stopped = false;
    let busy = false;
    const check = () => {
      if (stopped || busy || document.visibilityState === 'hidden') return;
      busy = true;
      continueSignUp(queryClient)
        .then(data => {
          if (stopped || !data?.signed_in) return;
          stopped = true;
          signed_in.current?.(data);
        })
        .catch(error => {
          if (error.response?.status !== 404) return;
          stopped = true;
          // e.g. the link was opened in another tab of this browser, which signed in: this page goes on too (LoginPage)
          queryClient.invalidateQueries({ queryKey: userQuery.queryKey });
        })
        .finally(() => { busy = false; });
    };
    const timer = setInterval(check, CONFIRMED_POLL_MS);
    window.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    return () => {
      stopped = true;
      clearInterval(timer);
      window.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [queryClient, waiting]);
};


// Accounts that must confirm their email (auth.signup_verify_email): where we sent the link, and a button to send it again.
// `credentials`: {username, password}, the server sends it again only to who knows them. `next`: where the link comes back to.
// `onSignedIn`: after signing up, this page continues by itself once the email is confirmed.
const ConfirmYourEmail = ({ email, credentials, next, onSignedIn }) => {
  useContinueSignUp(onSignedIn);
  const [state, setState] = useState(null);
  const resend = () => {
    setState({ busy: true });
    resendVerificationEmail({ ...credentials, next })
      .then(data => setState({ sent: data?.email ?? email }))
      .catch(error => setState({ error: errorMessage(error) }));
  };
  return <Callout intent={Intent.PRIMARY} icon="envelope" title="Confirm your email" style={{ marginBottom: 12 }} role="status">
    {onSignedIn
      ? <p>We sent a link to {email ? <strong>{email}</strong> : "your email"}. Open it, here or on your phone: this page continues by itself once your email is confirmed.</p>
      : <p>We sent a link to {email ? <strong>{email}</strong> : "your email"}. Open it, then sign in.</p>}
    {state?.sent && <p>We sent it again to <strong>{state.sent}</strong>. Check your spam folder too.</p>}
    {state?.error && <p role="alert" style={{ color: 'var(--qa-danger, inherit)' }}>{state.error}</p>}
    <Button size="small" icon="refresh" text="Send the link again" loading={!!state?.busy} disabled={!!state?.sent} onClick={resend}/>
  </Callout>;
};


// Local accounts, when auth.local_signup allows them. Signed in right away (the account may wait for an admin), or,
// when the server confirms emails, once they opened the link we emailed, which comes back to `next` (e.g. `qa auth
// login`'s page, opened later and often in another tab). With a captcha when the server asks for one.
const SignUpForm = ({ signup, next, onSignedIn }) => {
  const queryClient = useQueryClient();
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState(null);
  // answers are good once: a new widget after each try
  const [attempt, setAttempt] = useState(0);
  const [created, setCreated] = useState(null);
  const captcha = signup?.captcha;
  const verify_email = !!signup?.verify_email;
  // older servers don't say
  const min_length = signup?.min_password_length;

  const submit = event => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.target));
    if (!form.user_name?.trim() || !form.password) return setError({ message: "Choose a user name and a password." });
    if (/\s/.test(form.user_name.trim())) return setError({ field: 'user_name', message: "User names can't have spaces: they name your projects, like your-name/my-project." });
    if (min_length && form.password.length < min_length) return setError({ field: 'password', message: `Passwords need at least ${min_length} characters.` });
    if (verify_email && !form.email?.trim()) return setError({ field: 'email', message: "Enter your email: we send you a link to confirm it." });
    if (captcha && !answer) return setError({ message: "Answer the captcha first." });
    setBusy(true);
    setError(null);
    const credentials = { username: form.user_name.trim(), password: form.password };
    signUp({ ...form, user_name: credentials.username, captcha: answer, next })
      .then(data => {
        if (data?.status === 'unverified') return setCreated({ email: data.email, credentials });
        return signIn(queryClient, credentials).then(onSignedIn);
      })
      .catch(error => {
        // {error, field} when the server says which field is wrong: the password's too short, the email's domain is blocked
        const field = error.response?.data?.field;
        setError({ field: ['user_name', 'email', 'password'].includes(field) ? field : null, message: errorMessage(error) });
        setAnswer(null);
        setAttempt(attempt => attempt + 1);
      })
      .finally(() => setBusy(false));
  };
  const fieldError = field => error?.field === field ? { intent: Intent.DANGER, helperText: <span role="alert">{error.message}</span> } : {};

  if (created)
    return <ConfirmYourEmail email={created.email} credentials={created.credentials} next={next} onSignedIn={onSignedIn}/>;
  return <form onSubmit={submit} aria-label="Create an account">
    {error && !error.field && <Callout intent={Intent.DANGER} icon={null} style={{ marginBottom: 12 }} role="alert">{error.message}</Callout>}
    <FormGroup label="User name" labelFor="signup-user-name"
               helperText="It names your projects too, like your-name/my-project: no spaces." {...fieldError('user_name')}>
      <InputGroup id="signup-user-name" name="user_name" autoComplete="username" autoFocus required intent={fieldError('user_name').intent}/>
    </FormGroup>
    <FormGroup label="Full name" labelFor="signup-full-name" labelInfo="(optional)">
      <InputGroup id="signup-full-name" name="full_name" autoComplete="name"/>
    </FormGroup>
    <FormGroup label="Email" labelFor="signup-email" labelInfo={verify_email ? undefined : "(optional)"}
               helperText={verify_email ? "We send you a link to confirm it." : undefined} {...fieldError('email')}>
      <InputGroup id="signup-email" name="email" type="email" autoComplete="email" required={verify_email} intent={fieldError('email').intent}/>
    </FormGroup>
    <FormGroup label="Password" labelFor="signup-password"
               helperText={min_length ? `At least ${min_length} characters.` : undefined} {...fieldError('password')}>
      <InputGroup id="signup-password" name="password" type="password" autoComplete="new-password" required intent={fieldError('password').intent}/>
    </FormGroup>
    {captcha && <Captcha key={attempt} captcha={captcha} onAnswer={setAnswer}/>}
    <Button type="submit" size="large" intent={Intent.PRIMARY} fill loading={busy} text="Create the account"/>
  </form>;
};


// The single sign-ons, in the server's order. Each comes back to the page they were signing in to (start_url has `next`).
// `primary`: whether the first is the page's main action.
const ProviderButtons = ({ buttons, primary }) => buttons.length > 0 && <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
  {buttons.map((provider, index) => {
    const main = index === 0 && primary;
    return <AnchorButton
      key={provider.id}
      href={provider.start_url}
      size="large"
      fill
      icon={<ProviderLogo preset={provider.preset}/>}
      intent={main ? Intent.PRIMARY : undefined}
      variant={main ? undefined : 'outlined'}
      text={provider.name}
      data-testid={`provider-${provider.id}`}
    />;
  })}
</div>;


const Redirecting = ({ provider, next }) => {
  useEffect(() => { goTo(provider.start_url, { replace: true }); }, [provider.start_url]);
  return <Card style={{ textAlign: 'center' }} aria-live="polite">
    <Spinner size={28} aria-label="Redirecting"/>
    <p style={{ margin: '12px 0 4px' }}>Redirecting to {provider.name}…</p>
    <Link to={loginUrl(next, { local: 1 })} className={Classes.TEXT_MUTED}>Sign in with a password instead</Link>
  </Card>;
};


// `mode`: sign-in, sign-up or forgot-password, chosen by LoginPage
const Options = ({ next, local, error, user, mode, setMode }) => {
  const app_name = useAppName();
  const { data, isPending, error: load_error, refetch } = useQuery(providersQuery({ next, local }));

  const onSignedIn = data => {
    // pending users stay here: the page shows their request (see LoginPage)
    if (data?.status === 'pending') return;
    toaster.show({ message: `Welcome, ${data?.full_name || data?.user_name}`, intent: Intent.SUCCESS, timeout: 3000 });
    continueTo(next);
  };

  if (isPending) return <Card><Spinner size={24} aria-label="Loading the ways to sign in"/></Card>;
  if (load_error) return <QueryError error={load_error} refetch={refetch} what="the ways to sign in"/>;

  const buttons = redirectProviders(data.providers);
  // no loops: after an error, users choose
  if (data.auto_redirect && buttons.length === 1 && !error && !user.reason)
    return <Redirecting provider={buttons[0]} next={next}/>;

  if (mode === 'forgot-password')
    return <Card>
      <ForgotPasswordForm/>
      <p style={{ margin: '16px 0 0', textAlign: 'center' }}>
        <Button variant="minimal" intent={Intent.PRIMARY} size="small" icon="arrow-left" text="Back to sign in" onClick={() => setMode('sign-in')}/>
      </p>
    </Card>;

  if (mode === 'sign-up' && data.local_signup && !data.setup_required)
    return <Card>
      {/* GitHub, Google...: they create the account too, without a password, an email to confirm or a captcha */}
      {buttons.length > 0 && <>
        <ProviderButtons buttons={buttons} primary={false}/>
        <Or>or create one with a password</Or>
      </>}
      <SignUpForm signup={data.signup} next={next} onSignedIn={onSignedIn}/>
      <p style={{ margin: '16px 0 0', textAlign: 'center' }}>
        Already have an account? <Button variant="minimal" intent={Intent.PRIMARY} size="small" text="Sign in" onClick={() => setMode('sign-in')}/>
      </p>
    </Card>;

  const nothing = buttons.length === 0 && !data.password_form;
  return <>
  {/* a new server: nobody can sign in yet */}
  {data.setup_required && <Callout intent={Intent.PRIMARY} icon="wrench" title={`${app_name} isn't set up yet`}>
    <p>This server has no accounts yet. If you run it, create its first admin.</p>
    <Link to="/setup" className={`${Classes.BUTTON} ${Classes.INTENT_PRIMARY}`}>Set up {app_name}</Link>
  </Callout>}
  <Card>
    {nothing && <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>There is no way to sign in to this server yet. Tell your admins.</p>}
    {/* one main action: the first single sign-on, when it's recommended or there is no password form */}
    <ProviderButtons buttons={buttons} primary={!!buttons[0]?.recommended || !data.password_form}/>
    {buttons.length > 0 && data.password_form && <Or>or</Or>}
    {data.password_form && <PasswordForm primary={buttons.length === 0} next={next} onSignedIn={onSignedIn}/>}
    {data.password_form && <ForgotPasswordLink offer={data.password_reset} onClick={() => setMode('forgot-password')}/>}
    {data.local_signup && !data.setup_required && <p style={{ margin: '16px 0 0', textAlign: 'center' }}>
      No account yet? <Button variant="minimal" intent={Intent.PRIMARY} size="small" text="Create one" onClick={() => setMode('sign-up')}/>
    </p>}
    {/* break-glass admins, when single sign-on is down */}
    {!data.password_form && buttons.length > 0 && <p style={{ margin: '16px 0 0', textAlign: 'center', fontSize: 12 }}>
      <Link to={loginUrl(next, { local: 1 })} className={Classes.TEXT_MUTED}>Admins: sign in with a local account</Link>
    </p>}
  </Card>
  </>;
};


export const LoginPage = () => {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  const next = safeNext(params.get('next'));
  const local = ['1', 'true'].includes(params.get('local'));
  const error = params.get('error');
  const reference = params.get('ref');
  // /login?signup=1: links that invite people to create an account open its form
  const [mode, setMode] = useState(() => ['1', 'true'].includes(params.get('signup')) ? 'sign-up' : 'sign-in');
  const { data: user = logged_out_user, isPending } = useQuery({ ...userQuery, refetchOnMount });
  const app_name = useAppName();
  const { data: providers } = useQuery(providersQuery({ next, local }));
  // the error is about a single sign-on: the server says which, else we name it when there is only one
  const buttons = redirectProviders(providers?.providers ?? []);
  const provider_name = buttons.find(provider => provider.id === params.get('provider'))?.name ?? (buttons.length === 1 ? buttons[0].name : null);

  // already signed in, e.g. a bookmark of /login, or the back button
  const signed_in = user.is_logged && !error && location.pathname === '/login';
  useEffect(() => { if (signed_in) continueTo(next); }, [signed_in, next]);

  let content;
  if (isPending || signed_in)
    content = <Card><Spinner size={24} aria-label="Checking who you are"/></Card>;
  else if (user.reason === 'user_pending')
    // the page's title
    content = <HeadingLevel level={1}><PendingAccount user={user}/></HeadingLevel>;
  else
    content = <>
      {user.is_logged && <Callout intent={Intent.PRIMARY} icon="person">
        You're signed in as <strong>{user.full_name || user.user_name}</strong>. <Link to={next ?? '/'}>Continue</Link>
      </Callout>}
      {user.reason === 'user_disabled' && !error && <Callout intent={Intent.DANGER} icon="blocked-person" title="Your account is disabled" role="alert">
        {user.error || reason_messages.user_disabled}
      </Callout>}
      <Options next={next} local={local} error={error} user={user} mode={mode} setMode={setMode}/>
    </>;

  const signing_up = mode === 'sign-up' && !!providers?.local_signup && !providers?.setup_required;
  return <PageShell account={false} tab_title={signing_up ? "Create an account" : "Sign in"}>
    <Column>
      {user.reason !== 'user_pending' && <Heading look={2} level={1} style={{ margin: 0 }}>{signing_up ? `Create your ${app_name} account` : `Sign in to ${app_name}`}</Heading>}
      {error && !(error === 'user_pending' && user.reason === 'user_pending') && <SignInError code={error} reference={reference} provider={provider_name} app_name={app_name} signup={!!providers?.local_signup && !providers?.setup_required}/>}
      {content}
    </Column>
  </PageShell>;
};

export default LoginPage;
