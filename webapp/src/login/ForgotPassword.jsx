// "Forgot your password?" on the sign-in page, for local accounts (backend/sign_in/password_reset.py). With
// `password_reset: "email"`, people type their user name or email and we email a link to /reset-password; the answer
// is the same whether or not an account matches. With "admin" (the server can't send emails, or doesn't reset
// passwords), the page tells them to ask an admin.
import { useState } from "react";
import { Button, Classes, FormGroup, InputGroup, Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { requestPasswordReset } from "./api";
import { Callout } from "../components/headings";


// Below the password form
export const ForgotPasswordLink = ({ offer, onClick }) => {
  if (offer === 'email')
    return <p style={{ margin: '12px 0 0', textAlign: 'center' }}>
      <Button variant="minimal" size="small" text="Forgot your password?" onClick={onClick}/>
    </p>;
  if (offer === 'admin')
    return <p className={Classes.TEXT_MUTED} style={{ margin: '12px 0 0', textAlign: 'center', fontSize: 12 }}>
      Forgot your password? Ask an admin for a new one.
    </p>;
  return null;
};


export const ForgotPasswordForm = () => {
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(null);

  const submit = event => {
    event.preventDefault();
    const login = new FormData(event.target).get('login')?.trim();
    if (!login) return setError({ field: 'login', message: "Enter your user name or your email." });
    setBusy(true);
    setError(null);
    requestPasswordReset(login)
      .then(data => setSent(data?.message || "If an account matches, we emailed it a link to choose a new password."))
      .catch(error => setError({ field: error.response?.data?.field === 'login' ? 'login' : null, message: errorMessage(error) }))
      .finally(() => setBusy(false));
  };

  if (sent)
    return <Callout intent={Intent.SUCCESS} icon="envelope" title="Check your email" role="status">
      <p style={{ margin: 0 }}>{sent}</p>
    </Callout>;
  const login_error = error?.field === 'login';
  return <form onSubmit={submit} aria-label="Reset your password">
    <p style={{ marginTop: 0 }}>Type your user name or the email of your account: we email it a link to choose a new password.</p>
    {error && !login_error && <Callout intent={Intent.DANGER} icon={null} style={{ marginBottom: 12 }} role="alert">{error.message}</Callout>}
    <FormGroup label="User name or email" labelFor="reset-login" intent={login_error ? Intent.DANGER : undefined}
               helperText={login_error ? <span role="alert">{error.message}</span> : undefined}>
      <InputGroup id="reset-login" name="login" autoComplete="username" autoFocus size="large" intent={login_error ? Intent.DANGER : undefined}/>
    </FormGroup>
    <Button type="submit" size="large" intent={Intent.PRIMARY} fill loading={busy} text="Email me a link"/>
  </form>;
};
