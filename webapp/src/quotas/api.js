// Storage quotas (backend/api/quotas.py): limits on what projects and people store, and asking for more.
// A limit is for a subject (project | group | user | member), a scope (a project, "team/", "*"), a user ("*": the
// default of each) and a place: "server" (the storage QA-Board provides) or "bucket" (the project's own bucket).
import { keepPreviousData, queryOptions } from "@tanstack/react-query";

import { http } from "../api/http";


const api = '/api/v1/storage/quotas';
export const quotasKey = ['quotas'];
export const invalidateQuotas = queryClient => queryClient.invalidateQueries({ queryKey: quotasKey });

// A meter: {subject, id, place, used, limit, ratio, state: ok | warning | over | unlimited,
//           source: {subject, scope, user_name, default, note, updated_by, updated_at} | null}
// {mode: enforce | report, warn_at, currency, me, limited, user: meter,
//  projects: [{project, member: {server: meter, bucket?}, limits: {server: meter, bucket?}, groups: [meter], can_manage}],
//  requests: [request]}
const no_meter = { used: 0, limit: null, ratio: null, state: 'unlimited', source: null };
// What the calls answer, with defaults for what a server doesn't say
const asMine = data => ({ mode: 'report', currency: 'USD', limited: false, ...data, user: data?.user ?? no_meter, projects: data?.projects ?? [], requests: data?.requests ?? [] });
const asProject = data => ({
  mode: 'report', currency: 'USD', can_manage: false, is_admin: false, own_bucket: null, sees_members: false, unknown: null, ...data,
  places: data?.places ?? ['server'], limits: { server: no_meter, ...data?.limits }, groups: data?.groups ?? [],
  member_default: data?.member_default ?? {}, members: data?.members ?? [], costs: data?.costs ?? {}, requests: data?.requests ?? [],
});
const asAdmin = data => ({
  mode: 'report', currency: 'USD', price_per_tb_month: null, ...data, server: { ...no_meter, monthly: null, ...data?.server },
  defaults: data?.defaults ?? {}, rows: data?.rows ?? [], projects: data?.projects ?? [], users: data?.users ?? [], requests: data?.requests ?? [],
});

export const myQuotasQuery = project => queryOptions({
  queryKey: [...quotasKey, 'mine', project ?? ''],
  queryFn: async ({ signal }) => asMine((await http.get(api, { params: { project: project || undefined }, signal })).data),
  staleTime: 30 * 1000,
});

// The limits on what the signed-in user does (backend/api/limits.py): {runs: {period: "2026-12", limit: number | null,
// used, resets_at, exempt: "admin" | "service_account" | null, counted_for}, requests_per_minute: number | null}
export const myLimitsQuery = queryOptions({
  queryKey: ['limits', 'me'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/limits/me', { signal })).data ?? {},
  staleTime: 30 * 1000,
});

// {project, can_manage, is_admin, places, own_bucket, limits: {place: meter}, groups: [meter],
//  member_default: {place: {limit, own} | null}, members: [{user_name, server: meter, bucket?}], sees_members,
//  costs: {place: {price_per_tb_month, monthly}}, requests: [request with `now`: meter]}
export const projectQuotasQuery = project => queryOptions({
  queryKey: [...quotasKey, 'project', project],
  queryFn: async ({ signal }) => asProject((await http.get(`${api}/project`, { params: { project }, signal })).data),
  enabled: !!project,
  staleTime: 30 * 1000,
});

// {mode, server: meter & {monthly}, defaults: {project, user, member: {limit} | null}, rows, projects, users, requests}
// `projects` and `users`: the 500 biggest. `search`: among those with this text in their name
export const adminQuotasQuery = (search = '') => queryOptions({
  queryKey: [...quotasKey, 'admin', search],
  queryFn: async ({ signal }) => asAdmin((await http.get('/api/v1/admin/storage/quotas', { params: { q: search || undefined }, signal })).data),
  // while admins type, keep showing the previous answer
  placeholderData: keepPreviousData,
  staleTime: 30 * 1000,
});

// `limit` in bytes, null for "no limit"; {remove: true} goes back to the default
export const setQuota = (queryClient, { subject, scope = '', user_name = '', place = 'server' }, change) =>
  http.post(api, { subject, scope, user_name, place, ...change }).then(({ data }) => invalidateQuotas(queryClient).then(() => data));

export const askForMore = (queryClient, { subject, scope = '', place = 'server' }, { limit, message }) =>
  http.post(`${api}/requests`, { subject, scope, place, limit, message }).then(({ data }) => invalidateQuotas(queryClient).then(() => data));

// decision: approve (with an optional `limit`) | deny | cancel
export const decideRequest = (queryClient, id, body) => http.post(`${api}/requests/${id}`, body).then(({ data }) => {
  // the count in the admins' navigation (admin/api.js pendingRequestsQuery)
  queryClient.invalidateQueries({ queryKey: ['admin', 'access-requests'] });
  return invalidateQuotas(queryClient).then(() => data);
});
