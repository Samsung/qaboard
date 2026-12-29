// The Runs page's table: its columns, sorting, the best values, durations and links. Pure, tested in
// __tests__/runs.test.js. Runs are outputs from GET /api/v1/runs, with their `batch` and `commit`.
import { path_segment, stringify_query } from "../routing/selection";
import { DateTime } from "luxon";
import { formatDateTime } from "../utils/dates";
import { commit_message, is_placeholder_commit } from "../utils/commits";
import { run_labels, run_params, varying_params } from "../viewers/series/comparison";
import { chosen_metrics, key_metrics } from "../metrics/keyMetrics";
import { guessed_direction } from "../metrics/metricDirections";
import { run_status } from "./runStatus";
import { value_text } from "./format";
import { changes_sentence, is_dirty, local_changes_of, patch_id, short_sha, state_key } from "../components/LocalChanges/localChanges";
import { by_relevance } from "../components/LocalChanges/patch";
import { MAX_DAYS } from "./state";
import { plural } from "../utils/plural";
import { is_number } from "../utils/types";

// Run statuses and bookkeeping, not metrics to show
const NOT_METRICS = new Set(['is_failed', 'compute_time', 'params']);
// More columns don't fit, people pick theirs
const DEFAULT_METRIC_COLUMNS = 4;
const PROGRESS = /(^|[/_])(lr|learning_rate|step|global_step|iteration|epoch)$/i;
export const MAX_PARAM_COLUMNS = 8;


// What people look at first: the project's metrics, those declared, then validation, then training, then the rest (learning
// rates, system metrics last). Plots and columns use the same order.
// metrics: the project's, see metrics/keyMetrics.js
export const by_interest = (keys, metrics) => {
  const first = key_metrics(metrics, { used: new Set(keys) });
  // those the project didn't choose come after
  const { default_metric: _default, main_metrics: _main, summary_metrics: _summary, ...unlisted } = metrics ?? {};
  return [...new Set([...first, ...key_metrics(unlisted, { used: new Set(keys) }), ...keys])];
};

// Every metric the runs have, by interest, the most common first
export const metric_keys = (runs, metrics) => {
  const counts = new Map();
  for (const run of runs)
    for (const [key, value] of Object.entries(run.metrics ?? {}))
      if (!NOT_METRICS.has(key) && !key.startsWith('.') && (is_number(value) || typeof value === 'string'))
        counts.set(key, (counts.get(key) ?? 0) + 1);
  const keys = by_interest([...counts.keys()], metrics);
  const most = Math.max(0, ...counts.values());
  // metrics only a few runs have come after
  return keys.sort((a, b) => (counts.get(b) * 2 >= most) - (counts.get(a) * 2 >= most) || keys.indexOf(a) - keys.indexOf(b));
};

// The metrics shown as columns: those people chose, else the project's (chosen_metrics) that the runs have, else the first few
// A metric named like a parameter (the learning rate a training logs) is left out: the parameter has a column.
export const metric_columns = (runs, { chosen, metrics, params = [] } = {}) => {
  // those remembered from another experiment may not be here
  if (chosen && (chosen.length === 0 || runs.length === 0 || chosen.some(key => runs.some(run => run.metrics?.[key] !== undefined)))) return chosen;
  const keys = metric_keys(runs, metrics).filter(key => !params.includes(key));
  const listed = chosen_metrics(metrics).filter(key => keys.includes(key));
  if (listed.length > 0) return listed;
  // where a training is (its epoch, its learning rate) doesn't say how good it is
  const results = keys.filter(key => !PROGRESS.test(key));
  return (results.length > 0 ? results : keys).slice(0, DEFAULT_METRIC_COLUMNS);
};

// Lower is better? From the metric's definition, else guessed from its name, so that the best run stands out even
// for metrics nobody declared: from more names than elsewhere (metrics/metricDirections.js), as it only puts a value in bold. { smaller: true | false | null, guessed }
const SMALLER = /(^|[/_.\- ])(loss|err|error|errors|mse|mae|rmse|nll|perplexity|ppl|latency|time|duration|wer|cer|fid|epe|fpr|fnr|miss)([/_.\- ]|$)/i;
const LARGER = /(^|[/_.\- ])(acc|accuracy|map|ap|ap50|ap75|auc|f1|precision|recall|iou|miou|dice|psnr|ssim|bleu|rouge|score|top1|top5|tpr|throughput|fps)([/_.\- @]|$)/i;
export const metric_direction = (key, info) => {
  if (info && info.smaller_is_better !== null && info.smaller_is_better !== undefined && info.declared !== false)
    return { smaller: !!info.smaller_is_better, guessed: !!info.direction_guessed };
  const known = guessed_direction(key);
  if (known !== null) return { smaller: known, guessed: true };
  if (SMALLER.test(key)) return { smaller: true, guessed: true };
  if (LARGER.test(key)) return { smaller: false, guessed: true };
  return { smaller: null, guessed: true };
};

// Since which step a metric is NaN or infinite, undefined when it isn't: its value is the last finite one, from before the
// run diverged. It isn't the run's result, and must not be the best (qaboard/active_run.py _not_finite)
export const diverged_at = (run, key) => run.data?.not_finite?.[key];
// A metric's value to compare runs by
const metric_value = (run, key) => diverged_at(run, key) === undefined ? run.metrics?.[key] : undefined;

// The best value of each metric among the runs: { [key]: value }. Only for metrics with a known direction, and
// when more than one run has a value: one run alone is not "the best".
export const best_values = (runs, keys, available_metrics) => {
  const best = {};
  for (const key of keys) {
    const { smaller } = metric_direction(key, available_metrics?.[key]);
    if (smaller === null) continue;
    // a run that failed has no result: what it logged before isn't the best (group_metric)
    const values = runs.filter(run => !run.is_failed).map(run => metric_value(run, key)).filter(is_number);
    if (values.length < 2) continue;
    best[key] = smaller ? Math.min(...values) : Math.max(...values);
  }
  return best;
};

// The runs' names: what tells them apart (run_labels). A run that nothing tells apart, e.g. alone after a filter, is
// named by its first parameters rather than its input: the name stays meaningful as the table changes.
const SHOWN_PARAMS = 3;
// The parameters a filter is about, "lr>0.001 seed=0": they stay in the names, also when it leaves one value
export const filtered_params = q => [...(q ?? '').matchAll(/(?:^|\s)([\w./-]+?)(?:<=|>=|[=<>:])/g)].map(match => match[1]).filter(key => !key.startsWith('-'));
// What the server writes for every run, as key:value: searched_text in qaboard/filters.py and backend/backend/api/runs.py
export const FILTER_FIELDS = new Set(['id', 'status', 'changes', 'experiment', 'user', 'commit', 'branch']);
// The names a filter compares that can only be parameters: it finds nothing for a metric's
export const compared_names = q => filtered_params(q).filter(name => !FILTER_FIELDS.has(name.toLowerCase()));
export const display_labels = (runs, { q } = {}) => {
  const labels = run_labels(runs);
  // the same configuration on several commits: named by them, rather than by the runs' ids
  const same_name = Map.groupBy(runs, run => labels[run.id].endsWith(` · #${run.id}`) ? labels[run.id].slice(0, -` · #${run.id}`.length) : labels[run.id]);
  for (const [name, named] of same_name) {
    const commits = new Set(named.map(run => run.commit?.id).filter(id => id && !is_placeholder_commit(id)));
    if (named.length > 1 && commits.size === named.length)
      for (const run of named) labels[run.id] = `${name} · ${run.commit.id.slice(0, 7)}`;
  }
  const varying = new Set(varying_params(runs));
  const kept = filtered_params(q).filter(key => !varying.has(key));
  for (const run of runs) {
    const own = run_params(run);
    const kept_text = kept.filter(key => key in own).map(key => `${key}=${value_text(own[key])}`).join(' · ');
    if (kept_text && !labels[run.id].startsWith(run.test_input_path)) labels[run.id] = `${kept_text} · ${labels[run.id]}`;
    const label = labels[run.id];
    if (label !== run.test_input_path && !label.startsWith(`${run.test_input_path} · #`)) continue;
    const params = Object.entries(run_params(run)).slice(0, SHOWN_PARAMS).map(([key, value]) => `${key}=${value_text(value)}`);
    if (params.length > 0) labels[run.id] = label.includes(' · #') ? `${params.join(' · ')} · #${run.id}` : params.join(' · ');
  }
  return labels;
};

// The parameters that differ between the runs, for columns: those of the most runs first
export const param_columns = (varying, runs) => {
  const counts = Object.fromEntries(varying.map(key => [key, runs.filter(run => key in run_params(run)).length]));
  return [...varying].sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));
};

// Seconds a run ran: until it ended, or until now while it runs. null when we don't know.
export const duration_seconds = (run, now = Date.now()) => {
  const start = Date.parse(run.started_at ?? '');
  if (!Number.isFinite(start)) return null;
  const end = run.finished_at ? Date.parse(run.finished_at) : (run.is_running ? now : NaN);
  if (!Number.isFinite(end)) return null;
  return Math.max(0, (end - start) / 1000);
};

// 42s, 12m 3s, 3h 05m, 2d 4h
export const format_duration = seconds => {
  if (seconds === null || seconds === undefined) return '';
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
};

// When the run started, else when the server first heard of it
export const started = run => run.started_at ?? (run.created_date ? `${run.created_date}${/Z|[+-]\d\d:?\d\d$/.test(run.created_date) ? '' : 'Z'}` : null);

const status_order = ['running', 'pending', 'succeeded', 'missed', 'failed'];

// What a column sorts by. Missing values last, whatever the direction.
const sort_value = (run, key, labels) => {
  if (key === 'name') return labels[run.id] ?? '';
  if (key === 'experiment') return run.batch?.experiment ?? '';
  if (key === 'user') return run.batch?.user_name ?? '';
  if (key === 'started') return started(run) ?? '';
  if (key === 'duration') return duration_seconds(run);
  if (key === 'commit') return run.commit?.authored_datetime ?? '';
  if (key === 'code') return code_text(run);
  if (key === 'status') return status_order.indexOf(run_status(run));
  if (key.startsWith('metrics.')) return metric_value(run, key.slice('metrics.'.length));
  if (key.startsWith('params.')) return run_params(run)[key.slice('params.'.length)];
  return undefined;
};
const missing = value => value === undefined || value === null || value === '' || (typeof value === 'number' && !Number.isFinite(value));
export const sort_runs = (runs, sort, labels = {}) => {
  if (!sort) return runs;
  const direction = sort.desc ? -1 : 1;
  return [...runs].sort((a, b) => {
    const va = sort_value(a, sort.key, labels), vb = sort_value(b, sort.key, labels);
    if (missing(va) || missing(vb)) return missing(va) - missing(vb);
    if (typeof va === 'number' && typeof vb === 'number') return direction * (va - vb);
    return direction * String(va).localeCompare(String(vb), undefined, { numeric: true });
  });
};

// Sorting a column the first time: numbers and dates from the largest (the latest), names from A, metrics from their
// best value
export const first_sort = (key, available_metrics) => {
  if (key.startsWith('metrics.')) {
    const { smaller } = metric_direction(key.slice('metrics.'.length), available_metrics?.[key.slice('metrics.'.length)]);
    return { key, desc: smaller === false };
  }
  return { key, desc: ['started', 'duration', 'commit'].includes(key) };
};

// What a run's code is: { key, dirty, files, added, deleted }. key: runs with the same one ran the same code, null when we can't
// tell. dirty: true, false or null (unknown). files: those it changed since its commit, those that matter first.
export const run_code = run => {
  const changes = local_changes_of(run);
  if (!changes) {
    // the CI runs commits as they are. Older runs only said whether they had changes
    const clean = run.batch?.origin === 'ci' || run.data?.dirty === false;
    return { key: clean && run.commit?.id ? `${run.commit.id}:clean` : null, dirty: run.data?.dirty === true ? true : clean ? false : null, files: [], added: 0, deleted: 0 };
  }
  const { key, exact } = state_key(changes, run.id);
  const files = by_relevance((Array.isArray(changes.files) ? changes.files : []).filter(file => typeof file?.path === 'string'), { script: run.data?.sdk?.script });
  return { key: exact ? key : null, dirty: is_dirty(changes), files, added: changes.added ?? 0, deleted: changes.deleted ?? 0 };
};
// "train.py +3 −1", the file that matters first, in a cell
export const code_text = run => {
  const { dirty, files } = run_code(run);
  if (dirty !== true) return '';
  const [file] = files;
  if (!file) return 'changed';
  return `${file.path.split('/').pop()} +${file.added} −${file.deleted}${files.length > 1 ? `, ${plural(files.length - 1, 'more file')}` : ''}`;
};
// Each run's: { [id]: text }. Different edits that read the same get their patch's id, "train.py +1 −1 · 4f2a91c"
export const code_texts = runs => {
  const keys = Map.groupBy(runs, code_text);
  return Object.fromEntries(runs.map(run => {
    const text = code_text(run);
    const id = patch_id(local_changes_of(run));
    const several = !!text && new Set(keys.get(text).map(other => run_code(other).key)).size > 1;
    return [run.id, several && id ? `${text} · ${id}` : text];
  }));
};
// "3 files, +40 −12: train.py, model.py...", on hover
export const code_hint = run => {
  const changes = local_changes_of(run);
  if (!changes) return 'Run with changes that are not in the commit';
  const { files } = run_code(run);
  return `Not in the commit: ${changes_sentence(changes)}${files.length > 0 ? `\n${files.slice(0, 10).map(file => file.path).join('\n')}${files.length > 10 ? '\n…' : ''}` : ''}`;
};

// What runs can be grouped by, besides their parameters. @: no parameter is named so
export const GROUPINGS = [
  { key: '@commit', label: 'commit', value: run => run.commit?.id },
  { key: '@code', label: 'code', value: run => run_code(run).key },
  { key: '@experiment', label: 'experiment', value: run => run.batch?.experiment },
  { key: '@user', label: 'person', value: run => run.batch?.user_name },
  // the reader's days
  { key: '@day', label: 'day', value: run => started(run) ? DateTime.fromISO(started(run), { zone: 'utc' }).toLocal().toISODate() : undefined },
];
// The value of a run for a grouping: a parameter or one of the above. '—' without
export const group_value = (run, group_by) => {
  const grouping = GROUPINGS.find(({ key }) => key === group_by);
  if (grouping) return grouping.value(run) || '—';
  const params = run_params(run);
  return group_by in params ? value_text(params[group_by]) : '—';
};
export const grouping_label = group_by => GROUPINGS.find(({ key }) => key === group_by)?.label ?? group_by;
// "lr = 0.01", "Dec 5, 2026", "abc1234 · Try a warmup"
export const group_title = (group_by, value, run) => {
  if (group_by === '@code') {
    // what was changed, and since which commit
    if (value === '—') return 'Unknown code';
    if (is_placeholder_commit(run?.commit?.id)) return 'Outside git';
const commit = short_sha(run?.commit?.id).slice(0, 7);
    const text = code_text(run);
    return text ? [text, patch_id(local_changes_of(run)), `on ${commit}`].filter(Boolean).join(' · ') : `As committed · ${commit}`;
  }
  if (value === '—') return `No ${grouping_label(group_by)}`;
  if (group_by === '@commit') return is_placeholder_commit(value) ? 'Outside git' : [value.slice(0, 7), commit_message(run?.commit).split('\n')[0]].filter(Boolean).join(' · ');
  if (group_by === '@day') return formatDateTime(DateTime.fromISO(value), DateTime.DATE_MED);
  return group_by.startsWith('@') ? value : `${group_by} = ${value}`;
};

// The runs in groups, in the order of their first run: [{ value, runs }]
export const group_runs = (runs, group_by) =>
  [...Map.groupBy(runs, run => group_value(run, group_by))].map(([value, runs]) => ({ value, runs }));

// A metric over a group: { mean, spread, count, diverged }. spread: the standard deviation, null for one run. Runs that failed or
// diverged have no result: they are counted aside.
export const group_metric = (runs, key) => {
  const values = runs.filter(run => !run.is_failed && !run.is_pending).map(run => metric_value(run, key)).filter(is_number);
  const mean = values.length > 0 ? values.reduce((a, b) => a + b, 0) / values.length : null;
  return {
    mean, count: values.length,
    spread: values.length > 1 ? Math.sqrt(values.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (values.length - 1)) : null,
    diverged: runs.filter(run => diverged_at(run, key) !== undefined).length,
  };
};
// The best mean of each metric, when several groups have one: { [key]: mean }
export const best_groups = (groups, keys, available_metrics) => {
  const best = {};
  for (const key of keys) {
    const { smaller } = metric_direction(key, available_metrics?.[key]);
    const means = groups.map(group => group_metric(group.runs, key).mean).filter(is_number);
    if (smaller === null || means.length < 2) continue;
    best[key] = smaller ? Math.min(...means) : Math.max(...means);
  }
  return best;
};

// The run on its commit's page, alone (filtered by its id), compared with another run, or with the reference
// the commit page picks by default
export const commit_page_url = (project, run, compare) => {
  const query = {
    batch: run.batch?.label && run.batch.label !== 'default' ? run.batch.label : undefined,
    filter: `id:${run.id}`,
    ...(compare ? {
      reference: compare.commit?.id,
      batch_ref: compare.batch?.label && compare.batch.label !== 'default' ? compare.batch.label : undefined,
      filter_ref: `id:${compare.id}`,
      ref_project: undefined,
    } : {}),
    selected_views: 'visualizations',
  };
  Object.keys(query).forEach(key => query[key] === undefined && delete query[key]);
  return `/${path_segment(project)}/commit/${path_segment(run.commit?.id ?? '')}?${stringify_query(query)}`;
};

// The code that reads the runs shown, for notebooks and agents (qaboard.runs() takes the page's address too)
const py = value => JSON.stringify(value);
export const python_snippet = ({ project, experiment, state }) => {
  const args = [`project=${py(project)}`];
  if (experiment) args.push(`experiment=${py(experiment)}`);
  const py_date = day => `datetime.date(${day.split('-').map(Number).join(', ')})`;
  const has_dates = !!state.from || !!state.to;
  args.push(`since=${state.from ? py_date(state.from) : state.to ? MAX_DAYS : state.days}`);
  if (state.to) args.push(`until=${py_date(state.to)}`);
  if (state.scope === 'mine') args.push('scope="mine"');
  if (state.user) args.push(`user=${py(state.user)}`);
  if (state.status.length === 1) args.push(`status=${py(state.status[0])}`);
  else if (state.status.length > 1) args.push(`status=${py(state.status)}`);
  if (state.q) args.push(`filter=${py(state.q)}`);
  if (state.ci) args.push('include_ci=True');
  return [
    ...(has_dates ? ['import datetime'] : []),
    'import qaboard as qb',
    '',
    `runs = qb.runs(${args.join(', ')})`,
    'for run in runs:',
    '    print(run.experiment, run.params, run.metrics, run.output_dir)',
    '    # run.series("val/loss"): what it logged at each step',
  ].join('\n');
};

// How to start a run in this experiment, for empty states
export const start_snippet = experiment => [
  'import qaboard as qb',
  '',
  `with qb.start_run(experiment=${py(experiment || 'my-area/my-question')}, configs=[{"lr": 1e-3}]) as run:`,
  '    for step in range(1000):',
  '        run.log({"train/loss": loss}, step=step)',
].join('\n');

// The rows between two, in the order shown: what shift-click ticks. Only the second when the first isn't shown anymore.
export const ids_between = (ids, from, to) => {
  const [a, b] = [ids.indexOf(from), ids.indexOf(to)];
  return a < 0 || b < 0 ? [to] : ids.slice(Math.min(a, b), Math.max(a, b) + 1);
};
