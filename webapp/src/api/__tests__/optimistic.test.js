/**
 * Tests for the edits that show before the server answers.
 * Run with: cd webapp && npx vitest run src/api
 */
import { QueryClient, QueryObserver } from '@tanstack/react-query';

import { optimistic } from '../optimistic';
import { HttpError } from '../http';
import { toaster } from '../../toaster';

const queryKey = ['things', 'p'];
let queryClient;
const { show } = toaster; // a mock, see setupTests.js
beforeEach(() => {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  show.mockClear();
});
afterEach(() => queryClient.clear());

const data = () => queryClient.getQueryData(queryKey);
const refused = new HttpError({ status: 500, data: { error: 'The database is down' } });

// Sets fields of the cached object. `answer` and `fail` end the request
const edit = (fields, options = {}) => {
  let answer, fail;
  const response = new Promise((resolve, reject) => { answer = resolve; fail = () => reject(refused); });
  const send = vi.fn(() => response);
  const done = optimistic(queryClient, {
    edits: [{ queryKey, change: (thing, saved) => ({ ...thing, ...fields, ...saved }) }], send, what: 'save it', ...options,
  });
  // some tests only look at it later
  done.catch(() => {});
  return { done, answer, fail, send };
};
const sent = ({ send }) => vi.waitFor(() => expect(send).toHaveBeenCalled());

test('shows the edit at once, then what the server answered, and refetches', async () => {
  queryClient.setQueryData(queryKey, { name: 'a', version: 1 });
  const rename = edit({ name: 'b' });
  await sent(rename);
  expect(data()).toEqual({ name: 'b', version: 1 });
  rename.answer({ name: 'b', version: 2 });
  expect(await rename.done).toEqual({ name: 'b', version: 2 });
  expect(data()).toEqual({ name: 'b', version: 2 });
  expect(queryClient.getQueryState(queryKey).isInvalidated).toBe(true);
  expect(show).not.toHaveBeenCalled();
});

test('takes the edit back when it fails, says why, and throws', async () => {
  queryClient.setQueryData(queryKey, { name: 'a' });
  const rename = edit({ name: 'b' });
  await sent(rename);
  rename.fail();
  await expect(rename.done).rejects.toBe(refused);
  expect(data()).toEqual({ name: 'a' });
  expect(show).toHaveBeenCalledTimes(1);
  expect(show.mock.calls[0][0].message).toBe('Could not save it: The database is down');
});

test('two edits, the first fails: the second one stays', async () => {
  queryClient.setQueryData(queryKey, { name: 'a', notes: '' });
  const rename = edit({ name: 'b' });
  const describe_it = edit({ notes: 'fast' });
  await sent(describe_it);
  expect(data()).toEqual({ name: 'b', notes: 'fast' });
  rename.fail();
  await expect(rename.done).rejects.toBe(refused);
  expect(data()).toEqual({ name: 'a', notes: 'fast' });
  // the server is still to hear about the second one: a refetch now could answer without it
  expect(queryClient.getQueryState(queryKey).isInvalidated).toBe(false);
  describe_it.answer();
  await describe_it.done;
  expect(data()).toEqual({ name: 'a', notes: 'fast' });
  expect(queryClient.getQueryState(queryKey).isInvalidated).toBe(true);
});

test('two edits of the same thing: the last one shows, and what fails goes back to before both', async () => {
  queryClient.setQueryData(queryKey, { favorite: false, name: 'a' });
  const add = edit({ favorite: true });
  const remove = edit({ favorite: false });
  const rename = edit({ name: 'b' });
  await sent(rename);
  // answered in another order: the first one's answer doesn't undo the second
  remove.answer({ favorite: false, name: 'a' });
  await remove.done;
  expect(data()).toEqual({ favorite: false, name: 'b' });
  add.answer({ favorite: true, name: 'a' });
  await add.done;
  expect(data()).toEqual({ favorite: false, name: 'b' });
  rename.fail();
  await expect(rename.done).rejects.toBe(refused);
  expect(data()).toEqual({ favorite: false, name: 'a' });

  const again = [edit({ name: 'c' }), edit({ name: 'd' })];
  await sent(again[1]);
  for (const { fail } of again) fail();
  await Promise.allSettled(again.map(e => e.done));
  expect(data()).toEqual({ favorite: false, name: 'a' });
});

test("a refetch on its way doesn't bring the old value back", async () => {
  const answers = [];
  const queryFn = vi.fn(() => new Promise(resolve => answers.push(resolve)));
  queryClient.setQueryData(queryKey, { name: 'a' });
  const unsubscribe = new QueryObserver(queryClient, { queryKey, queryFn, staleTime: Infinity }).subscribe(() => {});
  queryClient.invalidateQueries({ queryKey });
  await vi.waitFor(() => expect(queryFn).toHaveBeenCalledTimes(1));
  const rename = edit({ name: 'b' });
  await sent(rename);
  answers[0]({ name: 'a' });
  await Promise.resolve();
  expect(data()).toEqual({ name: 'b' });
  rename.answer();
  await rename.done;
  // the one we stopped is made again
  await vi.waitFor(() => expect(queryFn).toHaveBeenCalledTimes(2));
  answers[1]({ name: 'b', by: 'the server' });
  await vi.waitFor(() => expect(data()).toEqual({ name: 'b', by: 'the server' }));
  unsubscribe();
});

test('what changed the cache meanwhile stays when the edit fails', async () => {
  queryClient.setQueryData(queryKey, { name: 'a', size: 1 });
  const rename = edit({ name: 'b' });
  await sent(rename);
  queryClient.setQueryData(queryKey, { name: 'z', size: 2 });
  const resize = edit({ size: 3 });
  await sent(resize);
  expect(data()).toEqual({ name: 'b', size: 3 });
  rename.fail();
  await expect(rename.done).rejects.toBe(refused);
  expect(data()).toEqual({ name: 'z', size: 3 });
});

test('nothing in the cache: the request is sent, and the first load goes on', async () => {
  let load;
  const loading = queryClient.fetchQuery({ queryKey, queryFn: () => new Promise(resolve => { load = resolve; }) });
  const change = vi.fn();
  const rename = edit({}, { edits: [{ queryKey, change }] });
  await sent(rename);
  load({ name: 'b' });
  expect(await loading).toEqual({ name: 'b' });
  rename.answer('saved');
  expect(await rename.done).toBe('saved');
  expect(change).not.toHaveBeenCalled();

  // emptied before the server answers, e.g. people signed out: the data doesn't come back
  const last = edit({ name: 'c' });
  await sent(last);
  queryClient.clear();
  last.fail();
  await expect(last.done).rejects.toBe(refused);
  expect(data()).toBeUndefined();
});
