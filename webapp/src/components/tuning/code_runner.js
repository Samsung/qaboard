// Runs the code of the values to try (code.js) in a worker, so that code that never ends doesn't freeze the page:
// after TIMEOUT_MS the worker is stopped, and the form says why. Without workers (jsdom, in tests), it runs here.
//
// The code may not be the person's own: "Start from a previous batch" fills the form with what others wrote, and it
// runs as soon as it is in the form. So the worker starts from a data: URL, in an origin of its own (opaque): its
// requests to QA-Board are another website's, without the person's session (no cookies; writes refused as
// cross-site, backend/actor.py). A worker loaded from our own URL could use the API as them.
import { useEffect, useState } from 'react';

import { run_code } from './code';
// the worker runs code.js alone: it imports nothing
// oxlint-disable-next-line import/default -- Vite gives the file's text
import code_source from './code.js?raw';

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

const worker_source = `${code_source.replace(/^export /gm, '')}
self.addEventListener('message', ({ data: { id, text } }) => {
  self.postMessage({ id, result: run_code_as_data(text) });
});
`;
export const worker_url = `data:text/javascript;charset=utf-8,${encodeURIComponent(worker_source)}`;
export const no_worker_error = "This browser could not start a worker to run the code apart from the page: write the values as JSON, or use the table";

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
  const started = new Worker(worker_url);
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
    // never in the page instead: it would run with the person's session
    resolve({ error: no_worker_error, line: null });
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
  if (results.has(text)) return results.get(text);
  if (!workers) {
    // jsdom
    const result = run_code(text);
    remember(text, result);
    return result;
  }
  return state.text === text ? state.result : { pending: true };
};

/** Stops the code running, and forgets the worker and the results: for tests */
export const reset_code_runner = () => {
  if (running) clearTimeout(running.timer);
  running = null;
  stop_worker();
  results.clear();
};
