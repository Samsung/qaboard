import {
  assignLanes, barBox, drawInterval, edgeSpeed, fitInterval, fitTime, isDuring, lastTime, moveBoundary, moveInterval,
  nextTo, pickAt, pixelStep, resizeInterval, snapPoints, stepInterval, touching, windowAround, windowFollowing, windowWith,
} from '../intervals';
import { formatLength, shortRange, timeTicks } from '../time';

const limits = { duration: 10 };
// 25 fps
const frames = { at: t => Math.floor(t * 25 + 1e-3) / 25, next: t => (Math.floor(t * 25 + 1e-3) + 1) / 25 };
const in_video = { duration: 10, frames };

describe('intervals', () => {
  it('stay in the file, on frames, and have some length', () => {
    expect(fitInterval({ start: -1, end: 2 }, limits)).toEqual({ start: 0, end: 2 });
    expect(fitInterval({ start: 3, end: 2 }, limits)).toEqual({ start: 2, end: 3 });
    expect(fitInterval({ start: 2, end: 2 }, limits)).toEqual({ start: 2, end: 2.001 });
    expect(fitInterval({ start: 2, end: 2 }, limits, 'end')).toEqual({ start: 1.999, end: 2 });
    expect(fitInterval({ start: 10, end: 10 }, limits)).toEqual({ start: 9.999, end: 10 });
    // microseconds
    expect(fitInterval({ start: 1.00000004, end: 2 }, limits).start).toBe(1);
    expect(fitInterval({ start: 1.03, end: 1.05 }, in_video)).toEqual({ start: 1.04, end: 1.08 });
    expect(fitInterval({ start: 1, end: 1 }, in_video)).toEqual({ start: 1, end: 1.04 });
    expect(fitInterval({ start: 10, end: 10 }, in_video)).toEqual({ start: 9.96, end: 10 });
  });

  it('are there from their start, without their end', () => {
    const region = { start: 1, end: 1.04 };
    expect([0.99, 1, 1.02, 1.04].map(t => isDuring(region, t))).toEqual([false, true, true, false]);
    // frames' timestamps are rounded
    expect(isDuring(region, 0.99995)).toBe(true);
    expect(isDuring({}, 5)).toBe(true);
  });

  it('are drawn in any direction, attracted to what is close', () => {
    expect(drawInterval(4, 2, limits)).toEqual({ start: 2, end: 4, point: null });
    expect(drawInterval(2, 3.95, limits, { points: [4], distance: 0.1 })).toEqual({ start: 2, end: 4, point: 4 });
    expect(drawInterval(2, 3.8, limits, { points: [4], distance: 0.1 })).toEqual({ start: 2, end: 3.8, point: null });
  });

  it('move as a whole, and stop at the ends of the file', () => {
    expect(moveInterval({ start: 1, end: 3 }, 2, limits)).toMatchObject({ start: 3, end: 5 });
    expect(moveInterval({ start: 1, end: 3 }, -5, limits)).toMatchObject({ start: 0, end: 2 });
    expect(moveInterval({ start: 1, end: 3 }, 20, limits)).toMatchObject({ start: 8, end: 10 });
    // the closest of its ends goes to the point
    expect(moveInterval({ start: 1, end: 3 }, 0.95, limits, { points: [4], distance: 0.1 })).toEqual({ start: 2, end: 4, point: 4 });
    expect(moveInterval({ start: 1, end: 1.4 }, 0.03, in_video)).toMatchObject({ start: 1.04, end: 1.44 });
  });

  it('are trimmed, also past the other end', () => {
    expect(resizeInterval({ start: 1, end: 3 }, 'end', 5, limits)).toMatchObject({ start: 1, end: 5 });
    expect(resizeInterval({ start: 1, end: 3 }, 'start', 4, limits)).toMatchObject({ start: 3, end: 4 });
    expect(resizeInterval({ start: 1, end: 3 }, 'end', 1, limits)).toMatchObject({ start: 1, end: 1.001 });
    expect(resizeInterval({ start: 1, end: 3 }, 'start', 3, in_video)).toMatchObject({ start: 2.96, end: 3 });
  });

  it('that touch can share the end that moves', () => {
    const [a, b] = [{ id: 1, start: 1, end: 3 }, { id: 2, start: 3, end: 5 }];
    expect(touching([a, b], a, 'end')).toBe(b);
    expect(touching([a, b], a, 'start')).toBe(null);
    expect(moveBoundary(a, b, 'end', 4, limits).intervals).toMatchObject([{ id: 1, start: 1, end: 4 }, { id: 2, start: 4, end: 5 }]);
    expect(moveBoundary(b, a, 'start', 2, limits).intervals).toMatchObject([{ id: 2, start: 2, end: 5 }, { id: 1, start: 1, end: 2 }]);
    // neither disappears
    expect(moveBoundary(a, b, 'end', 9, limits).intervals).toMatchObject([{ end: 4.999 }, { start: 4.999 }]);
  });

  it('are attracted to the others, the file and the playhead, not to themselves', () => {
    expect(snapPoints([{ id: 1, start: 1, end: 2 }, { id: 2, start: 3, end: 4 }, { id: 3 }], { except: 1, duration: 10, others: [5, null] })).toEqual([0, 10, 5, 3, 4]);
  });

  it('are copied where there is room', () => {
    expect(nextTo({ start: 1, end: 3 }, limits)).toEqual({ start: 3, end: 5 });
    expect(nextTo({ start: 7, end: 9 }, limits)).toEqual({ start: 5, end: 7 });
    expect(nextTo({ start: 1, end: 9 }, limits)).toEqual({ start: 1, end: 9 });
  });

  it('are gone through as they start, around the ends', () => {
    const regions = [{ id: 'b', start: 3, end: 4 }, { id: 'a', start: 1, end: 2 }, { id: 'whole' }, { id: 'long', start: 1, end: 5 }];
    const from = id => stepInterval(regions, id, 1).id;
    expect(['whole', 'long', 'a', 'b'].map(from)).toEqual(['a', 'b', 'long', 'whole']);
    // at the same time: in the order of the app's list
    expect(from('a')).toBe('long');
    expect(stepInterval(regions, 'whole', -1).id).toBe('b');
    expect(stepInterval(regions, null, 1, 2).id).toBe('b');
    expect(stepInterval(regions, null, -1, 3.5).id).toBe('b');
    expect(stepInterval([], null, 1)).toBe(null);
  });

  it('that overlap are picked in turn, the shortest first', () => {
    const regions = [{ id: 1, start: 0, end: 9 }, { id: 2, start: 2, end: 4 }];
    expect(pickAt(regions, 3, null).id).toBe(2);
    expect(pickAt(regions, 3, 2).id).toBe(1);
    expect(pickAt(regions, 3, 1).id).toBe(2);
    expect(pickAt(regions, 9.5, null)).toBe(null);
  });
});

describe('lanes', () => {
  const [a, b, c] = [{ id: 'a', start: 0, end: 3 }, { id: 'b', start: 2, end: 5 }, { id: 'c', start: 3, end: 4 }];

  it('are as few as needed', () => {
    expect(assignLanes([a, b, c, { id: 'whole' }])).toMatchObject({ of: { a: 0, b: 1, c: 0 }, count: 2 });
    expect(assignLanes([])).toMatchObject({ count: 0 });
  });

  it("don't change for the others when one changes", () => {
    const before = assignLanes([a, b, c]);
    // a goes away from over b: b stays
    expect(assignLanes([{ ...a, start: 7, end: 8 }, b, c], before).of).toEqual({ a: 0, b: 1, c: 0 });
    // empty lanes go
    expect(assignLanes([b], before)).toMatchObject({ of: { b: 0 }, count: 1 });
    // it keeps its lane while there's room in it
    expect(assignLanes([a, { ...b, start: 6, end: 7 }, c], before).of.b).toBe(1);
  });

  it('stay when a region just made gets the id it is saved with', () => {
    const late = { start: 6, end: 7 };
    const before = assignLanes([a, b, { id: 'new-1', ...late }]);
    before.parts[0].of['new-1'] = 1;
    expect(assignLanes([a, b, { id: 12, ...late }], before).of).toEqual({ a: 0, b: 1, 12: 1 });
  });
});

it("are first for those people can edit: the others are in lanes of their own", () => {
  const theirs = [{ id: 'x', start: 0, end: 9, readOnly: true }, { id: 'y', start: 6, end: 7, readOnly: true }];
  const mine = [{ id: 'a', start: 1, end: 2 }, { id: 'b', start: 1.5, end: 3 }];
  const before = assignLanes([...theirs, ...mine]);
  expect(before).toMatchObject({ of: { a: 0, b: 1, x: 2, y: 3 }, count: 4 });
  expect(assignLanes([...theirs, mine[0]], before)).toMatchObject({ of: { a: 0, x: 1, y: 2 }, count: 3 });
});

describe('times', () => {
  it('are never after the end of the file, even rounded', () => {
    const duration = 5.0166666;
    expect(lastTime(duration)).toBe(5.016666);
    expect(lastTime(20)).toBe(20);
    expect(fitInterval({ start: 5, end: 9 }, { duration })).toEqual({ start: 5, end: 5.016666 });
    expect(moveInterval({ start: 1, end: 2 }, 10, { duration }).end).toBeLessThanOrEqual(duration);
    expect(fitTime(9, { duration })).toBe(5.016666);
    expect(fitTime(-1, { duration })).toBe(0);
  });

  it('that people type are the closest start of a frame', () => {
    const starts = [0, 0.1, 0.35, 0.4];
    const frames = { at: t => starts.findLast(start => start <= t + 1e-4) ?? 0, next: t => starts.find(start => start > t + 1e-4) ?? 0.5 };
    const fit = t => fitTime(t, { duration: 0.5, frames });
    expect([0.11, 0.3, 0.349, 0.5, 2].map(fit)).toEqual([0.1, 0.35, 0.35, 0.5, 0.5]);
  });
});

describe('arrow keys', () => {
  it('move by about a pixel, a round number', () => {
    expect([0.0207, 0.0104, 0.0009, 0.004, 0.08].map(pixelStep).map(step => Number(step.toPrecision(3)))).toEqual([0.02, 0.01, 0.001, 0.005, 0.1]);
    expect(pixelStep(1e-9)).toBe(1e-6);
  });

  it('take the window along, always as wide', () => {
    const shown = { start: 2, end: 4 };
    expect(windowFollowing({ start: 2.5, end: 3 }, shown, 10, 'end')).toBe(shown);
    const after = windowFollowing({ start: 3.5, end: 4.1 }, shown, 10, 'end');
    expect(after.end - after.start).toBeCloseTo(2);
    expect(after.end).toBeCloseTo(4.26);
    // longer than the window: the end that moves
    const long = windowFollowing({ start: 1, end: 6 }, shown, 10, 'end');
    expect(long.end - long.start).toBeCloseTo(2);
    expect(long.end).toBeCloseTo(6.16);
  });
});

describe('the window', () => {
  it('shows short intervals, and says when they are cut', () => {
    expect(barBox({ start: 2, end: 4 }, { start: 0, end: 10 }, 1000)).toEqual({ left: 200, width: 200, start_cut: false, end_cut: false });
    expect(barBox({ start: 2, end: 2.001 }, { start: 0, end: 10 }, 1000).width).toBe(4);
    expect(barBox({ start: 9.999, end: 10 }, { start: 0, end: 10 }, 1000)).toMatchObject({ left: 996, width: 4 });
    expect(barBox({ start: 1, end: 9 }, { start: 2, end: 4 }, 100)).toEqual({ left: 0, width: 100, start_cut: true, end_cut: true });
    expect(barBox({ start: 1, end: 2 }, { start: 2, end: 4 }, 100)).toBe(null);
  });

  it('moves near its ends during drags, and to see an interval', () => {
    expect(edgeSpeed(500, 0, 1000)).toBeCloseTo(0);
    expect(edgeSpeed(5, 0, 1000)).toBeLessThan(0);
    expect(edgeSpeed(995, 0, 1000)).toBeGreaterThan(0);
    expect(windowWith({ start: 2, end: 3 }, { start: 1, end: 5 }, 10)).toEqual({ start: 1, end: 5 });
    const moved = windowWith({ start: 7, end: 8 }, { start: 1, end: 5 }, 10);
    expect(moved.start).toBeCloseTo(4.32);
    expect(moved.end).toBeCloseTo(8.32);
    expect(windowAround({ start: 1, end: 3 }, 10)).toEqual({ start: 0, end: 4 });
  });

  it('has ticks at round times', () => {
    expect(timeTicks(0, 10, 900).map(tick => tick.label)).toEqual(['0:00', '0:01', '0:02', '0:03', '0:04', '0:05', '0:06', '0:07', '0:08', '0:09', '0:10']);
    expect(timeTicks(0, 0, 900)).toEqual([]);
  });

  it('writes times like everywhere else', () => {
    expect(shortRange({ start: 12.4, end: 75 })).toBe('0:12.4–1:15');
    expect([0.035, 1.8, 125.5].map(formatLength)).toEqual(['35 ms', '1.8 s', '2:05.5']);
  });
});
