// /verify-email?token=<token>&next=<page>: the link we email local sign-ups (backend/sign_in/email_verification.py).
// Confirms the email once. In the browser that signed up, it's signed in and goes on to the page they signed up to see
// (e.g. `qa auth login`'s). Elsewhere, e.g. a phone's mail app, it doesn't sign in (whoever opens the link proves they
// read the email, not that they know the password): the browser that signed up continues by itself, or they sign in here.
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Card, Classes, Intent, Spinner } from "@blueprintjs/core";
import { useLocation } from "react-router";
import styled from "styled-components";

import { history, Link } from "../routing/router";
import { toaster } from "../toaster";
import { errorMessage } from "../api/http";
import { useAppName } from "../hooks/server";
import { PageShell } from "../components/PageShell";
import { verifyEmail, loginUrl, safeNext } from "./api";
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

export const VerifyEmailPage = () => {
  const app_name = useAppName();
  const params = new URLSearchParams(useLocation().search);
  const queryClient = useQueryClient();
  const token = params.get('token');
  const next = safeNext(params.get('next'));
  const sign_in = <Link to={loginUrl(next)} className={`${Classes.BUTTON} ${Classes.INTENT_PRIMARY}`}>Sign in</Link>;
  const [state, setState] = useState(token ? { busy: true } : { error: "This link has no token: copy the whole link from the email." });

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    verifyEmail(queryClient, token)
      .then(data => {
        if (cancelled) return;
        // the browser that signed up: on to the page they signed up to see. Pending accounts see their request there
        if (data?.signed_in) {
          if (data.status === 'pending') return history.replace(loginUrl(next));
          toaster.show({ message: `Your email is confirmed. Welcome, ${data.user_name}`, intent: Intent.SUCCESS, timeout: 4000 });
          return history.replace(next ?? '/');
        }
        setState({ done: data });
      })
      .catch(error => { if (!cancelled) setState({ error: error.response?.data?.error ?? errorMessage(error) }); });
    return () => { cancelled = true; };
  }, [token, queryClient, next]);

  let content;
  if (state.busy)
    content = <Card><Spinner size={24} aria-label="Confirming your email"/></Card>;
  else if (state.error)
    content = <Callout intent={Intent.DANGER} icon="error" title="We couldn't confirm your email" role="alert">
      <p>{state.error}</p>
      {sign_in}
    </Callout>;
  else if (state.done?.status === 'pending')
    content = <Callout intent={Intent.SUCCESS} icon="tick-circle" title="Your email is confirmed">
      <p>An admin still needs to approve your account: sign in to tell them why you need it.</p>
      {sign_in}
    </Callout>;
  else
    content = <Callout intent={Intent.SUCCESS} icon="tick-circle" title="Your email is confirmed">
      <p>If you signed up on another device or browser, go back to it: it continues by itself.</p>
      <p>Or sign in here as <strong>{state.done?.user_name}</strong>.</p>
      {sign_in}
    </Callout>;

  return <PageShell account={false} tab_title="Confirm your email">
    <Column>
      <Heading look={2} level={1} style={{ margin: 0 }}>Confirm your email for {app_name}</Heading>
      {content}
    </Column>
  </PageShell>;
};

export default VerifyEmailPage;
