// @ts-check
// Whether a run and its reference got other annotations: the same code would then give other numbers. Like annotations_change in
// qaboard/run_annotations.py, both tested on tests/fixtures/annotations-change.json
/** @import { Mismatch, Run } from "../api/types" */
import { INPUT_ANNOTATIONS, INPUT_REGION, is_region, regions_overlap } from "./runArea";
import { is_object } from "./types";

// added, removed, changed: how many, when people changed them, or when their batches ask for other sets, dates or labels (asked). only: the other one
// got none. {} when they differ but one had more than what the server keeps
/** @typedef {{ added?: number, removed?: number, changed?: number, asked?: boolean, only?: "run" | "reference" }} AnnotationsChange */
/** @typedef {Partial<Pick<Run, "data" | "extra_parameters" | "is_pending">>} AnnotatedRun */

const where = ['type', 'x', 'y', 'w', 'h', 'start', 'end'];
/** @type {(value: any) => any} */
const sorted = value => Array.isArray(value) ? value.map(sorted)
  : is_object(value) ? Object.fromEntries(Object.keys(value).sort().map(key => [key, sorted(value[key])])) : value;
// what results depend on: not what people arrange around (descriptions, colors, the order of the labels, the set's name)
/** @type {(annotation: Record<string, any>) => string} */
const content = annotation => JSON.stringify([[...annotation.labels ?? []].sort(), where.map(key => annotation.region?.[key] ?? null), sorted(Object.keys(annotation.attributes ?? {}).length ? annotation.attributes : null)]);

// The items of `some` left once each of `others` took one with the same key
/** @type {<T>(some: T[], others: T[], key: (item: T) => string) => T[]} */
const without = (some, others, key) => {
  /** @type {Map<string, number>} */
  const taken = new Map();
  for (const item of others) taken.set(key(item), (taken.get(key(item)) ?? 0) + 1);
  return some.filter(item => {
    const left = taken.get(key(item)) ?? 0;
    if (left > 0) taken.set(key(item), left - 1);
    return left === 0;
  });
};

/** @type {(run: AnnotatedRun, reference: AnnotatedRun) => AnnotationsChange | null} */
const change_between = (run, reference) => {
  const used = run.data?.annotations_used, used_before = reference.data?.annotations_used;
  const asked = run.extra_parameters?.[INPUT_ANNOTATIONS], asked_before = reference.extra_parameters?.[INPUT_ANNOTATIONS];
  const other_question = is_object(asked) && is_object(asked_before) && JSON.stringify(sorted(asked)) !== JSON.stringify(sorted(asked_before)) ? { asked: true } : {};
  /** @type {any[]} */
  let listed = run.data?.annotations ?? [], listed_before = reference.data?.annotations ?? [];
  if (listed.length !== used?.count || listed_before.length !== used_before?.count) return other_question;
  // a run about a region only counts those that overlap it: a box moved elsewhere in the image doesn't change what's there
  const about = run.extra_parameters?.[INPUT_REGION];
  if (is_region(about)) {
    const is_near = /** @param {any} a */ a => !is_region(a.region) || regions_overlap(a.region, about);
    // one that left the region counts, on both sides
    const ids = new Set([...listed, ...listed_before].filter(is_near).map(a => a.id ?? null).filter(id => id !== null));
    [listed, listed_before] = [listed, listed_before].map(some => some.filter(a => ids.has(a.id) || is_near(a)));
  }
  // those that say the same are the same: with the same id first, then any (a set imported again under another name)
  let [now, then] = [listed, listed_before].map(some => some.map(a => ({ id: a.id ?? null, text: content(a) })));
  for (const key of [/** @param {any} a */ a => `${a.id} ${a.text}`, /** @param {any} a */ a => a.text]) [now, then] = [without(now, then, key), without(then, now, key)];
  // of the others, those with the same id are one that changed
  const before = new Set(then.map(a => a.id));
  const changed = new Set(now.map(a => a.id).filter(id => id !== null && before.has(id))).size;
  return now.length || then.length ? { ...other_question, added: now.length - changed, removed: then.length - changed, changed } : null;
};

// Whether the only annotation it got is the region it's about, and nobody asked to score it against some
/** @type {(run: AnnotatedRun) => boolean} */
const is_a_crop = run => {
  const about = run.extra_parameters?.[INPUT_REGION], listed = run.data?.annotations ?? [];
  if (run.extra_parameters?.[INPUT_ANNOTATIONS] !== undefined || !is_region(about) || listed.length !== 1 || run.data?.annotations_used?.count !== 1) return false;
  const region = /** @type {any} */ (listed[0]).region;
  return ['x', 'y', 'w', 'h', 'start', 'end'].every(key => (region?.[key] ?? null) === (/** @type {any} */ (about)[key] ?? null));
};

// the pages ask for each metric of each run
/** @type {WeakMap<object, WeakMap<object, AnnotationsChange | null>>} */
const known = new WeakMap();

// null when they got the same, or both none
/** @type {(run: AnnotatedRun | null | undefined, reference: AnnotatedRun | null | undefined) => AnnotationsChange | null} */
export const annotations_change = (run, reference) => {
  if (!run || !reference) return null;
  const used = run.data?.annotations_used, used_before = reference.data?.annotations_used;
  if (!is_object(used) || !is_object(used_before)) {
    if (!is_object(used) && !is_object(used_before)) return null;
    const [marked, other] = is_object(used) ? [run, reference] : [reference, run];
    // not a run (they always have `data`), or it didn't say yet. A crop of what someone marked, compared with a crop of the same place:
    // the region is all they got
    return !is_object(other.data) || other.is_pending || is_a_crop(marked) ? null : { only: marked === run ? 'run' : 'reference' };
  }
  if (used.version === used_before.version && used.digest === used_before.digest) return null;
  const of_run = known.get(used) ?? new WeakMap();
  known.set(used, of_run);
  if (!of_run.has(used_before)) of_run.set(used_before, change_between(run, reference));
  return of_run.get(used_before) ?? null;
};

// The reference run a run's numbers are compared with: none when it's about another area, or when they got other annotations.
// Its images still show next to it. Like is_comparable in qaboard/matching.py
/** @type {<R>(run: (AnnotatedRun & { reference_mismatch?: Mismatch | null }) | null | undefined, reference: R) => R | undefined} */
export const compared_run = (run, reference) =>
  run?.reference_mismatch?.region || annotations_change(run, /** @type {AnnotatedRun} */ (reference)) ? undefined : reference;

// "2 added, 1 changed"
/** @type {(change: AnnotationsChange) => string} */
export const change_words = change => {
  if (change.only) return change.only === 'run' ? 'the reference has none' : 'only the reference has some';
  const counts = /** @type {const} */ (['added', 'removed', 'changed']).filter(key => change[key]).map(key => `${change[key]} ${key}`).join(', ');
  return change.asked ? ['other sets, dates or labels', counts].filter(Boolean).join(': ') : counts || 'they differ';
};

// A tag's words, why their numbers aren't compared, and what to do
/** @type {(change: AnnotationsChange) => { tag: string, why: string, advice: string }} */
export const why_not_compared = change => {
  if (change.only === 'run')
    return { tag: 'Reference has no annotations', why: "The run was scored against annotations, its reference wasn't", advice: 'Run the reference with the same annotations to compare them' };
  if (change.only === 'reference')
    return { tag: 'No annotations', why: "The reference was scored against annotations, the run wasn't", advice: 'Run both with the same annotations to compare them' };
  if (change.asked)
    return { tag: 'Other annotations', why: `Their batches ask for other annotations (${change_words(change)})`, advice: 'Run the reference with the same sets and labels to compare them' };
  return { tag: 'Annotations changed', why: `Someone changed their annotations since the reference ran (${change_words(change)})`, advice: 'Run the reference again to compare them' };
};
