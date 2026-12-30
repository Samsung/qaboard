// @ts-check
// Whether people changed the annotations that a run and its reference both used, since the reference's run: the same code would then give
// other numbers. Like annotations_change in qaboard/run_annotations.py, both tested on tests/fixtures/annotations-change.json
/** @import { Mismatch, Run } from "../api/types" */
import { INPUT_REGION, is_region, regions_overlap } from "./runArea";
import { is_object } from "./types";

/** @typedef {{ added?: number, removed?: number, changed?: number }} AnnotationsChange */
/** @typedef {Partial<Pick<Run, "data" | "extra_parameters">>} AnnotatedRun */

const where = ['type', 'x', 'y', 'w', 'h', 'start', 'end'];
/** @type {(value: any) => any} */
const sorted = value => Array.isArray(value) ? value.map(sorted)
  : is_object(value) ? Object.fromEntries(Object.keys(value).sort().map(key => [key, sorted(value[key])])) : value;
// what results depend on: not what people arrange around (descriptions, colors, the order of the labels, the set's name)
/** @type {(annotation: Record<string, any>) => string} */
const content = annotation => JSON.stringify([[...annotation.labels ?? []].sort(), where.map(key => annotation.region?.[key] ?? null), sorted(Object.keys(annotation.attributes ?? {}).length ? annotation.attributes : null)]);

/** @type {(run: AnnotatedRun, reference: AnnotatedRun) => AnnotationsChange | null} */
const change_between = (run, reference) => {
  const used = run.data?.annotations_used, used_before = reference.data?.annotations_used;
  const listed = run.data?.annotations ?? [], listed_before = reference.data?.annotations ?? [];
  if (listed.length !== used?.count || listed_before.length !== used_before?.count) return {};
  // a run about a region only counts those that overlap it: a box moved elsewhere in the image doesn't change what's there
  const about = run.extra_parameters?.[INPUT_REGION];
  const near = is_region(about)
    ? new Set([...listed, ...listed_before].filter(a => !is_region(a.region) || regions_overlap(a.region, about)).map(a => a.id))
    : null;
  /** @type {(annotations: any[]) => Map<any, string>} */
  const by_id = annotations => new Map(annotations.filter(a => !near || near.has(a.id)).map(a => [a.id, content(a)]));
  const now = by_id(listed), then = by_id(listed_before);
  const added = [...now.keys()].filter(id => !then.has(id)).length, removed = [...then.keys()].filter(id => !now.has(id)).length;
  const changed = [...now].filter(([id, text]) => then.has(id) && then.get(id) !== text).length;
  return added || removed || changed ? { added, removed, changed } : null;
};

// the pages ask for each metric of each run
/** @type {WeakMap<object, WeakMap<object, AnnotationsChange | null>>} */
const known = new WeakMap();

// null when they had the same, or when one of them had none. {} when they differ but one had more than what the server keeps
/** @type {(run: AnnotatedRun | null | undefined, reference: AnnotatedRun | null | undefined) => AnnotationsChange | null} */
export const annotations_change = (run, reference) => {
  const used = run?.data?.annotations_used, used_before = reference?.data?.annotations_used;
  if (!run || !reference || !is_object(used) || !is_object(used_before) || (used.version === used_before.version && used.digest === used_before.digest)) return null;
  const of_run = known.get(used) ?? new WeakMap();
  known.set(used, of_run);
  if (!of_run.has(used_before)) of_run.set(used_before, change_between(run, reference));
  return of_run.get(used_before) ?? null;
};

// The reference run a run's numbers are compared with: none when it's about another area, or when someone changed the annotations they used in between.
// Its images still show next to it. Like is_comparable in qaboard/matching.py
/** @type {<R>(run: (AnnotatedRun & { reference_mismatch?: Mismatch | null }) | null | undefined, reference: R) => R | undefined} */
export const compared_run = (run, reference) =>
  run?.reference_mismatch?.region || annotations_change(run, /** @type {AnnotatedRun} */ (reference)) ? undefined : reference;

// "2 added, 1 changed"
/** @type {(change: AnnotationsChange) => string} */
export const change_words = change =>
  /** @type {const} */ (['added', 'removed', 'changed']).filter(key => change[key]).map(key => `${change[key]} ${key}`).join(', ') || 'they differ';
