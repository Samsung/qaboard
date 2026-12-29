// The Runs page's data: a project's experiments, and its runs across commits (backend/backend/api/runs.py)
import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";
import { DateTime } from "luxon";

import { http } from "../api/http";
import { normalize_output } from "../api/normalize";
import { ref } from "../publicIds";
import { DEFAULT_DAYS, MAX_DAYS } from "./state";

// Exact dates: the reader's days, both included, as moments. Without a first day: everything until the last one.
const dates_params = ({ from, to }) => ({
  since_days: MAX_DAYS,
  from: from ? DateTime.fromISO(from).startOf('day').toUTC().toISO() : undefined,
  to: to ? DateTime.fromISO(to).plus({ days: 1 }).startOf('day').toUTC().toISO() : undefined,
});

// What both endpoints select, from the page's state (state.js)
export const selection_params = ({ project, state }) => ({
  project,
  scope: state.scope === 'mine' ? 'mine' : undefined,
  ...(state.from || state.to ? dates_params(state) : { since_days: state.days }),
  // the CI's runs are not experiments: left out unless asked
  origin: state.ci ? undefined : 'webapp,local',
  user: state.user || undefined,
});
const experiments_params = ({ project, state, experiment }) => ({
  ...selection_params({ project, state }),
  // the tree counts the runs the table shows. (The text filter reads the runs one by one: the tree doesn't follow it)
  status: state.status.length > 0 ? state.status.join(',') : undefined,
  experiment: experiment || undefined,
});

// While runs go on, the page follows them
const LIVE_INTERVAL = 15 * 1000;

// experiment: only this one and those under it
export const experimentsQuery = ({ project, state, experiment, enabled = true }) => queryOptions({
  queryKey: ['experiments', experiments_params({ project, state, experiment })],
  queryFn: async ({ signal }) => {
    const { data, headers } = await http.get('/api/v1/experiments', { params: experiments_params({ project, state, experiment }), signal });
    return { experiments: data, has_more: headers?.get('X-Has-More') === 'true' };
  },
  enabled: enabled && !!project,
  staleTime: 15 * 1000,
  placeholderData: (previous, previous_query) => previous_query?.queryKey[1]?.project === project && previous_query.queryKey[1].experiment === (experiment || undefined) ? previous : undefined,
  refetchInterval: query => query.state.data?.experiments?.some(e => e.running > 0 || e.pending > 0) ? LIVE_INTERVAL : false,
});

// What the page's filters select, but the order: GET /api/v1/runs, and what POST /api/v1/runs/delete can be asked about
export const filter_params = ({ project, experiment, state }) => ({
  ...selection_params({ project, state }),
  experiment: experiment || undefined,
  status: state.status.length > 0 ? state.status.join(',') : undefined,
  q: state.q || undefined,
});
// Every run of an experiment and of those under it, whenever it ran: all but the CI's
export const experiment_params = ({ project, experiment }) => ({ project, experiment, since_days: MAX_DAYS, origin: 'webapp,local' });

// What the server sorts by, over all the runs. The page orders the runs it loaded by the rest (names, parameters...).
export const is_sorted_by_server = sort => !!sort && (sort.key.startsWith('metrics.') || sort.key === 'started' || sort.key === 'duration');

// named by their public id, in the page's address and its links, whether or not the server hides integer ids
const as_run = run => ({ ...normalize_output(run), id: ref(run) });
const number_header = (headers, name) => headers?.get(name) ? Number(headers.get(name)) : null;

// Runs come with their batch and commit: { ...output, batch: { label, experiment, origin, user_name }, commit: {...} }
export const runs_page_size = 100;
export const runsPagesQuery = ({ project, experiment, state }) => {
  const params = {
    ...filter_params({ project, experiment, state }),
    sort: is_sorted_by_server(state.sort) ? `${state.sort.desc ? '-' : ''}${state.sort.key}` : undefined,
  };
  return infiniteQueryOptions({
    queryKey: ['runs', params],
    queryFn: async ({ signal, pageParam }) => {
      const { data, headers } = await http.get('/api/v1/runs', { params: { ...params, limit: runs_page_size, offset: pageParam }, signal });
      return {
        runs: data.map(as_run),
        has_more: headers?.get('X-Has-More') === 'true',
        // the filter only looked at the latest runs
        scanned: number_header(headers, 'X-Scanned'),
        // how many runs are older than the time window (1001: more than 1000)
        older: number_header(headers, 'X-Older'),
      };
    },
    initialPageParam: 0,
    // a page without runs never says there are more: asking again would get the same
    getNextPageParam: (last_page, pages, last_offset) => last_page.has_more && last_page.runs.length > 0 ? last_offset + last_page.runs.length : undefined,
    enabled: !!project,
    staleTime: 15 * 1000,
    // the table stays while another node or filter loads
    placeholderData: (previous, previous_query) => previous_query?.queryKey[1]?.project === project ? previous : undefined,
    refetchInterval: query => (query.state.data?.pages ?? []).some(page => page.runs.some(run => run.is_pending)) ? LIVE_INTERVAL : false,
  });
};

// Runs that start while people load more pages move the others down: those would be there twice
export const runs_of = data => [...new Map((data?.pages ?? []).flatMap(page => page.runs).map(run => [run.id, run])).values()];

// Runs of the address that the filters leave out, e.g. a link to a run older than the time window
// The server takes this many ids at once
const MAX_IDS = 200;
export const runsByIdQuery = ({ project, ids }) => queryOptions({
  queryKey: ['runs', { project, ids }],
  queryFn: async ({ signal }) => {
    const asked = new Set(ids);
    const found = [];
    for (let start = 0; start < ids.length; start += MAX_IDS) {
      const { data } = await http.get('/api/v1/runs', { params: { project, ids: ids.slice(start, start + MAX_IDS).join(','), since_days: DEFAULT_DAYS }, signal });
      // (servers from before ?ids= answer the latest runs)
      found.push(...data.map(as_run).filter(run => asked.has(run.id)));
    }
    return found;
  },
  enabled: !!project && ids.length > 0,
  staleTime: 15 * 1000,
  // the others stay while one more is asked
  placeholderData: (previous, previous_query) => previous_query?.queryKey[1]?.project === project ? previous : undefined,
  refetchInterval: query => query.state.data?.some(run => run.is_pending) ? LIVE_INTERVAL : false,
});

// What deleting runs would do, for the confirmation: { total, ids, others, ci, running, milestones, bytes... }
// target: { project, ids } or the parameters of a selection. soft: only their files
export const deletionPreviewQuery = ({ target, soft }) => queryOptions({
  queryKey: ['runs-deletion', target, soft],
  queryFn: async ({ signal }) => (await http.post('/api/v1/runs/delete', { ...target, soft, dry_run: true }, { signal })).data,
  // what people confirm is what is there now
  staleTime: 0,
  gcTime: 0,
  retry: false,
});

// Deletes runs, by a few at a time: `onProgress(done)`. Stops when `signal` is aborted. { deleted, kept, files_kept, error }
export const DELETED_AT_ONCE = 25;
export const delete_runs = async ({ project, ids, soft, onProgress, signal }) => {
  const result = { deleted: [], kept: [], files_kept: 0, error: null };
  for (let start = 0; start < ids.length && !signal?.aborted; start += DELETED_AT_ONCE) {
    try {
      const { data } = await http.post('/api/v1/runs/delete', { project, ids: ids.slice(start, start + DELETED_AT_ONCE), soft });
      result.deleted.push(...data.deleted);
      result.kept.push(...data.kept);
      result.files_kept += data.files_kept ?? 0;
    } catch (error) {
      result.error = error;
      break;
    }
    onProgress?.(Math.min(ids.length, start + DELETED_AT_ONCE));
  }
  return result;
};
