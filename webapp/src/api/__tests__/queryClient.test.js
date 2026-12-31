// What browsers keep between visits, so that pages show at once (queryClient.js)
import { QueryClient, dehydrate } from '@tanstack/react-query';

import { anyBatchQuery, batchesPagesQuery, commitCountsQuery, commitsPagesQuery, commitsQuery, list_of_another_day, logged_out_user, projectQuery, setUser, userQuery } from '../queries';
import { merge_saved, persistOptions } from '../queryClient';

const { shouldDehydrateQuery } = persistOptions.dehydrateOptions;
const day = 24 * 3600 * 1000;
const project = 'group/repo';
const page = batches => ({ pages: [{ batches, has_more: false }], pageParams: [0] });
const commits_page = (...ids) => ({ pages: [{ commits: ids.map(id => ({ id })), has_more: true }], pageParams: [0] });
const dates = (from, to) => ({ from: `2026-12-${from}T00:00:00.000Z`, to: `2026-12-${to}T23:59:59.999Z` });

const is_kept = ({ queryKey }, data, updatedAt = Date.now()) => {
  const client = new QueryClient();
  client.setQueryData(queryKey, data, { updatedAt });
  return shouldDehydrateQuery(client.getQueryCache().find({ queryKey }));
};

test('whether people ran something in the projects used recently: lists of commits wait for it', () => {
  for (const query of [anyBatchQuery({ project, scope: 'mine', origin: 'webapp,local', viewer: 1 }), anyBatchQuery({ project, scope: 'mine', viewer: 1 })]) {
    expect(is_kept(query, page([{ id: 1 }]))).toBe(true);
    expect(is_kept(query, page([{ id: 1 }]), Date.now() - 4 * day)).toBe(false);
    expect(is_kept(query, page([]))).toBe(true);
  }
  // the project's home would send people to its runs, although the CI sent results since
  expect(is_kept(anyBatchQuery({ project, origin: 'ci' }), page([]))).toBe(false);
});

test('the projects used recently, with their lists', () => {
  expect(is_kept(projectQuery(project), { id: project })).toBe(true);
  expect(is_kept(projectQuery(project), { id: project }, Date.now() - 4 * day)).toBe(false);
  expect(is_kept(batchesPagesQuery({ project }), page([{ id: 1 }]))).toBe(true);
  expect(is_kept(commitsPagesQuery({ project }), commits_page('a'))).toBe(true);
  expect(is_kept(commitsPagesQuery({ project }), commits_page('a'), Date.now() - 4 * day)).toBe(false);
  expect(is_kept(commitsQuery({ project, branch: 'main', limit: 1 }), [{ id: 'a' }])).toBe(true);
  expect(is_kept(commitCountsQuery({ project }), { all: 0 })).toBe(true);
});

test('not empty lists, searches, runs, nor very long lists', () => {
  expect(is_kept(commitsPagesQuery({ project }), commits_page())).toBe(false);
  expect(is_kept(batchesPagesQuery({ project }), page([]))).toBe(false);
  expect(is_kept(commitsPagesQuery({ project, q: 'fix' }), commits_page('a'))).toBe(false);
  expect(is_kept(commitsQuery({ project, with_outputs: true }), [{ id: 'a' }])).toBe(false);
  expect(is_kept(commitsPagesQuery({ project }), commits_page(...Array(101).keys()))).toBe(false);
});

describe('what several tabs save', () => {
  const list = branch => commitsPagesQuery({ project, branch }).queryKey;
  const saved_by = (user_id, lists) => {
    const client = new QueryClient();
    client.setQueryData(userQuery.queryKey, { user_id });
    lists.forEach(([queryKey, data, updatedAt]) => client.setQueryData(queryKey, data, { updatedAt }));
    return { buster: '3', timestamp: Date.now(), clientState: dehydrate(client) };
  };
  const branches = saved => saved.clientState.queries.filter(q => q.queryKey[0] === 'commits').map(q => q.queryKey[2].branch);
  const nowhere = () => false;

  test("a tab keeps the other tabs' lists", () => {
    const saved = merge_saved(saved_by(1, [[list('a'), commits_page('1')]]), saved_by(1, [[list('b'), commits_page('2')]]), nowhere);
    expect(branches(saved)).toEqual(['b', 'a']);
  });
  test("not those of another user, nor those it has and doesn't keep anymore", () => {
    const other = saved_by(1, [[list('a'), commits_page('1')]]);
    expect(branches(merge_saved(other, saved_by(2, []), nowhere))).toEqual([]);
    expect(branches(merge_saved(other, saved_by(null, []), nowhere))).toEqual([]);
    expect(branches(merge_saved(other, saved_by(1, []), () => true))).toEqual([]);
    expect(branches(merge_saved({ ...other, buster: '2' }, saved_by(1, []), nowhere))).toEqual([]);
    // saved as text by an older version
    expect(branches(merge_saved(JSON.stringify(other), saved_by(1, []), nowhere))).toEqual([]);
  });
  test('the latest lists only, and their first page', () => {
    const now = Date.now();
    const many = Array.from({ length: 40 }, (_, i) => [list(`b${i}`), commits_page('1'), now - i * 1000]);
    const saved = merge_saved(undefined, saved_by(1, many), nowhere);
    expect(branches(saved)).toEqual(Array.from({ length: 30 }, (_, i) => `b${i}`));
    const pages = { pages: [...commits_page('1').pages, ...commits_page('2').pages], pageParams: [0, 1] };
    const first = merge_saved(undefined, saved_by(1, [[list('a'), pages]]), nowhere).clientState.queries.find(q => q.queryKey[0] === 'commits');
    expect(first.state.data).toEqual(commits_page('1'));
  });
  test('what they save can be copied to IndexedDB while requests are tried again', () => {
    const saved = saved_by(1, [[list('a'), commits_page('1')]]);
    saved.clientState.queries[1].state.fetchFailureReason = Object.assign(new Error('500'), { config: { transform: () => {} } });
    expect(() => structuredClone(merge_saved(undefined, saved, nowhere))).not.toThrow();
  });
});

test("until today's list is there: the latest from another day, not of other dates or filters", () => {
  const client = new QueryClient();
  const today = commitsPagesQuery({ project, scope: 'mine', ...dates(26, 29) }).queryKey;
  const add = (filters, data, updatedAt) => client.setQueryData(commitsPagesQuery({ project, ...filters }).queryKey, data, { updatedAt });
  add({ scope: 'mine', ...dates('01', 29) }, commits_page('long'));
  add({ ...dates(25, 28) }, commits_page('everyone'));
  add({ scope: 'mine', project: 'group/other', ...dates(25, 28) }, commits_page('other'));
  expect(list_of_another_day(client, today)).toBe(undefined);
  add({ scope: 'mine', ...dates(24, 27) }, commits_page('two days ago'), 1000);
  add({ scope: 'mine', ...dates(25, 28) }, commits_page('yesterday'), 2000);
  expect(list_of_another_day(client, today)).toEqual(commits_page('yesterday'));
});

test('signing in or out forgets the projects and lists of the account before', () => {
  const client = new QueryClient();
  client.setQueryData(userQuery.queryKey, { user_id: 1, is_logged: true });
  client.setQueryData(projectQuery(project).queryKey, { id: project });
  client.setQueryData(commitsPagesQuery({ project }).queryKey, commits_page('a'));
  client.setQueryData(batchesPagesQuery({ project }).queryKey, page([{ id: 1 }]));
  setUser(client, logged_out_user);
  expect(client.getQueryCache().getAll().map(query => query.queryKey)).toEqual([['me']]);
});
