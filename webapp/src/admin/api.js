// The admin API (design/user-management.md, Appendix A.6). Writes go through http, then refresh the queries.
import { queryOptions, infiniteQueryOptions, keepPreviousData } from "@tanstack/react-query";

import { http, buildUrl } from "../api/http";


export const overviewQuery = queryOptions({
  queryKey: ['admin', 'overview'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/overview', { signal })).data,
  staleTime: 30 * 1000,
});

// The overview's usage-based items, apart: they can take seconds when the server didn't compute them in the last hour
export const overviewUsageQuery = queryOptions({
  queryKey: ['admin', 'overview', 'usage'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/overview/usage', { signal })).data?.items ?? [],
  staleTime: 5 * 60 * 1000,
});

// Admin → Security: {checks, summary, maintainers}, the security-relevant settings and what is recommended for servers
// open to sign-up or on the internet (backend/security_review.py)
export const securityReviewQuery = queryOptions({
  queryKey: ['admin', 'security'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/security', { signal })).data,
  staleTime: 30 * 1000,
});

export const users_page_size = 50;
// {search, status, admin, offset} => {users, total}
// `sort`: one of the server's (backend/api/admin.py USER_SORTS), "-" first for descending; the default: last sign-in
export const usersQuery = ({ search = '', status = '', admin = false, offset = 0, sort = '' }) => queryOptions({
  queryKey: ['admin', 'users', { search, status, admin, offset, sort }],
  queryFn: async ({ signal }) => {
    const params = { search: search || undefined, status: status || undefined, admin: admin ? true : undefined, sort: sort || undefined, limit: users_page_size, offset };
    const { data } = await http.get('/api/v1/admin/users', { params, signal });
    return { users: data?.users ?? [], total: data?.total ?? 0 };
  },
  // while users type or change page, keep showing the previous page
  placeholderData: keepPreviousData,
  staleTime: 30 * 1000,
});

// {user, tokens, audit}
export const adminUserQuery = id => queryOptions({
  queryKey: ['admin', 'user', String(id)],
  queryFn: async ({ signal }) => {
    const { data } = await http.get(`/api/v1/admin/users/${id}`, { signal });
    return { user: data?.user, tokens: data?.tokens ?? [], audit: data?.audit ?? [], access_request: data?.access_request ?? null };
  },
  enabled: !!id,
  staleTime: 30 * 1000,
});

const invalidateUsers = queryClient => Promise.all([
  queryClient.invalidateQueries({ queryKey: ['admin'] }),
  queryClient.invalidateQueries({ queryKey: ['tokens'] }),
]);

// {status?: "active"|"disabled", is_admin?: bool} => the user
export const updateUser = async (queryClient, id, changes) => {
  const { data } = await http.post(`/api/v1/admin/users/${id}`, changes);
  invalidateUsers(queryClient);
  return data;
};

// Deletes the accounts with this status (pending, unverified) that match the search, e.g. after a flood of sign-ups.
// The server deletes a few hundred per request: {deleted, remaining}
export const deletePendingUsers = async (queryClient, { status, search }) => {
  const { data } = await http.post('/api/v1/admin/users/delete-pending', { status, search: search || undefined });
  invalidateUsers(queryClient);
  return data;
};

// What admins set for one person instead of the server's limits (backend/api/limits.py):
// {limits: {runs_per_person_month: {override, value, default, limit}, requests_per_minute: {...}}, runs: {period, limit, used, resets_at, exempt, counted_for}}
export const userLimitsQuery = id => queryOptions({
  queryKey: ['admin', 'user', String(id), 'limits'],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/admin/users/${id}/limits`, { signal })).data ?? {},
  enabled: !!id,
  staleTime: 30 * 1000,
});

// `limits`: {name: a number, or null for no limit}; a name left out takes the server's setting
export const setUserLimits = async (queryClient, id, limits) => {
  const { data } = await http.put(`/api/v1/admin/users/${id}/limits`, { limits });
  invalidateUsers(queryClient);
  return data;
};

// Local accounts. {user_name, full_name, email, password?, is_admin} => {user, password: when the server generated it}
export const createUser = async (queryClient, body) => {
  const { data } = await http.post('/api/v1/admin/users', body);
  invalidateUsers(queryClient);
  return data;
};

// A local account's new password, generated without `password`. => {signed_out, password?}
export const resetPassword = async (queryClient, id, password) => {
  const { data } = await http.post(`/api/v1/admin/users/${id}/password`, password ? { password } : {});
  invalidateUsers(queryClient);
  return data;
};

// => {revoked: n}
export const revokeUserTokens = async (queryClient, id) => {
  const { data } = await http.post(`/api/v1/admin/users/${id}/revoke-tokens`);
  invalidateUsers(queryClient);
  return data;
};


export const tokens_page_size = 50;
export const adminTokensQuery = ({ status = '', user, offset = 0 }) => queryOptions({
  queryKey: ['admin', 'tokens', { status, user, offset }],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/admin/tokens', { params: { status: status || undefined, user, limit: tokens_page_size, offset }, signal });
    return { tokens: data?.tokens ?? [], total: data?.total ?? 0 };
  },
  placeholderData: keepPreviousData,
  staleTime: 30 * 1000,
});

export const adminRevokeToken = async (queryClient, id) => {
  const { data } = await http.delete(`/api/v1/admin/tokens/${id}`);
  invalidateUsers(queryClient);
  return data;
};


// The apps users can allow to get tokens for them (OAuth, e.g. MCP clients): [{id, client_id, name, redirect_uris, status, users}]
export const oauthClientsQuery = queryOptions({
  queryKey: ['admin', 'oauth-clients'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/oauth/clients', { signal })).data?.clients ?? [],
  staleTime: 30 * 1000,
});

// {name, redirect_uris} => the app, with its `client_secret`: only returned now
export const registerOAuthClient = async (queryClient, body) => {
  const { data } = await http.post('/api/v1/admin/oauth/clients', body);
  queryClient.invalidateQueries({ queryKey: ['admin', 'oauth-clients'] });
  return data;
};

// {name?, redirect_uris?}
export const updateOAuthClient = async (queryClient, id, changes) => {
  const { data } = await http.post(`/api/v1/admin/oauth/clients/${id}`, changes);
  queryClient.invalidateQueries({ queryKey: ['admin', 'oauth-clients'] });
  return data;
};

// the tokens it got stop working
export const revokeOAuthClient = async (queryClient, id) => {
  const { data } = await http.delete(`/api/v1/admin/oauth/clients/${id}`);
  invalidateUsers(queryClient);
  return data;
};

// Keyset pagination: each page gives the id to continue before
export const audit_page_size = 100;
// `params`: the filters, see audit/filters.js filterParams
export const auditQuery = (params = {}) => infiniteQueryOptions({
  queryKey: ['admin', 'audit', params],
  queryFn: async ({ signal, pageParam }) => {
    const { data } = await http.get('/api/v1/admin/audit', { params: { ...params, before_id: pageParam, limit: audit_page_size }, signal });
    return { events: data?.events ?? [], next_before_id: data?.next_before_id ?? null };
  },
  initialPageParam: undefined,
  getNextPageParam: last_page => last_page.next_before_id ?? undefined,
  placeholderData: keepPreviousData,
  staleTime: 30 * 1000,
});
// Every matching event, as a download: `format` is csv or jsonl
export const auditExportUrl = (params, format) => buildUrl('/api/v1/admin/audit', { ...params, format });

export const auditActionsQuery = queryOptions({
  queryKey: ['admin', 'audit-actions'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/audit/actions', { signal })).data?.actions ?? [],
  staleTime: 5 * 60 * 1000,
});


// Admin → Settings: {settings, groups, server: the variables only set in the environment, encryption: the key's status}
// (backend/api/admin_settings.py). Servers that predate groups only send `settings`.
const settings_data = data => ({
  settings: data?.settings ?? [],
  groups: data?.groups ?? [],
  server: data?.server ?? [],
  encryption: data?.encryption ?? null,
});

export const settingsDataQuery = queryOptions({
  queryKey: ['admin', 'settings'],
  queryFn: async ({ signal }) => settings_data((await http.get('/api/v1/admin/settings', { signal })).data),
  staleTime: 30 * 1000,
});

// Only the settings, e.g. for the sign-in page
export const settingsQuery = queryOptions({
  ...settingsDataQuery,
  select: data => data.settings,
});

const settingsChanged = (queryClient, data) => {
  if (Array.isArray(data?.settings)) queryClient.setQueryData(settingsDataQuery.queryKey, settings_data(data));
  queryClient.invalidateQueries({ queryKey: ['admin', 'overview'] });
  // e.g. whether sign-in is required
  queryClient.invalidateQueries({ queryKey: ['config'] });
  return data?.settings;
};

// `null` resets to the default. The server answers with all the settings.
export const saveSetting = async (queryClient, key, value) => saveSettings(queryClient, { [key]: value });

export const saveSettings = async (queryClient, values) => {
  const { data } = await http.post('/api/v1/admin/settings', values);
  return settingsChanged(queryClient, data);
};

// Copies the environment's value to the database: admins can then remove the variable
export const importSettingFromEnv = async (queryClient, key) => {
  const { data } = await http.post(`/api/v1/admin/settings/${encodeURIComponent(key)}/import-env`);
  return settingsChanged(queryClient, data);
};

// => {sent, to, server, sender}, or throws with what the SMTP server answered
// a rule as the settings send it: secrets `true` are the saved ones
export const sendTestNotification = async rule => (await http.post('/api/v1/admin/notifications/test', { rule })).data;
export const sendTestEmail = async to => (await http.post('/api/v1/admin/settings/test-email', { to: to || undefined })).data;

// => {key_id, rotated: [labels], unreadable: [labels], status}
export const rotateEncryptionKey = async queryClient => {
  const { data } = await http.post('/api/v1/admin/encryption/rotate');
  queryClient.invalidateQueries({ queryKey: ['admin', 'settings'] });
  queryClient.invalidateQueries({ queryKey: ['admin', 'overview'] });
  return data;
};


// Admin → Settings → Smart search: {service, enabled, reasons, stats, jobs, schedule} (api/admin_smart_search.py).
// Refreshed while the job runs.
export const smartSearchQuery = queryOptions({
  queryKey: ['admin', 'smart-search'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/smart-search', { signal })).data,
  staleTime: 10 * 1000,
  refetchInterval: query => (query.state.data?.jobs ?? []).some(isActiveJob) ? 5000 : 60000,
});

// The next runs of index_inputs try again the inputs it skipped for these reasons (all: none given). => {inputs, model}
export const retrySmartSearch = async (queryClient, reasons) => {
  const { data } = await http.post('/api/v1/admin/smart-search/retry', { reasons });
  queryClient.invalidateQueries({ queryKey: ['admin', 'smart-search'] });
  return data;
};


// => {revoked: n}. Users are signed out of every browser: they sign in again.
export const revokeUserSessions = async (queryClient, id) => {
  const { data } = await http.post(`/api/v1/admin/users/${id}/revoke-sessions`);
  invalidateUsers(queryClient);
  return data;
};


// Users waiting for an admin, with their message (design/user-management.md, Appendix C.4).
// `status`: "pending" or "all". Approving and denying are status changes of the user (updateUser).
export const accessRequestsQuery = (status = 'pending', { background = false } = {}) => queryOptions({
  queryKey: ['admin', 'access-requests', status],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/admin/access-requests', { params: { status }, signal, background });
    return { requests: data?.requests ?? [], storage_requests: data?.storage_requests ?? 0 };
  },
  select: ({ requests }) => requests,
  staleTime: 60 * 1000,
});

// How many requests wait for an admin, for the navigation: {access, storage}. `storage`: for more storage (Admin → Storage → Quotas)
export const pendingRequestsQuery = queryOptions({
  ...accessRequestsQuery('pending', { background: true }),
  select: ({ requests, storage_requests }) => ({ access: requests.length, storage: storage_requests }),
});


// Admin → Sign-in: {providers (in the sign-in page's order), can_encrypt: whether secrets can be stored here (QABOARD_ENCRYPTION_KEY), public_url}
const signInAdmin = data => ({ providers: data?.providers ?? [], can_encrypt: !!data?.can_encrypt, public_url: data?.public_url ?? '' });
export const signInAdminQuery = queryOptions({
  queryKey: ['admin', 'sign-in'],
  queryFn: async ({ signal }) => signInAdmin((await http.get('/api/v1/admin/sign-in', { signal })).data),
  staleTime: 30 * 1000,
});

const invalidateProviders = queryClient => Promise.all([
  queryClient.invalidateQueries({ queryKey: ['admin', 'sign-in'] }),
  queryClient.invalidateQueries({ queryKey: ['auth', 'providers'] }),
]);

// OIDC providers. `id` only when creating. => the provider
export const saveProvider = async (queryClient, { id, ...fields }, { create = false } = {}) => {
  const { data } = create
    ? await http.post('/api/v1/admin/sign-in/providers', { id, ...fields })
    : await http.post(`/api/v1/admin/sign-in/providers/${encodeURIComponent(id)}`, fields);
  invalidateProviders(queryClient);
  return data;
};

export const deleteProvider = async (queryClient, id) => {
  const { data } = await http.delete(`/api/v1/admin/sign-in/providers/${encodeURIComponent(id)}`);
  invalidateProviders(queryClient);
  return data;
};

// The order of the sign-in page, of every provider (the environment's too): their ids. => the new Admin → Sign-in
export const reorderProviders = async (queryClient, order) => {
  const { data } = await http.post('/api/v1/admin/sign-in/order', { order });
  const sign_in = signInAdmin(data);
  queryClient.setQueryData(signInAdminQuery.queryKey, sign_in);
  queryClient.invalidateQueries({ queryKey: ['auth', 'providers'] });
  return sign_in;
};

// The checks of `qaboard-admin check-sign-in`: {checks: [{check, ok, detail}], ok}. `user_name`: for LDAP, a user to look up.
export const testProvider = async (id, { user_name } = {}) =>
  (await http.post(`/api/v1/admin/sign-in/providers/${encodeURIComponent(id)}/test`, user_name ? { user_name } : {})).data;


// Groups of users (design/user-management.md, Appendix D.3): members added by admins, or by rules on the claims of
// their sign-in. {groups: [{id, name, description, member_count, rule_count}], sync: {last_job, schedule}}:
// the daily update of users' groups (backend/jobs/groups.py). Refreshed while it runs.
export const groupsQuery = queryOptions({
  queryKey: ['admin', 'groups'],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/admin/groups', { signal });
    return { groups: data?.groups ?? [], sync: data?.sync ?? null };
  },
  staleTime: 30 * 1000,
  refetchInterval: query => isActiveJob(query.state.data?.sync?.last_job) ? 2000 : false,
});

// {group, members: [{user: {id, user_name, full_name}, source: manual|rule, added_at}], rules: [{id, provider_id, claim, values}]}
// Servers may answer the group's fields at the top level, with its members and rules.
export const groupQuery = id => queryOptions({
  queryKey: ['admin', 'group', String(id)],
  queryFn: async ({ signal }) => {
    const { data } = await http.get(`/api/v1/admin/groups/${encodeURIComponent(id)}`, { signal });
    const { members, rules, group, ...fields } = data ?? {};
    return { group: group ?? fields, members: members ?? group?.members ?? [], rules: rules ?? group?.rules ?? [] };
  },
  enabled: id !== undefined && id !== null,
  staleTime: 30 * 1000,
});

const invalidateGroups = queryClient => Promise.all([
  queryClient.invalidateQueries({ queryKey: ['admin'] }),
  // the member pickers
  queryClient.invalidateQueries({ queryKey: ['directory'] }),
]);
const group_url = id => `/api/v1/admin/groups/${encodeURIComponent(id)}`;

// => the group
export const createGroup = async (queryClient, { name, description }) => {
  const { data } = await http.post('/api/v1/admin/groups', { name, description });
  await invalidateGroups(queryClient);
  return data?.group ?? data;
};

export const updateGroup = async (queryClient, id, changes) => {
  const { data } = await http.post(group_url(id), changes);
  await invalidateGroups(queryClient);
  return data;
};

export const deleteGroup = async (queryClient, id) => {
  const { data } = await http.delete(group_url(id));
  await invalidateGroups(queryClient);
  return data;
};

export const addGroupMember = async (queryClient, id, user_id) => {
  const { data } = await http.post(`${group_url(id)}/members`, { user_id });
  await invalidateGroups(queryClient);
  return data;
};

export const removeGroupMember = async (queryClient, id, user_id) => {
  const { data } = await http.delete(`${group_url(id)}/members/${encodeURIComponent(user_id)}`);
  await invalidateGroups(queryClient);
  return data;
};

// `provider_id`: null for any way of signing in. `values`: any of them matches.
export const addGroupRule = async (queryClient, id, { provider_id, claim, values }) => {
  const { data } = await http.post(`${group_url(id)}/rules`, { provider_id: provider_id ?? null, claim, values });
  await invalidateGroups(queryClient);
  return data;
};

export const deleteGroupRule = async (queryClient, id, rule_id) => {
  const { data } = await http.delete(`${group_url(id)}/rules/${encodeURIComponent(rule_id)}`);
  await invalidateGroups(queryClient);
  return data;
};


// Roles on all projects, private ones included: [{id, subject, role, granted_by, granted_at, expires_at}]
export const instanceGrantsQuery = queryOptions({
  queryKey: ['admin', 'grants', 'instance'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/grants', { params: { resource_type: 'instance' }, signal })).data?.grants ?? [],
  staleTime: 30 * 1000,
});

const invalidateGrants = queryClient => Promise.all([
  queryClient.invalidateQueries({ queryKey: ['admin'] }),
  queryClient.invalidateQueries({ queryKey: ['access'] }),
]);

// `subject`: {type: user|group, id}. Same subject: changes the role. => the grant
export const addInstanceGrant = async (queryClient, { subject, role }) => {
  const { data } = await http.post('/api/v1/admin/grants', { subject: { type: subject.type, id: subject.id }, role });
  await invalidateGrants(queryClient);
  return data;
};

export const deleteInstanceGrant = async (queryClient, id) => {
  const { data } = await http.delete(`/api/v1/admin/grants/${encodeURIComponent(id)}`);
  await invalidateGrants(queryClient);
  return data;
};

// Admin → Jobs (and Storage's): server jobs (hard deletes, old results...), their errors and schedules (api/admin_jobs.py).
const active_statuses = ['queued', 'running'];
export const isActiveJob = job => active_statuses.includes(job?.status);

// {jobs, next_before_id, workers: {online, last_seen_at}, kinds: {kind: label}}. `kind`: kinds separated by commas.
// Refreshed while jobs run.
// `q`: words each job has somewhere (its id, kind, status, parameters, who started it, its error...)
export const jobsQuery = ({ status = '', kind = '', q = '' } = {}) => infiniteQueryOptions({
  queryKey: ['admin', 'jobs', { status, kind, q }],
  queryFn: async ({ signal, pageParam }) => {
    const { data } = await http.get('/api/v1/admin/jobs', { params: { status: status || undefined, kind: kind || undefined, q: q || undefined, before_id: pageParam, limit: 30 }, signal });
    return { jobs: data?.jobs ?? [], next_before_id: data?.next_before_id ?? null, workers: data?.workers ?? { online: [], last_seen_at: null }, kinds: data?.kinds ?? {} };
  },
  initialPageParam: undefined,
  getNextPageParam: last_page => last_page.next_before_id ?? undefined,
  refetchInterval: query => query.state.data?.pages?.some(page => page.jobs.some(isActiveJob)) ? 3000 : 30000,
});

export const jobQuery = id => queryOptions({
  queryKey: ['admin', 'job', String(id)],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/admin/jobs/${id}`, { signal })).data,
  enabled: !!id,
  refetchInterval: query => isActiveJob(query.state.data) ? 2000 : false,
});

export const jobErrorsQuery = (id, { kind = '', owner = '', project = '', offset = 0 } = {}, { active = false } = {}) => queryOptions({
  queryKey: ['admin', 'job', String(id), 'errors', { kind, owner, project, offset }],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/admin/jobs/${id}/errors`, {
    params: { kind: kind || undefined, owner: owner || undefined, project: project || undefined, offset, limit: job_errors_page_size }, signal,
  })).data,
  placeholderData: keepPreviousData,
  refetchInterval: active ? 5000 : false,
});
export const job_errors_page_size = 100;

const invalidateJobs = queryClient => queryClient.invalidateQueries({ queryKey: ['admin'] });

// 409 when a job of the same kind is queued or running: error.response.data.job is that job
export const startJob = async (queryClient, kind, params) => {
  const { data } = await http.post('/api/v1/admin/jobs', { kind, params });
  invalidateJobs(queryClient);
  return data;
};

// `force`: don't wait for its worker, e.g. stuck reading a storage that doesn't answer
export const cancelJob = async (queryClient, id, { force = false } = {}) => {
  const { data } = await http.post(`/api/v1/admin/jobs/${id}/cancel`, force ? { force } : undefined);
  invalidateJobs(queryClient);
  return data;
};

// A finished job, with its log and errors
export const deleteJob = async (queryClient, id) => {
  const { data } = await http.delete(`/api/v1/admin/jobs/${id}`);
  queryClient.removeQueries({ queryKey: ['admin', 'job', String(id)] });
  invalidateJobs(queryClient);
  return data;
};

// The same job again. `changes`: e.g. {dry_run: false} to run a dry run for real
export const retryJob = async (queryClient, id, changes = {}) => {
  const { data } = await http.post(`/api/v1/admin/jobs/${id}/retry`, changes);
  invalidateJobs(queryClient);
  return data;
};

// hard_delete: {total, projects: {id: count}, timeout}, how many deleted runs it would look at.
// clean_history: {scans, scan_rows, scan_bytes, jobs, job_errors, timeout}, what it would delete
export const estimateJob = async (kind, params) => (await http.post('/api/v1/admin/jobs/estimate', { kind, params })).data;

// The projects that patterns select: {total, projects (the first 200)}
export const matchingProjectsQuery = ({ projects, exclude_projects }) => queryOptions({
  queryKey: ['admin', 'jobs-projects', { projects, exclude_projects }],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/jobs/projects', { params: { projects, exclude_projects }, signal })).data,
  placeholderData: keepPreviousData,
  staleTime: 60 * 1000,
});

export const schedulesQuery = queryOptions({
  queryKey: ['admin', 'job-schedules'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/job-schedules', { signal })).data?.schedules ?? [],
  refetchInterval: 30 * 1000,
});

// When a cron expression runs next: {next_runs} or an error
export const nextRunsQuery = (cron, timezone) => queryOptions({
  queryKey: ['admin', 'next-runs', cron, timezone],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/job-schedules/next-runs', { params: { cron, timezone }, signal })).data?.next_runs ?? [],
  enabled: !!cron?.trim(),
  retry: false,
  staleTime: 60 * 1000,
});

// `id` to update, else creates it
export const saveSchedule = async (queryClient, id, fields) => {
  const { data } = id
    ? await http.post(`/api/v1/admin/job-schedules/${id}`, fields)
    : await http.post('/api/v1/admin/job-schedules', fields);
  invalidateJobs(queryClient);
  return data;
};

export const deleteSchedule = async (queryClient, id) => {
  const { data } = await http.delete(`/api/v1/admin/job-schedules/${id}`);
  invalidateJobs(queryClient);
  return data;
};

// => the job, started now
export const runSchedule = async (queryClient, id) => {
  const { data } = await http.post(`/api/v1/admin/job-schedules/${id}/run`);
  invalidateJobs(queryClient);
  return data;
};


export const estimateQuery = (kind, params) => queryOptions({
  queryKey: ['admin', 'jobs-estimate', kind, params],
  queryFn: () => estimateJob(kind, params),
  staleTime: 30 * 1000,
});

// What takes space in the database (backend/database_size.py): {bytes, areas: {scans: bytes...}, tables, schedule, last_job}
export const databaseQuery = queryOptions({
  queryKey: ['admin', 'database'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/database', { signal })).data,
  staleTime: 30 * 1000,
  refetchInterval: query => isActiveJob(query.state.data?.last_job) ? 5000 : false,
});

// Every project's runs, deleted runs, storage and inputs (backend/projects_overview.py): {projects, totals, updated_at}
export const projectsOverviewQuery = queryOptions({
  queryKey: ['admin', 'projects'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/projects', { signal })).data,
  staleTime: 5 * 1000,
});
export const projects_csv_url = '/api/v1/admin/projects?format=csv';

// Storage scans (api/admin_storage.py): what's on disk, what QA-Board tracks or not, and acting on it
export const scansQuery = queryOptions({
  queryKey: ['admin', 'scans'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/admin/scans', { signal })).data?.scans ?? [],
  refetchInterval: query => query.state.data?.some(scan => scan.status === 'running') ? 5000 : false,
});

export const scanQuery = id => queryOptions({
  queryKey: ['admin', 'scan', String(id)],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/admin/scans/${id}`, { signal })).data,
  refetchInterval: query => query.state.data?.status === 'running' ? 5000 : false,
});

// {parent} for a folder's entries (none: the roots), or {flat: true, kind} for all the entries of some kinds
export const scanEntriesQuery = (id, { parent, flat, kind, owner, sort, offset = 0 } = {}) => queryOptions({
  queryKey: ['admin', 'scan', String(id), 'entries', { parent, flat, kind, owner, sort, offset }],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/admin/scans/${id}/entries`, {
    params: { parent: parent || undefined, flat: flat ? true : undefined, kind: kind || undefined, owner: owner || undefined, sort: sort || undefined, offset, limit: 200 }, signal,
  })).data,
  placeholderData: keepPreviousData,
});

const invalidateScan = (queryClient, id) => Promise.all([
  queryClient.invalidateQueries({ queryKey: ['admin', 'scan', String(id)] }),
  queryClient.invalidateQueries({ queryKey: ['admin', 'jobs'] }),
]);

// What the scan found, not the files
export const deleteScan = async (queryClient, id) => {
  await http.delete(`/api/v1/admin/scans/${id}`);
  queryClient.removeQueries({ queryKey: ['admin', 'scan', String(id)] });
  await queryClient.invalidateQueries({ queryKey: ['admin', 'scans'] });
};

// => {job}
export const deleteScanPaths = async (queryClient, id, paths) => {
  const { data } = await http.post(`/api/v1/admin/scans/${id}/delete`, { paths });
  invalidateScan(queryClient, id);
  return data;
};

// => {job}
export const importScanRuns = async (queryClient, id, paths) => {
  const { data } = await http.post(`/api/v1/admin/scans/${id}/import-runs`, { paths });
  invalidateScan(queryClient, id);
  return data;
};


// Admin → Usage: who uses QA-Board, how much, for what (docs/design/usage-analytics.md, section 12).
// params: {since, until: ISO dates, project: a project id or a product (the first path element)}
export const usageParams = ({ since, until, project } = {}) => ({ since: since || undefined, until: until || undefined, project: project || undefined });
const usageQuery = (name, params, extra = {}) => queryOptions({
  queryKey: ['admin', 'usage', name, { ...usageParams(params), ...extra }],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/admin/usage/${name}`, { params: { ...usageParams(params), ...extra }, signal })).data,
  placeholderData: keepPreviousData,
  staleTime: 60 * 1000,
});
// {since, until, counts, previous_counts}. With `part` ('events': what people did, 'runs': the runs and batches), only
// those counts, of the period or of the one before (`previous`): {since, until, part, previous, counts}
export const usageSummaryQuery = (params, part, previous = false) => usageQuery('summary', params, part ? { part, previous: previous ? 1 : undefined } : {});
// {buckets: [{start, web_users, cli_users, commits_viewed, outputs_opened, batches_started, cli_commands}]}
export const usageTimeseriesQuery = (params, bucket = 'day') => usageQuery('timeseries', params, { bucket });
// {users: [...]}, {groups: [...]}, {projects: [...]}: the leaderboards, most active first
export const usageUsersQuery = params => usageQuery('users', params);
export const usageGroupsQuery = params => usageQuery('groups', params);
export const usageProjectsQuery = params => usageQuery('projects', params);
// Who did what (backend/usage.py ACTIVITIES): {activities: [{id, label, description, group, events, people}]}, the
// known ones first, then the other events (`event:<name>`)
export const usageActivitiesQuery = params => usageQuery('activities', params);
// The people of one activity, the latest first: {activity, people: [{user_id, user_name, full_name, email, verified,
// times, first_at, last_at, projects}]}
export const usagePeopleQuery = (params, activity) => ({ ...usageQuery('people', params, { activity }), enabled: !!activity });
// A user's last 30 days: {total, active_days, first_seen_at, last_seen_at, by_event, by_project}
export const usageUserQuery = id => queryOptions({
  queryKey: ['admin', 'usage', 'user', String(id)],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/admin/usage/users/${id}`, { signal })).data,
  enabled: !!id,
  staleTime: 60 * 1000,
});
// The same tables as CSV, for spreadsheets: users, groups, projects, or the raw events
export const usageCsvUrl = (table, params, extra = {}) => buildUrl(`/api/v1/admin/usage/${table}`, { ...usageParams(params), ...extra, format: 'csv' });


// Admin → Storage → Storage locations (backend/locations.py): {locations: [{id, url, path, projects, runs,
// outside_storage_roots, reachable}], default: {path, reachable} | null, default_off_reason, storage_roots}
export const storageLocationsQuery = queryOptions({
  queryKey: ['admin', 'storage-locations'],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/admin/storage-locations', { signal });
    return { locations: data?.locations ?? [], default: data?.default ?? null, default_off_reason: data?.default_off_reason ?? null, storage_roots: data?.storage_roots ?? [] };
  },
  staleTime: 30 * 1000,
});

const invalidateStorageLocations = queryClient => queryClient.invalidateQueries({ queryKey: ['admin', 'storage-locations'] });

// {url, path, projects} to add one, {path, projects} to change one => the location
export const saveStorageLocation = async (queryClient, { id, ...fields }) => {
  const { data } = id == null
    ? await http.post('/api/v1/admin/storage-locations', fields)
    : await http.post(`/api/v1/admin/storage-locations/${id}`, fields);
  invalidateStorageLocations(queryClient);
  return data;
};

// force: even with runs in it => {runs}
export const deleteStorageLocation = async (queryClient, id, { force = false } = {}) => {
  const { data } = await http.delete(`/api/v1/admin/storage-locations/${id}`, { params: force ? { force: 1 } : undefined });
  invalidateStorageLocations(queryClient);
  return data;
};


// Admin → Storage → Data folders (backend/data_folders.py), read but never changed: {data_folders: [{path, reachable,
// in_storage}], storage_roots}
export const dataFoldersQuery = queryOptions({
  queryKey: ['admin', 'data-folders'],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/admin/data-folders', { signal });
    return { data_folders: data?.data_folders ?? [], storage_roots: data?.storage_roots ?? [] };
  },
  staleTime: 30 * 1000,
});

const invalidateDataFolders = queryClient => queryClient.invalidateQueries({ queryKey: ['admin', 'data-folders'] });

// {path, check} => {path, reachable, in_storage}
export const addDataFolder = async (queryClient, { path, check = true }) => {
  const { data } = await http.post('/api/v1/admin/data-folders', { path, check });
  invalidateDataFolders(queryClient);
  return data;
};

export const removeDataFolder = async (queryClient, path) => {
  const { data } = await http.delete('/api/v1/admin/data-folders', { params: { path } });
  invalidateDataFolders(queryClient);
  return data;
};
