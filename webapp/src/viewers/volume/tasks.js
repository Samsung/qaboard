// The slow work on volumes: decompressing and reading files, the values' percentiles, the labels' sizes. Runs in a
// Web Worker (worker.js) when there is one, so that the page stays responsive with large volumes, else here (tests).
import { parseNifti } from './nifti';
import { as_labels, intensity_stats, label_stats } from './slices';

export const tasks = {
  // kind: 'labels' for label maps: integers, with what each label takes; else intensities, with their range
  parse: async ({ buffer, kind }) => {
    const volume = await parseNifti(buffer);
    if (kind === 'labels') {
      const labels = as_labels(volume);
      return { ...labels, ...label_stats(labels) };
    }
    return { ...volume, stats: intensity_stats(volume) };
  },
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
      for (const { reject } of pending.values()) reject(new Error(event.message || 'The volume worker failed'));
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
