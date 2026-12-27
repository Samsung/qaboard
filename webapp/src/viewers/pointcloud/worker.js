// The Web Worker of point clouds: see tasks.js
import { buffers_of, tasks } from './tasks';

self.addEventListener('message', ({ data: { id, task, payload } }) => {
  let result;
  try {
    result = tasks[task](payload);
  } catch (error) {
    self.postMessage({ id, error: error?.message ?? String(error) });
    return;
  }
  self.postMessage({ id, result }, buffers_of(result));
});
