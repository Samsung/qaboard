// How often what shows runs waiting or running is refreshed
import { QueryClient } from '@tanstack/react-query';

import { batchesPagesQuery, commitQuery, commitCountsQuery, commitsPagesQuery, commitsQuery, findCachedCommit, manifestQuery } from '../queries';

const minutes = 60 * 1000;
const commit = ({ pending = 1, valid = 9 } = {}) => ({
  id: 'abc', data: {}, batches: { default: { valid_outputs: valid, pending_outputs: pending, outputs: {} } },
});

let queryClient;
beforeEach(() => {
  queryClient = new QueryClient();
  vi.useFakeTimers({ toFake: ['Date'] });
});
afterEach(() => {
  queryClient.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

// The server answers `body` at `time`: when would the query be refreshed next?
const refreshAt = async (options, time, body) => {
  vi.setSystemTime(time);
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body))));
  await queryClient['initialPageParam' in options ? 'fetchInfiniteQuery' : 'fetchQuery']({ ...options, staleTime: 0 });
  return options.refetchInterval(queryClient.getQueryCache().find({ queryKey: options.queryKey }));
};

test('commits with runs waiting are refreshed every 15s, less often while nothing changes', async () => {
  const options = commitQuery({ project: 'p', id: 'abc' });
  expect(await refreshAt(options, 0, commit())).toBe(15 * 1000);
  expect(await refreshAt(options, 15 * 1000, commit())).toBe(15 * 1000);
  expect(await refreshAt(options, 1 * minutes, commit())).toBe(1 * minutes);
  expect(await refreshAt(options, 20 * minutes, commit())).toBe(5 * minutes);
  // a run ended
  expect(await refreshAt(options, 25 * minutes, commit({ valid: 10 }))).toBe(15 * 1000);
  expect(await refreshAt(options, 26 * minutes, commit({ valid: 11, pending: 0 }))).toBe(false);
});

test('big commits are refreshed less often: each refresh downloads all their outputs', async () => {
  const options = commitQuery({ project: 'p', id: 'abc' });
  expect(await refreshAt(options, 0, commit({ valid: 4000, pending: 1000 }))).toBe(75 * 1000);
  expect(await refreshAt(options, 10 * minutes, commit({ valid: 4000, pending: 1000 }))).toBe(5 * minutes);
});

test('so are lists of batches with runs waiting', async () => {
  const options = batchesPagesQuery({ project: 'p' });
  const batches = [{ id: 1, pending_outputs: 3 }];
  expect(await refreshAt(options, 0, batches)).toBe(15 * 1000);
  expect(await refreshAt(options, 3 * minutes, batches)).toBe(3 * minutes);
  expect(await refreshAt(options, 4 * minutes, [{ id: 1, pending_outputs: 0 }])).toBe(false);
});

test('so are those with a batch started from the web app whose runs did not show yet', async () => {
  const starting = { default: { valid_outputs: 0, pending_outputs: 0, outputs: {}, data: { submissions: { s1: { id: 's1', status: 'submitted', created_at: new Date(0).toISOString() } } } } };
  const options = commitQuery({ project: 'p', id: 'abc' });
  expect(await refreshAt(options, 0, { ...commit(), batches: starting })).toBe(15 * 1000);
  // `qa batch` started, and its runs ended
  const started = { default: { ...starting.default, valid_outputs: 3, data: { ...starting.default.data, commands: { s1: {} } } } };
  expect(await refreshAt(options, 1 * minutes, { ...commit(), batches: started })).toBe(false);
  const batches = batchesPagesQuery({ project: 'p' });
  expect(await refreshAt(batches, 0, [{ id: 1, pending_outputs: 0, data: { submissions: { s1: { id: 's1', status: 'submitting', created_at: new Date(0).toISOString() } } } }])).toBe(15 * 1000);
});

// Lists of commits share ['commits', project] with the counts, which are no list
test('commits are found in the lists of the cache, next to the counts', () => {
  queryClient.setQueryData(commitCountsQuery({ project: 'p' }).queryKey, { all: 3, mine: 1, without_ci: 0 });
  expect(findCachedCommit(queryClient, 'p', 'abc')).toBeUndefined();
  queryClient.setQueryData(commitsQuery({ project: 'p' }).queryKey, [commit()]);
  expect(findCachedCommit(queryClient, 'p', 'abc')?.id).toBe('abc');
});

// Lists ask for each qaboard.yaml and its metrics once: commits with the same as one before them say which one
describe('lists of commits with the same configuration', () => {
  const config = { qatools_config: { project: { name: 'p' } }, qatools_metrics: { available_metrics: { psnr: { target: 30 } }, main_metrics: ['psnr'] } };
  const list = [
    { id: 'a', data: { ...config, commit_branch: 'main' }, batches: {} },
    { id: 'b', data: { commit_branch: 'dev' }, same_config_as: 'a', batches: {} },
    // it declares a metric in its code, too
    { id: 'c', data: { metrics_definitions: { ssim: { target: 1 } } }, same_config_as: 'a', batches: {} },
    { id: 'd', data: {}, batches: {} },
  ];
  const fetched = async options => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(list))));
    const data = await queryClient['initialPageParam' in options ? 'fetchInfiniteQuery' : 'fetchQuery'](options);
    const [request] = fetch.mock.calls[0];
    expect(new URL(request.url ?? request, 'http://localhost').searchParams.get('config')).toBe('once');
    return data.pages ? data.pages[0].commits : data;
  };

  test.each([['all', commitsQuery], ['by page', commitsPagesQuery]])('they all have it: %s', async (_, query) => {
    const [a, b, c, d] = await fetched(query({ project: 'p' }));
    expect(b.data).toEqual({ ...a.data, commit_branch: 'dev' });
    expect(b).not.toHaveProperty('same_config_as');
    expect(c.data.qatools_config).toEqual(config.qatools_config);
    expect(Object.keys(c.data.qatools_metrics.available_metrics).sort()).toEqual(['psnr', 'ssim']);
    expect(Object.keys(a.data.qatools_metrics.available_metrics)).toEqual(['psnr']);
    expect(d.data).toEqual({});
  });
});

test('a search keeps the commits other lists have, so that their rows do not render again', async () => {
  const listed = async (q, commits) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(commits))));
    return (await queryClient.fetchInfiniteQuery(commitsPagesQuery({ project: 'p', q }))).pages[0].commits;
  };
  const row = (id, message) => ({ id, message, authored_datetime: '2026-01-01T00:00:00Z', data: {}, batches: {} });
  const all = await listed(undefined, [row('a', 'fix'), row('b', 'wip')]);
  const found = await listed('fix', [row('a', 'fix'), row('b', 'fix, amended')]);
  expect(found[0]).toBe(all[0]);
  expect(found[1]).toMatchObject({ id: 'b', message: 'fix, amended' });
});

// The server tags commits with an ETag: refreshes send it back, and keep what they have when it answers 304
describe('commits refreshed with their ETag', () => {
  const options = commitQuery({ project: 'p', id: 'abc' });
  const fetch_answers = (...responses) => {
    const fetch = vi.fn();
    for (const response of responses) fetch.mockResolvedValueOnce(response);
    vi.stubGlobal('fetch', fetch);
    return fetch;
  };
  const sent_etag = (fetch, call) => fetch.mock.calls[call][1].headers['If-None-Match'];
  const refresh = () => queryClient.fetchQuery({ ...options, staleTime: 0 });

  test('keep what they have when nothing changed', async () => {
    const fetch = fetch_answers(
      new Response(JSON.stringify(commit()), { headers: { ETag: 'W/"v1"' } }),
      new Response(null, { status: 304 }),
    );
    const first = await refresh();
    expect(sent_etag(fetch, 0)).toBeUndefined();
    const second = await refresh();
    expect(sent_etag(fetch, 1)).toBe('W/"v1"');
    expect(second).toBe(first);
    expect(queryClient.getQueryData(options.queryKey)).toBe(first);
  });

  test('send the latest ETag, also when structural sharing keeps the cached data', async () => {
    const fetch = fetch_answers(
      new Response(JSON.stringify(commit()), { headers: { ETag: 'W/"v1"' } }),
      // the same content, with another ETag
      new Response(JSON.stringify(commit()), { headers: { ETag: 'W/"v2"' } }),
      new Response(JSON.stringify(commit({ valid: 10 })), { headers: { ETag: 'W/"v3"' } }),
      new Response(null, { status: 304 }),
    );
    const cached = () => queryClient.getQueryData(options.queryKey);
    await refresh();
    const first = cached();
    await refresh();
    expect(sent_etag(fetch, 1)).toBe('W/"v1"');
    expect(cached()).toBe(first);
    await refresh();
    expect(sent_etag(fetch, 2)).toBe('W/"v2"');
    const changed = cached();
    expect(changed.batches.default.valid_outputs).toBe(10);
    await refresh();
    expect(sent_etag(fetch, 3)).toBe('W/"v3"');
    expect(cached()).toBe(changed);
  });

  test('download everything when the cache has other data, or no ETag', async () => {
    const fetch = fetch_answers(
      new Response(JSON.stringify(commit())),
      new Response(JSON.stringify(commit()), { headers: { ETag: 'W/"v1"' } }),
      new Response(JSON.stringify(commit({ valid: 10 }))),
    );
    await refresh();
    expect(sent_etag(fetch, 0)).toBeUndefined();
    await refresh();
    expect(sent_etag(fetch, 1)).toBeUndefined();
    // e.g. the same commit, fetched for a branch
    queryClient.setQueryData(options.queryKey, commit({ valid: 10 }));
    await refresh();
    expect(sent_etag(fetch, 2)).toBeUndefined();
  });

  test('a 304 without a cached ETag is an error', async () => {
    fetch_answers(new Response(null, { status: 304 }));
    await expect(refresh()).rejects.toThrow('304');
  });
});

describe("a finished run's manifest", () => {
  const files = '{"out.png": {"st_size": 3}}';
  // the server's answers, in order: what was asked?
  const fetchManifest = async (...answers) => {
    const fetch = vi.fn();
    for (const answer of answers) fetch.mockResolvedValueOnce(answer);
    vi.stubGlobal('fetch', fetch);
    const manifest = await queryClient.fetchQuery(manifestQuery({ id: 7, output_dir_url: '/s/run', is_running: false }));
    return [manifest, fetch.mock.calls.map(([url, { method }]) => `${method} ${url}`)];
  };

  test('is read from its folder, and listed too: it is written after the files are listed', async () => {
    expect(await fetchManifest(new Response(files))).toEqual([{ 'out.png': { st_size: 3 }, 'manifest.outputs.json': {} }, ['GET /s/run/manifest.outputs.json']]);
  });

  test('when corrupt, or missing (runs that crashed), is listed by the server, which saves nothing', async () => {
    for (const saved of [new Response('{"out.png": {"st_si'), new Response('Not found', { status: 404 })]) {
      queryClient.clear();
      expect(await fetchManifest(saved, new Response(files))).toEqual([
        { 'out.png': { st_size: 3 } },
        ['GET /s/run/manifest.outputs.json', 'GET /api/v1/output/7/manifest/'],
      ]);
    }
  });

  test('other errors are errors', async () => {
    await expect(fetchManifest(new Response('', { status: 500 }))).rejects.toThrow('500');
  });
});
