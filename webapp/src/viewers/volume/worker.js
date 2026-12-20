// The Web Worker of volumes: see tasks.js
import { tasks } from './tasks';

self.addEventListener('message', async ({ data: { id, task, payload } }) => {
  let result;
  try {
    result = await tasks[task](payload);
  } catch (error) {
    self.postMessage({ id, error: error?.message ?? String(error) });
    return;
  }
  // the voxels move, they aren't copied
  self.postMessage({ id, result }, result?.data?.buffer ? [result.data.buffer] : []);
});
