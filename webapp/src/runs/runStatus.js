// @ts-check
import { misses_targets } from "../metrics/missed";

// A run's status, the one way to read it. A running run is pending too: the server says so (Output.set_status, and a
// check constraint on outputs). Older servers left some runs that ended running: they aren't, and aren't polled.
/** @import { Run } from "../api/types" */
/** @type {(output?: Pick<Run, "is_pending" | "is_running"> | null) => boolean} */
export const is_running = output => !!(output?.is_pending && output?.is_running);

// 'failed', 'running', 'pending' (queued), 'missed' (it worked and misses its targets: src/metrics/missed.js) or 'succeeded'
/** @type {(output?: Run | null) => 'failed' | 'running' | 'pending' | 'missed' | 'succeeded'} */
export const run_status = output => {
  if (output?.is_failed) return 'failed';
  if (is_running(output)) return 'running';
  if (output?.is_pending) return 'pending';
  if (misses_targets(output)) return 'missed';
  return 'succeeded';
};

// Why it failed, in a line: why the server ended it (it stopped reporting...), why the run says it was stopped
// (qaboard/stopped.py), or its error (qaboard/active_run.py). undefined when nobody said.
/** @type {(output?: Pick<Run, "is_failed" | "data"> | null) => string | undefined} */
export const why_failed = output => output?.is_failed ? output.data?.failed_reason ?? output.data?.stopped ?? output.data?.error : undefined;
