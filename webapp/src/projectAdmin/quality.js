// The table of the project's Quality page: a row per metric, with what the owners set (the form), what its code says
// and how its reference branch does (GET /api/v1/project/metrics), and the gate's rules about it. Pure.
// Design: docs/rfcs/metrics.md
import { metrics_fill_defaults, metric_info } from "../utils";
import { format_metric, tolerance_text } from "../components/metrics";
import { didYouMean } from "../utils/jsonSchema";
import { allowed_change, clean_tolerance } from "../utils/tolerance";
import {
  allowed_tests_text, allows_tests, default_aggregate, has_aggregate, has_option, is_change_kind, is_pattern, limit_change, limit_text, matches_names,
  names_of, only_warns, options_texts, rule_kinds, rule_rows, scope_text, scopes, typed_names,
} from "./rules";


// What owners edit. key: the metrics shown first, in order, null when they leave it to the code.
// directions: { metric: true | false | null (neither is better) }, tolerances: { metric: "2%" or "0.05", as typed },
// for those they decide. count_failed_runs: failed runs count in comparisons and the gate, with the metrics they sent
const set_by_owners = (metrics, field) => Object.entries(metrics?.definitions ?? {}).filter(([, definition]) => definition?.[field] !== undefined);
export const form_from_metrics = metrics => ({
  key: metrics?.key?.length > 0 ? metrics.key : null,
  directions: Object.fromEntries(set_by_owners(metrics, 'smaller_is_better').map(([key, { smaller_is_better }]) => [key, smaller_is_better])),
  tolerances: Object.fromEntries(set_by_owners(metrics, 'tolerance').map(([key, { tolerance }]) => [key, String(tolerance)])),
  count_failed_runs: metrics?.count_failed_runs === true,
});
export const metrics_from_form = ({ key, directions, tolerances, count_failed_runs }) => {
  const definitions = Object.fromEntries(Object.entries(directions).map(([metric, smaller_is_better]) => [metric, { smaller_is_better }]));
  for (const [metric, text] of Object.entries(tolerances))
    definitions[metric] = { ...definitions[metric], tolerance: clean_tolerance(text) };
  return { key: key ?? [], definitions, ...(count_failed_runs ? { count_failed_runs } : {}) };
};
// Whether owners must fix a row's tolerance before they save: it doesn't read, or they just gave it another unit than the
// metric's, and it would do nothing. One saved before the code changed the unit only shows a problem.
export const is_tolerance_invalid = ({ metric, tolerance, info }, form, saved) =>
  tolerance === null
  || (tolerance !== undefined && form.tolerances[metric] !== saved.tolerances[metric] && allowed_change(tolerance, info) === null);

// The metrics with a star: the owners', else those the code or the metrics file choose. Those QA-Board picks have none
export const starred = (form, default_key) => form.key ?? (default_key.source === 'automatic' ? [] : default_key.metrics);

export const toggle_star = (form, default_key, metric) => {
  const current = starred(form, default_key);
  const key = current.includes(metric) ? current.filter(m => m !== metric) : [...current, metric];
  return { ...form, key: key.length > 0 ? key : null };
};

// Puts a starred metric where another one is
export const move_star = (form, default_key, metric, index) => {
  const others = starred(form, default_key).filter(m => m !== metric);
  const to = Math.max(0, Math.min(index, others.length));
  return { ...form, key: [...others.slice(0, to), metric, ...others.slice(to)] };
};

// smaller_is_better: undefined follows the code
export const set_direction = (form, metric, smaller_is_better) => {
  const { [metric]: _previous, ...others } = form.directions;
  return { ...form, directions: smaller_is_better === undefined ? others : { ...others, [metric]: smaller_is_better } };
};

// text: '' follows the code
export const set_tolerance = (form, metric, text) => {
  const { [metric]: _previous, ...others } = form.tolerances;
  return { ...form, tolerances: text.trim() === '' ? others : { ...others, [metric]: text } };
};

export const direction_text = smaller_is_better => smaller_is_better === true ? 'lower' : smaller_is_better === false ? 'higher' : 'not declared';


// Rules on getting worse need to know which way is better, those on any change don't
const is_regression_kind = kind => kind === 'max_regression' || kind === 'per_test_max_regression';

// "median 31.2 dB", "94% pass", "ship 16 · hold 2"
export const latest_text = (measured, info) => {
  if (!measured) return null;
  if (measured.kind === 'check') return `${Number((measured.value * 100).toFixed(1))}% pass`;
  if (measured.kind === 'label') return measured.values
    ? measured.values.slice(0, 3).map(({ value, runs }) => `${value} ${runs}`).join(' · ') + (measured.values.length > 3 ? ` · ${measured.values.length - 3} more` : '')
    : `${measured.distinct} different texts`;
  if (measured.value === null || measured.value === undefined) return null;
  return format_metric(measured.value, info);
};

// When a rule blocks a change: "if worse by 1%", "if over 2 s", "if over 2 tests are worse by over 10%". Those that only
// warn say so: "warns if worse by 1%"
export const blocks_text = (rule, info) => {
  if (!rule_kinds.includes(rule.kind)) return options_texts(rule).join(', ') || String(rule.kind ?? '');
  const aggregate = !rule.aggregate || rule.aggregate === default_aggregate ? '' : `${rule.aggregate} `;
  const limit = is_change_kind(rule.kind) || !Number.isFinite(Number(rule.limit)) ? limit_text(rule.kind, rule.limit, rule.unit, info) : format_metric(Number(rule.limit), info);
  const several = allows_tests(rule);
  const tests = several ? `over ${allowed_tests_text(rule.allowed_tests)}` : 'a test';
  const text = {
    max_regression: `if ${aggregate}worse by over ${limit}`,
    per_test_max_regression: `if ${tests} ${several ? 'are' : 'is'} worse by over ${limit}`,
    max_change: `if ${aggregate}changed by over ${limit}`,
    per_test_max_change: `if ${tests} changed by over ${limit}`,
    min: `if ${aggregate}under ${limit}`,
    max: `if ${aggregate}over ${limit}`,
    per_test_min: `if ${tests} ${several ? 'are' : 'is'} under ${limit}`,
    per_test_max: `if ${tests} ${several ? 'are' : 'is'} over ${limit}`,
  }[rule.kind];
  const reference = has_option('reference', rule.kind) && rule.reference ? `compared with ${rule.reference}` : null;
  return [`${only_warns(rule) ? 'warns ' : ''}${text}`, reference, scope_text(rule)].filter(Boolean).join(', ');
};

const percent_text = fraction => `${Number((100 * fraction).toPrecision(2))}%`;

// How much the metric usually moves between two commits: "0.8%", or "0.05 dB" next to a tolerance in its unit. null when unknown
export const usual_change_text = (usual, info) => {
  if (!usual) return null;
  if (allowed_change(info.tolerance, info)?.absolute === undefined && usual.relative !== null) return percent_text(usual.relative);
  return tolerance_text({ ...info, tolerance: usual.absolute });
};
// allowed: allowed_change of the tolerance
const is_under_usual = (allowed, usual) => {
  if (!usual || !allowed) return false;
  if (allowed.absolute !== undefined) return allowed.absolute > 0 && usual.absolute > allowed.absolute;
  return allowed.relative > 0 && usual.relative !== null && usual.relative > allowed.relative;
};
// The rules that block changes the tolerance calls too small to matter: a percentage and a value don't compare
const is_under_tolerance = (rule, allowed, info) => {
  const limit = is_change_kind(rule.kind) && !only_warns(rule) && allowed ? limit_change(rule, info) : null;
  return !!limit && (limit.relative < allowed.relative || limit.absolute < allowed.absolute);
};

// The names or patterns of a row of rule_rows
const metrics_of = rule => rule.metrics ?? names_of(rule.metric) ?? [];

const has_number = value => typeof value === 'number' && Number.isFinite(value);

const problems_of = ({ measured, complete, starred_by, rank, code, direction, is_set, tolerance, info, rules }) => {
  const problems = [];
  // the runs looked at are those of one batch: rules about others may well be right
  if (!measured && complete && (rank !== null || rules.some(rule => !scope_text(rule))))
    problems.push('No run returned it in these results.');
  if (typeof code === 'boolean' && is_set && direction !== code)
    problems.push(`The code says ${direction_text(code)} is better.`);
  if (direction === null && rules.some(rule => is_regression_kind(rule.kind)))
    problems.push('Its rule about getting worse needs to know which way is better: the gate fails until then.');
  else if (direction === null && !is_set && rank !== null && (measured?.kind ?? 'number') === 'number')
    problems.push('Say which way is better: until then no change counts as a regression.');
  if (tolerance === null) {
    problems.push('Its tolerance is a percentage, like 2%, or a value in its unit, like 0.05.');
  } else if (tolerance !== undefined && allowed_change(tolerance, info) === null) {
    const unit = info.suffix?.trim();
    problems.push(`Its tolerance isn't used: ${unit ? `the metric is in ${unit === '%' ? '%, that change by pts' : unit}` : 'the metric has no unit'}.`);
  } else {
    const allowed = tolerance === undefined ? null : allowed_change(tolerance, info);
    if (rules.some(rule => is_under_tolerance(rule, allowed, info))) problems.push('A rule blocks changes that are within its tolerance.');
    if (is_under_usual(allowed, measured?.usual_change))
      problems.push(`It usually moves by ${usual_change_text(measured.usual_change, info)} between commits, more than its tolerance.`);
  }
  if (has_number(info.target)) {
    const looser = rules.find(({ kind, limit }) => (kind === 'min' && direction === false && Number(limit) < info.target) || (kind === 'max' && direction === true && Number(limit) > info.target));
    if (looser) problems.push('Its limit is looser than its target.');
  }
  if (starred_by === 'owners' && rank === null && info.is_key)
    problems.push("The code marks it as a key metric, the project doesn't.");
  return problems;
};

/**
 * [{ metric, info, rank, measured, code, direction, is_set, rules, problems }], the metrics with a star first, then the server's order
 * - rank: the position among those with a star, or null. info: its definition, with the owners' direction.
 * - tolerance: the owners', else the code's: undefined without one, null when what they typed isn't one.
 *   code_tolerance: the code's, or null
 * - code: the direction the code says (true: lower is better), null when it doesn't. is_set: the owners decide it.
 *   guess: when nobody says it, what QA-Board guesses from its name, else null
 * - rules: the gate's about it, as in rule_rows, with their `source`: 'project' or 'yaml'
 */
export const quality_rows = ({ recap, form, gate, reference }) => {
  const stars = starred(form, recap.default_key);
  const measured = new Map(recap.metrics.map(m => [m.metric, m]));
  const rules = [
    ...rule_rows(gate?.rules).map(rule => ({ ...rule, source: 'project' })),
    ...(reference?.rules ?? []).map(rule => ({ ...rule, source: 'yaml' })),
  ];
  const definitions = metrics_fill_defaults(Object.fromEntries(recap.metrics.filter(m => m.definition).map(m => [m.metric, m.definition])));
  // a pattern isn't a metric: it's about those it matches
  const rules_metrics = rules.map(rule => ({ rule, metrics: metrics_of(rule) }));
  const names = new Set([...stars, ...measured.keys(), ...rules_metrics.flatMap(({ metrics }) => metrics).filter(name => !is_pattern(name)), ...Object.keys(form.directions), ...Object.keys(form.tolerances)]);
  // without results, or with more metrics than the server lists, we don't know which are missing
  const complete = !!recap.batch && recap.total <= recap.metrics.length;
  return [...names].filter(metric => metric !== '').map(metric => {
    const { smaller_is_better, direction_guessed } = metric_info(definitions, metric);
    const [code, guess] = direction_guessed ? [null, smaller_is_better] : [smaller_is_better, null];
    const is_set = form.directions[metric] !== undefined;
    const direction = is_set ? form.directions[metric] : smaller_is_better;
    const code_tolerance = clean_tolerance(metric_info(definitions, metric).tolerance);
    const typed = form.tolerances[metric];
    const tolerance = typed === undefined ? code_tolerance ?? undefined : clean_tolerance(typed);
    const row = {
      metric, code, guess, is_set, direction, tolerance, code_tolerance,
      info: { ...metric_info(definitions, metric), smaller_is_better: direction, tolerance: tolerance ?? undefined, ...(is_set ? { direction_guessed: undefined } : {}) },
      rank: stars.includes(metric) ? stars.indexOf(metric) : null,
      measured: measured.get(metric) ?? null,
      rules: rules_metrics.filter(({ metrics }) => matches_names(metric, metrics)).map(({ rule }) => rule),
    };
    return { ...row, problems: problems_of({ ...row, complete, starred_by: form.key ? 'owners' : 'code' }) };
  });
};


// What the page knows of the project's metrics, for the editor of rules: how the metrics table shows them, with what owners saved
// - rows: quality_rows. complete: a metric that isn't measured is one that no run returned
// - info_of: metric => its definition
export const known_metrics = ({ recap, metrics }) => {
  const rows = quality_rows({ recap, form: form_from_metrics(metrics), gate: null, reference: null });
  const by_name = new Map(rows.map(row => [row.metric, row]));
  return {
    rows, by_name,
    complete: !!recap.batch && recap.total <= recap.metrics.length,
    info_of: metric => by_name.get(metric)?.info ?? metric_info({}, metric),
  };
};

// Metrics to suggest for what's typed: those whose name starts with it, then those that contain it, without the ones listed
// already. The gate checks numbers: no texts
export const suggested_metrics = (known, typed, listed) => {
  const query = typed.toLowerCase();
  const names = ({ metric, info }) => [metric.toLowerCase(), String(info.label ?? '').toLowerCase()];
  const candidates = known.rows.filter(row => row.measured && row.measured.kind !== 'label' && !listed.includes(row.metric));
  const starts = candidates.filter(row => names(row).some(name => name.startsWith(query)));
  return [...starts, ...candidates.filter(row => !starts.includes(row) && names(row).some(name => name.includes(query)))];
};

// The metrics a rule's patterns match in the latest results: [{pattern, metrics}]
export const matched_metrics = (row, known) => typed_names(row, 'metric').filter(is_pattern).map(pattern => ({
  pattern, metrics: known.rows.filter(({ metric, measured }) => measured && matches_names(metric, [pattern])).map(({ metric }) => metric),
}));

const unit_text = info => info.suffix?.trim() ? `is in ${info.suffix.trim() === '%' ? '%, that change by pts' : info.suffix.trim()}` : 'has no unit';

// What looks wrong with a row of the editor: the server would refuse it, or the gate could only fail, or miss failures.
// known: known_metrics(), or null while they load
export const rule_problems = (row, known) => {
  const problems = [];
  const { kind } = row;
  const limit = row.limit.trim();
  const names = typed_names(row, 'metric');
  if (limit !== '' && is_change_kind(kind) && clean_tolerance(limit) === null)
    problems.push('Write the limit as a percentage of the reference, like 5%, or as a value, like 1 dB.');
  if (limit !== '' && !is_change_kind(kind) && !Number.isFinite(Number(limit)))
    problems.push('Write the limit as a number alone, like the values your runs return.');
  if (has_option('allowed_tests', kind) && (row.allowed_tests ?? '').trim() !== '' && !/^(\d+|\d+(\.\d+)?\s*%)$/.test(row.allowed_tests.trim()))
    problems.push('Write how many tests may be over as a number, like 2, or a percentage, like 5%.');
  if (!known) return problems;

  const { by_name, info_of, complete } = known;
  // the runs looked at are those of one batch: rules about others may well be right
  const everywhere = scope_text(Object.fromEntries(scopes.map(scope => [scope, typed_names(row, scope)]))) === null;
  const missing = complete && everywhere ? names.filter(name => !is_pattern(name) && !by_name.get(name)?.measured) : [];
  if (missing.length > 0) {
    const guess = missing.length === 1 ? didYouMean(missing[0], known.rows.filter(({ measured }) => measured).map(({ metric }) => metric)) : '';
    problems.push(`No run returned ${missing.join(' or ')} in the latest results.${guess}`);
  }
  if (complete && everywhere)
    for (const { pattern, metrics } of matched_metrics(row, known)) if (metrics.length === 0) problems.push(`No metric is named like ${pattern} in the latest results.`);

  const matching = names.flatMap(name => is_pattern(name) && !by_name.has(name) ? known.rows.filter(({ metric }) => matches_names(metric, [name])).map(({ metric }) => metric) : [name]).filter(name => !missing.includes(name));
  const of_kind = value => matching.filter(name => by_name.get(name)?.measured?.kind === value);
  const texts = of_kind('label');
  if (texts.length > 0) problems.push(`${texts.join(', ')}: runs return a text, and the gate checks numbers.`);
  const undirected = is_regression_kind(kind) ? matching.filter(name => !texts.includes(name) && info_of(name).smaller_is_better === null) : [];
  // the table has no direction for those that pass or fail
  if (undirected.length > 0 && undirected.every(name => of_kind('check').includes(name)))
    problems.push(`${undirected.join(', ')}: runs pass or fail, and the gate doesn't know which one is better. Check that each test is at least 1, or say it in the code.`);
  else if (undirected.length > 0)
    problems.push(`Which way is better for ${undirected.join(', ')}? The gate fails until it knows: choose it in the table of metrics, under Better, and save.`);
  const checks = has_aggregate(kind) && (row.aggregate || default_aggregate) === 'median' ? of_kind('check') : [];
  if (checks.length > 0 && undirected.length === 0)
    problems.push(`${checks.join(', ')}: runs pass or fail, and the median only moves when half of them change. Check each test, or the mean.`);

  if (names.length !== 1 || !is_change_kind(kind) || matching.length !== 1 || problems.length > 0 || limit === '') return problems;
  const [name] = names;
  const info = info_of(name);
  const change = limit_change({ limit }, info);
  if (change === null) problems.push(`${name} ${unit_text(info)}: the limit is in another unit.`);
  const { usual_change: usual, aggregation } = by_name.get(name)?.measured ?? {};
  // measured between commits of the reference branch, over all the runs: the mean and the median move about as much
  const comparable = has_aggregate(kind) && ['median', 'mean'].includes(row.aggregate || default_aggregate) && ['median', 'average'].includes(aggregation);
  if (everywhere && comparable && !(row.reference ?? '').trim() && is_under_usual(change, usual))
    problems.push(`${name} usually moves by ${usual_change_text(usual, info)} between commits: this would often ${only_warns(row) ? 'warn' : 'fail'}.`);
  return problems;
};
