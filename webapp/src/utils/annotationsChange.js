// @ts-check
// Whether people changed the annotations that a run and its reference both used, since the reference's run: part of their difference
// may come from there. Like annotations_change in qaboard/run_annotations.py, both tested on tests/fixtures/annotations-change.json
/** @import { Run } from "../api/types" */
import { is_object } from "./types";

/** @typedef {{ added?: number, removed?: number, changed?: number }} AnnotationsChange */

// what results can depend on: not the versions nor the colors
/** @type {(annotation: Record<string, any>) => string} */
const content = annotation => JSON.stringify([
  annotation.set ?? null, annotation.labels ?? null, annotation.description ?? null,
  Object.entries(annotation.region ?? {}).sort(([a], [b]) => a < b ? -1 : 1),
]);

// null when they had the same, or when one of them had none. {} when they differ but one had more than what the server keeps
/** @type {(run: Partial<Pick<Run, "data">> | null | undefined, reference: Partial<Pick<Run, "data">> | null | undefined) => AnnotationsChange | null} */
export const annotations_change = (run, reference) => {
  const used = run?.data?.annotations_used, used_before = reference?.data?.annotations_used;
  if (!is_object(used) || !is_object(used_before) || used.digest === used_before.digest) return null;
  const listed = run?.data?.annotations ?? [], listed_before = reference?.data?.annotations ?? [];
  if (listed.length !== used.count || listed_before.length !== used_before.count) return {};
  const now = new Map(listed.map(a => [a.id, content(a)])), then = new Map(listed_before.map(a => [a.id, content(a)]));
  const added = [...now.keys()].filter(id => !then.has(id)).length, removed = [...then.keys()].filter(id => !now.has(id)).length;
  const changed = [...now].filter(([id, text]) => then.has(id) && then.get(id) !== text).length;
  return added || removed || changed ? { added, removed, changed } : null;
};

// "2 added, 1 changed"
/** @type {(change: AnnotationsChange) => string} */
export const change_words = change =>
  /** @type {const} */ (['added', 'removed', 'changed']).filter(key => change[key]).map(key => `${change[key]} ${key}`).join(', ') || 'they differ';
