// @ts-check
// Which reference run each run is compared with.
//
// Without rules, it's what the backend does for `qa gate` and the API (backend/backend/compare.py, `matching_output`):
// the same input (in the run's database, else in another), else the same metadata.id, then the closest settings and the
// same platform. A run about a region of its input goes with the same annotation's, else the same box's, never another
// area's (area_rank in ../utils/runArea.js). Both are tested against tests/fixtures/matching.json (src/__tests__/matchingOutput.test.js) and
// metrics-compare.json (src/utils/__tests__/compare.test.jsx): change one, change the other.
// With the rules users add on the commit page (src/matching/rules.js), the web app can pair runs by name, prefer some
// reference runs, or pin one. The backend doesn't know them: to port them, port names.js's `rename`, rules.js's
// `run_facts` and the pins to qaboard/matching.py, with a shared fixture like metrics-compare.json.
import { config_distance } from "../configurations/tokens";
import { name_changes, name_rewrite, names_by_likeness, paired_name, rule_of_change, similar_positions } from "./names";
import { INPUT_REGION, area_of, area_rank } from "../utils/runArea";
import { add_rules, preferences_for, preferred_score, without_pin } from "./rules";
/** @import { AnyBatch, Fact, FilteredBatch, Mismatch, NoRun, PairRule, ReferenceMatch, ReferenceRules, Run, RunIndex } from "../api/types" */
/**
 * A reference run that could do. Those of the kind "other" have a `likeness`, and no distances
 * @typedef {{ o: Run, position: number, kind: keyof typeof RANK, rank: number, preferred: number, likeness?: number,
 *   area?: number, redrawn?: number, other_database?: number, dist_configurations?: number, dist_extra_parameters?: number }} Candidate
 * @typedef {Candidate & { area: number, redrawn: number, other_database: number, dist_configurations: number, dist_extra_parameters: number }} Measured
 */
/** @typedef {{ pairs: PairRule[], prefer: Fact[] }} Added */
/** @typedef {AnyBatch & { filtered?: FilteredBatch["filtered"] }} Runs */

/** @type {NoRun} */
const empty_output = { metrics: undefined, extra_parameters: {} };

// The same parameters, but which region of the input the runs are about: that isn't one of their settings
/** @type {(output: Run, o: Run) => boolean} */
const same_parameters = (output, o) => {
  if (o.extra_parameters_str === output.extra_parameters_str) return true;
  if (!area_of(output) && !area_of(o)) return false;
  const [a, b] = [output, o].map(run => JSON.stringify({ ...run.extra_parameters, [INPUT_REGION]: undefined }));
  return a === b;
};

// How different a reference run is, high => more different
// (any: TypeScript refuses numbers from true and false)
/** @type {(output: Run, o: Run) => number} */
const match_score = (output, o) =>
  16 * (/** @type {any} */ ((area_of(o)?.box !== area_of(output)?.box)) | 0) +
  8 * (/** @type {any} */ ((o.input_path !== output.input_path)) | 0) +
  4 * (/** @type {any} */ ((o.configurations_str !== output.configurations_str)) | 0) +
  2 * (/** @type {any} */ ((o.platform !== output.platform)) | 0) +
  1 * (/** @type {any} */ (!same_parameters(output, o)) | 0);
/** @type {(output: Run, o: Run) => NonNullable<Mismatch["region"]>} */
const region_of = (output, o) => {
  const not_read = o.data?.region_not_read === true;
  return {
    ...(not_read ? {} : area_of(o)?.region),
    redrawn: not_read === (output.data?.region_not_read === true) && area_rank(area_of(output), area_of(o)) === 0,
  };
};
// `region`: the reference run's, when it's about another area: its annotation was redrawn, people picked the run, or one of the two
// runs never read its region (data.region_not_read). Without a box: the whole input
/** @type {(output: Run, o: Run, score: number) => Mismatch} */
const mismatch_of = (output, o, score) => ({
  test_input_path: score & 8 ? o.test_input_path : null,
  configurations: score & 4 ? o.configurations : null,
  platform: score & 2 ? o.platform : null,
  extra_parameters: score & 1 ? o.extra_parameters : null,
  ...(score & 16 && { region: region_of(output, o) }),
});

// Kinds of reference runs, the likeliest first: paired by users' name rules, on the same input, with the same
// metadata.id. "similar" names, and all the "other" reference runs, are only offered in the picker.
const RANK = { pair: 0, input: 1, id: 2, similar: 3, other: 4 };
/** @type {Readonly<ReferenceMatch>} */
const SAME_RUN = Object.freeze({ by: 'input', others: 0, tied: 0, preferred: false });

// The order of the reference runs that could do. Without rules (no pair, no preference), it's compare.py's sort_key:
// the same input first (rank), in its own database, then the closest configuration, tuning parameters, and the same platform.
// `preferences`: false to order them as if users had none
/** @type {(output: Run, options?: { preferences?: boolean }) => (a: Measured, b: Measured) => number} */
const closer = (output, { preferences = true } = {}) => (a, b) =>
  (a.rank - b.rank) ||
  (a.area - b.area) ||
  (preferences ? b.preferred - a.preferred : 0) ||
  (a.other_database - b.other_database) ||
  (a.dist_configurations - b.dist_configurations) ||
  (a.dist_extra_parameters - b.dist_extra_parameters) ||
  (/** @type {any} */ ((b.o.platform === output.platform)) - /** @type {any} */ ((a.o.platform === output.platform))) ||
  (a.redrawn - b.redrawn) ||
  // like Python's stable sort, ties keep the order of the reference runs
  (a.position - b.position);

// The same path in two databases is two inputs. Between runs that are on another path, the database says nothing
/** @type {(o: Run, output: Run, kind: keyof typeof RANK) => number} */
const in_other_database = (o, output, kind) => Number(
  kind === 'input' ? o.input_path !== output.input_path :
  kind === 'pair' ? o.test_input_database !== output.test_input_database :
  false
);

/** @type {(output: Run, index: RunIndex, renamed_positions: number[], prefer: Fact[]) => Array<Measured & { kind: "pair" | "input" | "id" }>} */
const candidates_of = (output, index, renamed_positions, prefer) => {
  const renamed = new Set(renamed_positions);
  const positions = new Set([
    ...renamed_positions,
    ...(index.by_input_path.get(output.input_path) ?? []),
    ...(index.by_test_input_path.get(output.test_input_path) ?? []),
    ...((output.test_input_metadata?.id && index.by_metadata_id.get(output.test_input_metadata.id)) || []),
  ]);
  const area = area_of(output);
  const candidates = [...positions].flatMap(position => {
    const o = index.outputs[position];
    const area_o = area_of(o), found_area = area_rank(area, area_o);
    // people paired these inputs by name: then any of its runs do, the same area's first
    if (found_area === null && !renamed.has(position)) return [];
    const same_input = o.input_path === output.input_path || o.test_input_path === output.test_input_path;
    /** @type {"pair" | "input" | "id"} */
    const kind = renamed.has(position) ? 'pair' : same_input ? 'input' : 'id';
    return {
      o,
      position,
      kind,
      rank: RANK[kind],
      area: found_area ?? 2,
      redrawn: Number(area?.box !== area_o?.box),
      other_database: in_other_database(o, output, kind),
      preferred: preferred_score(o, prefer),
      dist_configurations: config_distance(o.configurations, output.configurations),
      dist_extra_parameters: config_distance(o.extra_parameters, output.extra_parameters),
    };
  });
  return candidates.sort(closer(output));
};

/** @type {(output: Run, index: RunIndex, pairs: PairRule[]) => number[]} */
const renamed_positions_of = (output, index, pairs) => {
  if (!pairs.length) return [];
  const renamed = paired_name(output.test_input_path, pairs);
  return renamed !== output.test_input_path ? index.by_test_input_path.get(renamed) ?? [] : [];
};

// Finds the reference output that best matches an output: { output_ref, mismatch, match }.
// Pass an index made with index_outputs(batch) when matching many outputs against the same batch.
// `rules`: what users changed, { pairs, prefer, pins } (src/matching/rules.js).
// `mismatch`: how the reference run differs, compared with the backend's. Its `alternatives` are the reference runs as
// close, only when there are some.
// `match`: how we found it, for the run cards: { by: 'pin' | 'pair' | 'input' | 'id', others: how many more could do,
// tied: mismatch.alternatives, preferred: the preferences changed the pick }, null without reference run.
/**
 * @param {{ output: Run, batch?: Runs, index?: RunIndex, rules?: ReferenceRules }} match  batch or index: at least one
 * @returns {{ output_ref: Run | NoRun, mismatch: Mismatch | null, match: ReferenceMatch | null }}
 */
export const matching_output = ({ output, batch, index, rules }) => {
  index = index ?? index_outputs(/** @type {Runs} */ (batch));
  const pairs = rules?.pairs ?? [], prefer = rules?.prefer ?? [];

  const pinned = rules?.pins?.[output.id];
  const pinned_position = pinned !== undefined ? index.by_id.get(String(pinned)) : undefined;
  if (pinned_position !== undefined) {
    const o = index.outputs[pinned_position];
    const score = match_score(output, o);
    return { output_ref: o, mismatch: score > 0 ? mismatch_of(output, o, score) : null, match: { by: 'pin', others: 0, tied: 0, preferred: false } };
  }

  const renamed_positions = renamed_positions_of(output, index, pairs);
  // Most of the time there's an identical run: no need to measure how different the others are
  // (not for regions of an input: another annotation can have had the same box)
  if (!renamed_positions.length && !prefer.length && !area_of(output)) {
    const exact = index.exact.get(run_key(output));
    if (exact !== undefined)
      return { output_ref: index.outputs[exact], mismatch: null, match: SAME_RUN };
  }

  const candidates = candidates_of(output, index, renamed_positions, prefer);
  const best = candidates[0];
  if (!best) return { output_ref: empty_output, mismatch: null, match: null };
  const score = match_score(output, best.o);
  const mismatch = score > 0 ? mismatch_of(output, best.o, score) : null;
  const alternatives = mismatch ? count_alternatives(candidates, output) : 0;
  if (alternatives > 0) /** @type {Mismatch} */ (mismatch).alternatives = alternatives;
  const preferred = best.preferred > 0 && candidates.reduce((a, c) => closer(output, { preferences: false })(c, a) < 0 ? c : a) !== best;
  return { output_ref: best.o, mismatch, match: { by: best.kind, others: candidates.length - 1, tied: alternatives, preferred } };
};

// How many other reference runs are as close as the one we picked: as many different settings, only how similar
// their values are (the distances' fractional part) made us choose. Runs on other inputs count: e.g. two reference
// shots with the same metadata.id and settings, we take the first.
/** @type {(candidates: Measured[], output: Run) => number} */
const count_alternatives = (candidates, output) => {
  const [best] = candidates;
  /** @type {(a: number, b: number) => boolean} */
  const same = (a, b) => Math.floor(a) === Math.floor(b);
  /** @param {Measured} c */
  const key = c => `${c.o.input_path}\u0000${c.o.configurations_str}\u0000${c.o.extra_parameters_str}`;
  const runs = new Set();
  for (const c of candidates.slice(1)) {
    if (c.rank !== best.rank || c.area !== best.area || c.preferred !== best.preferred || c.other_database !== best.other_database) continue;
    if ((c.o.platform === output.platform) !== (best.o.platform === output.platform)) continue;
    if (!same(c.dist_configurations, best.dist_configurations) || !same(c.dist_extra_parameters, best.dist_extra_parameters)) continue;
    if (key(c) === key(best)) continue;
    runs.add(key(c));
  }
  return runs.size;
};

// The reference runs users can pick for a run, the likeliest first, for the reference picker:
// [{ o, kind: 'pair' | 'input' | 'id' | 'similar' | 'other', ... }]. "similar": their name differs by one part
// (src/matching/names.js). With `all`, every other reference run follows as "other", the closest names first (their
// `likeness`, see names_by_likeness), then the preferred, on the same platform: users search them when nothing else
// fits. Without measuring how different their settings are: that's too slow for 100k runs.
/** @type {(search: { output: Run, batch?: Runs, index?: RunIndex, rules?: ReferenceRules, all?: boolean }) => Candidate[]} */
export const reference_candidates = ({ output, batch, index, rules, all = false }) => {
  index = index ?? index_outputs(/** @type {Runs} */ (batch));
  const pairs = rules?.pairs ?? [], prefer = rules?.prefer ?? [];
  const candidates = candidates_of(output, index, renamed_positions_of(output, index, pairs), prefer);
  const seen = new Set(candidates.map(c => c.o));
  const similar = similar_positions(paired_name(output.test_input_path, pairs), index)
    .filter(position => !seen.has(index.outputs[position]))
    .map(/** @returns {Measured} */ position => {
      const o = index.outputs[position];
      return { o, position, kind: 'similar', rank: RANK.similar, area: 0, redrawn: 0, other_database: 0, preferred: preferred_score(o, prefer), dist_configurations: config_distance(o.configurations, output.configurations), dist_extra_parameters: 0 };
    })
    .sort(closer(output));
  const listed = [...candidates, ...similar];
  if (!all) return listed;
  const taken = new Set(listed.map(c => c.position));
  /** @type {Candidate[]} */
  const others = [];
  for (const { positions, likeness } of names_by_likeness(paired_name(output.test_input_path, pairs), index)) {
    const runs = positions
      .filter(position => !taken.has(position))
      .map(/** @returns {Candidate} */ position => {
        const o = index.outputs[position];
        return { o, position, kind: 'other', rank: RANK.other, likeness, preferred: preferred_score(o, prefer) };
      });
    if (runs.length > 1) runs.sort((a, b) => (b.preferred - a.preferred) || (/** @type {any} */ ((b.o.platform === output.platform)) - /** @type {any} */ ((a.o.platform === output.platform))) || (a.position - b.position));
    others.push(...runs);
  }
  return [...listed, ...others];
};

// The rules that would compare every run like this one with a reference run like `candidate`: { added, rules }, null
// when there are none, and the pick is for this run only (a pin).
// For a name: its changes from the run's name, or for names not built alike, what's between their common start and end
// (name_rewrite). Else what it has that the reference run of now (`current`) hasn't, e.g.
// the other shot of a scene with the same metadata.id. Only rules that make this run compare with the candidate.
/** @type {(pick: { output: Run, candidate: Candidate, current?: Run, rules: ReferenceRules, index: RunIndex }) => { added: Added, rules: ReferenceRules } | null} */
export const rules_for_all = ({ output, candidate, current, rules, index }) => {
  let added = null;
  const by_name = candidate.kind === 'similar' || candidate.kind === 'pair' || candidate.kind === 'other';
  if (by_name || !current) {
    const name = output.test_input_path ?? '', other = candidate.o.test_input_path ?? '';
    const changes = name_changes(name, other);
    if (changes?.length && changes.length <= 2 && changes.every(c => c.from && c.to))
      added = { pairs: changes.map(rule_of_change), prefer: [] };
    else {
      const rule = name_rewrite(name, other);
      if (rule) added = { pairs: [rule], prefer: [] };
    }
  }
  if (!added && !by_name && current) {
    const prefer = preferences_for(candidate.o, current);
    if (prefer.length) added = { pairs: [], prefer };
  }
  if (!added) return null;
  const next = add_rules(without_pin(rules, output.id), added);
  return matching_output({ output, index, rules: next }).output_ref === candidate.o ? { added, rules: next } : null;
};

/** @param {Run} o */
const run_key = o => `${o.input_path}\u0000${o.configurations_str}\u0000${o.extra_parameters_str}\u0000${o.platform}`;

// Lookups by input, for the outputs of a batch that are shown and not pending
/** @type {(batch: Runs) => RunIndex} */
export const index_outputs = batch => {
  const outputs = (batch.filtered?.outputs ?? Object.keys(batch.outputs ?? {}))
    .map(id => batch.outputs[id])
    .filter(o => !!o && !o.is_pending);
  const by_input_path = new Map();
  const by_test_input_path = new Map();
  const by_metadata_id = new Map();
  const by_id = new Map();
  const exact = new Map();
  /** @type {(map: Map<any, number[]>, key: any, i: number) => void} */
  const add = (map, key, i) => {
    if (key === undefined || key === null) return;
    if (!map.has(key)) map.set(key, []);
    /** @type {number[]} */ (map.get(key)).push(i);
  };
  outputs.forEach((o, i) => {
    add(by_input_path, o.input_path, i);
    add(by_test_input_path, o.test_input_path, i);
    if (o.test_input_metadata?.id) add(by_metadata_id, o.test_input_metadata.id, i);
    by_id.set(String(o.id), i);
    if (!exact.has(run_key(o))) exact.set(run_key(o), i);
  });
  return { outputs, by_input_path, by_test_input_path, by_metadata_id, by_id, exact };
};

// A run without reference run, though the reference ran its input: it's about an area that the reference didn't run
// Or it's about the whole input, and the reference only ran areas of it. No name to pair then: it would be with another input
/** @type {(output: Run, index: RunIndex) => boolean} */
export const is_new_area = (output, index) => index.by_test_input_path.has(output.test_input_path);

// Whether a run can be compared with a reference run: not pending, not a tuning iteration nor a batch's own run
/** @param {Run} output */
export const can_have_reference = output =>
  !output.is_pending && output.output_type !== 'optim_iteration' && output.output_type !== 'batch';
