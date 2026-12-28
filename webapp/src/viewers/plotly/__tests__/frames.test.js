/** Plots by frame of a video. Run with: cd webapp && npm test -- frames */
import { describe, expect, it } from 'vitest';
import { clicked_frame, frame_axes, mark_frame } from '../frames';

const curve = more => ({ type: 'scatter', x: [1200, 1201, 1202], y: [30, 31, 32], ...more });
const axes_of = (title, frame_axis) => [...frame_axes({ data: [curve()], layout: { xaxis: { title } } }, frame_axis)];

describe('frame_axes', () => {
  it.each(['Frame', 'frame', 'Frames', 'frame_number', 'Frame index', 'frame #', 'Source frame', 'frame_id', '<b>Frame</b>', 'Frame (30 fps)'])('finds "%s"', title => {
    expect(axes_of({ text: title })).toEqual(['x']);
    // older figures
    expect(axes_of(title)).toEqual(['x']);
  });
  it.each(['Number of frames', 'Frame time (ms)', 'Frame rate', 'Frame size', 'Time', '', undefined])('leaves "%s"', title => expect(axes_of(title)).toEqual([]));

  it('does what qaboard.yaml says', () => {
    expect(axes_of('n', true)).toEqual(['x']);
    expect(axes_of('Frame', false)).toEqual([]);
  });

  it('finds the subplots that share the axis named under the last one', () => {
    // make_subplots(rows=2, shared_xaxes=True)
    const data = [curve(), curve({ xaxis: 'x2', yaxis: 'y2' }), curve({ xaxis: 'x3', yaxis: 'y3' })];
    const layout = { xaxis: { matches: 'x2' }, xaxis2: { title: { text: 'Frame' } }, xaxis3: { title: { text: 'Time' } } };
    expect([...frame_axes({ data, layout })]).toEqual(['x', 'x2']);
    // curves of CSV files: the others match the first
    expect([...frame_axes({ data: data.slice(0, 2), layout: { xaxis: {}, xaxis2: { matches: 'x', title: { text: 'frame' } } } })]).toEqual(['x', 'x2']);
  });

  it('only on axes of numbers, of plots with axes', () => {
    expect([...frame_axes({ data: [curve({ x: ['a', 'b', 'c'] })], layout: { xaxis: { title: 'Frame' } } })]).toEqual([]);
    expect([...frame_axes({ data: [curve({ x: ['2027-01-01', '2027-01-02', '2027-01-03'] })], layout: {} }, true)]).toEqual([]);
    expect([...frame_axes({ data: [{ type: 'pie', values: [1] }], layout: { xaxis: { title: 'Frame' } } }, true)]).toEqual([]);
    expect([...frame_axes({ data: [], layout: {} }, true)]).toEqual([]);
  });
});

describe('clicked_frame', () => {
  const axes = new Set(['x2']);
  it('is where the click is, on an axis of frames', () => {
    expect(clicked_frame({ points: [{ x: 1242, fullData: { type: 'scatter', xaxis: 'x2', yaxis: 'y2' } }] }, axes)).toBe(1242);
    expect(clicked_frame({ points: [{ x: 1242, fullData: { type: 'scatter' } }] }, axes)).toBeUndefined();
    expect(clicked_frame({ points: [{ x: 1242, fullData: { type: 'scatter3d' } }] }, new Set(['x']))).toBeUndefined();
    expect(clicked_frame(undefined, axes)).toBeUndefined();
  });
});

describe('mark_frame', () => {
  it('draws a line in each subplot, once, and keeps the shapes of the figure', () => {
    const data = [curve(), curve(), curve({ yaxis: 'y2' }), curve({ xaxis: 'x3', yaxis: 'y3' })];
    const limit = { type: 'line', y0: 30, y1: 30 };
    const layout = { yaxis2: { overlaying: 'y' }, shapes: [limit] };
    const marked = mark_frame({ data, layout }, new Set(['x']), 1242, 'red');
    expect(marked.shapes).toEqual([limit, expect.objectContaining({ xref: 'x', yref: 'y domain', x0: 1242, x1: 1242, y0: 0, y1: 1 })]);
    expect(layout.shapes).toEqual([limit]);
    expect(mark_frame({ data, layout }, new Set(['x']), undefined, 'red')).toBe(layout);
  });
});
