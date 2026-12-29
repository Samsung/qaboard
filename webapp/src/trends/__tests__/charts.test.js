// cd webapp && npm test -- trends/__tests__/charts
import { describe, expect, it } from 'vitest';
import { xLabels } from '../charts';

describe('the labels under the commits', () => {
  const point = (id, date) => ({ id, label: id.slice(0, 8), date });

  it('say the day, and the short hash of the commits after the first of a day', () => {
    const points = [
      point('aaaaaaaa1', '2026-12-07T12:00:00'),
      point('bbbbbbbb2', '2026-12-08T09:00:00'),
      point('cccccccc3', '2026-12-08T10:00:00'),
      point('dddddddd4', '2026-12-08T11:00:00'),
      point('eeeeeeee5', '2026-12-09T12:00:00'),
    ];
    expect(xLabels(points, [0, 1, 2, 3, 4])).toEqual(['Dec 7', 'Dec 8', 'ccccccc', 'ddddddd', 'Dec 9']);
    // only the commits labeled count
    expect(xLabels(points, [1, 4])).toEqual(['Dec 8', 'Dec 9']);
  });

  it('say the year when the commits cover several: on the first label, and where it changes', () => {
    const points = ['2021-08-02', '2021-10-04', '2022-09-21', '2023-01-16', '2023-12-22'].map((day, i) => point(`${i}`.repeat(9), `${day}T12:00:00`));
    expect(xLabels(points, [0, 1, 2, 3, 4])).toEqual(['Aug 2, 2021', 'Oct 4', 'Sep 21, 2022', 'Jan 16, 2023', 'Dec 22']);
    // the same day of two years isn't the same day
    expect(xLabels([point('a', '2021-08-02T12:00:00'), point('b', '2022-08-02T12:00:00')], [0, 1])).toEqual(['Aug 2, 2021', 'Aug 2, 2022']);
  });

  it('name commits without a date by their hash', () => {
    expect(xLabels([point('aaaaaaaa1', undefined)], [0])).toEqual(['aaaaaaa']);
  });
});
