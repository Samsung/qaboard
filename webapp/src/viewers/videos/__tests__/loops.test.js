import { describe, expect, it } from 'vitest';

import { describePeriod, describeWhen, loopOf } from '../loops';

// 10 s at 25 fps
const times = Array.from({ length: 250 }, (_, i) => i / 25);

describe('describeWhen', () => {
  it('tells an instant from a period', () => {
    expect(describeWhen({ start: 74, end: 74, frame: 74 }, times)).toBe('frame 74 only');
    expect(describeWhen({ start: 38, end: 47, frame: 40 }, times)).toBe('frames 38–47 (0.4 s)');
    expect(describeWhen({ start: 38, end: 39, frame: 38 }, times)).toBe('frames 38–39 (0.08 s)');
    expect(describeWhen({ start: 0, end: 249, frame: 12 }, times)).toBe('every frame, most at 12');
  });
  it("uses the project's numbers, and does without the times", () => {
    expect(describeWhen({ start: 38, end: 47, frame: 40 }, times, { first: 1200, step: 2 })).toBe('frames 1276–1294 (0.4 s)');
    expect(describePeriod({ start: 38, end: 47 }, undefined)).toBe('frames 38–47');
  });
  it('counts the time the frames show, with variable frame rates', () => {
    expect(describePeriod({ start: 1, end: 2 }, [0, 0.1, 1.1, 2.1, 2.2])).toBe('frames 1–2 (2.0 s)');
  });
});

describe('loopOf', () => {
  const seconds = ({ start, end }) => (end - start + 1) / 25;
  it('shows a bit before and after, and never flickers', () => {
    expect(loopOf({ start: 100, end: 124, frame: 110 }, times)).toEqual({ start: 94, end: 130 });
    const instant = loopOf({ start: 100, end: 100, frame: 100 }, times);
    expect(seconds(instant)).toBe(1);
    expect(instant.start).toBeLessThan(100);
    expect(instant.end).toBeGreaterThan(100);
  });
  it('stays short, around the frame that differs most', () => {
    expect(loopOf({ start: 0, end: 249, frame: 125 }, times)).toEqual({ start: 75, end: 174 });
    // that frame is in it, also at the ends of the video
    expect(loopOf({ start: 0, end: 249, frame: 0 }, times)).toEqual({ start: 0, end: 99 });
    expect(loopOf({ start: 0, end: 249, frame: 249 }, times)).toEqual({ start: 150, end: 249 });
  });
  it('stays in the video', () => {
    expect(loopOf({ start: 0, end: 0, frame: 0 }, times)).toEqual({ start: 0, end: 24 });
    expect(loopOf({ start: 249, end: 249, frame: 249 }, times)).toEqual({ start: 225, end: 249 });
    // shorter than a loop
    expect(loopOf({ start: 2, end: 2, frame: 2 }, times.slice(0, 5))).toEqual({ start: 0, end: 4 });
    expect(loopOf({ start: 0, end: 0, frame: 0 }, [0])).toBeNull();
    expect(loopOf({ start: 0, end: 0, frame: 0 }, undefined)).toBeNull();
  });
  it('starts at a keyframe when one is close: browsers start again right away', () => {
    expect(loopOf({ start: 100, end: 124, frame: 110 }, times, [0, 85, 95])).toMatchObject({ start: 85 });
    expect(loopOf({ start: 100, end: 124, frame: 110 }, times, [0, 60])).toMatchObject({ start: 94 });
  });
});
