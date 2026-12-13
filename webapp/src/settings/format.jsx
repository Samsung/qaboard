// Shared by the settings and the admin pages: dates, scopes, audit actions, sign-in methods.
import { Classes, Intent, Tag, Tooltip } from "@blueprintjs/core";
import { DateTime } from "luxon";
import { toRelative, formatDateTime } from '../utils/dates';

// The server's dates are UTC, with or without their offset
export const parseDate = iso => iso ? DateTime.fromISO(iso, { zone: 'utc' }).toLocal() : null;

// "3 days ago", "just now" rather than "0 seconds ago", and "in a few seconds" for what's about to happen (a code that
// expires), not "just now"
export const relativeTime = date => {
  const seconds = date.diffNow('seconds').seconds;
  if (Math.abs(seconds) >= 45) return toRelative(date);
  return seconds > 1 ? 'in a few seconds' : 'just now';
};

// "3 days ago", the full date on hover. `never` when there is no date.
export const Time = ({ iso, never = "Never" }) => {
  const date = parseDate(iso);
  if (!date?.isValid) return <span className={Classes.TEXT_MUTED} style={{ whiteSpace: 'nowrap' }}>{never}</span>;
  return <Tooltip content={formatDateTime(date, DateTime.DATETIME_FULL)} hoverOpenDelay={300}>
    <time dateTime={iso} style={{ whiteSpace: 'nowrap' }}>{relativeTime(date)}</time>
  </Tooltip>;
};

export const formatDate = iso => { const date = parseDate(iso); return date ? formatDateTime(date, DateTime.DATE_MED) : ''; };


// What tokens can do (design/user-management.md §7). `admin` is only offered to admins.
// Scopes the server gives that aren't listed here are shown as they are.
export const scopes = [
  { id: 'read', label: 'Read', description: 'See projects, commits and runs.' },
  { id: 'ingest', label: 'Ingest', description: 'Save runs and batches, e.g. from qa run or qa batch in CI.' },
  { id: 'act', label: 'Act', description: 'Redo, delete and tune runs, edit milestones.' },
  { id: 'admin', label: 'Admin', description: 'Use the admin API: users, tokens, settings.', admin_only: true },
];
// For service accounts only, and alone on a token: an agent's (qa agent run). It is refused everywhere else.
export const agent_scope = { id: 'agent', label: 'Agent', description: 'Run the batches people start, on your machines (qa agent run): its account needs the developer role. Nothing else: choose it alone.', exclusive: true };
const scope_descriptions = Object.fromEntries([...scopes, agent_scope].map(scope => [scope.id, scope.description]));

export const ScopeTags = ({ scopes: token_scopes = [] }) => <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: 4 }}>
  {token_scopes.map(scope => <Tooltip key={scope} content={scope_descriptions[scope] ?? scope} hoverOpenDelay={300}>
    <Tag minimal round intent={scope === 'admin' ? 'danger' : undefined}>{scope}</Tag>
  </Tooltip>)}
</span>;


// Why signing in failed (`meta.reason` of auth.login_failed events)
export const login_failure_reasons = {
  'invalid-password': 'wrong password',
  'invalid-username': 'unknown user',
  'disabled': 'disabled account',
  'pending': 'pending account',
};

// Audit actions are codes, e.g. "token.create": the server's registry says them in words (settings/api.js
// auditRegistryQuery). Actions it doesn't know (older servers), or while it loads: "user.sign_in_failed" => "User: sign in failed"
export const actionLabel = (action, registry) => {
  if (!action) return '';
  const label = registry?.actions?.[action]?.label;
  if (label) return label;
  const [subject, ...rest] = action.split('.');
  const words = text => text.replace(/[_-]+/g, ' ');
  const what = rest.length ? `${words(subject)}: ${words(rest.join(' '))}` : words(subject);
  return what.charAt(0).toUpperCase() + what.slice(1);
};


// How users sign in (`login_type` of users and of the server)
const login_type_labels = {
  LOCAL: 'User name and password',
  LDAP: 'LDAP',
  SAML: 'SAML',
};
export const loginTypeLabel = login_type => login_type ? login_type_labels[String(login_type).toUpperCase()] ?? login_type : null;

// Users' job, from their sign-in (`profile` of /api/v1/user/me/ and of admin users): "Engineer · Imaging · Example Corp"
export const profileLine = profile => [profile?.title, profile?.department, profile?.organization].filter(Boolean).join(' · ');

// The same everywhere: the profile, the users list, a user's page
export const AdminTag = ({ from_env = false }) => <Tag minimal intent={Intent.PRIMARY} icon="shield">Admin{from_env ? ' (env)' : ''}</Tag>;


// Server texts (settings' descriptions...) write code between `backticks`: we show it as code
export const WithCode = ({ text }) => {
  if (typeof text !== 'string') return text ?? null;
  return text.split(/`([^`]+)`/).map((part, i) => i % 2 ? <code key={i}>{part}</code> : part);
};
