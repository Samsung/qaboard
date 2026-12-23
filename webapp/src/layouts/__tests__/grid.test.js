import { fitting_metrics, grid_step, two_lines_below } from '../grid';

describe('arrows in the grid of tiles', () => {
  // two sections, four columns: 0 1 2 3 / 4 5, then 6 7 8
  const step = (key, index) => index + grid_step({ key, index, counts: [6, 3], columns: 4 });

  it('go left and right through all the runs, and stop at the ends', () => {
    expect(step('ArrowRight', 5)).toBe(6);
    expect(step('ArrowLeft', 6)).toBe(5);
    expect(step('ArrowLeft', 0)).toBe(0);
    expect(step('ArrowRight', 8)).toBe(8);
  });

  it('go up and down in the same column, through the sections', () => {
    expect(step('ArrowDown', 1)).toBe(5);
    expect(step('ArrowDown', 5)).toBe(7);
    expect(step('ArrowUp', 7)).toBe(5);
    expect(step('ArrowUp', 5)).toBe(1);
  });

  it('go to the last tile of a shorter line, and stay on the first and last lines', () => {
    expect(step('ArrowDown', 3)).toBe(5);
    expect(step('ArrowUp', 8)).toBe(5);
    expect(step('ArrowUp', 2)).toBe(2);
    expect(step('ArrowDown', 7)).toBe(7);
  });

  it('skip sections without tiles, and leave other keys alone', () => {
    expect(grid_step({ key: 'ArrowDown', index: 0, counts: [1, 0, 2], columns: 4 })).toBe(1);
    expect(step('Home', 4)).toBe(4);
  });
});

describe('the metrics that fit in a row', () => {
  const widths = [100, 100, 100, 100];
  it('are the first ones, fewer as the list gets narrower', () => {
    const counts = [1400, 900, 700, 600, 500].map(width => fitting_metrics({ width, widths, thumbnail: true }));
    expect(counts[0]).toBe(4);
    expect(counts).toEqual(counts.toSorted((a, b) => b - a));
    expect(counts.at(-1)).toBe(0);
  });
  it('are none on two lines, and as many or more without thumbnails', () => {
    expect(fitting_metrics({ width: two_lines_below - 1, widths: [1], thumbnail: false })).toBe(0);
    expect(fitting_metrics({ width: 680, widths, thumbnail: false })).toBeGreaterThanOrEqual(fitting_metrics({ width: 680, widths, thumbnail: true }));
  });
});
