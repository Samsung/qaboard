// @ts-check
// Runs that miss their targets: they worked, and their result isn't good enough. Not failures. The server decides when
// results arrive (backend/backend/missed.py): output.missed says why, batch.missed_outputs counts them among valid_outputs.

/** @import { Batch, Run } from "../api/types" */
/** @import { Missed } from "../api/schema" */
/** @typedef {Pick<Run, "is_failed" | "is_pending" | "missed"> | null | undefined} Output */

// [{ reason }] or [{ metric, value, target, smaller_is_better }]. Empty for runs that failed (they're failed), that
// aren't finished, that miss nothing, and for runs and servers from before it was saved.
/** @type {NonNullable<Missed>} */
const none = [];
/** @type {(output: Output) => NonNullable<Missed>} */
export const missed_of = output => !output || output.is_failed || output.is_pending || !Array.isArray(output.missed) ? none : output.missed;
/** @type {(output: Output) => boolean} */
export const misses_targets = output => missed_of(output).length > 0;

/** @type {(batch: Partial<Pick<Batch, "missed_outputs">> | null | undefined) => number} */
export const nb_missed = batch => batch?.missed_outputs ?? 0;
// "1 misses its targets", "3 miss their targets"
/** @type {(count: number) => string} */
export const missed_text = count => count === 1 ? '1 misses its targets' : `${count} miss their targets`;
