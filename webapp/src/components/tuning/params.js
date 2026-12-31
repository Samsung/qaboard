// The parameters a project describes for the tuning form: what its entrypoint's params(context) answers, through
// `qa batch --list-params` and POST /api/v1/tests/params (qaboard/params_contract.py).
// The answer has one list per configuration of the batch's tests; the form shows one catalog, merged by key.
import { closest_name } from './batchSearch';
import { filled_rows } from './model';
import { check_value } from './values';
import { is_object } from '../../utils/types';
import { plural } from '../../utils/plural';

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export const no_catalog = { available: false, params: new Map(), total_tests: 0, configurations: [], warnings: [], errors: [] };

// "base.yaml + night.yaml"
export const configs_label = configs => (configs ?? []).map(c => typeof c === 'string' ? c : JSON.stringify(c)).join(' + ') || 'no configuration';

/**
 * What one configuration is made of: `configurations` in batches files mix configuration files (strings) and
 * extra parameters (objects, like {retry: 3}). {extras: [{key, value: text}], files: [path]}
 */
export const describe_configuration = configs => {
  const files = [];
  const extras = [];
  for (const part of configs ?? []) {
    if (typeof part === 'string') files.push(part);
    else if (part && typeof part === 'object') for (const [key, value] of Object.entries(part))
      extras.push({ key, value: typeof value === 'object' ? JSON.stringify(value) : String(value) });
  }
  return { extras, files };
};

// What several configurations allow for a parameter: a value is refused only when it's out of range for all of them.
// (without a bound in one of them, there is none)
const widest = (a, b) => ({
  min: a.min === undefined || b.min === undefined ? undefined : Math.min(a.min, b.min),
  max: a.max === undefined || b.max === undefined ? undefined : Math.max(a.max, b.max),
  categories: a.categories && b.categories ? [...a.categories, ...b.categories.filter(c => !a.categories.some(o => same(o, c)))] : undefined,
  readonly: a.readonly && b.readonly,
  structural: a.structural || b.structural,
  // the type and the shape say how to read a value: when they differ, only the project's code can check it
  ...(a.type !== b.type || !same(a.shape, b.shape) ? { mixed: true } : {}),
});

/**
 * The answer, merged by key: {available, total_tests, configurations: [{label, tests, configs, error}], warnings, errors,
 * params: Map(key => {key, type, min, max, categories, shape, default, description, path, readonly, structural,
 *   values: [{value, tests, configs: [label], sources: [source]}], tests, partial: [labels] | null})}.
 * A parameter some configurations don't have is `partial`: tuning it applies to their tests only.
 */
export const catalog_from = answer => {
  if (!answer?.available) return { ...no_catalog, warnings: answer?.warnings ?? [] };
  const configurations = (answer.configurations ?? []).map(c => ({ label: configs_label(c.configs), tests: c.tests ?? 0, error: c.error, configs: c.configs }));
  const total_tests = configurations.reduce((sum, c) => sum + c.tests, 0);
  const params = new Map();
  (answer.configurations ?? []).forEach((configuration, index) => {
    const { label, tests } = configurations[index];
    for (const p of configuration.params ?? []) {
      if (!p?.key) continue;
      const before = params.get(p.key);
      const known = before ? Object.assign(before, widest(before, p)) : { ...p, values: [], tests: 0, configurations: [] };
      known.tests += tests;
      known.configurations.push(label);
      const existing = known.values.find(v => same(v.value, p.value));
      if (existing) {
        existing.tests += tests;
        existing.configs.push(label);
        if (p.source) existing.sources.push(p.source);
      } else {
        known.values.push({ value: p.value, tests, configs: [label], sources: p.source ? [p.source] : [] });
      }
      params.set(p.key, known);
    }
  });
  // where params() fails, tests get every parameter (params_contract.TunedParameters)
  const failed_tests = configurations.reduce((sum, c) => sum + (c.error ? c.tests : 0), 0);
  for (const p of params.values()) {
    p.partial = p.tests + failed_tests < total_tests ? p.configurations : null;
    delete p.value;
    delete p.source;
  }
  return {
    available: true,
    params,
    total_tests,
    configurations,
    warnings: answer.warnings ?? [],
    errors: configurations.filter(c => c.error).map(c => `${c.label}: ${c.error}`),
  };
};

const short = value => {
  const text = typeof value === 'string' ? value : JSON.stringify(value);
  return text.length > 24 ? `${text.slice(0, 22)}…` : text;
};

/**
 * "Integer, 0–8191", "Real, 0–20 ms, step 0.5", "Real 3×3 matrix, -4 to 4", "Categorical: box, gaussian", with " · read-only".
 * A range that has a negative bound reads with "to": "-4–4" would look like one number.
 */
export const describe_type = p => {
  const shape = p.shape?.length ? ` ${p.shape.join('×')} matrix` : '';
  const between = p.min !== undefined && p.max !== undefined
    ? `${p.min}${p.min < 0 || p.max < 0 ? ' to ' : '–'}${p.max}` : null;
  const range = between !== null ? `, ${between}`
    : p.min !== undefined ? `, at least ${p.min}` : p.max !== undefined ? `, at most ${p.max}` : '';
  const options = p.categories?.length ? `: ${p.categories.slice(0, 6).join(', ')}${p.categories.length > 6 ? '…' : ''}` : '';
  const unit = typeof p.unit === 'string' && p.unit ? ` ${p.unit}` : '';
  const step = typeof p.step === 'number' ? `, step ${p.step}` : '';
  return `${p.type}${shape}${range}${unit}${step}${options}${p.readonly ? ' · read-only' : ''}`;
};

/**
 * "now 0.35", or "now 0.35 in base.yaml · 0.6 in base.yaml + night.yaml" when the configurations
 * don't have the same value. How many tests have each value is describe_partial's, so it isn't repeated here.
 */
export const describe_current = p =>
  p.values.length === 1 && !p.partial ? `now ${short(p.values[0].value)}`
    : `now ${p.values.map(v => `${short(v.value)} in ${v.configs.join(' · ')}`).join(' · ')}`;

/**
 * A few values to start a row with, from what the project describes: the current values first, then the categories
 * for a Categorical, true and false for a Bool, and evenly spaced values between min and max for numbers. At most `limit`
 * of each kind.
 */
export const suggest_values = (p, limit = 5) => {
  if (!p || p.readonly) return [];
  const current = p.values.map(v => v.value);
  let more = [];
  if (p.categories?.length) more = p.categories;
  else if (p.type === 'Bool') more = [true, false];
  else if (!p.shape?.length && ['Integer', 'Real'].includes(p.type) && p.min !== undefined && p.max !== undefined && p.max >= p.min) {
    const spread = Array.from({ length: 5 }, (_, i) => Number((p.min + (p.max - p.min) * i / 4).toPrecision(6)));
    more = p.type === 'Integer' ? [...new Set(spread.map(v => Math.round(v)))] : spread;
  }
  const fresh = more.filter((o, i) => !more.slice(0, i).some(x => same(x, o)) && !current.some(c => same(c, o)));
  return [...current.slice(0, limit), ...fresh.slice(0, limit)];
};

/** "Only in 6 of 12 tests (base.yaml · night.yaml)": a parameter only some of the configurations describe */
export const describe_partial = (p, total_tests) =>
  `Only in ${plural(p.tests, 'test')} of ${total_tests} (${(p.partial ?? []).join(' · ')})`;

/**
 * Where the current value comes from: {short: "denoise/config.yaml", full: the path in the repository},
 * or null when the project says nothing. The short one is the last two folders: the full path is a tooltip.
 */
export const describe_source = p => {
  const sources = [...new Set(p.values.flatMap(v => v.sources ?? [])
    .filter(s => s?.path).map(s => JSON.stringify([s.path, s.comment ?? ''])))]
    .map(pair => { const [path, comment] = JSON.parse(pair); return { path, comment }; });
  if (!sources.length) return null;
  return {
    short: sources.map(({ path, comment }) => `${path.split('/').slice(-2).join('/')}${comment ? ` (${comment})` : ''}`).join(' · '),
    full: sources.map(({ path, comment }) => [path, comment].filter(Boolean).join(', ')).join(' · '),
  };
};

/**
 * Suggestions for what's typed in a name: names that start with it first, then those containing it ("gain" is x.gain before
 * x.gain_table). Several words are all looked for, anywhere: "denoise str".
 */
export const matching_params = (catalog, text, limit = 8) => {
  const query = text.trim().toLowerCase();
  if (!catalog.available) return [];
  const all = [...catalog.params.values()];
  if (!query) return all.slice(0, limit);
  const score = p => {
    const key = p.key.toLowerCase();
    if (key === query) return -1;
    if (key.startsWith(query)) return 0;
    if (key.split('.').at(-1) === query) return 0.5;
    if (key.split(/[._]/).some(part => part.startsWith(query))) return 1;
    if (key.includes(query)) return 2;
    const description = String(p.description ?? '').toLowerCase();
    if (description.includes(query)) return 3;
    return query.split(/\s+/).every(word => key.includes(word) || description.includes(word)) ? 4 : null;
  };
  return all.map(p => [score(p), p]).filter(([s]) => s !== null).sort((a, b) => a[0] - b[0]).slice(0, limit).map(([, p]) => p);
};

/**
 * What a row says about its parameter: {param, errors: [{value, error}], unknown, suggestion}.
 * Unknown names are a warning only: the project may read parameters it doesn't describe. The values the project has now
 * are never refused, whatever its description says. While it's asked again (`updating`), names it didn't have may be new.
 */
export const check_row = (catalog, key, values) => {
  if (!catalog.available || !key) return null;
  const param = catalog.params.get(key);
  if (!param && catalog.updating) return null;
  if (!param) return { param: null, errors: [], unknown: true, suggestion: closest_name(key, [...catalog.params.keys()]) ?? null };
  const errors = values.filter(value => !param.values.some(v => same(v.value, value))).map(value => ({ value, error: check_value(value, param) })).filter(e => e.error);
  return { param, errors, unknown: false, suggestion: null };
};

/** Every value the project's description refuses, in all the sets: the form doesn't start with them. */
export const refused_values = (catalog, sets) => {
  if (!catalog.available || !sets) return [];
  const refused = [];
  for (const rows of sets)
    for (const row of rows) {
      const checked = check_row(catalog, row.key?.trim(), row.values ?? []);
      for (const e of checked?.errors ?? []) refused.push(`${row.key.trim()}: ${e.error}`);
    }
  return [...new Set(refused)];
};

// The project's option that reads like the value, or the value
const option_of = ({ type, categories, mixed } = {}, value) =>
  type !== 'Categorical' || mixed || !Array.isArray(categories) || categories.some(c => same(c, value)) ? value
    : categories.find(c => String(c) === String(value)) ?? value;

/**
 * The parameters to send ({key: [values]}, or a list of those), with the project's options where people's values read the
 * same: names typed before the project answered, links and code give 1.2 for the option "1.2".
 */
export const with_options = (catalog, parameters) => {
  if (Array.isArray(parameters)) return parameters.map(set => with_options(catalog, set));
  if (!catalog.available || !is_object(parameters)) return parameters;
  return Object.fromEntries(Object.entries(parameters).map(([key, values]) =>
    [key, Array.isArray(values) ? values.map(value => option_of(catalog.params.get(key), value)) : values]));
};

/**
 * The structural parameters given one value (e.g. another version of a block): the project describes its parameters
 * again with them. Several values, or several sets: the first configuration's list stays.
 */
export const structural_changes = (catalog, sets) => {
  if (!catalog.available || !sets || sets.length !== 1) return {};
  const changes = {};
  for (const row of sets[0]) {
    const param = catalog.params.get(row.key?.trim());
    if (param?.structural && row.values?.length === 1 && !check_value(row.values[0], param)) changes[param.key] = option_of(param, row.values[0]);
  }
  return changes;
};

/**
 * How many runs start when some parameters exist only in some tests: `qa batch` gives each test only the parameters it
 * has, and doesn't repeat it for the values of the others (params_contract.TunedParameters). `total`: the usual count
 * (tests × combinations), never less than what starts.
 * {runs, up_to}: `up_to` when only `qa batch` can tell, as it asks the project again for each structural value, and runs
 * once what several sets or samples have in common. null when nothing changes the usual count.
 */
export const count_partial_runs = (catalog, sets, { tests, total, search_type = 'grid' }) => {
  if (!catalog.available || !Number.isFinite(total)) return null;
  const params = [...catalog.params.values()];
  const up_to = { runs: total, up_to: true };
  // code: we don't know which parameters it gives
  if (!sets) return params.some(p => p.partial || p.structural) ? up_to : null;
  const filled = sets.map(filled_rows).filter(rows => rows.length > 0);
  const rows = filled.flat().map(r => ({ ...r, param: catalog.params.get(r.key.trim()) }));
  const partial = rows.some(r => r.param?.partial);
  const structural = rows.filter(r => r.param?.structural);
  // (a name this version of a block doesn't have may be one of another version)
  if (structural.length > 0 && (partial || filled.length > 1 || structural.some(r => r.values.length > 1) || rows.some(r => !r.param))) return up_to;
  // the same values in two sets run once
  const overlap = filled.some((a, i) => filled.slice(i + 1).some(b => a.length === b.length && a.every(r =>
    b.some(o => o.key.trim() === r.key.trim() && o.values.some(v => r.values.some(w => same(v, w)))))));
  if (overlap) return up_to;
  // written twice in the text: also runs once
  const repeated = rows.some(r => r.values.some((v, i) => r.values.slice(0, i).some(w => same(v, w))));
  if (repeated || catalog.updating) return up_to;
  if (!partial) return null;
  if (filled.length > 1 || search_type !== 'grid' || catalog.total_tests !== tests) return up_to;
  const has = (configuration, r) => configuration.error || !r.param?.partial || r.param.partial.includes(configuration.label);
  return {
    runs: catalog.configurations.reduce((sum, configuration) => sum + configuration.tests *
      rows.filter(r => has(configuration, r)).reduce((product, r) => product * r.values.length, 1), 0),
    up_to: false,
  };
};
