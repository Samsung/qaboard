// Runs the code of the values to try (code.js) in a worker, so that code that never ends doesn't freeze the page:
// after TIMEOUT_MS the worker is stopped, and the form says why. Without workers (tests), it runs here.
import { useEffect, useState } from 'react';

import { evaluate_code } from './code';

export const TIMEOUT_MS = 2000;
export const timeout_error = `The code ran for more than ${TIMEOUT_MS / 1000} s and was stopped: does a loop never end?`;

// what each text returned, so that going back to a text, or rendering again, doesn't run it again
const results = new Map();
const MAX_RESULTS = 50;
const remember = (text, result) => {
  results.delete(text);
  results.set(text, result);
  if (results.size > MAX_RESULTS) results.delete(results.keys().next().value);
};

let worker = null;
let running = null; // {id, timer, resolve}
let last_id = 0;

const stop_worker = () => {
  worker?.terminate();
  worker = null;
};

const finish = (id, result) => {
  if (!running || running.id !== id) return;
  clearTimeout(running.timer);
  const { resolve } = running;
  running = null;
  resolve(result);
};

// The worker is reused from run to run: it answers the run that is `running`
const start_worker = () => {
  const started = new Worker(new URL('./code.worker.js', import.meta.url), { type: 'module' });
  started.addEventListener('message', ({ data }) => finish(data?.id, data?.result));
  started.addEventListener('error', event => {
    event.preventDefault?.();
    const id = running?.id;
    stop_worker();
    finish(id, { error: event.message || 'The code failed', line: null });
  });
  return started;
};

/** Runs the code in the worker: resolves with its result, or null if newer code replaced it before it ended */
const run_in_worker = text => new Promise(resolve => {
  // one run at a time: the one still running is for text people already changed
  if (running) {
    clearTimeout(running.timer);
    running.resolve(null);
    running = null;
    stop_worker();
  }
  try {
    worker ??= start_worker();
  } catch {
    // no workers here: run it in the page
    resolve(evaluate_code(text));
    return;
  }
  const id = ++last_id;
  running = {
    id,
    resolve,
    timer: setTimeout(() => {
      stop_worker();
      finish(id, { error: timeout_error, line: null });
    }, TIMEOUT_MS),
  };
  worker.postMessage({ id, text });
});

export const can_use_workers = () => typeof Worker !== 'undefined';

/**
 * What the code returns: {value} or {error, line} (code.js), {pending: true} while it runs, null without code.
 */
export const useCodeResult = text => {
  const workers = can_use_workers();
  const [state, setState] = useState({ text: null, result: null });
  useEffect(() => {
    if (text === null || text === undefined || !workers || results.has(text)) return undefined;
    let current = true;
    run_in_worker(text).then(result => {
      if (!result) return;
      remember(text, result);
      if (current) setState({ text, result });
    });
    return () => { current = false; };
  }, [text, workers]);
  if (text === null || text === undefined) return null;
  if (!workers) return evaluate_code(text);
  if (results.has(text)) return results.get(text);
  return state.text === text ? state.result : { pending: true };
};

/** Stops the code running, and forgets the worker and the results: for tests */
export const reset_code_runner = () => {
  if (running) clearTimeout(running.timer);
  running = null;
  stop_worker();
  results.clear();
};
