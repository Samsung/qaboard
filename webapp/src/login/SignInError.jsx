// Why signing in failed, from the server's redirect: /login?error=<code>&ref=<audit event id> (api/sign_in.py).
// The details are in the audit log and the server's log, never in the URL: users give the reference to their admins.
import { Button, Classes, Intent } from "@blueprintjs/core";

import { copyWithToast } from "../utils/clipboard";
import { Callout } from "../components/headings";


// `provider`: the single sign-on's name when we know it, e.g. "Company SSO". `app`: the server's name (web.app_name)
const messages = {
  sso_unavailable: provider => ({
    title: `We couldn't reach ${provider ?? 'the sign-in service'}`,
    text: "Try again in a minute; if it keeps failing, tell your admins.",
  }),
  sso_expired: () => ({
    title: "Your sign-in expired",
    text: "Your sign-in took too long or started in another tab. Try again.",
  }),
  sso_failed: provider => ({
    title: `${provider ?? 'The sign-in service'} didn't sign you in`,
    text: "Try again; if it keeps failing, tell your admins.",
  }),
  sso_misconfigured: (provider, app) => ({
    title: "Signing in isn't set up correctly",
    text: `${app} couldn't read what ${provider ?? 'the sign-in service'} sent. Tell your admins: they need to fix it.`,
  }),
  not_allowed: (provider, app) => ({
    title: `Your account can't use ${app}`,
    text: `You signed in, but this ${app} server doesn't accept your account. Ask your admins if you need access.`,
  }),
  user_disabled: () => ({
    title: "Your account is disabled",
    text: "Ask an admin if you need it back.",
  }),
  user_pending: (provider, app) => ({
    title: "Your account is waiting for approval",
    text: `An admin needs to approve your account before you can use ${app}.`,
  }),
  unlinked: provider => ({
    title: `You unlinked ${provider ?? 'this sign-in method'}`,
    text: "Sign in another way, then link it again in Settings → Sign-in, or ask an admin.",
  }),
  account_exists: (provider, app, { signup } = {}) => ({
    title: "This user name is already taken",
    text: `A QA-Board account already has the user name ${provider ?? 'this sign-in method'} gives you. If it's yours, sign in the way you usually do, then link ${provider ?? 'it'} in Settings → Sign-in methods; ${signup
      ? `otherwise create an account with another user name below, then link ${provider ?? 'it'} there.`
      : 'otherwise ask an admin.'}`,
  }),
  // the server's limits on new accounts (auth.signups_per_day, auth.signups_per_address_per_day)
  rate_limited: (provider, app) => ({
    title: "Too many new accounts today",
    text: `This ${app} server isn't taking more new accounts today. Try again tomorrow, or ask an admin.`,
  }),
  // linking a sign-in method from Settings
  identity_taken: (provider, app) => ({
    title: "It's another account's",
    text: `This ${provider ?? 'sign-in'} account is already linked to another ${app} account. Sign in with it to unlink it there, or ask an admin.`,
  }),
  sign_in_required: () => ({
    title: "Sign in first",
    text: "Sign in, then try again.",
  }),
};
const generic = () => ({
  title: "We couldn't sign you in",
  text: "Try again; if it keeps failing, tell your admins.",
});

// `signup`: whether people can create a local account here (auth.local_signup)
export const signInError = (code, provider, app = 'QA-Board', { signup = false } = {}) => (messages[code] ?? generic)(provider, app, { signup });

const intents = { user_pending: Intent.WARNING, sso_expired: Intent.WARNING, sign_in_required: Intent.WARNING, rate_limited: Intent.WARNING };


export const SignInError = ({ code, reference, provider, app_name, signup, style }) => {
  const { title, text } = signInError(code, provider, app_name, { signup });
  return <Callout intent={intents[code] ?? Intent.DANGER} title={title} role="alert" style={style}>
    <p style={{ marginBottom: reference ? 6 : 0 }}>{text}</p>
    {reference && <p className={Classes.TEXT_MUTED} style={{ margin: 0, display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 4 }}>
      <span>Reference: <code>{reference}</code></span>
      <Button
        size="small"
        variant="minimal"
        icon="duplicate"
        aria-label="Copy the reference"
        onClick={() => copyWithToast(String(reference), { what: 'the reference' })}
      />
    </p>}
  </Callout>;
};
