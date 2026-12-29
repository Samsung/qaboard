/**
 * The frames OpenSeadragon's viewers get: all of them while something happens, a few per second once nothing does.
 */
import { AWAKE_MS, REST_MS, cancelFrame, requestFrame, wake } from '../frames';

// a viewer: at each frame, it looks whether something changed and asks for the next one, forever
const viewer = () => {
  const state = { frames: 0, stop: () => cancelFrame(state.id) };
  const update = () => { state.frames += 1; state.id = requestFrame(update); };
  state.id = requestFrame(update);
  return state;
};

describe('frames', () => {
  let shown;
  beforeEach(() => {
    vi.useFakeTimers();
    shown = [];
  });
  afterEach(() => shown.forEach(({ stop }) => stop()));
  const show = () => { const state = viewer(); shown.push(state); return state; };
  const frames_in = (state, ms) => {
    const before = state.frames;
    vi.advanceTimersByTime(ms);
    return state.frames - before;
  };

  test('come at the full rate while something happens, then a few times per second, without asking the browser', () => {
    wake();
    const state = show();
    expect(frames_in(state, AWAKE_MS / 2)).toBeGreaterThan(20);
    vi.advanceTimersByTime(AWAKE_MS);
    const request = vi.spyOn(window, 'requestAnimationFrame');
    expect(frames_in(state, 10 * REST_MS)).toBeLessThanOrEqual(10);
    // what nobody told us about still shows
    expect(frames_in(state, 10 * REST_MS)).toBeGreaterThanOrEqual(9);
    expect(request).not.toHaveBeenCalled();
    request.mockRestore();
  });

  test('come right away when something happens in a viewer that rests', () => {
    const state = show();
    vi.advanceTimersByTime(3 * AWAKE_MS);
    wake();
    expect(frames_in(state, 20)).toBeGreaterThanOrEqual(1);
    expect(frames_in(state, AWAKE_MS / 2)).toBeGreaterThan(20);
  });

  test('are shared: many viewers ask the browser for one', () => {
    wake();
    const request = vi.spyOn(window, 'requestAnimationFrame');
    const states = [show(), show(), show()];
    vi.advanceTimersByTime(100);
    const frames = states[0].frames;
    expect(states.map(state => state.frames)).toEqual([frames, frames, frames]);
    expect(request.mock.calls.length).toBeLessThanOrEqual(frames + 1);
    request.mockRestore();
  });

  test("stop once cancelled, also by another viewer in the same frame, and one's error doesn't stop the others", () => {
    wake();
    const report = vi.fn();
    vi.stubGlobal('reportError', report);
    const cancelled = vi.fn();
    let id;
    requestFrame(() => { cancelFrame(id); throw new Error('broken'); });
    id = requestFrame(cancelled);
    const state = show();
    vi.advanceTimersByTime(50);
    expect(cancelled).not.toHaveBeenCalled();
    expect(report).toHaveBeenCalledTimes(1);
    expect(state.frames).toBeGreaterThan(0);
    state.stop();
    expect(frames_in(state, 500)).toBe(0);
    expect(vi.getTimerCount()).toBe(0);
    vi.unstubAllGlobals();
  });
});
