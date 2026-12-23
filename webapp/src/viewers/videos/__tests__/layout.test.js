import { describe, expect, it } from 'vitest';

import { layoutPanes, paneAt } from '../layout';
import { FIT, transformOf, videoPointAt, zoomAt } from '../viewTransform';

const GAP = 4;
// a 16:9 screen in full screen, under the toolbar and above the transport
const screen = { width: 1896, height: 966 };

describe('layoutPanes', () => {
  it('fits one pane in the room, keeping the aspect ratio', () => {
    const grid = layoutPanes({ count: 1, ...screen, aspect: 16 / 9, gap: GAP, stack: true });
    expect(grid.pane).toMatchObject({ width: 1717, height: 965 });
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

  it('keeps the videos side by side when stacking makes them only a bit larger', () => {
    // 16:9 videos on 16:10 and 3:2 screens, and wide ones on a 16:9 screen
    for (const [width, height, aspect] of [[2536, 1450, 16 / 9], [2232, 1354, 16 / 9], [1896, 966, 2.39]])
      expect(layoutPanes({ count: 2, width, height, aspect, gap: GAP, stack: true }).stacked).toBe(false);
    // panoramas, twice as large
    expect(layoutPanes({ count: 2, ...screen, aspect: 4, gap: GAP, stack: true }).stacked).toBe(true);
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
    expect(layoutPanes({ count: 3, width: 0, height: 0, aspect: 1, gap: GAP, grow: 1 }).pane).toMatchObject({ width: 0, height: 0 });
  });
});

describe('panes that grow with the zoom', () => {
  const at = (grow, options) => layoutPanes({ count: 2, ...screen, aspect: 16 / 9, gap: GAP, stack: true, grow, ...options });

  it("have the videos' size at zoom 1, or less", () => {
    const { pane, origins } = layoutPanes({ count: 2, ...screen, aspect: 16 / 9, gap: GAP, stack: true });
    expect(at(1)).toMatchObject({ pane, origins });
    expect(at(0.5)).toMatchObject({ pane, origins });
  });

  it('fill the bands above and under the videos, then stop', () => {
    expect(at(1.5).pane).toMatchObject({ width: 946, height: Math.floor(532 * 1.5) });
    expect(at(1.5).margin).toEqual({ x: 0, y: (966 - 798) / 2 });
    expect(at(4).pane).toMatchObject({ width: 946, height: 966 });
    expect(at(4)).toMatchObject({ width: screen.width, height: screen.height, margin: { x: 0, y: 0 } });
  });

  it('fill the bands on the sides of tall videos', () => {
    expect(at(1, { aspect: 9 / 16 }).width).toBeLessThan(screen.width * 0.6);
    expect(at(4, { aspect: 9 / 16 })).toMatchObject({ width: screen.width, height: screen.height });
  });

  it("don't change what the zoom means, nor where the pointer is", () => {
    const media = { width: 1920, height: 1080 };
    // 100px right and 50px under the center of the first pane
    const point = { x: 946 / 2 + 100, y: 966 / 2 + 50 };
    const before = at(1);
    const view = zoomAt(FIT, 3, point, before.max_pane, media);
    const after = at(view.zoom);
    const pixel = ({ pane, margin }, v) => videoPointAt({ x: point.x - margin.x, y: point.y - margin.y }, v, pane, media);
    const { u, v } = pixel(before, FIT);
    expect(pixel(after, view).u).toBeCloseTo(u);
    expect(pixel(after, view).v).toBeCloseTo(v);
    expect(transformOf(view, after.pane, media).width).toBe(transformOf(FIT, before.pane, media).width);
  });
});

describe('zooming on a pixel as the panes grow', () => {
  // The first pane's center moves as the panes of tall videos grow: the pointer doesn't
  const zoomSteps = (aspect, pointer, steps) => {
    const media = { width: 1000 * aspect, height: 1000 };
    const layoutAt = view => layoutPanes({ count: 2, ...screen, aspect, gap: GAP, stack: true, grow: view.zoom });
    // the stage is centered in the room
    const local = (grid, { x, y }) => {
      const at = paneAt(grid, x - (screen.width - grid.width) / 2, y - (screen.height - grid.height) / 2);
      return { x: at.x + grid.margin.x, y: at.y + grid.margin.y, clientX: x, clientY: y };
    };
    const pixel = view => videoPointAt(local(layoutAt(view), pointer), view, layoutAt(view).max_pane, media);
    let view = FIT;
    const start = pixel(view);
    for (let i = 0; i < steps; i++) {
      const grid = layoutAt(view);
      view = zoomAt(view, 1.3, local(grid, pointer), grid.max_pane, media);
    }
    return { start, end: pixel(view) };
  };

  it.each([['wide', 16 / 9, { x: 200, y: 350 }], ['tall', 9 / 16, { x: 500, y: 300 }]])('ends with the pixel under the pointer: %s videos', (_, aspect, pointer) => {
    const { start, end } = zoomSteps(aspect, pointer, 8);
    expect(end.u).toBeCloseTo(start.u, 2);
    expect(end.v).toBeCloseTo(start.v, 2);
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
