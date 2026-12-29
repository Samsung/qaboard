// The Web Worker of fields: see engine.js
import { tasks, transferred } from './engine';

self.addEventListener('message', async ({ data: { id, task, payload } }) => {
  let result;
  try {
    result = await tasks[task](payload);
  } catch (error) {
    self.postMessage({ id, error: error?.message ?? String(error) });
    return;
  }
  self.postMessage({ id, result }, transferred(result));
});
