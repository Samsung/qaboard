// The geometry of editable regions (regionEditing.js): pure functions, in whole pixels, inside the image.
import { describe, it, expect } from 'vitest';

import {
  centeredRect, clampRect, copyRect, describeRect, dragRect, dragTo, edgePan, flippedHandle, moveRect, nextInStack, nudgeRect, rectFromDrag,
  rectToScreen, regionAt, regionsAt, regionFrame, resizeRect, roomToPan, sameRect, sayRegion, screenDelta, screenToFrame, snapRect, startDrag,
} from '../regionEditing';

const bounds = { width: 100, height: 50 };

describe('snapping and clamping', () => {
  it('rounds the edges, not the size: the other edges stay', () => {
    expect(snapRect({ x: 1.4, y: 2.6, w: 3.4, h: 1.2 })).toEqual({ x: 1, y: 3, w: 4, h: 1 });
    // negative sizes go left or up
    expect(snapRect({ x: 10, y: 10, w: -4, h: -2 })).toEqual({ x: 6, y: 8, w: 4, h: 2 });
  });

  it('keeps regions inside the image, at least 1x1', () => {
    expect(clampRect({ x: -5, y: 45, w: 10, h: 10 }, bounds)).toEqual({ x: 0, y: 40, w: 10, h: 10 });
    expect(clampRect({ x: 3, y: 3, w: 0, h: 0.2 }, bounds)).toEqual({ x: 3, y: 3, w: 1, h: 1 });
    // larger than the image: as large as it
    expect(clampRect({ x: 10, y: 0, w: 500, h: 20 }, bounds)).toEqual({ x: 0, y: 0, w: 100, h: 20 });
    // the image's size unknown: only whole pixels
    expect(clampRect({ x: -3.2, y: 4.6, w: 2, h: 2 })).toEqual({ x: -3, y: 5, w: 2, h: 2 });
  });
});

describe('drawing', () => {
  it('makes a rectangle from a drag, in any direction', () => {
    expect(rectFromDrag({ x: 10.4, y: 5.6 }, { x: 2.2, y: 20.5 }, bounds)).toEqual({ x: 2, y: 6, w: 8, h: 15 });
    expect(rectFromDrag({ x: 2, y: 3 }, { x: 12, y: 13 }, bounds)).toEqual({ x: 2, y: 3, w: 10, h: 10 });
  });

  it('stops at the edges of the image', () => {
    expect(rectFromDrag({ x: 90, y: 40 }, { x: 140, y: -20 }, bounds)).toEqual({ x: 90, y: 0, w: 10, h: 40 });
  });

  it('makes squares, and draws from the center, inside the image', () => {
    expect(rectFromDrag({ x: 10, y: 10 }, { x: 30, y: 15 }, bounds, { square: true })).toEqual({ x: 10, y: 10, w: 20, h: 20 });
    expect(rectFromDrag({ x: 30, y: 30 }, { x: 10, y: 28 }, bounds, { square: true })).toEqual({ x: 10, y: 10, w: 20, h: 20 });
    // as large as fits
    expect(rectFromDrag({ x: 10, y: 10 }, { x: 90, y: 15 }, bounds, { square: true })).toEqual({ x: 10, y: 10, w: 40, h: 40 });
    expect(rectFromDrag({ x: 20, y: 20 }, { x: 30, y: 25 }, bounds, { center: true })).toEqual({ x: 10, y: 15, w: 20, h: 10 });
    expect(rectFromDrag({ x: 20, y: 5 }, { x: 60, y: 25 }, bounds, { square: true, center: true })).toEqual({ x: 15, y: 0, w: 10, h: 10 });
    // always as wide as high, wherever the pointer is between two pixels
    for (const at of [10.2, 10.5, 10.8]) {
      const { w, h } = rectFromDrag({ x: at, y: 7.3 }, { x: 25.6, y: 9 }, bounds, { square: true });
      expect(w).toBe(h);
    }
  });

  it('is nothing when less than a pixel wide or high', () => {
    expect(rectFromDrag({ x: 10, y: 10 }, { x: 10.3, y: 30 }, bounds)).toBe(null);
    expect(rectFromDrag({ x: 120, y: 10 }, { x: 150, y: 30 }, bounds)).toBe(null);
  });
});

describe('moving', () => {
  it('keeps the size, inside the image', () => {
    const rect = { x: 10, y: 10, w: 20, h: 10 };
    expect(moveRect(rect, 5.4, -2.6, bounds)).toEqual({ x: 15, y: 7, w: 20, h: 10 });
    expect(moveRect(rect, 200, 200, bounds)).toEqual({ x: 80, y: 40, w: 20, h: 10 });
    expect(moveRect(rect, -200, -200, bounds)).toEqual({ x: 0, y: 0, w: 20, h: 10 });
  });

  it('nudges with the arrows, by 10 with Shift', () => {
    const rect = { x: 10, y: 10, w: 20, h: 10 };
    expect(nudgeRect(rect, 'ArrowRight', {}, bounds)).toEqual({ x: 11, y: 10, w: 20, h: 10 });
    expect(nudgeRect(rect, 'ArrowUp', { shift: true }, bounds)).toEqual({ x: 10, y: 0, w: 20, h: 10 });
    expect(nudgeRect(rect, 'ArrowLeft', { shift: true }, bounds)).toEqual({ x: 0, y: 10, w: 20, h: 10 });
    expect(nudgeRect(rect, 'ArrowDown', {}, bounds)).toEqual({ x: 10, y: 11, w: 20, h: 10 });
    expect(nudgeRect(rect, 'a', {}, bounds)).toBe(null);
    // its size, never empty nor out of the image
    expect(nudgeRect(rect, 'ArrowRight', { resizes: true }, bounds)).toEqual({ x: 10, y: 10, w: 21, h: 10 });
    expect(nudgeRect(rect, 'ArrowUp', { resizes: true, shift: true }, bounds)).toEqual({ x: 10, y: 10, w: 20, h: 1 });
    expect(nudgeRect({ x: 10, y: 45, w: 20, h: 4 }, 'ArrowDown', { resizes: true, shift: true }, bounds)).toEqual({ x: 10, y: 45, w: 20, h: 5 });
  });
});

describe('resizing by the handles', () => {
  const rect = { x: 10, y: 10, w: 20, h: 10 };

  it('moves the edges of the handle, not the others', () => {
    expect(resizeRect(rect, 'se', 5, 5, bounds)).toEqual({ x: 10, y: 10, w: 25, h: 15 });
    expect(resizeRect(rect, 'nw', 5, -5, bounds)).toEqual({ x: 15, y: 5, w: 15, h: 15 });
    expect(resizeRect(rect, 'n', 50, -3, bounds)).toEqual({ x: 10, y: 7, w: 20, h: 13 });
    expect(resizeRect(rect, 'e', 2.6, 50, bounds)).toEqual({ x: 10, y: 10, w: 23, h: 10 });
    expect(resizeRect(rect, 'sw', -4, 1, bounds)).toEqual({ x: 6, y: 10, w: 24, h: 11 });
    expect(resizeRect(rect, 'w', 3, 0, bounds)).toEqual({ x: 13, y: 10, w: 17, h: 10 });
    expect(resizeRect(rect, 's', 0, -4, bounds)).toEqual({ x: 10, y: 10, w: 20, h: 6 });
    expect(resizeRect(rect, 'ne', -10, -10, bounds)).toEqual({ x: 10, y: 0, w: 10, h: 20 });
  });

  it('keeps its proportions, or its center', () => {
    expect(resizeRect(rect, 'se', 20, 0, bounds, { proportional: true })).toEqual({ x: 10, y: 10, w: 40, h: 20 });
    const wide = resizeRect(rect, 'e', 20, 0, bounds, { proportional: true });
    expect([wide.x, wide.w, wide.h]).toEqual([10, 40, 20]);
    expect(resizeRect(rect, 'se', 5, 5, bounds, { center: true })).toEqual({ x: 5, y: 5, w: 30, h: 20 });
    const inside = resizeRect(rect, 'se', 500, 500, bounds, { proportional: true });
    expect(inside).toEqual({ x: 10, y: 10, w: 80, h: 40 });
  });

  it('stops at the edges of the image', () => {
    expect(resizeRect(rect, 'se', 500, 500, bounds)).toEqual({ x: 10, y: 10, w: 90, h: 40 });
    expect(resizeRect(rect, 'nw', -500, -500, bounds)).toEqual({ x: 0, y: 0, w: 30, h: 20 });
  });

  it('flips when dragged past the opposite edge, never less than a pixel', () => {
    expect(resizeRect(rect, 'e', -30, 0, bounds)).toEqual({ x: 0, y: 10, w: 10, h: 10 });
    expect(resizeRect(rect, 'e', -20, 0, bounds)).toEqual({ x: 10, y: 10, w: 1, h: 10 });
    expect(resizeRect(rect, 'w', 20, 0, bounds)).toEqual({ x: 29, y: 10, w: 1, h: 10 });
    expect(resizeRect(rect, 'n', 0, 10, bounds)).toEqual({ x: 10, y: 19, w: 20, h: 1 });
    // at the image's edge, it stays inside
    expect(resizeRect({ x: 99, y: 0, w: 1, h: 1 }, 'w', 5, 0, bounds)).toEqual({ x: 99, y: 0, w: 1, h: 1 });
  });
});

describe('frames: regions of an image of another size', () => {
  it("scales from the region's image to the image shown", () => {
    // drawn on the full-size input (2000x1000), shown on a preview of 1000x500
    const region = { x: 200, y: 100, w: 400, h: 200, imageWidth: 2000, imageHeight: 1000 };
    const frame = regionFrame(region, { width: 1000, height: 500 });
    expect(frame).toEqual({ width: 2000, height: 1000, sx: 0.5, sy: 0.5 });
    const transform = { origin: { x: 10, y: 20 }, scale: 0.5 };
    expect(rectToScreen(region, frame, transform)).toEqual({ left: 60, top: 45, width: 100, height: 50 });
    // and back: a point on screen, a drag on screen, in the region's own pixels
    expect(screenToFrame({ x: 60, y: 45 }, frame, transform)).toEqual({ x: 200, y: 100 });
    expect(screenDelta(10, -5, frame, transform)).toEqual({ dx: 40, dy: -20 });
    // without imageWidth, the region is in the pixels of the image shown
    expect(regionFrame({ x: 0, y: 0, w: 1, h: 1 }, { width: 1000, height: 500 })).toEqual({ width: 1000, height: 500, sx: 1, sy: 1 });
  });

  it('edits stay in the frame of the region, inside its image', () => {
    const frame = regionFrame({ imageWidth: 2000, imageHeight: 1000 }, { width: 1000, height: 500 });
    expect(moveRect({ x: 1900, y: 0, w: 100, h: 100 }, 400, 0, frame)).toEqual({ x: 1900, y: 0, w: 100, h: 100 });
  });

  it('finds the smallest region under a point of the image shown', () => {
    const size = { width: 1000, height: 500 };
    const regions = [
      { id: 'big', x: 0, y: 0, w: 500, h: 500 },
      { id: 'small', x: 200, y: 100, w: 100, h: 100, imageWidth: 2000, imageHeight: 1000 },
      { id: 'broken', x: null, y: 0, w: 10, h: 10 },
    ];
    expect(regionAt(regions, { x: 120, y: 70 }, size)).toBe(1);
    expect(regionAt(regions, { x: 300, y: 300 }, size)).toBe(0);
    expect(regionAt(regions, { x: 800, y: 300 }, size)).toBe(null);
  });
});

describe('what a click selects', () => {
  const regions = [{ x: 0, y: 0, w: 90, h: 40 }, { x: 10, y: 10, w: 20, h: 20 }, { x: 12, y: 12, w: 2, h: 2 }];

  it('all the regions there, the smallest first; tiny ones are easier to hit', () => {
    expect(regionsAt(regions, { x: 13, y: 13 }, bounds)).toEqual([2, 1, 0]);
    expect(regionsAt(regions, { x: 17, y: 17 }, bounds)).toEqual([1, 0]);
    expect(regionsAt(regions, { x: 17, y: 17 }, bounds, 10)).toEqual([2, 1, 0]);
  });

  it('the smallest, then the next at each click there', () => {
    const stack = ['small', 'middle', 'big'];
    expect(nextInStack(stack, null)).toBe('small');
    expect(nextInStack(stack, 'small')).toBe('middle');
    expect(nextInStack(stack, 'middle', true)).toBe('big');
    expect(nextInStack(stack, 'big', true)).toBe('small');
    // the big one was selected from elsewhere: it doesn't hide the others
    expect(nextInStack(stack, 'big')).toBe('small');
    expect(nextInStack(['only'], 'only')).toBe('only');
    expect(nextInStack([], 'big')).toBe(null);
  });
});

describe('drags', () => {
  const size = { width: 1000, height: 500 };
  const frame = regionFrame({}, size);
  const transform = { origin: { x: 0, y: 0 }, scale: 0.5 };
  const start = (drag, at) => startDrag({ frame, ...drag }, at, transform);

  it('nothing moves before 4 pixels', () => {
    const drag = start({ kind: 'move', original: { x: 100, y: 100, w: 50, h: 50 } }, { x: 60, y: 60 });
    expect(dragRect(dragTo(drag, { x: 62, y: 62 }, transform), transform)).toEqual({ x: 100, y: 100, w: 50, h: 50 });
    expect(dragRect(dragTo(drag, { x: 65, y: 60 }, transform), transform)).toEqual({ x: 110, y: 100, w: 50, h: 50 });
  });

  it('moves along one direction with Shift', () => {
    const drag = dragTo(start({ kind: 'move', original: { x: 100, y: 100, w: 50, h: 50 } }, { x: 60, y: 60 }), { x: 80, y: 65 }, transform);
    expect(dragRect({ ...drag, straight: true }, transform)).toEqual({ x: 140, y: 100, w: 50, h: 50 });
  });

  it('stays at its place in the picture when it zooms or pans', () => {
    const drag = dragTo(start({ kind: 'draw' }, { x: 100, y: 100 }), { x: 150, y: 150 }, transform);
    expect(dragRect(drag, transform)).toEqual({ x: 200, y: 200, w: 100, h: 100 });
    // panned to the left by 50: the pointer is further in the picture
    expect(dragRect(drag, { origin: { x: -50, y: 0 }, scale: 0.5 })).toEqual({ x: 200, y: 200, w: 200, h: 100 });
  });

  it('Space carries what is drawn, whole, to the edges of the image; then drawing goes on', () => {
    let drag = dragTo(start({ kind: 'draw' }, { x: 100, y: 100 }), { x: 150, y: 120 }, transform);
    drag = dragTo(drag, { x: 160, y: 130 }, transform, { carry: true });
    expect(dragRect(drag, transform)).toEqual({ x: 220, y: 220, w: 100, h: 40 });
    drag = dragTo(drag, { x: 900, y: 130 }, transform, { carry: true });
    expect(dragRect(drag, transform)).toEqual({ x: 900, y: 220, w: 100, h: 40 });
    drag = dragTo(drag, { x: 890, y: 130 }, transform);
    expect(dragRect(drag, transform)).toEqual({ x: 900, y: 220, w: 80, h: 40 });
  });

  it('the cursor of a handle turns when it goes past the opposite side', () => {
    const drag = start({ kind: 'resize', handle: 'se', original: { x: 100, y: 100, w: 50, h: 50 } }, { x: 75, y: 75 });
    expect(flippedHandle(dragTo(drag, { x: 85, y: 85 }, transform), transform)).toBe('se');
    expect(flippedHandle(dragTo(drag, { x: 30, y: 80 }, transform), transform)).toBe('sw');
    expect(flippedHandle(dragTo(drag, { x: 30, y: 30 }, transform), transform)).toBe('nw');
  });

  it('pans near the edges, faster the further, and only as long as there is more of the picture', () => {
    const pane = { width: 500, height: 400 };
    const middle = { x: 250, y: 200 };
    expect(edgePan(middle, middle, pane)).toEqual({ dx: -0, dy: -0 });
    const near = edgePan({ x: 490, y: 200 }, middle, pane), out = edgePan({ x: 530, y: 200 }, middle, pane);
    expect(near.dx).toBeLessThan(0);
    expect(out.dx).toBeLessThan(near.dx);
    // it started there: not until it goes further
    expect(Math.abs(edgePan({ x: 490, y: 200 }, { x: 490, y: 200 }, pane).dx)).toBe(0);
    expect(roomToPan({ dx: -20, dy: 0 }, { origin: { x: -495, y: 0 }, scale: 1 }, size, pane).dx).toBe(-5);
    expect(roomToPan({ dx: 20, dy: 0 }, { origin: { x: 0, y: 0 }, scale: 1 }, size, pane).dx).toBe(0);
  });
});

describe('helpers', () => {
  it('copies go next to the region, inside the image', () => {
    expect(copyRect({ x: 10, y: 10, w: 20, h: 10 }, 5, bounds)).toEqual({ x: 15, y: 15, w: 20, h: 10 });
    expect(copyRect({ x: 80, y: 40, w: 20, h: 10 }, 5, bounds)).toEqual({ x: 75, y: 35, w: 20, h: 10 });
  });

  it('says regions to screen readers', () => {
    expect(sayRegion({ label: 'cyclist', x: 10, y: 20, w: 120, h: 80, ticked: true })).toBe('cyclist, 120×80 at 10, 20, ticked');
    expect(sayRegion({ x: 10, y: 20, w: 120, h: 80, readOnly: true })).toBe('Region without a label, 120×80 at 10, 20, read-only');
  });

  it('adds rectangles in the middle of the image, to adjust', () => {
    expect(centeredRect({ width: 1000, height: 500 })).toEqual({ x: 375, y: 188, w: 250, h: 125 });
    expect(centeredRect({ width: 2, height: 2 })).toEqual({ x: 1, y: 1, w: 1, h: 1 });
    expect(centeredRect({ width: 10, height: 10 }, 0.5)).toEqual({ x: 3, y: 3, w: 5, h: 5 });
  });

  it('compares and describes rectangles', () => {
    expect(sameRect({ x: 1, y: 2, w: 3, h: 4 }, { x: 1, y: 2, w: 3, h: 4, label: 'a' })).toBe(true);
    expect(sameRect({ x: 1, y: 2, w: 3, h: 4 }, null)).toBe(false);
    expect(describeRect({ x: 1, y: 2, w: 3, h: 4 })).toBe('3×4 at (1, 2)');
  });
});
