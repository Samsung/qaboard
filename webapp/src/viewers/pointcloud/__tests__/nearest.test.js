import { describe, expect, it } from 'vitest';

import { build_tree, distance_stats, nearest_distances, spatial_order } from '../nearest';
import { run_task } from '../tasks';

// a deterministic pseudo-random cloud
const random_cloud = (n, seed = 1) => {
  let state = seed;
  const random = () => (state = (state * 16807) % 2147483647) / 2147483647;
  return Float32Array.from({ length: 3 * n }, (_, i) => random() * (i % 3 === 2 ? 2 : 50));
};
const brute_force = (target, query, i, shift = [0, 0, 0]) => {
  let best = Infinity;
  for (let k = 0; k < target.length; k += 3) {
    const d = (target[k] - query[3 * i] - shift[0]) ** 2 + (target[k + 1] - query[3 * i + 1] - shift[1]) ** 2 + (target[k + 2] - query[3 * i + 2] - shift[2]) ** 2;
    best = Math.min(best, d);
  }
  return Math.sqrt(best);
};

describe('nearest_distances', () => {
  it('finds the distance to the nearest point, as brute force does', () => {
    const target = random_cloud(3000, 1);
    const query = random_cloud(500, 2);
    const distances = nearest_distances(build_tree(target), query);
    for (let i = 0; i < 500; i++) expect(distances[i]).toBeCloseTo(brute_force(target, query, i), 5);
    // shifted: clouds read with different origins
    const shifted = nearest_distances(build_tree(target), query, [1, -2, 0.5]);
    for (let i = 0; i < 50; i++) expect(shifted[i]).toBeCloseTo(brute_force(target, query, i, [1, -2, 0.5]), 5);
  });

  it('is 0 for the points of the target, and handles duplicates and tiny clouds', () => {
    const target = Float32Array.from([1, 1, 1, 1, 1, 1, 2, 2, 2]);
    expect(Array.from(nearest_distances(build_tree(target), target))).toEqual([0, 0, 0]);
    expect(Array.from(nearest_distances(build_tree(new Float32Array(0)), target))).toEqual([Infinity, Infinity, Infinity]);
  });

  it('goes through points in Z-order', () => {
    const order = spatial_order(Float32Array.from([10, 10, 10, 0, 0, 0, 10, 0, 0]));
    expect(Array.from(order)).toEqual([1, 2, 0]);
  });

  it('runs as a task, with statistics', async () => {
    const [{ distances, stats }] = await run_task('distances', {
      target: Float32Array.from([0, 0, 0]),
      clouds: [{ positions: Float32Array.from([3, 4, 0, 0, 0, 1, 0, 0, 0, 0, 0, 2]), shift: [0, 0, 0] }],
    });
    expect(Array.from(distances)).toEqual([5, 1, 0, 2]);
    expect(stats).toMatchObject({ count: 4, mean: 2, max: 5, median: 2 });
    expect(stats.rmse).toBeCloseTo(Math.sqrt(30 / 4));
    expect(distance_stats(new Float32Array(0))).toBeNull();
  });
});
