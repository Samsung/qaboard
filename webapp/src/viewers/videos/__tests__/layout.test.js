import { describe, expect, it } from 'vitest';

import { layoutPanes, paneAt } from '../layout';

const GAP = 4;
// a 16:9 screen in full screen, under the toolbar and above the transport
const screen = { width: 1896, height: 966 };

describe('layoutPanes', () => {
  it('fits one pane in the room, keeping the aspect ratio', () => {
    const grid = layoutPanes({ count: 1, ...screen, aspect: 16 / 9, gap: GAP, stack: true });
    expect(grid.pane).toEqual({ width: 1717, height: 965 });
    expect(grid).toMatchObject({ width: 1717, height: 965, stacked: false, origins: [{ left: 0, top: 0 }] });
  });

  it('keeps wide videos side by side when they are larger so', () => {
    const grid = layoutPanes({ count: 2, ...screen, aspect: 16 / 9, gap: GAP, stack: true });
    expect(grid.stacked).toBe(false);
    expect(grid.pane.width).toBe(946);
    expect(grid.origins).toEqual([{ left: 0, top: 0 }, { left: 950, top: 0 }]);
    expect(grid.width).toBe(2 * 946 + GAP);
  });

  it('stacks the videos when they are larger so, e.g. on a portrait screen', () => {
    const grid = layoutPanes({ count: 2, width: 1056, height: 1800, aspect: 16 / 9, gap: GAP, stack: true });
    expect(grid.stacked).toBe(true);
    expect(grid.pane.width).toBe(1056);
    expect(grid.origins).toEqual([{ left: 0, top: 0 }, { left: 0, top: grid.pane.height + GAP }]);
    expect(grid.height).toBe(2 * grid.pane.height + GAP);
  });

  it('puts the difference under the videos when they are larger so', () => {
    const row = layoutPanes({ count: 3, ...screen, aspect: 16 / 9, gap: GAP });
    const grid = layoutPanes({ count: 3, ...screen, aspect: 16 / 9, gap: GAP, stack: true });
    expect(row.stacked).toBe(false);
    expect(grid.stacked).toBe(true);
    expect(grid.pane.width).toBeGreaterThan(row.pane.width);
    const { width, height } = grid.pane;
    // new, difference, reference: the difference is centered under the videos
    expect(grid.origins).toEqual([{ left: 0, top: 0 }, { left: Math.round((width + GAP) / 2), top: height + GAP }, { left: width + GAP, top: 0 }]);
    expect(grid.width).toBe(2 * width + GAP);
    expect(grid.height).toBeLessThanOrEqual(screen.height);
  });

  it('stacks only when asked', () => {
    expect(layoutPanes({ count: 2, width: 1056, height: 1800, aspect: 16 / 9, gap: GAP }).stacked).toBe(false);
  });

  it('never fits in a negative room', () => {
    expect(layoutPanes({ count: 3, width: 0, height: 0, aspect: 1, gap: GAP }).pane).toEqual({ width: 0, height: 0 });
  });
});

describe('paneAt', () => {
  it('finds the pane under the point, and where in it', () => {
    const grid = layoutPanes({ count: 3, ...screen, aspect: 16 / 9, gap: GAP, stack: true });
    const { width } = grid.pane;
    expect(paneAt(grid, 10, 20)).toEqual({ x: 10, y: 20, pane: 0 });
    expect(paneAt(grid, width + GAP + 10, 20)).toEqual({ x: 10, y: 20, pane: 2 });
    const diff = grid.origins[1];
    expect(paneAt(grid, diff.left + 5, diff.top + 6)).toEqual({ x: 5, y: 6, pane: 1 });
  });

  it('takes the closest pane outside them: in the gap, under the videos', () => {
    const grid = layoutPanes({ count: 2, ...screen, aspect: 16 / 9, gap: GAP });
    expect(paneAt(grid, grid.pane.width + 1, 10).pane).toBe(0);
    expect(paneAt(grid, grid.pane.width + GAP - 1, 10).pane).toBe(1);
    const stacked = layoutPanes({ count: 3, ...screen, aspect: 16 / 9, gap: GAP, stack: true });
    // next to the difference, under the first video
    const diff = stacked.origins[1];
    expect(paneAt(stacked, diff.left - 10, diff.top + stacked.pane.height / 2)).toMatchObject({ x: -10, pane: 1 });
  });
});
