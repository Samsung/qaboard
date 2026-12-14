// The slow work on point clouds: reading files and computing distances. Runs in a Web Worker (worker.js) when there
// is one, so that the page stays responsive with millions of points, else here (tests).
import { build_tree, distance_stats, nearest_distances } from './nearest';
import { parseCloud } from './parse';

export const tasks = {
  parse: ({ buffer, max_points }) => parseCloud(buffer, { max_points }),
  // the distance of each cloud's points to the nearest point of `target`. shift: added to the clouds' points
  distances: ({ target, clouds }) => {
    const tree = build_tree(target);
    return clouds.map(({ positions, shift }) => {
      const distances = nearest_distances(tree, positions, shift);
      return { distances, stats: distance_stats(distances) };
    });
  },
};

// The buffers to transfer instead of copying, in a task's result
export const buffers_of = result => {
  const values = (Array.isArray(result) ? result : [result]).flatMap(r => (ArrayBuffer.isView(r) ? [r] : Object.values(r ?? {})));
  return [...new Set(values.filter(ArrayBuffer.isView).map(array => array.buffer))];
};

let worker;
let next_id = 0;
const pending = new Map();
const start_worker = () => {
  if (typeof Worker === 'undefined') return null;
  if (worker === undefined) {
    try {
      worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
    } catch {
      worker = null;
      return null;
    }
    worker.addEventListener('message', ({ data: { id, result, error } }) => {
      const { resolve, reject } = pending.get(id) ?? {};
      pending.delete(id);
      if (error !== undefined) reject?.(new Error(error));
      else resolve?.(result);
    });
    worker.addEventListener('error', event => {
      for (const { reject } of pending.values()) reject(new Error(event.message || 'The point cloud worker failed'));
      pending.clear();
    });
  }
  return worker;
};

// Runs a task, in the worker if there is one. transfer: buffers of the payload the caller doesn't need anymore
export const run_task = (task, payload, transfer = []) => {
  const w = start_worker();
  if (!w) return Promise.resolve().then(() => tasks[task](payload));
  const id = next_id++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    w.postMessage({ id, task, payload }, transfer);
  });
};
