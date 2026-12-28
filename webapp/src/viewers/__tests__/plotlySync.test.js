/**
 * Plotly figures that zoom and pan together (viewers/plotlySync.js): what they follow, and that they don't answer.
 * Plotly doesn't run in jsdom: graph divs are faked with what we read of them (_fullLayout, layout.uirevision).
 * Run with: cd webapp && npm test -- plotlySync
 */
import { axesOf, viewChanged, relayoutFor, joinPlotGroup, createPlotMember } from '../plotlySync';

const auto = { range: [undefined, undefined], autorange: undefined };
const axis = (type, range, more = {}) => ({ type, range, autorange: false, fixedrange: false, initial: auto, ...more });

describe('viewChanged', () => {
  it("follows the axes the event changed, with their range after the change", () => {
    // a drag on one end of the axis only gives that end: the figure has both
    const axes = { xaxis: axis('linear', [2, 8]), yaxis: axis('linear', [0, 1]) };
    expect(viewChanged({ 'xaxis.range[0]': 2 }, axes)).toEqual({ xaxis: { type: 'linear', range: [2, 8] } });
    expect(viewChanged({ 'xaxis.range[0]': 2, 'xaxis.range[1]': 8, 'yaxis.range': [0, 1] }, axes)).toEqual({
      xaxis: { type: 'linear', range: [2, 8] }, yaxis: { type: 'linear', range: [0, 1] },
    });
  });

  it("says when an axis is back where it started (a double-click), with its own range or autorange", () => {
    expect(viewChanged({ 'xaxis.autorange': true }, { xaxis: axis('log', [0, 3], { autorange: true }) })).toEqual({ xaxis: { type: 'log', reset: true } });
    const fixed = { range: [0, 10], autorange: false };
    expect(viewChanged({ 'xaxis.range[0]': 0, 'xaxis.range[1]': 10 }, { xaxis: axis('linear', [0, 10], { initial: fixed }) })).toEqual({ xaxis: { type: 'linear', reset: true } });
    // autoscale on a figure that sets its range isn't where it started
    expect(viewChanged({ 'xaxis.autorange': true }, { xaxis: axis('linear', [-1, 12], { autorange: true, initial: fixed }) })).toEqual({ xaxis: { type: 'linear', autorange: true } });
  });

  it("follows 3D cameras: the event's, Plotly may not have it in its layout yet", () => {
    const [before, after] = [1, 2].map(x => ({ eye: { x, y: 2, z: 3 } }));
    expect(viewChanged({ 'scene.camera': after }, { scene: { type: 'scene', camera: before } })).toEqual({ scene: { type: 'scene', camera: after } });
  });

  it("follows maps and polar plots by what changed in them", () => {
    const full = { map: { center: { lon: 1, lat: 2 }, zoom: 3 }, polar: { angularaxis: { rotation: 10 }, radialaxis: { range: [0, 5] } } };
    const axes = axesOf({ _fullLayout: full });
    const view = viewChanged({ 'map.zoom': 5, 'map.center': { lon: 1, lat: 2 }, 'map._derived': {}, 'polar.angularaxis.rotation': 90 }, axes);
    expect(view).toEqual({ map: { type: 'map', values: { zoom: 5, center: { lon: 1, lat: 2 } } }, polar: { type: 'polar', values: { 'angularaxis.rotation': 90 } } });
    // only what isn't there already
    expect(relayoutFor(view, axes)).toEqual({ 'map.zoom': 5, 'polar.angularaxis.rotation': 90 });
  });

  it("follows 3D cameras, not the size, the drag mode or maps it doesn't have", () => {
    const camera = { eye: { x: 1, y: 2, z: 3 } };
    expect(viewChanged({ 'scene.camera': camera }, { scene: { type: 'scene', camera } })).toEqual({ scene: { type: 'scene', camera } });
    expect(viewChanged({ autosize: true, dragmode: 'pan', 'map.zoom': 3, 'map.center': {} }, { xaxis: axis('linear', [0, 1]) })).toEqual({});
  });
});

describe('relayoutFor', () => {
  it("moves the axes of the same id and type, that users can move", () => {
    const view = { xaxis: { type: 'linear', range: [2, 8] }, yaxis: { type: 'log', range: [0, 2] }, xaxis2: { type: 'linear', range: [0, 1] } };
    expect(relayoutFor(view, { xaxis: axis('linear', [0, 10]), yaxis: axis('linear', [0, 100]) })).toEqual({ 'xaxis.range': [2, 8] });
    expect(relayoutFor(view, { xaxis: axis('linear', [0, 10], { fixedrange: true }) })).toBe(null);
    expect(relayoutFor(view, { xaxis: axis('date', ['2026-01-01', '2026-02-01']) })).toBe(null);
  });

  it("does nothing when the figure already shows the view: figures that follow don't answer", () => {
    expect(relayoutFor({ xaxis: { type: 'linear', range: [2, 8] } }, { xaxis: axis('linear', [2, 8.000000000001]) })).toBe(null);
    expect(relayoutFor({ xaxis: { type: 'date', range: ['2026-01-01', '2026-01-02'] } }, { xaxis: axis('date', ['2026-01-01', '2026-01-02']) })).toBe(null);
    expect(relayoutFor({ xaxis: { type: 'linear', autorange: true } }, { xaxis: axis('linear', [0, 1], { autorange: true }) })).toBe(null);
    const camera = { eye: { x: 1, y: 2, z: 3 } };
    expect(relayoutFor({ scene: { type: 'scene', camera } }, { scene: { type: 'scene', camera: { eye: { x: 1, y: 2, z: 3 } } } })).toBe(null);
    // an autoranged axis showing the same range still gets it, else it would autorange again when its data grows
    expect(relayoutFor({ xaxis: { type: 'linear', range: [0, 1] } }, { xaxis: axis('linear', [0, 1], { autorange: true }) })).toEqual({ 'xaxis.range': [0, 1] });
  });

  it("sends each figure back where it started, by itself", () => {
    const reset = { xaxis: { type: 'linear', reset: true } };
    expect(relayoutFor(reset, { xaxis: axis('linear', [2, 3]) })).toEqual({ 'xaxis.autorange': true });
    expect(relayoutFor(reset, { xaxis: axis('linear', [2, 3], { initial: { range: [0, 5], autorange: false } }) })).toEqual({ 'xaxis.range': [0, 5] });
    expect(relayoutFor(reset, { xaxis: axis('linear', [1, 5], { initial: { range: [undefined, 5], autorange: 'min' } }) })).toEqual({ 'xaxis.autorange': 'min', 'xaxis.range': [null, 5] });
    expect(relayoutFor(reset, { xaxis: axis('linear', [0, 5], { autorange: true }) })).toBe(null);
  });
});

describe('axesOf', () => {
  it("reads the axes and 3D scenes of a graph div", () => {
    const gd = { _fullLayout: {
      xaxis: { type: 'linear', range: [0, 1], autorange: true, _rangeInitial0: undefined },
      yaxis2: { type: 'log', range: [0, 2], autorange: false, fixedrange: true, _rangeInitial0: 0, _rangeInitial1: 2, _autorangeInitial: false },
      scene: { camera: { eye: { x: 1 } } },
      legend: {}, width: 400,
    } };
    expect(axesOf(gd)).toEqual({
      xaxis: { type: 'linear', range: [0, 1], autorange: true, fixedrange: false, initial: auto },
      yaxis2: { type: 'log', range: [0, 2], autorange: false, fixedrange: true, initial: { range: [0, 2], autorange: false } },
      scene: { type: 'scene', camera: { eye: { x: 1 } } },
    });
    expect(axesOf(null)).toEqual({});
  });
});

describe('joinPlotGroup', () => {
  it("sends a member's view to the others, and remembers it for those that show up later", () => {
    const a = { follow: vi.fn() };
    const b = { follow: vi.fn() };
    const group_a = joinPlotGroup('g', a);
    const group_b = joinPlotGroup('g', b);
    const view = { xaxis: { type: 'linear', range: [1, 2] } };
    group_a.publish(view);
    expect(a.follow).not.toHaveBeenCalled();
    expect(b.follow).toHaveBeenCalledWith(view);
    group_a.publish({ yaxis: { type: 'linear', range: [3, 4] } });
    expect(group_b.view()).toEqual({ xaxis: { type: 'linear', range: [1, 2] }, yaxis: { type: 'linear', range: [3, 4] } });
    // the last ones to leave take the view with them
    group_a.leave();
    group_b.leave();
    expect(joinPlotGroup('g', a).view()).toEqual({});
  });
});


// A fake graph div, whose x axis relayouts change
const graphDiv = (uirevision = 'a') => {
  const gd = { layout: { uirevision }, _fullLayout: { xaxis: { type: 'linear', range: [0, 10], autorange: true } } };
  return gd;
};
let fakeRelayout;
const tick = () => new Promise(resolve => setTimeout(resolve));

describe('createPlotMember', () => {
  beforeEach(() => {
    fakeRelayout = vi.fn(async (gd, update) => {
      const ax = gd._fullLayout.xaxis;
      if (update['xaxis.range']) Object.assign(ax, { range: update['xaxis.range'], autorange: false });
      if (update['xaxis.autorange']) Object.assign(ax, { range: [0, 10], autorange: true });
    });
  });

  const pair = (key = 'card') => {
    const observers = new Map();
    const observe = (gd, callback) => { observers.set(gd, callback); return () => observers.delete(gd); };
    const members = [createPlotMember({ relayout: fakeRelayout, observe }), createPlotMember({ relayout: fakeRelayout, observe })];
    const gds = [graphDiv(), graphDiv()];
    members.forEach((member, i) => member.drawn(gds[i], key));
    return { members, gds, observers };
  };

  it("zooms the other figure, which doesn't answer, and double-click resets both", async () => {
    const { members: [a, b], gds: [gd_a, gd_b] } = pair();
    Object.assign(gd_a._fullLayout.xaxis, { range: [2, 4], autorange: false });
    a.relayouted({ 'xaxis.range[0]': 2, 'xaxis.range[1]': 4 });
    expect(fakeRelayout).toHaveBeenCalledTimes(1);
    expect(fakeRelayout).toHaveBeenCalledWith(gd_b, { 'xaxis.range': [2, 4] });
    // Plotly tells the figure that followed about its relayout: it isn't sent back
    b.relayouted({ 'xaxis.range': [2, 4] });
    await tick();
    b.relayouted({ 'xaxis.range': [2, 4] });
    expect(fakeRelayout).toHaveBeenCalledTimes(1);

    Object.assign(gd_b._fullLayout.xaxis, { range: [0, 10], autorange: true });
    b.relayouted({ 'xaxis.autorange': true });
    expect(fakeRelayout).toHaveBeenLastCalledWith(gd_a, { 'xaxis.autorange': true });
    expect(gd_a._fullLayout.xaxis.autorange).toBe(true);
  });

  it("a figure whose subplots moved zooms the same one: by the names its group gives its axes", () => {
    const { members: [a], gds: [gd_a] } = pair('moved');
    const c = createPlotMember({ relayout: fakeRelayout, observe: () => () => {} });
    const gd_c = graphDiv();
    // its first subplot is one the others don't have
    gd_c._fullLayout.xaxis2 = { ...gd_c._fullLayout.xaxis };
    c.drawn(gd_c, 'moved', { xaxis2: 'xaxis' });
    Object.assign(gd_a._fullLayout.xaxis, { range: [2, 4], autorange: false });
    a.relayouted({ 'xaxis.range': [2, 4] });
    expect(fakeRelayout).toHaveBeenCalledWith(gd_c, { 'xaxis2.range': [2, 4] });
    fakeRelayout.mockClear();
    c.relayouted({ 'xaxis.autorange': true });
    expect(fakeRelayout).not.toHaveBeenCalled();
  });

  it("figures off-screen catch up when they show", async () => {
    const { members: [a], gds: [gd_a, gd_b], observers } = pair();
    observers.get(gd_b)(false);
    Object.assign(gd_a._fullLayout.xaxis, { range: [2, 4], autorange: false });
    a.relayouted({ 'xaxis.range': [2, 4] });
    expect(fakeRelayout).not.toHaveBeenCalled();
    observers.get(gd_b)(true);
    expect(fakeRelayout).toHaveBeenCalledWith(gd_b, { 'xaxis.range': [2, 4] });
  });

  it("a figure drawn later, or a new figure, shows the group's view; a redraw of the same figure keeps its own", () => {
    const { members: [a], gds: [gd_a] } = pair('file.plotly.json');
    Object.assign(gd_a._fullLayout.xaxis, { range: [2, 4], autorange: false });
    a.relayouted({ 'xaxis.range': [2, 4] });
    fakeRelayout.mockClear();

    const c = createPlotMember({ relayout: fakeRelayout, observe: () => () => {} });
    const gd_c = graphDiv('c');
    c.drawn(gd_c, 'file.plotly.json');
    expect(fakeRelayout).toHaveBeenCalledWith(gd_c, { 'xaxis.range': [2, 4] });
    fakeRelayout.mockClear();
    gd_c._fullLayout.xaxis = { type: 'linear', range: [0, 10], autorange: true };
    c.drawn(gd_c, 'file.plotly.json');
    expect(fakeRelayout).not.toHaveBeenCalled();
    gd_c.layout.uirevision = 'c2';
    c.drawn(gd_c, 'file.plotly.json');
    expect(fakeRelayout).toHaveBeenCalledWith(gd_c, { 'xaxis.range': [2, 4] });
  });

  it("figures in other groups, or gone, don't follow", () => {
    const { members: [a, b], gds: [gd_a] } = pair();
    const other = createPlotMember({ relayout: fakeRelayout, observe: () => () => {} });
    other.drawn(graphDiv(), 'another card');
    b.detach();
    Object.assign(gd_a._fullLayout.xaxis, { range: [2, 4], autorange: false });
    a.relayouted({ 'xaxis.range': [2, 4] });
    expect(fakeRelayout).not.toHaveBeenCalled();
  });
});
