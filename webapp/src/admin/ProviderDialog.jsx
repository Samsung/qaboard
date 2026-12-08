// Admin → Sign-in → Add or edit an OIDC provider, or Google, Microsoft, GitHub, GitLab (api/admin_sign_in.py,
// presets: backend/sign_in/presets.py). The server checks everything again: its errors are shown at the top of the form.
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Button, Classes, Collapse, Dialog, DialogBody, DialogFooter, FormGroup, InputGroup, Intent, Radio,
  RadioGroup, SegmentedControl, Switch,
} from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { saveProvider } from "./api";
import { ProviderLogo } from "../login/ProviderLogo";
import { Callout } from "../components/headings";


// providers.py valid_id(): the environment's providers and the callback route take these
const reserved_ids = ['local', 'ldap', 'saml', 'sso', 'callback'];
// providers.py DEFAULT_CLAIMS
const default_claims = {
  username: 'preferred_username', email: 'email', name: 'name', groups: 'groups',
  picture: 'picture', title: 'title', department: 'department', organization: 'organization',
};
const claim_labels = {
  username: 'User name', email: 'Email', name: 'Full name', groups: 'Groups',
  picture: 'Picture', title: 'Job title', department: 'Department', organization: 'Organization',
};
const claim_helpers = {
  picture: "A URL or a data: URI. QA-Board downloads it and serves it itself.",
};

// Microsoft Graph: the signed-in user's photo
const entra_picture_url = 'https://graph.microsoft.com/v1.0/me/photo/$value';

// presets.py DEFAULTS: `register` says where admins get a client id and secret
export const presets = {
  oidc: { label: 'OpenID Connect', scopes: 'openid profile email' },
  google: {
    label: 'Google', scopes: 'openid email profile',
    register: <>In the Google Cloud console: <em>APIs &amp; Services → Credentials → Create credentials → OAuth client ID</em>, a <em>Web application</em>, with this authorized redirect URI:</>,
  },
  microsoft: {
    label: 'Microsoft', scopes: 'openid profile email User.Read',
    register: <>In the Microsoft Entra admin center: <em>App registrations → New registration</em>, a <em>Web</em> platform with this redirect URI, then <em>Certificates &amp; secrets → New client secret</em>:</>,
  },
  github: {
    label: 'GitHub', scopes: 'read:user user:email',
    register: <>On GitHub: <em>Settings → Developer settings → OAuth Apps → New OAuth App</em> (in your organization's settings, for an app it owns), with this <em>Authorization callback URL</em>:</>,
  },
  gitlab: {
    label: 'GitLab', scopes: 'openid profile email',
    register: <>On GitLab: <em>Edit profile → Applications</em> (or a group's settings, or the Admin area), confidential, with the scopes <code>openid profile email</code> and this redirect URI:</>,
  },
};
const microsoft_public_tenants = ['', 'common', 'organizations', 'consumers'];
// presets.py public_service(): anyone can choose their user name there, so accounts aren't matched by it
export const is_public_service = form => {
  if (form.preset === 'google') return true;
  if (form.preset === 'microsoft') return microsoft_public_tenants.includes(form.tenant.trim().toLowerCase());
  if (form.preset === 'github' || form.preset === 'gitlab') return ['', 'https://github.com', 'https://gitlab.com'].includes(form.base_url.trim().replace(/\/$/, ''));
  return false;
};

export const match_users_options = [
  { value: 'none', label: "Don't match: new accounts", description: "Users get a new QA-Board account the first time they sign in with it, unless they link it to their account in their settings." },
  { value: 'username', label: 'By user name', description: "The provider shares the directory's user names (e.g. it's federated to the same LDAP): alice there is alice here." },
  { value: 'email', label: 'By verified email', description: "Accounts with the same email are the same person, when the provider says the email is verified." },
];

const fromProvider = provider => {
  const config = provider?.config ?? {};
  const preset = config.preset ?? 'oidc';
  return {
    preset,
    id: provider?.id ?? '',
    name: provider?.name ?? '',
    issuer: preset === 'oidc' ? config.issuer ?? '' : '',
    tenant: config.tenant ?? '',
    hosted_domain: config.hosted_domain ?? '',
    base_url: config.base_url ?? '',
    allowed_organizations: (config.allowed_organizations ?? []).join(' '),
    client_id: config.client_id ?? '',
    secret_mode: config.client_secret_env ? 'env' : 'stored',
    client_secret: '',
    client_secret_env: config.client_secret_env ?? '',
    scopes: config.scopes ? config.scopes.join(' ') : presets[preset].scopes,
    match_users: config.match_users ?? 'none',
    claims: { ...Object.fromEntries(Object.keys(default_claims).map(key => [key, ''])), ...config.claims },
    redirect_uri: config.redirect_uri ?? '',
    picture_url: config.picture_url ?? '',
    enabled: provider?.enabled ?? true,
    recommended: !!provider?.recommended,
    refresh_groups: !!config.refresh_groups,
  };
};

// => {field: "a sentence"}
export const validateProvider = (form, { create, can_encrypt, has_secret }) => {
  const errors = {};
  if (create) {
    if (!/^[a-z0-9_-]{1,40}$/.test(form.id)) errors.id = "Lowercase letters, digits, - and _, e.g. keycloak.";
    else if (reserved_ids.includes(form.id)) errors.id = `${form.id} is taken by the server's own sign-in methods.`;
  }
  if (!form.name.trim()) errors.name = "Users see it on the sign-in button.";
  if (form.preset === 'oidc' && !/^https?:\/\/\S+$/.test(form.issuer.trim())) errors.issuer = "A URL, e.g. https://keycloak.example.com/realms/company";
  if (form.base_url?.trim() && !/^https:\/\/\S+$/.test(form.base_url.trim())) errors.base_url = "A URL, e.g. https://github.example.com, or leave it empty.";
  if (!form.client_id.trim()) errors.client_id = "The client id the provider gave you.";
  if (form.preset !== 'github' && !form.scopes.split(/[\s,]+/).includes('openid')) errors.scopes = "The scopes must include openid.";
  if (form.match_users === 'username' && is_public_service(form)) errors.match_users = "Anyone can choose their user name there.";
  if (form.secret_mode === 'env' && !/^[A-Za-z_][A-Za-z0-9_]*$/.test(form.client_secret_env.trim()))
    errors.client_secret_env = "The name of an environment variable of the server, e.g. QABOARD_KEYCLOAK_SECRET.";
  if (form.secret_mode === 'stored' && can_encrypt && !form.client_secret && !has_secret)
    errors.client_secret = "The client secret the provider gave you.";
  if (form.redirect_uri.trim() && !/^https?:\/\/\S+$/.test(form.redirect_uri.trim())) errors.redirect_uri = "A URL, or leave it empty.";
  if (form.picture_url?.trim() && !/^https?:\/\/\S+$/.test(form.picture_url.trim())) errors.picture_url = "A URL, or leave it empty.";
  return errors;
};

// What the server takes. The secret is only sent when typed: empty keeps the current one.
const toBody = (form, { create }) => ({
  ...(create ? { id: form.id } : {}),
  ...(create && form.preset !== 'oidc' ? { preset: form.preset } : {}),
  name: form.name.trim(),
  ...(form.preset === 'oidc' ? { issuer: form.issuer.trim() } : {}),
  ...(form.preset === 'microsoft' ? { tenant: form.tenant.trim() } : {}),
  ...(form.preset === 'google' ? { hosted_domain: form.hosted_domain.trim() } : {}),
  ...(form.preset === 'github' || form.preset === 'gitlab' ? { base_url: form.base_url.trim() } : {}),
  ...(form.preset === 'github' ? { allowed_organizations: form.allowed_organizations.split(/[\s,]+/).filter(Boolean) } : {}),
  client_id: form.client_id.trim(),
  scopes: form.scopes.split(/[\s,]+/).filter(Boolean),
  match_users: form.match_users,
  claims: Object.fromEntries(Object.entries(form.claims).map(([key, value]) => [key, value.trim()])),
  redirect_uri: form.redirect_uri.trim(),
  picture_url: form.picture_url.trim(),
  enabled: form.enabled,
  recommended: form.recommended,
  refresh_groups: form.preset !== 'github' && form.refresh_groups,
  client_secret_env: form.secret_mode === 'env' ? form.client_secret_env.trim() : '',
  ...(form.secret_mode === 'stored' && form.client_secret ? { client_secret: form.client_secret } : {}),
});


// `provider`: the one to edit, else a new one. `public_url`: to show the redirect URI the server will use.
export const ProviderDialog = ({ isOpen, onClose, provider = null, can_encrypt, public_url = '' }) => {
  const create = !provider;
  return <Dialog
    isOpen={isOpen}
    onClose={onClose}
    title={create ? "Add a sign-in provider" : `Edit ${provider.name}`}
    icon="log-in"
    style={{ width: 600, maxWidth: 'calc(100vw - 32px)' }}
    canOutsideClickClose={false}
  >
    {/* a new form each time it opens */}
    {isOpen && <ProviderForm provider={provider} onClose={onClose} can_encrypt={can_encrypt} public_url={public_url}/>}
  </Dialog>;
};


const ProviderForm = ({ provider, onClose, can_encrypt, public_url }) => {
  const queryClient = useQueryClient();
  const create = !provider;
  // a secret stored here: the form can keep it
  const has_secret = !!provider?.has_secret && !provider?.config?.client_secret_env;
  const [form, setForm] = useState(() => {
    const initial = fromProvider(provider);
    // without an encryption key, secrets can only come from the environment
    return can_encrypt ? initial : { ...initial, secret_mode: 'env' };
  });
  const [errors, setErrors] = useState({});
  const [server_error, setServerError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [advanced, setAdvanced] = useState(() => !!(provider?.config?.redirect_uri || provider?.config?.picture_url || Object.keys(provider?.config?.claims ?? {}).length));
  const set = changes => setForm(form => ({ ...form, ...changes }));
  // a new provider: the preset's defaults, unless they were changed
  const choosePreset = preset => setForm(form => {
    const previous = presets[form.preset];
    const is_default = (value, of) => !value || value === of;
    return {
      ...form,
      preset,
      id: is_default(form.id, form.preset === 'oidc' ? '' : form.preset) ? (preset === 'oidc' ? '' : preset) : form.id,
      name: is_default(form.name, form.preset === 'oidc' ? '' : previous.label) ? (preset === 'oidc' ? '' : presets[preset].label) : form.name,
      scopes: is_default(form.scopes, previous.scopes) ? presets[preset].scopes : form.scopes,
      match_users: form.match_users === 'username' ? 'none' : form.match_users,
    };
  });
  const is_public = is_public_service(form);
  const field = name => ({
    id: `provider-${name}`,
    value: form[name],
    onChange: e => set({ [name]: e.target.value }),
    intent: errors[name] ? Intent.DANGER : undefined,
  });
  const group = (name, helper) => ({
    labelFor: `provider-${name}`,
    intent: errors[name] ? Intent.DANGER : undefined,
    helperText: errors[name] ?? helper,
  });

  const submit = event => {
    event.preventDefault();
    const found = validateProvider(form, { create, can_encrypt, has_secret });
    setErrors(found);
    setServerError(null);
    if (Object.keys(found).length) {
      // the claims and the redirect and picture URIs are in "Advanced"
      if (found.redirect_uri || found.picture_url) setAdvanced(true);
      return;
    }
    setBusy(true);
    saveProvider(queryClient, { id: create ? form.id : provider.id, ...toBody(form, { create }) }, { create })
      .then(saved => {
        toaster.show({ message: create ? `Added ${saved?.name ?? form.name}` : `Saved ${saved?.name ?? form.name}`, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
        onClose(saved);
      })
      .catch(error => setServerError(errorMessage(error)))
      .finally(() => setBusy(false));
  };

  const id = create ? form.id : provider.id;
  const default_redirect_uri = `${(public_url || window.location.origin).replace(/\/$/, '')}/api/v1/auth/oidc/${id || '<id>'}/callback`;
  const preset = presets[form.preset];
  return <form onSubmit={submit} noValidate>
    <DialogBody>
      {server_error && <Callout intent={Intent.DANGER} style={{ marginBottom: 16 }} role="alert" title="The server refused it">{server_error}</Callout>}
      {create && <FormGroup label="Provider">
        <SegmentedControl
          aria-label="Provider"
          fill
          options={Object.entries(presets).map(([value, { label }]) => ({ value, label, icon: value === 'oidc' ? 'log-in' : <ProviderLogo preset={value}/> }))}
          value={form.preset}
          onValueChange={choosePreset}
        />
      </FormGroup>}
      {preset.register && <Callout intent={Intent.PRIMARY} icon={null} style={{ marginBottom: 16, fontSize: 13 }}>
        {preset.register}{' '}
        <code style={{ overflowWrap: 'anywhere' }}>{form.redirect_uri.trim() || default_redirect_uri}</code>.
        {' '}Then copy its client ID and secret here.
      </Callout>}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', columnGap: 16 }}>
        <FormGroup label="Name" {...group('name', "On the sign-in button, e.g. Company SSO.")}>
          <InputGroup {...field('name')} autoFocus/>
        </FormGroup>
        <FormGroup label="ID" {...group('id', create ? "In URLs: lowercase letters, digits, - and _." : "It can't change: it's in the redirect URI.")}>
          <InputGroup {...field('id')} value={id} disabled={!create} className={Classes.MONOSPACE_TEXT}/>
        </FormGroup>
      </div>
      {form.preset === 'oidc' && <FormGroup label="Issuer" {...group('issuer', "Its discovery document is at <issuer>/.well-known/openid-configuration.")}>
        <InputGroup {...field('issuer')} type="url" placeholder="https://keycloak.example.com/realms/company"/>
      </FormGroup>}
      {form.preset === 'microsoft' && <FormGroup label="Tenant" {...group('tenant', <>Your Microsoft Entra ID tenant's id or domain: only its users sign in. Empty: <code>organizations</code>, any work or school account; <code>common</code> adds personal accounts.</>)}>
        <InputGroup {...field('tenant')} placeholder="organizations" spellCheck={false} className={Classes.MONOSPACE_TEXT}/>
      </FormGroup>}
      {form.preset === 'google' && <FormGroup label="Google Workspace domain" {...group('hosted_domain', "Optional: only accounts of this domain sign in, e.g. example.com. Empty: any Google account.")}>
        <InputGroup {...field('hosted_domain')} placeholder="example.com" spellCheck={false}/>
      </FormGroup>}
      {(form.preset === 'github' || form.preset === 'gitlab') && <FormGroup label={`${preset.label} URL`} {...group('base_url', form.preset === 'github' ? "Only for GitHub Enterprise Server. Empty: github.com." : "Only for a self-managed GitLab. Empty: gitlab.com.")}>
        <InputGroup {...field('base_url')} type="url" placeholder={form.preset === 'github' ? 'https://github.com' : 'https://gitlab.com'} spellCheck={false}/>
      </FormGroup>}
      {form.preset === 'github' && <FormGroup label="Allowed organizations" {...group('allowed_organizations', "Optional, separated by spaces: only their members sign in. Asks for read:org, and adds users' organizations and teams to their groups. Organizations that restrict OAuth Apps must approve this one.")}>
        <InputGroup {...field('allowed_organizations')} placeholder="my-company" spellCheck={false} className={Classes.MONOSPACE_TEXT}/>
      </FormGroup>}
      <FormGroup label="Client ID" {...group('client_id')}>
        <InputGroup {...field('client_id')} autoComplete="off" spellCheck={false}/>
      </FormGroup>

      <FormGroup
        label="Client secret"
        labelFor={form.secret_mode === 'env' ? 'provider-client_secret_env' : 'provider-client_secret'}
        intent={errors.client_secret || errors.client_secret_env ? Intent.DANGER : undefined}
        helperText={form.secret_mode === 'stored'
          ? errors.client_secret ?? (has_secret ? "Leave it empty to keep the current secret." : "Encrypted with the server's key. Nobody can read it back.")
          : errors.client_secret_env ?? "Set it on every replica of the server."}
      >
        <RadioGroup
          inline
          selectedValue={form.secret_mode}
          onChange={e => set({ secret_mode: e.target.value })}
          aria-label="Where the client secret is"
        >
          <Radio value="stored" label="Stored encrypted" disabled={!can_encrypt}/>
          <Radio value="env" label="From an environment variable"/>
        </RadioGroup>
        {!can_encrypt && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '0 0 6px' }}>
          To store secrets here, set <code>QABOARD_ENCRYPTION_KEY</code> on the server. Until then, put the secret in an
          environment variable of the server, and give its name.
        </p>}
        {form.secret_mode === 'stored'
          ? <InputGroup {...field('client_secret')} type="password" autoComplete="new-password" placeholder={has_secret ? "Unchanged" : undefined}/>
          : <InputGroup {...field('client_secret_env')} placeholder="QABOARD_KEYCLOAK_SECRET" className={Classes.MONOSPACE_TEXT} aria-label="Environment variable with the client secret" spellCheck={false}/>}
      </FormGroup>

      <FormGroup label="Scopes" {...group('scopes', form.preset === 'github' ? "Separated by spaces. user:email reads verified emails, read:org their organizations and teams." : "Separated by spaces. openid is required, profile and email give the name and email.")}>
        <InputGroup {...field('scopes')} className={Classes.MONOSPACE_TEXT} spellCheck={false}/>
      </FormGroup>

      <FormGroup label="Match existing accounts" labelFor="provider-match_users" intent={errors.match_users ? Intent.DANGER : undefined} helperText={errors.match_users}>
        <RadioGroup selectedValue={form.match_users} onChange={e => set({ match_users: e.target.value })} aria-label="Match existing accounts">
          {match_users_options.filter(option => !(is_public && option.value === 'username')).map(option => <Radio key={option.value} value={option.value} labelElement={<span>
            {option.label}
            <span className={Classes.TEXT_MUTED} style={{ display: 'block', fontSize: 12 }}>{option.description}</span>
          </span>}/>)}
        </RadioGroup>
      </FormGroup>

      <div style={{ display: 'flex', flexWrap: 'wrap', columnGap: 24 }}>
        <Switch checked={form.enabled} onChange={() => set({ enabled: !form.enabled })} label="Enabled: on the sign-in page"/>
        <Switch checked={form.recommended} onChange={() => set({ recommended: !form.recommended })} label="Recommended: the first, main button"/>
      </div>
      {form.preset !== 'github' && <Switch
        checked={form.refresh_groups}
        disabled={!can_encrypt && !form.refresh_groups}
        onChange={() => set({ refresh_groups: !form.refresh_groups })}
        labelElement={<span>
          Refresh groups daily
          <span className={Classes.TEXT_MUTED} style={{ display: 'block', fontSize: 12 }}>
            Asks for <code>offline_access</code> and keeps users' refresh tokens, encrypted, to read their groups every day.
            When the provider refuses one (e.g. a disabled user), their groups from it and their sessions end.
            {!can_encrypt && <> Needs <code>$QABOARD_ENCRYPTION_KEY</code> on the server.</>}
          </span>
        </span>}
      />}

      <Button
        variant="minimal"
        icon={advanced ? 'chevron-down' : 'chevron-right'}
        text="Advanced"
        onClick={() => setAdvanced(!advanced)}
        aria-expanded={advanced}
        style={{ marginLeft: -8 }}
      />
      <Collapse isOpen={advanced} keepChildrenMounted>
        <div style={{ paddingTop: 8 }}>
          {form.preset !== 'github' && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>The claims QA-Board reads in the ID token. Leave them empty for the defaults.</p>}
          {form.preset !== 'github' && <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', columnGap: 16 }}>
            {Object.keys(default_claims).map(claim => <FormGroup key={claim} label={`${claim_labels[claim]} claim`} labelFor={`provider-claim-${claim}`} helperText={claim_helpers[claim]}>
              <InputGroup
                id={`provider-claim-${claim}`}
                value={form.claims[claim] ?? ''}
                onChange={e => set({ claims: { ...form.claims, [claim]: e.target.value } })}
                placeholder={default_claims[claim]}
                className={Classes.MONOSPACE_TEXT}
                spellCheck={false}
              />
            </FormGroup>)}
          </div>}
          <FormGroup label="Redirect URI" {...group('redirect_uri', <>Leave it empty for <code style={{ overflowWrap: 'anywhere' }}>{default_redirect_uri}</code>. Change it only when the provider sees the server under another URL.</>)}>
            <InputGroup {...field('redirect_uri')} type="url" placeholder={default_redirect_uri}/>
          </FormGroup>
          <FormGroup label="Picture URL" {...group('picture_url', <>
            Optional. QA-Board downloads the user's photo from this URL with their access token, at each sign-in.
            Microsoft Entra ID: <code style={{ overflowWrap: 'anywhere' }}>{entra_picture_url}</code> (scope <code>User.Read</code>).
            Leave empty to use the picture claim.
          </>)}>
            <InputGroup {...field('picture_url')} type="url" spellCheck={false}/>
          </FormGroup>
        </div>
      </Collapse>
    </DialogBody>
    <DialogFooter actions={<>
      <Button text="Cancel" onClick={() => onClose(null)}/>
      <Button type="submit" intent={Intent.PRIMARY} text={create ? "Add the provider" : "Save"} loading={busy}/>
    </>}/>
  </form>;
};

export default ProviderDialog;
