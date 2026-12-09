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

  it('name commits without a date by their hash', () => {
    expect(xLabels([point('aaaaaaaa1', undefined)], [0])).toEqual(['aaaaaaa']);
  });
});
