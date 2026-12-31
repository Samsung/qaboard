// Where handles, labels and the app's panel go on screen (regionLayout.js)
import { describe, it, expect } from 'vitest';

import { handleLayout, labelsShown, placePanel, regionName, tipPlace } from '../regionLayout';

const pane = { width: 1000, height: 600 };
const names = layout => layout.handles.map(({ handle }) => handle);

describe('handles', () => {
  it('8 of them, and the sides all along', () => {
    const layout = handleLayout({ left: 100, top: 100, width: 200, height: 100 }, pane);
    expect(names(layout)).toHaveLength(8);
    expect(layout.handles.find(({ handle }) => handle === 'n')).toEqual({ handle: 'n', x: 200, y: 100 });
    expect(layout.sides.find(({ handle }) => handle === 'n')).toEqual({ handle: 'n', left: 100, top: 95, width: 200, height: 10 });
  });

  it("are around a tiny box: they don't hide it, and it can still be moved", () => {
    const box = { left: 100, top: 100, width: 6, height: 6 };
    const { handles, body } = handleLayout(box, pane);
    expect(handles.map(({ handle }) => handle)).toEqual(['nw', 'ne', 'se', 'sw']);
    for (const { x, y } of handles) expect(Math.max(Math.abs(x - 103), Math.abs(y - 103))).toBeGreaterThanOrEqual(12);
    expect(body).toEqual({ left: 88, top: 88, width: 30, height: 30 });
  });

  it("a tiny box in the picture's corner has them beside it (bug: only one was left)", () => {
    const { handles } = handleLayout({ left: 994, top: 594, width: 6, height: 6 }, pane);
    expect(handles.length).toBeGreaterThanOrEqual(3);
    for (const { x, y } of handles) expect(x <= 1000 && y <= 600).toBe(true);
  });

  it('of a side longer than the pane: in the middle of what shows', () => {
    const { handles } = handleLayout({ left: -2000, top: 100, width: 2500, height: 5000 }, pane);
    expect(handles).toEqual([{ handle: 'n', x: 250, y: 100 }, { handle: 'ne', x: 500, y: 100 }, { handle: 'e', x: 500, y: 350 }]);
  });

  it('are larger for fingers, and alone while drawing: drags next to the region draw', () => {
    const box = { left: 100, top: 100, width: 200, height: 200 };
    expect(handleLayout(box, pane, { coarse: true }).grab).toBeGreaterThanOrEqual(24);
    expect(handleLayout(box, pane, { coarse: true }).sides[0].height).toBeGreaterThanOrEqual(24);
    expect(handleLayout(box, pane, { drawing: true }).sides).toEqual([]);
  });
});

describe('labels', () => {
  const boxAt = (id, left, top, more) => ({ region: { id, label: `label ${id}`, ...more }, box: { left, top, width: 100, height: 60 } });

  it("don't hide one another, nor the handles; the selected region's always shows", () => {
    const boxes = [boxAt(1, 200, 200), boxAt(2, 205, 202), boxAt(3, 500, 200)];
    expect(labelsShown(boxes, pane).map(({ region }) => region.id)).toEqual([1, 3]);
    expect(labelsShown(boxes, pane, { first: [2] }).map(({ region }) => region.id)).toEqual([2, 3]);
    expect(labelsShown(boxes, pane, { taken: [{ left: 505, top: 180, width: 10, height: 10 }] }).map(({ region }) => region.id)).toEqual([1]);
  });

  it('of many regions: only those ticked, selected or pointed at', () => {
    const boxes = Array.from({ length: 100 }, (_, i) => boxAt(i, 10 + (i % 8) * 120, 60 + Math.floor(i / 8) * 40, { ticked: i === 5 }));
    expect(labelsShown(boxes, pane, { first: [40] }).map(({ region }) => region.id)).toEqual([40, 5]);
  });
});

describe("the app's panel", () => {
  const panel = { width: 200, height: 50 };
  const at = (left, top, width = 100, height = 100) => ({ left, top, width, height });

  it('is under the region, else above, else beside it', () => {
    expect(placePanel(at(300, 200), panel, pane)).toEqual({ left: 300, top: 312, side: 'below' });
    expect(placePanel(at(300, 480), panel, pane)).toEqual({ left: 300, top: 398, side: 'above' });
    expect(placePanel(at(300, 20, 100, 570), panel, pane).side).toBe('right');
    expect(placePanel(at(890, 20, 100, 570), panel, pane).side).toBe('left');
    // inside the pane
    expect(placePanel(at(950, 200), panel, pane).left).toBe(794);
  });

  it("stays on its side while there's room: it doesn't jump when it grows", () => {
    expect(placePanel(at(300, 200), panel, pane, { side: 'above' }).side).toBe('above');
  });

  it('is in a corner when the region fills the view, or is out of it', () => {
    expect(placePanel(at(-100, -100, 2000, 2000), panel, pane).side).toBe('docked');
    expect(placePanel(at(-500, 0), panel, pane)).toEqual({ left: 6, top: 544, side: 'docked' });
  });
});

describe("what's said of the region under the pointer", () => {
  const pane = { width: 1000, height: 600 }, tip = { width: 280, height: 60 }, region = { label: 'flare' };
  const box = (left, top, width = 100, height = 100) => ({ left, top, width, height });
  it('is next to the region and its label, not over them', () => {
    expect(tipPlace(region, box(300, 200), tip, pane)).toEqual({ left: 300, top: 306 });
    // no room under it: above its label
    expect(tipPlace(region, box(300, 480), tip, pane)).toEqual({ left: 300, top: 480 - 22 - 60 });
    // its label is under it: further
    expect(tipPlace(region, box(300, 5), tip, pane)).toEqual({ left: 300, top: 105 + 22 });
    expect(tipPlace(region, box(300, 20, 100, 570), tip, pane).left).toBe(406);
    // inside the picture
    expect(tipPlace(region, box(950, 200, 40), tip, pane).left).toBe(714);
  });
  it('is in a corner when the region takes all the room', () => {
    expect(tipPlace(region, box(-10, -10, 1020, 620), tip, pane)).toEqual({ left: 6, top: 534 });
  });
});

it('names the regions without a label the same way, whoever edits them', () => {
  expect([{}, { label: '', readOnly: true }, { label: 'flare' }].map(regionName)).toEqual(['No label', 'No label', 'flare']);
});
