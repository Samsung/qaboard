/**
 * What people mark is kept, and sent again, while the server doesn't answer.
 * Run with: cd webapp && npm test -- keepTrying
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { HttpError } from '../../api/http';
import { keep_trying, try_now, useUnsavedStore } from '../keepTrying';
import { useInputAnnotations } from '../useAnnotations';

const failure = status => new HttpError({ status, statusText: '', data: { error: 'Restarting.' }, headers: new Headers() });
const closing = () => {
  const event = new Event('beforeunload', { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
};

afterEach(() => vi.unstubAllGlobals());

test('tries again later, or now; says why, and that closing the page would lose something', async () => {
  vi.useFakeTimers();
  const answers = [failure(502), failure(500), new TypeError('Failed to fetch')];
  const task = vi.fn(async () => { if (answers.length) throw answers.shift(); return 'saved'; });
  const saved = keep_trying(task);
  await vi.advanceTimersByTimeAsync(0);
  expect(useUnsavedStore.getState()).toEqual({ waiting: 1, why: 'Restarting.' });
  expect(closing()).toBe(true);
  await vi.advanceTimersByTimeAsync(1000);
  expect(task).toHaveBeenCalledTimes(2);
  try_now();
  await vi.advanceTimersByTimeAsync(0);
  expect(useUnsavedStore.getState().why).toBe("QA-Board doesn't answer.");
  window.dispatchEvent(new Event('online'));
  expect(await saved).toBe('saved');
  // the first try, then the others, that check what the first ones did
  expect(task.mock.calls).toEqual([[false], [true], [true], [true]]);
  expect(useUnsavedStore.getState()).toEqual({ waiting: 0, why: '' });
  expect(closing()).toBe(false);
});

test("what's refused isn't tried again", async () => {
  const task = vi.fn(async () => { throw failure(403); });
  await expect(keep_trying(task)).rejects.toThrow('403');
  expect(task).toHaveBeenCalledOnce();
  expect(useUnsavedStore.getState().waiting).toBe(0);
});

test('a region drawn stays, with its label; it is not made twice when only the answer was lost', async () => {
  const annotations = [];
  let down = true;
  const answer = (method, body) => {
    if (method === 'POST') annotations.push({ id: 100 + annotations.length, set_id: 2, input_id: 5, labels: [], version: 1, can_edit: true, created_by: { id: 1 }, ...body });
    if (method === 'PATCH') Object.assign(annotations[0], { labels: body.labels, version: 2 });
    return method === 'GET' ? { annotations, sets: [], image_width: null, image_height: null } : annotations.at(-1);
  };
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const method = init.method ?? 'GET';
    const data = answer(method, init.body ? JSON.parse(init.body) : undefined);
    // the server did it, then the proxy gave up
    if (down && method !== 'GET') return new Response('<html>Bad gateway</html>', { status: 502 });
    return new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } });
  }));
  const client = new QueryClient();
  const { result } = renderHook(() => useInputAnnotations('p', 5, { user: { id: 1 } }), { wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> });
  await waitFor(() => expect(result.current.isPending).toBe(false));
  let id;
  act(() => { ({ id } = result.current.create({ group: 2, x: 1, y: 2, w: 3, h: 4, image_width: 10, image_height: 10, labels: [] })); });
  act(() => { result.current.update(id, { labels: ['car'] }); });
  await waitFor(() => expect(useUnsavedStore.getState().waiting).toBe(1));
  expect(result.current.annotations).toMatchObject([{ x: 1, labels: ['car'] }]);
  expect(result.current.saving).toBe(true);
  down = false;
  act(() => try_now());
  await waitFor(() => expect(result.current.saving).toBe(false));
  expect(annotations).toMatchObject([{ id: 100, labels: ['car'] }]);
  expect(result.current.annotations).toMatchObject([{ id: 100, labels: ['car'] }]);
});
