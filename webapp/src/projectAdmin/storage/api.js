// Bring your own bucket (backend/api/project_storage.py): the buckets a scope connected for the big files of its
// uploaded runs. A scope is a project's id (its owners manage it), or for admins a group ("team-a/") or "*".
// Secrets go to the server and never come back: answers only say `has_secret`.
import { queryOptions } from "@tanstack/react-query";

import { http } from "../../api/http";


const api = '/api/v1/project/storage';
const storageKey = scope => ['project-storage', scope];
const adminBucketsKey = ['admin', 'buckets'];

const no_server = { policy: 'owners', endpoints: [], identity: null, inline_max: 0, max_object_size: null, default_max_file_size: null, index_files: [], redirect_min_bytes: 0 };

// What the calls answer, with defaults for what the server doesn't say
const asStorage = (data, scope) => ({
  scope: data?.scope ?? scope,
  can_manage: !!data?.can_manage,
  buckets: data?.buckets ?? [],
  effective: data?.effective ?? null,
  // where the commits' new artifacts go: a bucket for artifacts, or null for the server
  effective_artifacts: data?.effective_artifacts ?? null,
  // the bucket people can export to (api/export_bucket.py), or null
  effective_exports: data?.effective_exports ?? null,
  uploads: { enabled: true, off_reason: null, ...data?.uploads },
  server: { ...no_server, ...data?.server, endpoints: data?.server?.endpoints ?? [] },
});

// {scope, can_manage, buckets: [{id, scope, url, enabled, purposes: ["runs" | "artifacts" | "exports"], provider, bucket, prefix, region, endpoint, addressing,
// credentials: keys | role | server, access_key_id, role_arn, external_id, checksums, delete, redirect_downloads, inline_max, has_secret,
// status: {ok, at, steps: [{id, label, ok, error, hint}]} | null, runs, commits, policy, trust_policy}],
// effective: {url, scope, inherited, inline_max} | null, effective_artifacts: {url, scope, inherited} | null, uploads: {enabled, off_reason},
// server: {policy: owners | admins | off, endpoints, identity, inline_max, redirect_min_bytes}}. 403 for those who can't manage access.
export const projectStorageQuery = scope => queryOptions({
  queryKey: storageKey(scope),
  queryFn: async ({ signal }) => {
    const { data } = await http.get(api, { params: { scope }, signal });
    return asStorage(data, scope);
  },
  enabled: !!scope,
  staleTime: 30 * 1000,
});

const remember = (queryClient, scope, data) => {
  queryClient.setQueryData(storageKey(scope), asStorage(data, scope));
  queryClient.invalidateQueries({ queryKey: adminBucketsKey });
};

// The policies to copy in the cloud's console, for what the form holds: {url, policy, trust_policy, external_id}.
// The server calls nobody: cheap. 400 {error} while the form isn't valid.
export const previewBucket = async (body, { signal } = {}) => (await http.post(`${api}/preview`, body, { signal })).data;

// `body`: {scope, id, dry_run, provider, bucket, ...}. dry_run only tests: {saved: false, test}. Else the server
// tests, then saves: {saved: true, test, bucket, ...the scope's storage}; 422 {error, test} when the test fails.
export const saveBucket = async (queryClient, body) => {
  const { data } = await http.post(api, body);
  if (data?.saved) remember(queryClient, body.scope, data);
  return data;
};

// `change`: {enabled} or {test: true} => the scope's storage (and `test`)
export const changeBucket = async (queryClient, scope, id, change) => {
  const { data } = await http.post(`${api}/${id}`, { scope, ...change });
  remember(queryClient, scope, data);
  return data;
};

// 409 {reason: 'has_runs', error} while runs have files there, unless `force`. Never deletes the bucket's files.
export const disconnectBucket = async (queryClient, scope, id, { force = false } = {}) => {
  const { data } = await http.delete(`${api}/${id}`, { params: { scope, ...(force ? { force: 1 } : {}) } });
  remember(queryClient, scope, data);
  return data;
};

// Admin → Storage → Buckets: every bucket on the server, {buckets: [...], server}
export const adminBucketsQuery = queryOptions({
  queryKey: adminBucketsKey,
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/admin/buckets', { signal });
    return { buckets: data?.buckets ?? [], server: { ...no_server, ...data?.server, endpoints: data?.server?.endpoints ?? [] } };
  },
  staleTime: 30 * 1000,
});

export const is_project_scope = scope => !!scope && scope !== '*' && !scope.endsWith('/');
// "every project", "the projects of team-a/", "group/repo"
export const scope_text = scope => scope === '*' ? 'every project' : is_project_scope(scope) ? scope : `the projects of ${scope}`;

// 1048576 => "1 MiB": the server counts in bytes, powers of 2
export const binary_size = bytes => {
  const units = ['bytes', 'KiB', 'MiB', 'GiB', 'TiB'];
  let size = Number(bytes ?? 0);
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${Number.isInteger(size) ? size : size.toFixed(1)} ${units[unit]}`;
};
