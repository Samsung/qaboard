// A tile grows into the run pane, and back (transition.js). In a real browser: e2e/layouts.spec.js
import { useCurrentRunStore } from '../../../routing/currentRun';
import { grow_from_tile, shrink_to_tile } from '../transition';

const setRun = run => useCurrentRunStore.setState({ run });
const cover = () => document.querySelector('[data-run-cover]');
let transitions;
beforeEach(() => {
  document.body.innerHTML = '<div data-runs-layout="tiles"><li data-run="a"><div data-run-cover></div></li></div><aside id="run-pane"></aside>';
  cover().getBoundingClientRect = () => ({ top: 100, bottom: 200 });
  transitions = [];
  document.startViewTransition = vi.fn(update => {
    const transition = { named: document.querySelector('[style*="view-transition-name: qa-run"]') };
    update();
    transitions.push(transition);
    return Object.assign(transition, { ready: Promise.resolve(), finished: new Promise(resolve => { transition.finish = resolve; }) });
  });
  setRun(null);
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete document.startViewTransition;
  document.body.innerHTML = '';
  delete document.documentElement.dataset.runTransition;
});

it('opens from the tile, and goes back to it', async () => {
  const open = vi.fn(() => setRun('a'));
  grow_from_tile('a', open);
  expect(open).toHaveBeenCalledTimes(1);
  expect(document.startViewTransition).toHaveBeenCalledTimes(1);
  shrink_to_tile(() => setRun(null));
  expect(document.startViewTransition).toHaveBeenCalledTimes(2);
  // the first one ends: the second still needs its styles
  transitions[0].finish();
  await Promise.resolve();
  expect(document.documentElement.dataset.runTransition).toBe('');
  transitions[1].finish();
  await vi.waitFor(() => expect(document.documentElement.dataset.runTransition).toBeUndefined());
});

it.each([
  ['the browser has no transitions', () => { delete document.startViewTransition; }],
  ['people prefer less motion', () => { vi.stubGlobal('matchMedia', () => ({ matches: true })); }],
  ['another run is open: people step through them', () => setRun('b')],
  ['the tile is out of the screen', () => { cover().getBoundingClientRect = () => ({ top: -300, bottom: -200 }); }],
  ['the runs are not tiles', () => { document.querySelector('[data-runs-layout]').dataset.runsLayout = 'rows'; }],
])('opens at once when %s', (_why, given) => {
  const { startViewTransition } = document;
  given();
  const open = vi.fn();
  grow_from_tile('a', open);
  expect(open).toHaveBeenCalledTimes(1);
  expect(startViewTransition).not.toHaveBeenCalled();
});
