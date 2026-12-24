import { misses_targets } from "./missed";

// A run's status, the one way to read it. A running run is pending too: the server says so (Output.set_status, and a
// check constraint on outputs). Older servers left some runs that ended running: they aren't, and aren't polled.
export const is_running = output => !!(output?.is_pending && output?.is_running);

// 'failed', 'running', 'pending' (queued), 'missed' (it worked and misses its targets: src/missed.js) or 'succeeded'
export const run_status = output => {
  if (output?.is_failed) return 'failed';
  if (is_running(output)) return 'running';
  if (output?.is_pending) return 'pending';
  if (misses_targets(output)) return 'missed';
  return 'succeeded';
};
