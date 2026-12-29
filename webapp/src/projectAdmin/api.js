// A project's settings, from its Admin pages (docs/rfcs/project-admin.md): its metrics and the quality gate's project rules, how long
// batches wait for an agent, its audit log.
// Everyone who sees the project reads them, its owners (and admins) change them.
import { queryOptions, infiniteQueryOptions, keepPreviousData } from "@tanstack/react-query";

import { http, buildUrl } from "../api/http";
import { projectQuery } from "../api/queries";
import { path_segment } from "../routing/selection";


const no_reference = {
  exists: false, branch: null, has_config: false, has_gate: false, error: null,
  reference: null, labels: [], batches: [], expect_batches: {}, rules: [], max_failed_runs: null, max_missed_runs: null, max_missing_tests: null, require_bit_accuracy: false,
};

// What both calls answer, with defaults for what the server doesn't say
const asSettings = (data, project) => ({
  ...data,
  project: data?.project ?? project,
  can_manage: !!data?.can_manage,
  gate: data?.gate ?? null,
  gate_updated: data?.gate_updated ?? null,
  metrics: data?.metrics ?? null,
  agents: data?.agents ?? null,
  retention: data?.retention ?? null,
  reference: { ...no_reference, ...data?.reference, rules: data?.reference?.rules ?? [] },
});

const settingsKey = project => ['project-settings', project];

// {project, can_manage, gate, gate_updated: {at, by}, metrics, agents, reference}
// - metrics: {key: [the metrics shown first], definitions: {metric: {smaller_is_better}}}, or null: see with_key_metrics
// - gate: the project rules, as qaboard.yaml writes them: {rules: [{metric: name | [names or patterns], a limit (rule_kinds in
//   rules.js), aggregate, batch, label, input, configuration, platform, reference, allowed_tests, missing_values, on_fail}],
//   max_failed_runs, require_bit_accuracy: false | true | strict, on_looser_rules: warn | fail, and only when set max_missed_runs, max_missing_tests,
//   expect_batches: [batches] or {label: [batches]}}, or null. Newer servers can have more: the page keeps it
// - agents: {wait_minutes, server_wait_minutes}: how long a batch waits when no agent can take it, null for the
//   server's, 0 until one comes. null from servers that don't say.
// - retention: how long results are kept, null from servers that don't say: {own, own_updated, applies, inherited,
//   override, server: {default, max}}, see backend/retention.py serialize
// - reference: the gate: section of the reference branch's qaboard.yaml, as `qa gate` reads it:
//   {exists, branch, has_config, has_gate, error, rules: [{metric, kind, limit, unit, aggregate, and the same options}],
//   max_failed_runs, max_missed_runs, max_missing_tests, require_bit_accuracy, labels, expect_batches: {label or '*' for all: [batches]}}
export const projectSettingsQuery = project => queryOptions({
  queryKey: settingsKey(project),
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/project/settings', { params: { project }, signal });
    return asSettings(data, project);
  },
  enabled: !!project,
  staleTime: 30 * 1000,
});

// `gate`: the project rules, or null to remove them. => the settings, as the server saved them.
// It refuses rules `qa gate` couldn't read (400, with a sentence: "gate.rules[0]: give a limit for psnr...")
export const saveGate = async (queryClient, project, gate) => {
  const { data } = await http.post('/api/v1/project/settings/gate', { project, gate });
  const settings = asSettings(data, project);
  queryClient.setQueryData(settingsKey(project), settings);
  return settings;
};

// `metrics`: { key, definitions }, empty to leave it to the code => the settings, as the server saved them
export const saveMetrics = async (queryClient, project, metrics) => {
  const { data } = await http.post('/api/v1/project/settings/metrics', { project, metrics });
  const settings = asSettings(data, project);
  queryClient.setQueryData(settingsKey(project), settings);
  // every page shows them in that order
  queryClient.invalidateQueries({ queryKey: projectQuery(project).queryKey });
  return settings;
};

// What the project measures, computed by the server from the latest results of its reference branch:
// {branch, batch: {label, commit, message, authored_datetime, is_reference, runs, more_runs} or null, total,
//  metrics: [{metric, definition, kind: number|check|label, runs, aggregation, value, values, distinct}],
//  default_key: {source: code|file|automatic, metrics}}: those shown first when the owners don't choose
export const projectMetricsQuery = project => queryOptions({
  queryKey: ['project-metrics', project],
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/project/metrics', { params: { project }, signal });
    return {
      branch: data?.branch ?? null, batch: data?.batch ?? null, metrics: data?.metrics ?? [], total: data?.total ?? 0,
      default_key: data?.default_key ?? { source: 'automatic', metrics: [] },
    };
  },
  enabled: !!project,
  staleTime: 60 * 1000,
});

// `wait_minutes`: null for the server's => the settings, as the server saved them
export const saveAgentsWait = async (queryClient, project, wait_minutes) => {
  const { data } = await http.post('/api/v1/project/settings/agents', { project, wait_minutes });
  const settings = asSettings(data, project);
  queryClient.setQueryData(settingsKey(project), settings);
  return settings;
};


const saveSettings = async (queryClient, project, path, body) => {
  const { data } = await http.post(path, { project, ...body });
  const settings = asSettings(data, project);
  queryClient.setQueryData(settingsKey(project), settings);
  // its subprojects inherit it, and the pages say what is deleted when
  queryClient.invalidateQueries({ queryKey: ['project-settings'] });
  queryClient.invalidateQueries({ queryKey: ['retention-preview'] });
  queryClient.invalidateQueries({ queryKey: ['storage', 'rules'] });
  return settings;
};
// `retention`: {results, artifacts, keep_artifacts, reference_branch}, or null to inherit it
export const saveRetention = (queryClient, project, retention) => saveSettings(queryClient, project, '/api/v1/project/settings/retention', { retention });
// Admins: {results, artifacts, reason}, or null to remove it
export const saveRetentionOverride = (queryClient, project, override) => saveSettings(queryClient, project, '/api/v1/project/settings/retention/override', { override });

// What the next cleanup deletes: as it is (`retention` undefined), or with other settings
export const retentionPreviewQuery = (project, retention) => queryOptions({
  queryKey: ['retention-preview', project, retention === undefined ? 'saved' : retention],
  queryFn: async ({ signal }) => {
    const { data } = await http.post('/api/v1/project/settings/retention/preview', { project, ...(retention !== undefined && { retention }) }, { signal });
    return data;
  },
  staleTime: 30 * 1000,
});


// The project's audit log (and its subprojects'), for its developers and owners: pages of events, newest first,
// without addresses. `params`: the filters, see audit/filters.js filterParams. Viewers get a 403.
export const project_audit_page_size = 50;
export const projectAuditQuery = (project, params = {}) => infiniteQueryOptions({
  queryKey: ['project-audit', project, params],
  queryFn: async ({ signal, pageParam }) => {
    const { data } = await http.get('/api/v1/project/audit', { params: { project, ...params, before_id: pageParam, limit: project_audit_page_size }, signal });
    return { events: data?.events ?? [], next_before_id: data?.next_before_id ?? null };
  },
  initialPageParam: undefined,
  getNextPageParam: last_page => last_page.next_before_id ?? undefined,
  placeholderData: keepPreviousData,
  enabled: !!project,
  staleTime: 30 * 1000,
});
// Every matching event, as a download: `format` is csv or jsonl
export const projectAuditExportUrl = (project, params, format) => buildUrl('/api/v1/project/audit', { project, ...params, format });

// The project's audit log page, about something, e.g. ('batch', 12)
export const project_audit_page = project => `/${path_segment(project)}/admin/audit`;
export const target_audit_location = (project, target_type, target_id) => `${project_audit_page(project)}?${new URLSearchParams({ target: `${target_type}:${target_id}` })}`;
