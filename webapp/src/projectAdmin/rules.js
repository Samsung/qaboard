// The quality gate's rules, as qaboard.yaml writes them ({metric, max_regression: "5%", aggregate}) and as the
// Quality page shows and edits them: one row per limit, {metric, kind, limit, aggregate}, and only when they're set the
// rule's options: which runs it checks (`scopes`), reference, allowed_tests, missing_values, on_fail.
// A newer server can save what this page doesn't know (`unknown`): it's shown, and saved again as it was.
// Design: docs/rfcs/gate-like-with-like.md
import { allowed_change } from "../utils/tolerance";
import { fnmatchRegExp } from "../viewers/bit_accuracy/checked";

// The limits a rule can have
export const rule_kinds = ['max_regression', 'per_test_max_regression', 'max_change', 'per_test_max_change', 'min', 'max', 'per_test_min', 'per_test_max'];
// `qa gate` takes any percentile: these are the ones the page offers, see aggregate_choices
export const aggregates = ['median', 'mean', 'geomean', 'sum', 'min', 'max', 'p1', 'p5', 'p95', 'p99'];
// ...with the one a saved rule has, like p99.9
export const aggregate_choices = aggregate => !aggregate || aggregates.includes(aggregate) ? aggregates : [...aggregates, aggregate];
export const default_aggregate = 'median';

// Limits on how much it changes ("5%", "1 dB"), the others are values of the metric
export const is_change_kind = kind => ['max_regression', 'per_test_max_regression', 'max_change', 'per_test_max_change'].includes(kind);
// Limits on each test: they don't aggregate them
export const is_per_test_kind = kind => ['per_test_max_regression', 'per_test_max_change', 'per_test_min', 'per_test_max'].includes(kind);
export const has_aggregate = kind => !is_per_test_kind(kind);

// "median may get worse by at most"
export const check_text = (kind, aggregate) => {
  const what = is_per_test_kind(kind) ? 'each test' : aggregate || default_aggregate;
  if (kind === 'max_regression' || kind === 'per_test_max_regression') return `${what} may get worse by at most`;
  // in both directions: up or down
  if (kind === 'max_change' || kind === 'per_test_max_change') return `${what} may change by at most`;
  if (kind === 'min' || kind === 'per_test_min') return `${what} is at least`;
  if (kind === 'max' || kind === 'per_test_max') return `${what} is at most`;
  return String(kind ?? '');
};

// 0.07 * 100 is 7.000000000000001
const percent = fraction => `${Number((fraction * 100).toPrecision(10))}%`;

// A limit, for people: regressions and changes as percentages ("1%", also for the server's 0.01 with `unit: "%"`) or in the
// metric's unit ("1 dB"), the others as they are. A number alone is a value like those runs return, never a percentage, as
// `qa gate` reads it (qaboard/tolerance.py): shown with the unit of the metric's definition (`metric`)
export const limit_text = (kind, limit, unit, metric) => {
  if (limit === null || limit === undefined || limit === '') return '';
  if (!is_change_kind(kind)) return String(limit);
  if (unit === '%') return percent(Number(limit));
  if (unit) return `${limit} ${unit}`;
  if (typeof limit === 'string' && limit.trim().endsWith('%')) return limit.trim();
  const number = Number(limit);
  if (!Number.isFinite(number)) return String(limit);
  // percentages change by points
  const suffix = metric?.suffix?.trim() === '%' ? ' pts' : metric?.suffix ?? '';
  return `${Number((number * (metric?.scale ?? 1)).toPrecision(10))}${suffix}`;
};

// How much a rule lets a metric change, like a tolerance: { relative } or { absolute }. null when it doesn't read
export const limit_change = ({ limit, unit }, metric) =>
  unit === '%' ? { relative: Number(limit) } : allowed_change(unit ? `${limit} ${unit}` : limit, metric);

// A rule's metrics or scopes: a name, a list, or shell patterns ("perf-*"). null without any: every run, every label
export const names_of = value => {
  if (value === null || value === undefined || value === '') return null;
  const names = (Array.isArray(value) ? value : [value]).map(name => String(name).trim()).filter(name => name !== '');
  return names.length > 0 ? names : null;
};
// As owners type them
const names_text = value => (names_of(value) ?? []).join(', ');
const split_names = text => (text ?? '').split(',').map(name => name.trim()).filter(name => name !== '');

export const is_pattern = name => /[*?[]/.test(name);
// Whether a name is one of the names or patterns. A name with brackets matches itself
export const matches_names = (name, names) => names.some(pattern => pattern === name || (is_pattern(pattern) && fnmatchRegExp(pattern).test(name)));


// Which runs a rule checks: names or patterns, as `qa gate` matches them
export const scopes = ['batch', 'label', 'input', 'configuration', 'platform'];
// For people: "only `qa batch perf`", "only the label nightly", [] for all
export const scope_parts = rule => scopes.flatMap(what => {
  const names = names_of(rule[what]);
  if (!names) return [];
  if (what === 'batch') return [{ what, text: 'only ', names: names.map(name => `qa batch ${name}`) }];
  return [{ what, text: `only the ${what}${names.length > 1 ? 's' : ''} `, names }];
});
export const scope_text = rule => {
  const parts = scope_parts(rule);
  if (parts.length === 0) return null;
  return parts.map(part => part.text + part.names.join(part.what === 'batch' ? ' or ' : ', ')).join(', ');
};

// What a rule can also say, for the limits where it means something: there's only another reference when it compares, and only
// limits on each test can let some be over. `missing_values`: limits on values fail only for the runs that ended NaN or infinite
export const has_option = (option, kind) => {
  if (option === 'allowed_tests') return is_per_test_kind(kind);
  if (option === 'reference') return is_change_kind(kind);
  return true;
};
const is_set = (option, value) => {
  if (value === null || value === undefined) return false;
  const text = String(value).trim();
  // those are what `qa gate` does without them
  return text !== '' && !(text === 'fail' && (option === 'on_fail' || option === 'missing_values')) && !(option === 'allowed_tests' && Number(text) === 0);
};
const rule_options = ['reference', 'allowed_tests', 'missing_values', 'on_fail'];
export const allows_tests = row => has_option('allowed_tests', row.kind) && is_set('allowed_tests', row.allowed_tests);
export const only_warns = row => row.on_fail === 'warn';

// "2 tests", "5% of the tests"
export const allowed_tests_text = allowed => {
  const text = String(allowed).trim();
  if (text.endsWith('%')) return `${text} of the tests`;
  return `${text} test${Number(text) === 1 ? '' : 's'}`;
};

const unknown_text = unknown => Object.entries(unknown ?? {}).map(([key, value]) => `${key}: ${typeof value === 'string' ? value : JSON.stringify(value)}`);
// What a rule says besides its limit and which runs it checks, for people: ["compared with last-release", "only warns"]
export const options_texts = row => rule_options.filter(option => has_option(option, row.kind) && is_set(option, row[option])).map(option => {
  if (option === 'reference') return `compared with ${String(row.reference).trim()}`;
  if (option === 'allowed_tests') return `up to ${allowed_tests_text(row.allowed_tests)} may be over`;
  if (option === 'missing_values' && row.missing_values === 'ignore') return is_change_kind(row.kind) ? 'tests may stop returning it' : 'tests may end NaN or infinite';
  if (option === 'on_fail' && only_warns(row)) return 'only warns';
  return `${option}: ${row[option]}`;
}).concat(unknown_text(row.unknown));
// How many are set, those hidden by the kind left out
export const options_count = row => scopes.filter(scope => names_of(row[scope])).length + options_texts(row).length;


const rule_keys = new Set(['metric', 'aggregate', ...rule_kinds, ...scopes, ...rule_options]);
const without = (object, keys) => Object.fromEntries(Object.entries(object).filter(([key]) => !keys.has(key)));
const is_empty = object => Object.keys(object).length === 0;

// Saved rules can have several limits ({metric, max_regression, min}): one row per limit, with the value as written.
// kind: null when the rule has only limits this page doesn't know
export const rule_rows = rules => (Array.isArray(rules) ? rules : [])
  .filter(rule => rule && typeof rule === 'object')
  .flatMap(rule => {
    const kinds = rule_kinds.filter(kind => kind in rule);
    const unknown = without(rule, rule_keys);
    // a rule without a limit isn't valid: still a row, to give it one
    const no_kind = is_empty(unknown) ? rule_kinds[0] : null;
    return (kinds.length > 0 ? kinds : [no_kind]).map(kind => ({
      metric: names_text(rule.metric),
      ...(Array.isArray(rule.metric) ? { metrics: names_of(rule.metric) ?? [] } : {}),
      kind,
      limit: rule[kind] ?? '',
      aggregate: kind && has_aggregate(kind) ? rule.aggregate ?? default_aggregate : null,
      // only for rules on some runs
      ...Object.fromEntries(scopes.map(scope => [scope, names_of(rule[scope])]).filter(([, names]) => names)),
      ...Object.fromEntries(rule_options.filter(option => has_option(option, kind) && is_set(option, rule[option])).map(option => [option, rule[option]])),
      ...(is_empty(unknown) ? {} : { unknown }),
    }));
  });


// `expect_batches`, the batches that must have runs: a list for every label ("ci, perf"), or a list per label
// ("default: ci, perf; nightly: all"), as owners type them
export const expect_batches_text = expect => {
  if (Array.isArray(expect) || typeof expect === 'string') return (names_of(expect) ?? []).join(', ');
  if (!expect || typeof expect !== 'object') return '';
  const entries = Object.entries(expect).map(([label, batches]) => [label, names_of(batches) ?? []]).filter(([, batches]) => batches.length > 0);
  // what qa gate reads from a list: every label ('*')
  if (entries.length === 1 && entries[0][0] === '*') return entries[0][1].join(', ');
  return entries.map(([label, batches]) => `${label}: ${batches.join(', ')}`).join('; ');
};

export const expect_batches_from_text = text => {
  const trimmed = text.trim();
  if (trimmed === '') return null;
  if (!trimmed.includes(':')) return split_names(trimmed);
  const expect = {};
  for (const part of trimmed.split(';')) {
    const [label, ...rest] = part.split(':');
    if (label.trim() === '' && rest.length === 0) continue;
    expect[label.trim()] = split_names(rest.join(':'));
  }
  return expect;
};


// What the editor holds, as the text owners type. saved: what the rule's names were before: a name with a comma isn't two,
// until its field changes. A rule that only has limits this page doesn't know is kept: {kept: the rule}
export const new_rule = () => ({
  metric: '', kind: 'max_regression', limit: '', aggregate: default_aggregate,
  batch: '', label: '', input: '', configuration: '', platform: '', reference: '', allowed_tests: '', missing_values: 'fail', on_fail: 'fail',
});

const form_rule = rule => rule_rows([rule]).map(({ metrics: _names, ...row }) => row.kind === null ? { kept: rule } : {
  ...new_rule(), ...row,
  limit: String(row.limit), aggregate: row.aggregate ?? default_aggregate,
  ...Object.fromEntries(scopes.map(scope => [scope, names_text(row[scope])])),
  allowed_tests: String(row.allowed_tests ?? ''),
  reference: String(row.reference ?? ''),
  saved: Object.fromEntries(['metric', ...scopes].filter(field => field in rule).map(field => [field, rule[field]])),
});

const gate_keys = new Set(['rules', 'max_failed_runs', 'max_missed_runs', 'max_missing_tests', 'require_bit_accuracy', 'on_looser_rules', 'expect_batches']);

export const form_from_gate = gate => {
  const unknown = without(gate ?? {}, gate_keys);
  return {
    rules: (Array.isArray(gate?.rules) ? gate.rules : []).flatMap(form_rule),
    // empty: no limit from the project
    max_failed_runs: String(gate?.max_failed_runs ?? ''),
    max_missed_runs: String(gate?.max_missed_runs ?? ''),
    max_missing_tests: String(gate?.max_missing_tests ?? ''),
    require_bit_accuracy: gate?.require_bit_accuracy || false,
    on_looser_rules: gate?.on_looser_rules || 'warn',
    expect_batches: expect_batches_text(gate?.expect_batches),
    // names can have a `:`, that means something else when it's typed
    saved_expect_batches: gate?.expect_batches ?? null,
    ...(is_empty(unknown) ? {} : { unknown }),
  };
};

// `require_bit_accuracy`: false (or nothing), true, 'strict', or what a newer server saved, kept as it is.
// `id`: radio buttons only have texts
export const bit_accuracy_choices = saved => {
  const choices = [
    { value: false, label: "Not checked, unless the commit's own rules ask for it" },
    { value: true, label: 'Files that both runs have must be identical' },
    { value: 'strict', label: 'Files must be identical, and none may be missing' },
  ];
  const known = !saved || choices.some(({ value }) => value === saved);
  return [...choices, ...(known ? [] : [{ value: saved, label: `${JSON.stringify(saved)}, from a newer version` }])].map(choice => ({ ...choice, id: JSON.stringify(choice.value) }));
};
// For people, null when it isn't checked
export const bit_accuracy_text = value => {
  if (!value) return null;
  if (value === true) return "Output files must be identical to the reference's (bit-accurate), those that both runs have.";
  if (value === 'strict') return "Output files must be identical to the reference's (bit-accurate), and none may be missing.";
  return `Output files must be bit-accurate: ${JSON.stringify(value)}`;
};

// The names in a row's field, as they'll be saved
export const typed_names = (row, field) => {
  const saved = row.saved?.[field];
  return saved !== undefined && row[field] === names_text(saved) ? names_of(saved) ?? [] : split_names(row[field]);
};
// "perf" for one name, as qaboard.yaml usually writes it, a list for several. null without any
const names_value = (row, field) => {
  const saved = row.saved?.[field];
  if (saved !== undefined && row[field] === names_text(saved)) return names_of(saved) ? saved : null;
  const names = split_names(row[field]);
  if (names.length === 0) return null;
  return names.length === 1 ? names[0] : names;
};

// Numbers as numbers. What isn't one is sent as typed: the server says what's wrong with it
const number_or_text = text => {
  const number = Number(text);
  return text !== '' && Number.isFinite(number) ? number : text;
};

const rule_from_row = row => {
  if (row.kept) return row.kept;
  const { kind, aggregate } = row;
  const limit = row.limit.trim();
  const names = scopes.map(scope => [scope, names_value(row, scope)]).filter(([, value]) => value !== null);
  const options = rule_options.filter(option => has_option(option, kind) && is_set(option, row[option])).map(option => [option, String(row[option]).trim()]);
  return {
    metric: names_value(row, 'metric') ?? '',
    [kind]: is_change_kind(kind) ? limit : number_or_text(limit),
    // the median is the default
    ...(has_aggregate(kind) && aggregate && aggregate !== default_aggregate ? { aggregate } : {}),
    ...Object.fromEntries(names),
    ...Object.fromEntries(options.map(([option, text]) => [option, option === 'allowed_tests' ? number_or_text(text) : text])),
    ...row.unknown,
  };
};

// The settings to save, in qaboard.yaml's format: one rule per row. Rows left empty are skipped.
// What isn't set isn't written: older versions of `qa` refuse what they don't know, so only those who use it need a newer one.
export const gate_from_form = form => {
  const typed = form.expect_batches ?? '';
  const expect_batches = typed !== '' && typed === expect_batches_text(form.saved_expect_batches) ? form.saved_expect_batches : expect_batches_from_text(typed);
  const limits = ['max_missed_runs', 'max_missing_tests'].map(key => [key, (form[key] ?? '').trim()]).filter(([, text]) => text !== '');
  return {
    rules: form.rules.filter(row => row.kept || row.metric.trim() !== '' || row.limit.trim() !== '').map(rule_from_row),
    max_failed_runs: form.max_failed_runs.trim() === '' ? null : number_or_text(form.max_failed_runs.trim()),
    ...Object.fromEntries(limits.map(([key, text]) => [key, number_or_text(text)])),
    require_bit_accuracy: form.require_bit_accuracy,
    on_looser_rules: form.on_looser_rules,
    ...(expect_batches ? { expect_batches } : {}),
    ...form.unknown,
  };
};


const ordinal = number => {
  const last = number.slice(-1);
  const suffix = /^1\d$/.test(number) || number.includes('.') ? 'th' : { 1: 'st', 2: 'nd', 3: 'rd' }[last] ?? 'th';
  return `${number}${suffix}`;
};
const aggregate_words = aggregate => {
  const words = { median: 'the median of', mean: 'the mean of', geomean: 'the geometric mean of', sum: 'the sum of', min: 'the lowest', max: 'the highest' };
  const percentile = /^p(\d+(?:\.\d+)?)$/.exec(aggregate)?.[1];
  return words[aggregate] ?? (percentile ? `the ${ordinal(percentile)} percentile of` : `the ${aggregate} of`);
};
const or_list = names => names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names.at(-1)}` : names[0];

// The limit with the metric's unit, `info` its definition when there's one metric. A number compared with the reference isn't
// a percentage: said when no unit shows it
const sentence_limit = ({ kind, limit }, info) => {
  const text = String(limit).trim();
  if (text === '') return '…';
  if (is_change_kind(kind)) {
    const shown = limit_text(kind, text, undefined, info);
    return Number.isFinite(Number(text)) && !info?.suffix?.trim() ? `${shown} (a value, not a %)` : shown;
  }
  const number = Number(text);
  return Number.isFinite(number) ? `${Number((number * (info?.scale ?? 1)).toPrecision(10))}${info?.suffix ?? ''}` : text;
};

// What a row of the editor does, in a sentence: "Fails when any test's latency_p99 is more than 10% worse (higher) than in the
// reference, but for up to 2 tests." What's left to type shows as "…".
// info_of: metric => its definition, to say the unit and what worse means
// `qa gate --explain` says the same ones, qaboard/gate/sentences.py, tested on tests/fixtures/gate-sentences.json
export const rule_sentence = (row, info_of) => {
  const { kind } = row;
  const names = typed_names(row, 'metric');
  const infos = names.some(is_pattern) ? [] : names.map(name => info_of?.(name));
  const info = infos.length === 1 ? infos[0] : undefined;
  const directions = new Set(infos.map(i => i?.smaller_is_better ?? null));
  const worse = directions.has(true) && directions.size === 1 ? 'worse (higher)' : directions.has(false) && directions.size === 1 ? 'worse (lower)' : 'worse';

  const what = `${is_per_test_kind(kind) ? "any test's" : aggregate_words(row.aggregate || default_aggregate)} ${or_list(names) ?? '…'}`;
  const limit = sentence_limit(row, info);
  const is_zero = String(row.limit).trim() !== '' && Number.parseFloat(row.limit) === 0;
  const reference = has_option('reference', kind) && is_set('reference', row.reference) ? row.reference.trim() : 'the reference';
  const over = {
    max_regression: is_zero ? `is ${worse} than in ${reference}` : `is more than ${limit} ${worse} than in ${reference}`,
    max_change: is_zero ? `isn't the same as in ${reference}` : `changes by more than ${limit} from ${reference}, up or down`,
    min: `is under ${limit}`,
    max: `is over ${limit}`,
  }[kind.replace('per_test_', '')];
  const but = allows_tests(row) ? `, but for up to ${allowed_tests_text(row.allowed_tests)}` : '';
  const scope = scopes.map(field => ({ [field]: typed_names(row, field) })).map(part => scope_text(part)?.replace('only ', '')).filter(Boolean);
  return [
    `${only_warns(row) ? 'Warns, without failing,' : 'Fails'} when ${what} ${over}${but}.`,
    ...(row.missing_values === 'ignore' ? [is_change_kind(kind) ? 'Tests may stop returning it.' : 'Tests may end NaN or infinite.'] : []),
    ...(scope.length > 0 ? [`Only for ${scope.join(', ')}.`] : []),
  ].join(' ');
};


// The name around the caret, in a list as owners type it ("psnr, lat|"): what suggestions complete
const name_at = (text, caret) => {
  const start = text.lastIndexOf(',', caret - 1) + 1;
  const comma = text.indexOf(',', caret);
  return { start: start + /^\s*/.exec(text.slice(start))[0].length, end: comma < 0 ? text.length : comma };
};
export const typed_name = (text, caret) => {
  const { start, end } = name_at(text, caret);
  return text.slice(start, end).trim();
};
// => { text, caret } with the name in its place
export const complete_name = (text, caret, name) => {
  const { start, end } = name_at(text, caret);
  return { text: text.slice(0, start) + name + text.slice(end), caret: start + name.length };
};
