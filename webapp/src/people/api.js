// People's pages (/~alice, docs/design/user-pages.md): who they are (/api/v1/people/<name>), the projects they work on
// (/api/v1/people/<name>/projects), what they ran (/api/v1/batches?scope=mine&user=<name>). The server filters all
// of it to the projects the viewer reads.
import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";

import { http } from "../api/http";


// The page of someone, by user name (or the name runs were sent as, for people without an account)
export const person_url = user_name => `/~${encodeURIComponent(user_name)}`;

// Their work in a project, on the project page: their batches, else the commits they wrote. The project page keeps
// its dates, views and filters; the CI is hidden when they ran something themselves, else what they have there is
// the CI's: their service account's batches, or the CI's runs of their commits.
export const person_project_url = (user_name, { project, batches, ci_batches = 0 }) => {
  const params = new URLSearchParams({ user: user_name, view: batches + ci_batches > 0 ? 'batches' : 'commits', hide_ci: batches > 0 ? '1' : '0' });
  return `/${project.split('/').map(encodeURIComponent).join('/')}?${params}`;
};

export const personQuery = user_name => queryOptions({
  queryKey: ['people', user_name],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/people/${encodeURIComponent(user_name)}`, { signal })).data,
  // 404: nobody has this name, no need to ask again
  retry: (count, error) => error?.response?.status !== 404 && count < 2,
  staleTime: 5 * 60 * 1000,
});

export const personProjectsQuery = user_name => queryOptions({
  queryKey: ['people', user_name, 'projects'],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/people/${encodeURIComponent(user_name)}/projects`, { signal })).data,
  staleTime: 60 * 1000,
});

const batches = async (params, signal) => {
  const { data, headers } = await http.get('/api/v1/batches', { params, signal });
  // servers that don't know this endpoint answer with something else
  return { batches: Array.isArray(data) ? data : [], has_more: Array.isArray(data) && headers?.get('X-Has-More') === 'true' };
};

// Under ['batches']: what invalidates batches (a redo, a deletion...) refreshes them too
export const running_days = 14;
export const personRunningQuery = user_name => queryOptions({
  queryKey: ['batches', 'person', user_name, 'running'],
  queryFn: async ({ signal }) => (await batches({ scope: 'mine', user: user_name, status: 'pending', since_days: running_days, limit: 20 }, signal)).batches,
  staleTime: 5 * 1000,
  refetchInterval: query => query.state.data?.some(b => b.pending_outputs > 0) ? 15 * 1000 : 60 * 1000,
});

export const work_page_size = 20;
// `ci`: with the CI's batches (their token's in pipelines), else what they ran from the web app or their terminal
export const personWorkQuery = (user_name, ci) => infiniteQueryOptions({
  queryKey: ['batches', 'person', user_name, 'work', { ci }],
  queryFn: ({ signal, pageParam }) => batches({
    scope: 'mine', user: user_name, origin: ci ? undefined : 'webapp,local', metrics: 'default', limit: work_page_size, offset: pageParam,
  }, signal),
  initialPageParam: 0,
  getNextPageParam: (last_page, pages, last_offset) => last_page.has_more ? last_offset + last_page.batches.length : undefined,
  staleTime: 30 * 1000,
});
