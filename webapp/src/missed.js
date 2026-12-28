// Runs that miss their targets: they worked, and their result isn't good enough. Not failures. The server decides when
// results arrive (backend/backend/missed.py): output.missed says why, batch.missed_outputs counts them among valid_outputs.

// [{ reason }] or [{ metric, value, target, smaller_is_better }]. Empty for runs that failed (they're failed), that
// aren't finished, that miss nothing, and for runs and servers from before it was saved.
const none = [];
export const missed_of = output => !output || output.is_failed || output.is_pending || !Array.isArray(output.missed) ? none : output.missed;
export const misses_targets = output => missed_of(output).length > 0;

export const nb_missed = batch => batch?.missed_outputs ?? 0;
// "1 misses its targets", "3 miss their targets"
export const missed_text = count => count === 1 ? '1 misses its targets' : `${count} miss their targets`;
