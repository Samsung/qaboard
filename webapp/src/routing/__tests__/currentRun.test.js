// The run people are on: the URL, and going from one run to the next
import { act, renderHook } from '@testing-library/react';

import { closeRun, moveCursor, openRun, run_after, stepRun, useCurrentRun, useCurrentRunStore, useShownRuns, write_delay } from '../currentRun';
import { history } from '../router';

const [a, b, c] = ['a', 'b', 'c'].map(letter => letter.repeat(16));
const page = '/group/repo/commit/1234';
const in_url = () => new URLSearchParams(window.location.search).get('run');
const later = () => act(() => vi.advanceTimersByTime(write_delay));

beforeEach(() => {
  vi.useFakeTimers();
  history.push(`${page}?selected_views=metrics-diff`);
});

test('the next and previous runs, in the order shown', () => {
  const shown = [a, b, c];
  expect(run_after(shown, a, 1)).toBe(b);
  expect(run_after(shown, b, -1)).toBe(a);
  expect(run_after(shown, c, 1)).toBe(null);
  expect(run_after(shown, a, -1)).toBe(null);
  // a run that a filter hides since: back in the list
  expect(run_after([a, c], b, 1)).toBe(a);
  expect(run_after([a, c], b, -1)).toBe(c);
  expect(run_after([], b, 1)).toBe(null);
});

test('steps through the runs a view shows', () => {
  const { result, unmount } = renderHook(() => {
    useShownRuns([a, b, c].slice());
    return useCurrentRun();
  });
  expect(result.current).toMatchObject({ run: null, index: -1 });
  act(() => openRun(a));
  expect(result.current).toMatchObject({ run: a, index: 0, previous: null, next: b });
  act(() => stepRun(1));
  act(() => stepRun(1));
  act(() => stepRun(1));
  expect(result.current).toMatchObject({ run: c, index: 2, previous: b, next: null });
  act(() => closeRun());
  expect(result.current.run).toBe(null);
  // the keyboard starts again from there
  expect(useCurrentRunStore.getState().cursor).toBe(c);
  act(() => moveCursor(-1));
  expect(useCurrentRunStore.getState()).toMatchObject({ run: null, cursor: b });
  unmount();
  expect(useCurrentRunStore.getState().shown).toBe(null);
});

test("a view that says which runs it shows wins over the batch's", () => {
  const batch = [a, b, c], shown = [c, a];
  renderHook(() => useShownRuns(batch, { batch: true }));
  const view = renderHook(({ runs }) => useShownRuns(runs), { initialProps: { runs: null } });
  const { result } = renderHook(() => useCurrentRun());
  expect(result.current.shown).toBe(batch);
  view.rerender({ runs: shown });
  expect(result.current.shown).toBe(shown);
  view.unmount();
  expect(result.current.shown).toBe(batch);
});

test('the URL says which run it is once people pause, without adding to the history', () => {
  const push = vi.spyOn(history, 'push'), replace = vi.spyOn(history, 'replace');
  for (const run of [a, b, c]) openRun(run);
  expect(in_url()).toBe(null);
  later();
  expect(in_url()).toBe(c);
  expect(window.location.search).toContain('selected_views=metrics-diff');
  expect(push).not.toHaveBeenCalled();
  expect(replace).toHaveBeenCalledTimes(1);
  closeRun();
  later();
  expect(in_url()).toBe(null);
});

test('links, and the back button', () => {
  history.push(`${page}?run=${b}`);
  expect(useCurrentRunStore.getState().run).toBe(b);
  // links can have integer ids
  history.push(`${page}?run=12`);
  expect(useCurrentRunStore.getState().run).toBe(12);
  history.push(`${page}?run=not-an-id`);
  expect(useCurrentRunStore.getState().run).toBe(null);
});

test('other changes to the URL keep the run people just went to; other pages forget it', () => {
  history.push(`${page}?run=${a}`);
  openRun(b);
  history.replace(`${page}?run=${a}&filter=night`);
  expect(useCurrentRunStore.getState().run).toBe(b);
  later();
  expect(in_url()).toBe(b);
  expect(window.location.search).toContain('filter=night');

  openRun(c);
  history.push('/group/repo/commit/5678');
  expect(useCurrentRunStore.getState().run).toBe(null);
  later();
  expect(in_url()).toBe(null);
});
