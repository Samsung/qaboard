// The page's side of the fields: the worker that has the numbers (engine.js), the files it has open, and what the viewer
// shows of them, as queries.
import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { fileQuery } from '../../api/queries';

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
      for (const { reject } of pending.values()) reject(new Error(event.message || 'The worker that reads the files failed'));
      pending.clear();
    });
  }
  return worker;
};
// Runs a task of engine.js, in the worker if there is one. transfer: buffers of the payload we don't need anymore
export const run_task = (task, payload, transfer = []) => {
  const w = start_worker();
  if (!w) return import('./engine').then(({ tasks }) => tasks[task](payload));
  const id = next_id++;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    w.postMessage({ id, task, payload }, transfer);
  });
};


// The files open in the worker are closed when the queries that opened them are dropped from the cache
const watched = new WeakSet();
const close_dropped_files = client => {
  if (watched.has(client)) return;
  watched.add(client);
  client.getQueryCache().subscribe(({ type, query }) => {
    if (type === 'removed' && query.queryKey[0] === 'field' && query.state.data) run_task('close', { file: query.state.data.id });
  });
};

let opened = 0;
const permanent = error => Object.assign(error, { unreadable: true });
const retry = (failures, error) => !error?.unreadable && failures < 2;

// A file's variables: { id, format, refused, variables }. Its numbers are only in the worker.
export const useFieldFile = (url, { is_running, enabled = true } = {}) => {
  const file = fileQuery(url, { is_running, responseType: 'arraybuffer' });
  const query = useQuery({
    queryKey: ['field', url],
    queryFn: async context => {
      close_dropped_files(context.client);
      const previous = context.client.getQueryData(context.queryKey);
      const buffer = await file.queryFn(context);
      const id = `${url}#${++opened}`;
      const summary = await run_task('open', { file: id, buffer }, buffer instanceof ArrayBuffer ? [buffer] : []).catch(error => { throw permanent(error); });
      // a run still going wrote it again: what's shown of the previous version goes in a moment
      if (previous) setTimeout(() => run_task('close', { file: previous.id }), 10_000);
      return { id, ...summary };
    },
    retry,
    enabled: !!url && enabled,
    staleTime: file.staleTime,
    gcTime: 60_000,
  });
  return url && enabled ? query : { isPending: false, isError: false, data: undefined };
};

// What the viewer shows: { first, second, difference }. first, second: planes ({ ref, width, height, unit, stats, grid, steps }),
// difference: { refused } or { refused: null, stats }, first - second. The previous ones stay while people step along.
export const usePlanes = (first, second, labels) => useQuery({
  queryKey: ['field-planes', first, second, labels],
  queryFn: async () => {
    const describe = async ref => (ref ? { ref, ...await run_task('describe', ref) } : null);
    const [a, b, difference] = await Promise.all([describe(first), describe(second), first && second ? run_task('compare', { first, second, labels }) : null]).catch(error => { throw permanent(error); });
    return { first: a, second: b, difference };
  },
  retry,
  enabled: !!first,
  staleTime: Infinity,
  gcTime: 60_000,
  placeholderData: keepPreviousData,
});

// A tile of the image viewer (its sources.js, serverLayers.jsx), as a canvas
export const load_tile = async payload => {
  const { width, height, pixels } = await run_task('tile', payload);
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  canvas.getContext('2d').putImageData(new ImageData(pixels, width, height), 0, 0);
  return canvas;
};
// Its getPixels: the values themselves
export const get_values = (image, region) => run_task('values', { ref: image.ref, region });
