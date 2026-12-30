import { afterAll, afterEach, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { cleanup, configure } from '@testing-library/react';
import { resetTestState } from './testState';

// Blueprint loads the icons' paths asynchronously, then re-renders them, outside of act():
// load them all up front, or tests log "An update to Blueprint6.Icon inside a test was not wrapped in act(...)".
// Up front is when a test file first imports Blueprint: half of them never do, and its thousands of icon modules took
// a third of a second in each (more on a network filesystem, like some CI runners').
const with_icons = vi.hoisted(() => async importOriginal => {
  const { Icons } = await vi.importActual('@blueprintjs/icons');
  await Icons.loadAll();
  return importOriginal();
});
vi.mock('@blueprintjs/icons', with_icons);
vi.mock('@blueprintjs/core', with_icons);

// Blueprint's toasts render in a portal with timers that can fire after a test's DOM is gone
vi.mock('./toaster', () => ({ toaster: { show: vi.fn(), dismiss: vi.fn(), clear: vi.fn() } }));

// jsdom has no canvas: the tab's icon (src/routing/favicon.js) finds no 2d context and keeps the plain icon, silently
HTMLCanvasElement.prototype.getContext = () => null;

// findBy*/waitFor give up after 1 s by default. With the suite's workers on all cores (or a busy CI host), a lazy
// component's first import or a *ByRole query on a big page takes longer: tests that pass alone timed out. A wait
// returns as soon as its condition holds, so this only delays the failures. testTimeout (vite.config.js) is above it.
configure({ asyncUtilTimeout: 5000 });

// Module-level state outlives the test that changed it: reset it after each test, whatever the order (src/testState.js).
// Every zustand store goes back to its initial state. The persisted ones (src/stores/prefs.js) forget what they saved too.
vi.mock('zustand', async importOriginal => {
  const zustand = await importOriginal();
  const { resetAfterEachTest } = await import('./testState');
  const resettable = store => {
    resetAfterEachTest(() => {
      store.setState(store.getInitialState(), true);
      store.persist?.clearStorage();
    });
    return store;
  };
  // create(initializer), or create()(initializer) as prefs.js does
  const create = initializer => initializer ? resettable(zustand.create(initializer)) : init => resettable(zustand.create(init));
  return { ...zustand, create };
});
// after the hooks of the test files, and Testing Library's unmount: mounted components would re-render outside of act()
afterEach(() => {
  cleanup();
  resetTestState();
  // tests with fake timers don't have to put the real ones back
  vi.useRealTimers();
});

// Blueprint's popovers don't clear their delays when they unmount. A delay that ended just after the last test, when
// jsdom is gone but the worker isn't yet, failed the run ("window is not defined"): none outlives its test file.
const timeouts = new Set();
const { setTimeout: realSetTimeout } = globalThis;
globalThis.setTimeout = Object.assign((callback, ...args) => {
  const timeout = realSetTimeout((...values) => {
    timeouts.delete(timeout);
    callback(...values);
  }, ...args);
  timeouts.add(timeout);
  return timeout;
}, realSetTimeout);
afterAll(() => timeouts.forEach(timeout => clearTimeout(timeout)));
