// @ts-check
// The filters of runs people type: "night psnr>30 status:failed". The same as qaboard/filters.py, on the cases of tests/fixtures/filters.json
import { ref } from "../publicIds";
import { misses_targets } from "../metrics/missed";

/** @import { AnyBatch, FilteredBatch, Run } from "../api/types" */
/** @typedef {(searched: string) => boolean} Matcher */

/** @param {string} s */
const safe_regex = s => {
  // creating regexes with user input can lead to invalid regexes...
  try {
    return new RegExp(s);
  } catch {
    const s_safe = s.replace(/[\W]/g, ".")
    return new RegExp(s_safe)
  }
}

// Numbers are compared as numbers: "wd=0" doesn't keep wd=0.05, "lr=1e-3" keeps lr=0.001, and "lr>0.01", "lr<=1e-3" work
// ("lr<:1e-3" once "=" is ":"). A value that isn't a number still matches by its start: "version=1" keeps version=1.2.3.
// The same as _number_matcher in qaboard/filters.py
const on_number = /^([a-z0-9_./@-]+)(:|[<>]:?)([+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?)$/;
const is_number_text = /^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?$/;
/** @type {Record<string, (a: number, b: number) => boolean>} */
const compare_numbers = {
  ':': (a, b) => a === b, '<': (a, b) => a < b, '>': (a, b) => a > b, '<:': (a, b) => a <= b, '>:': (a, b) => a >= b,
};
/** @type {(token: string) => Matcher | null} */
const number_matcher = token => {
  const parsed = token.match(on_number);
  if (!parsed || /^id:\d+$/.test(token)) return null;
  const [, key, operator, text] = parsed;
  const start = `${key}:`;
  return searched => {
    for (let at = searched.indexOf(start); at >= 0; at = searched.indexOf(start, at + start.length)) {
      const value = /** @type {RegExpMatchArray} */ (searched.slice(at + start.length).match(/^[^\s,}\]]*/))[0];
      if (is_number_text.test(value) ? compare_numbers[operator](Number(value), Number(text)) : operator === ':' && value.startsWith(text))
        return true;
    }
    return false;
  };
};

/** @type {(pattern: string | null | undefined) => Matcher} */
export const match_query = pattern => {
  if (pattern === undefined || pattern === null)
    return () => true
  const tokens = pattern
    .trim()
    .toLowerCase()
    .replace(/"/g, "")
    .replace(/(=+|: )/g, ":")
    // CDE has pipes in register names, so we're willing to be accomodating!
    .replace(/\.sim\|/g, ".sim.")
    .replace(/\.def\|/g, ".def.")
    .replace(/\.eco\|/g, ".eco.")
    .split(" ");
  const negative_tokens = tokens
    .filter(t => t[0] === "-" && t.length > 1)
    .map(t => t.substring(1));
  const positive_tokens = tokens.filter(t => t[0] !== "-");
  // id:12 is run 12, not 123
  /** @param {string} t */
  const token_regex = t => /^id:\d+$/.test(t) ? new RegExp(`${t}(?!\\d)`) : safe_regex(t)
  /** @type {Matcher[]} */
  const positive_matchers = positive_tokens.map(t => {
    const regex = number_matcher(t) ?? token_regex(t)
    return typeof regex === 'function' ? regex : s => regex.test(s)
  })
  /** @type {Matcher[]} */
  const negative_matchers = negative_tokens.map(t => number_matcher(t) ?? (/^id:\d+$/.test(t) ? s => token_regex(t).test(s) : s => s.includes(t)))
  // console.log(positive_tokens, negative_tokens)
  return query => {
    // console.log("query", query)
    const searched = query.toLowerCase().replace(/(=+|: )/g, ":").replace(/"/g, "");
    // console.log("searched", searched)
    if (negative_matchers.some(matches => matches(searched)))
      return false;
    if (positive_tokens.length === 0)
      return true;
    return positive_matchers.every(matches => matches(searched))
  }
}

// Runs that recorded their local changes (docs/rfcs/local-changes.md): changes:local (uncommitted changes), changes:none,
// changes:unknown (git couldn't tell)
/** @param {Run} output */
const changes_keyword = output => {
  const changes = output.data?.local_changes;
  const dirty = changes ? changes.dirty : output.data?.dirty;
  if (dirty === true) return ' changes:local';
  if (dirty === false) return ' changes:none';
  return changes ? ' changes:unknown' : '';
};

// Which runs a chart over commits keeps, like the filter of the runs on the Trends page: words that must all
// match the input, platform, metadata or configurations. Not the pending runs.
/** @type {(output_filter: string) => (o: Run) => boolean} */
export const make_output_filter = output_filter => {
  const matcher = match_query(output_filter)
  return o => {
    if (o.is_pending) return false;
    if (output_filter.length === 0) return true;
    let metadata_s = Object.keys(o.test_input_metadata ?? {}).length > 0 ? JSON.stringify(o.test_input_metadata) : "";
    let searched = `${o.test_input_path} ${o.platform} ${metadata_s} ${JSON.stringify(o.configurations)}`.replace(/"/g, "");
    return matcher(searched)
  };
};

// A run's ids in the text filters search, like searched_text in qaboard/filters.py: the public id (backend/public_ids.py)
// before the integer id, so that links with id:<id>$ keep matching
/** @type {(output: Run, id: string) => string} */
const run_ids_text = (output, id) => output.public_id ? `id:${output.public_id} id:${id}` : `id:${id}`
// How links and API calls name a run: its public id, else (older runs and servers) its integer id. The server takes both.
export const run_ref = ref

/** @type {(batch: AnyBatch, filter_values: string | null | undefined) => FilteredBatch["filtered"]} */
export const filter_batch = (batch, filter_values) => {
  if (filter_values === undefined || filter_values === null || filter_values.length === 0)
    return {
      outputs: Object.keys(batch.outputs || {}),
      valid_outputs: batch.valid_outputs,
      running_outputs: batch.running_outputs,
      pending_outputs: batch.pending_outputs,
      failed_outputs: batch.failed_outputs,
      missed_outputs: batch.missed_outputs,
      deleted_outputs: batch.deleted_outputs,    
    };

  const matcher = match_query(filter_values)

  let filtered = {
    outputs: /** @type {string[]} */ ([]),
    valid_outputs: 0,
    running_outputs: 0,
    pending_outputs: 0,
    failed_outputs: 0,
    missed_outputs: 0,
    deleted_outputs: 0,  
  }

  Object.entries(batch.outputs).forEach(([id, output]) => {
    let metadata = Object.keys(output.test_input_metadata ?? {}).length > 0 ? JSON.stringify(output.test_input_metadata ?? {}) : "";
    let failed = output.is_failed ? 'fail crash status:failed' : '';
    let pending = output.is_pending ? 'pending running' : ''
    let status = !output.is_failed && !output.is_pending && !output.is_running ? `status:success${misses_targets(output) ? ' status:missed' : ''}` : '';
    let searched = `${output.test_input_path} ${output.configurations_str} ${metadata} ${JSON.stringify(output.params)} ${output.data?.batch} ${failed} ${pending} ${status} ${output.platform} ${run_ids_text(output, id)}${changes_keyword(output)}`;
    // console.log(searched)
    if (matcher(searched)) {
      filtered.outputs.push(id);
      if (output.is_running)
        filtered.running_outputs += 1
      else if (output.is_pending && !output.is_running)
        filtered.pending_outputs += 1
      else if (output.is_failed)
        filtered.failed_outputs += 1
      else {
        filtered.valid_outputs += 1
        if (misses_targets(output))
          filtered.missed_outputs += 1
      }
      if (output.deleted)
        filtered.deleted_outputs += 1
    }
  });

  return filtered;
};

// The filter that keeps the runs that failed, among those `filter` keeps, and back
const failed_token = 'status:failed'
/** @param {string | null | undefined} filter */
const filter_tokens = filter => (filter ?? '').trim().split(/\s+/).filter(Boolean)
/** @type {(filter: string | null | undefined) => boolean} */
export const shows_only_failed = filter => filter_tokens(filter).some(t => t.toLowerCase() === failed_token)
/** @type {(filter: string | null | undefined) => string} */
export const only_failed_filter = filter => shows_only_failed(filter) ? (filter ?? '') : [...filter_tokens(filter), failed_token].join(' ')
/** @type {(filter: string | null | undefined) => string} */
export const without_failed_filter = filter => filter_tokens(filter).filter(t => t.toLowerCase() !== failed_token).join(' ')
// ...that keeps only one of them
const run_id_token = /^id:(\d+\$?|[a-z2-7]{16})$/i
/** @type {(filter: string | null | undefined, ref: string | number) => string} */
export const only_run_filter = (filter, ref) => [...filter_tokens(filter).filter(t => !run_id_token.test(t)), `id:${ref}`].join(' ')
