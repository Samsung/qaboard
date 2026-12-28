import { interpolateRainbow } from "d3-scale-chromatic";
import md5 from "js-md5";

import { setPathMappings, linux_to_windows } from "./utils/paths";
import { repo_url } from "./git";
import { ref } from './publicIds';
import { fill_template } from './templates';
import { misses_targets } from "./missed";
import { guessed_direction } from "./metricDirections";


const calendarStrings = {
  lastDay: "[Yesterday]",
  sameDay: "[Today]",
  nextDay: "[Tomorrow]",
  lastWeek: "[last] dddd",
  nextWeek: "dddd",
  sameElse: "L"
};

// of the runs that have the metric, like the median
const average = array => {
  const values = array.filter(x => x !== undefined && x !== null);
  return values.length > 0 ? values.reduce((a, b) => a + b, 0) / values.length : null;
};
const median = array => {
  const sorted = array.filter(x => x !== undefined && x !== null).sort((a, b) => a - b);
  if (sorted.length === 0) return null;
  const middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
};

// 1234567.5 => "1,234,567.5". `integer`: only digits
const with_thousands = integer => integer.replace(/\B(?=(\d{3})+$)/g, ',');

// Formats numbers for people: `precision` significant digits rounded half up from the shortest representation
// (1.005 => "1.01"), no trailing zeros, thousands separators. format(1234.5, {precision: 3}) => "1,230"
// - Whole numbers are counts: in full, whatever the precision. format(1001542, {precision: 3}) => "1,001,542"
// - Exponential notation below 1e-3, and from 1e5 when it's shorter: format(1234567.8, {precision: 3}) => "1.23e+6",
//   but with {precision: 7} => "1,234,568"
// - A `precision` of 0, that metrics can have, gives whole numbers: format(80.09, {precision: 0}) => "80", 0.02 => "0.02"
const format = (value, { precision } = {}) => {
  if (!Number.isFinite(value)) return String(value);
  if (precision === 0) return Math.abs(value) < 0.5 ? format(value, { precision: 1 }) : format(Math.round(value));
  // past 2^53, doubles are whole but their last digits mean nothing
  if (Number.isSafeInteger(value)) return `${value < 0 ? '-' : ''}${with_thousands(String(Math.abs(value)))}`;
  // 1234.5 => digits "12345", exponent 3
  const [, sign, mantissa, exp = '0'] = /^(-?)([\d.]+)(?:e([+-]\d+))?$/.exec(String(value));
  const dot = mantissa.indexOf('.');
  let digits = mantissa.replace('.', '');
  let exponent = Number(exp) + (dot === -1 ? mantissa.length : dot) - 1;
  const leading_zeros = /^0*/.exec(digits)[0].length;
  exponent -= leading_zeros;
  digits = digits.slice(leading_zeros).replace(/0+$/, '');
  if (!digits) { digits = '0'; exponent = 0; }
  if (precision && digits.length > precision) {
    const round_up = digits[precision] >= '5';
    digits = digits.slice(0, precision);
    if (round_up) {
      // 999 => 1000
      const rounded = String(BigInt(digits) + 1n);
      if (rounded.length > digits.length) exponent++;
      digits = rounded.slice(0, precision);
    }
    digits = digits.replace(/0+$/, '') || '0';
  }
  // the lengths with all the digits asked for: values of the same size read the same way, whatever their zeros
  const length = precision || digits.length;
  const exponential = length + (length > 1 ? 1 : 0) + `e+${exponent}`.length;
  const in_full = Math.max(length, exponent + 1) + Math.floor(exponent / 3) + (length > exponent + 1 ? 1 : 0);
  if (exponent < -3 || (exponent >= 5 && exponential < in_full))
    return `${sign}${digits[0]}${digits.length > 1 ? `.${digits.slice(1)}` : ''}e${exponent >= 0 ? '+' : ''}${exponent}`;
  if (exponent < 0) return `${sign}0.${'0'.repeat(-exponent - 1)}${digits}`;
  if (digits.length <= exponent + 1) return sign + with_thousands(digits.padEnd(exponent + 1, '0'));
  return `${sign}${with_thousands(digits.slice(0, exponent + 1))}.${digits.slice(exponent + 1)}`;
};


const groupBy = (array, prop) => {
  return array.reduce(function (groups, item) {
    var val = item[prop];
    groups[val] = groups[val] || [];
    groups[val].push(item);
    return groups;
  }, {});
};

const groupByObject = (array, prop) => {
  return array.reduce(function (groups, item) {
    var val = JSON.stringify(item[prop]);
    groups[val] = groups[val] || [];
    groups[val].push(item);
    return groups;
  }, {});
};

// Runs outside a git repository are attached to a commit of their own, "<local:user>" (qaboard/config.py)
export const is_placeholder_commit = id => typeof id === 'string' && id.startsWith('<');
// Whose runs they are: "alice" for "<local:alice>", null for git commits
export const placeholder_user = id => is_placeholder_commit(id) ? (id.match(/^<local:(.+)>$/)?.[1] ?? null) : null;
// What the web app calls them, instead of a commit's message: it has no message, author or branch of its own
export const placeholder_title = id => {
  const user = placeholder_user(id);
  return user ? `Runs from ${user}'s machine` : 'Runs outside git';
};
// The tooltip that says what they are
export const placeholder_hint = "Runs sent with qaboard.start_run() or qa upload from outside a git repository. They are grouped by who sent them, with no commit to compare with: pass commit= (qa upload --commit) to attach runs to one."

// A commit's message as shown: whose runs for the placeholder commit, nothing for the "<NA>" the server stores when it
// doesn't know it. For commits from any endpoint (normalize_commit does it for the commits' endpoints)
export const commit_message = commit => is_placeholder_commit(commit?.id) ? placeholder_title(commit.id)
  : commit?.message === '<NA>' ? '' : (commit?.message ?? '');
// Its branch as shown: none for runs outside git, whose "branch" is the placeholder too
export const commit_branch = commit => is_placeholder_commit(commit?.branch) ? null : (commit?.branch ?? null);

// A commit's short id, or what we call the placeholder commit of runs outside git
const shortId = (project, id) => {
  return is_placeholder_commit(id) ? placeholder_title(id) : id.substring(0, 8);
};

// A user's local batches are "@user| label": "user 🏠 label", or "user 🏠" for their default one
export const local_batch_user = batch => (batch.data || {}).type === 'local' || !!batch.label.match(/^@.+\| .+/)
  ? batch.label.replace('@', '').split('| ')[0]
  : null;
// What a batch is called wherever the UI shows it. The CI's batch is labeled "default": the UI calls it "default" too,
// never "CI batch" (a small CI tag next to it can say that the CI ran it). Local batches are "@alice| name": "name",
// "local run" for their default one, or with `with_user`, "alice 🏠 name" ("alice 🏠" for their default one).
export const batch_name = (batch, { with_user = false } = {}) => {
  const label = batch?.label ?? 'default';
  if (with_user) {
    const user = local_batch_user({ ...batch, label });
    if (user !== null) {
      const own = label.replace('@', '').split('| ')[1];
      return own && own !== 'default' ? `${user} 🏠 ${own}` : `${user} 🏠`;
    }
    return label;
  }
  const local = label.match(/^@[^|]+\| (.*)$/);
  if (local) return local[1] === 'default' ? 'local run' : local[1];
  return label;
};
// with the user of local batches
const pretty_label = batch => batch_name(batch, { with_user: true })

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
const compare_numbers = {
  ':': (a, b) => a === b, '<': (a, b) => a < b, '>': (a, b) => a > b, '<:': (a, b) => a <= b, '>:': (a, b) => a >= b,
};
const number_matcher = token => {
  const parsed = token.match(on_number);
  if (!parsed || /^id:\d+$/.test(token)) return null;
  const [, key, operator, text] = parsed;
  const start = `${key}:`;
  return searched => {
    for (let at = searched.indexOf(start); at >= 0; at = searched.indexOf(start, at + start.length)) {
      const value = searched.slice(at + start.length).match(/^[^\s,}\]]*/)[0];
      if (is_number_text.test(value) ? compare_numbers[operator](Number(value), Number(text)) : operator === ':' && value.startsWith(text))
        return true;
    }
    return false;
  };
};

const match_query = pattern => {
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
  const token_regex = t => /^id:\d+$/.test(t) ? new RegExp(`${t}(?!\\d)`) : safe_regex(t)
  const positive_matchers = positive_tokens.map(t => {
    const regex = number_matcher(t) ?? token_regex(t)
    return typeof regex === 'function' ? regex : s => regex.test(s)
  })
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
const changes_keyword = output => {
  const changes = output.data?.local_changes;
  const dirty = changes ? changes.dirty : output.data?.dirty;
  if (dirty === true) return ' changes:local';
  if (dirty === false) return ' changes:none';
  return changes ? ' changes:unknown' : '';
};

// Which runs a chart over commits keeps, like the filter of the runs on the Trends page: words that must all
// match the input, platform, metadata or configurations. Not the pending runs.
const make_output_filter = output_filter => {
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
const run_ids_text = (output, id) => output.public_id ? `id:${output.public_id} id:${id}` : `id:${id}`
// How links and API calls name a run: its public id, else (older runs and servers) its integer id. The server takes both.
const run_ref = ref

const filter_batch = (batch, filter_values) => {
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
    outputs: [],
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
const filter_tokens = filter => (filter ?? '').trim().split(/\s+/).filter(Boolean)
const shows_only_failed = filter => filter_tokens(filter).some(t => t.toLowerCase() === failed_token)
const only_failed_filter = filter => shows_only_failed(filter) ? (filter ?? '') : [...filter_tokens(filter), failed_token].join(' ')
const without_failed_filter = filter => filter_tokens(filter).filter(t => t.toLowerCase() !== failed_token).join(' ')
// ...that keeps only one of them
const run_id_token = /^id:(\d+\$?|[a-z2-7]{16})$/i
const only_run_filter = (filter, ref) => [...filter_tokens(filter).filter(t => !run_id_token.test(t)), `id:${ref}`].join(' ')

const plotly_palette_colors = [
  '#1f77b4',  // muted blue
  '#ff7f0e',  // safety orange
  '#2ca02c',  // cooked asparagus green
  '#d62728',  // brick red
  '#9467bd',  // muted purple
  '#8c564b',  // chestnut brown
  '#e377c2',  // raspberry yogurt pink
  '#7f7f7f',  // middle gray
  '#bcbd22',  // curry yellow-green
  '#17becf'   // blue-teal
]
const plotly_palette = idx => plotly_palette_colors[idx % plotly_palette_colors.length]


const hash_numeric = str => {
  const md5_array = md5.array(str);
  const md5_value = md5_array.reduce(
    (accumulator, current, current_idx) =>
      accumulator + (current >> 7) / Math.pow(2, current_idx + 1),
    0
  );
  const correction = 1 + Math.pow(2, -16);
  return md5_value * correction
}

const hash_color = str => {
  return interpolateRainbow(hash_numeric(str));
};


const project_avatar_style = project_id => {
  const hue_rotate = hash_numeric(project_id) * 360;
  const saturate = hash_numeric(`saturate-${project_id}`);
  // const invert = hash_numeric(`invert-${project_id}`);
  return {
    filter: `hue-rotate(${hue_rotate}deg) saturate(${1-Math.log(saturate)})`,
  }
};


// The project's page on its git server
const project_web_url = project_data => repo_url(project_data);


const path_regex = /^(\\\\[^\\]+)(\\[^\\]+)/;
const extract_drive_and_folder = path => {
  // e.g. "\\netapp\folder\subfolder" => "\\netapp\folder"
  //
  // we currently assume windows-flavoured paths with backslashes 
  // path = path.replace(/\//g, '\\');
  const match = path.match(path_regex);
  if (match) {
    return match[1] + match[2];
  }
  return null
}

const are_on_same_filesystem = (path1, path2) => {
  if (!path1 || !path2) return false;
  // path2 = path2.replace(/\//g, '\\');
  const drive_folder_1 = extract_drive_and_folder(path1);
  const drive_folder_2 = extract_drive_and_folder(path2);
  return drive_folder_1 && drive_folder_2 && drive_folder_1 === drive_folder_2;
}


// Apply a function to all elements of a JS object (go into dict, array...)
// Returns a new object/array; does NOT mutate its input. This matters because
// integration configs come from Redux state and are reused across renders:
// mutating them in-place replaces template strings like "${commit.x}" with
// concrete values from the *first* render, so when the user navigates to a
// different commit the template no longer exists and the stale URL is used
// (leading to 404s on artifact links, etc.).
const recursively_apply = function(object, func) {
  if (object === null || typeof object !== 'object') {
    return func(object)
  }
  if (Array.isArray(object)) {
    return object.map(item => recursively_apply(item, func))
  }
  const result = {}
  Object.keys(object).forEach(k => {result[k] = recursively_apply(object[k], func)})
  return result
}

// `${...}` templates are filled by templates.js: expressions over the page's values, never code


const make_eval_templates_recursively = ({project, project_data, branch, commit, batch, ...rest }) => {
  let project_repo = (project_data && project_data.data && project_data.data.git && project_data.data.git.path_with_namespace) || '';
  let subproject = project.slice(project_repo.length + 1);
  let project_parts = project.split('/');
  let subproject_parts = subproject.split('/');
  let project_parts_tolower = project.toLowerCase().split('/');
  let subproject_parts_tolower = subproject.toLowerCase().split('/');
  let project_name = project_parts[project_parts.length-1];
  let project_name_tolower = project_name.toLowerCase();
  let context = {
      // integrations' templates use e.g. ${git.web_url}
      git: { ...project_data?.data?.git, web_url: project_web_url(project_data) },
      project,                  // "group/project/my/Subproject"
      subproject,               // "my/Subproject"
      project_name,             // "Subproject"
      project_parts,            // ["group", "project", "my", "Subproject"]
      subproject_parts,         // ["my", "Subproject"]
      project_name_tolower,     // "subproject"
      project_parts_tolower,    // ["group", "project", "my", "subproject"]
      subproject_parts_tolower, // ["my", "subproject"]
      ...rest,
      // branch,
      // commit,
      // batch,
      // user,
  }
  if (batch !== undefined && batch !== null) {
    context.batch = batch.label
  }
  if (branch !== undefined){
    context.branch = branch
    context.branch_slug = slug(branch)
  }
  if (commit?.branch !== undefined) {
    context.commit = {
      ...commit,
      branch_slug: slug(commit.branch),
      // backward compatibility
      ...(commit.artifacts_url !== undefined ? { commit_dir_url: commit.artifacts_url } : {}),
      ...(commit.repo_artifacts_url !== undefined ? { repo_commit_dir_url: commit.repo_artifacts_url } : {}),
    }
  }
  
  return integration => recursively_apply(integration, s => fill_template(s, context));
}

const slug = text => {
  const maxlength = 64
  return text
    .toString()                     // Cast to string
    .slice(0, maxlength - 1)        // truncate to maxlength
    .toLowerCase()                  // Convert the string to lowercase letters
    .trim()                         // Remove whitespace from both sides of a string
    .replace(/[^0-9a-z.=]+/g, '-')  // Remove all non-word chars
    .replace(/--+/g, '-')         // Replace multiple '-' with single '-'
    .replace(/^-+|-+$/g, '');     // Remove excess '-' from both sides of a string
}

// Returns a new mapping of metrics, with defaults for label, scale, suffix...
// Metrics whose key starts with a dot are hidden.
// The value of input events, or the value itself
const event_value = e => (e?.target && e.target.value !== undefined) ? e.target.value : e;

// Whether smaller values of a metric are better: true or false, null when we don't know.
// Metrics files leave it out when smaller is better. `null` says neither is (e.g. a count of frames).
// The backend does the same (smaller_is_better in backend/backend/compare.py).
const parse_smaller_is_better = m => {
  const value = m.smaller_is_better;
  if (value === undefined) return true;
  if (value === null) return null;
  if (typeof value === "string") return value.toLowerCase() !== 'false';
  return !!value;
};

const metrics_fill_defaults = available_metrics => {
  const filled = {};
  Object.entries(available_metrics || {}).forEach(([key, m]) => {
    if (key.startsWith('.'))
      return;
    m = m ?? {};
    filled[key] = {
      ...m,
      key,
      label: m.label || key,
      short_label: m.short_label || m.label || key,
      scale: m.scale || 1.0,
      suffix: m.suffix || '',
      smaller_is_better: parse_smaller_is_better(m),
      declared: true,
      // `key` is the metric's name here. In definitions it marks the metrics shown first: Metric(..., key=True)
      ...(m.key === true ? { is_key: true } : {}),
    };
  });
  return filled;
}

// Metrics that were not declared are shown as they are, in neutral colors: we don't know which way is better, unless their
// name says it (metricDirections.js). Then `direction_guessed` is true, and what shows the direction says it's a guess.
// The same object for the same key, so that memoized components don't re-render.
const undeclared_metrics = new Map();
const undeclared_metric = key => {
  if (!undeclared_metrics.has(key)) {
    const smaller_is_better = guessed_direction(key);
    undeclared_metrics.set(key, { key, label: key, short_label: key, scale: 1.0, suffix: '', smaller_is_better, declared: false, ...(smaller_is_better === null ? {} : { direction_guessed: true }) });
  }
  return undeclared_metrics.get(key);
};

// A metric's definition, declared or not
const metric_info = (available_metrics, key) => available_metrics?.[key] ?? undeclared_metric(key);

// Run statuses, not metrics. Projects can declare them (`qa init` used to): views don't pick them by default even so
const not_metrics = new Set(['is_failed']);
const is_run_status = key => not_metrics.has(key);

// The definitions of all the metrics runs have: the declared ones, then the others in alphabetical order
const with_undeclared_metrics = (available_metrics = {}, used_metrics) => {
  const undeclared = [...(used_metrics ?? [])]
    .filter(key => available_metrics[key] === undefined && !not_metrics.has(key) && !key.startsWith('.'))
    .sort();
  if (undeclared.length === 0) return available_metrics;
  return { ...available_metrics, ...Object.fromEntries(undeclared.map(key => [key, undeclared_metric(key)])) };
};

// The metrics file's definitions, with those declared in code (`metrics_definitions` in the data of commits and
// projects), field by field: see backend/backend/metrics_definitions.py
const merge_metrics_definitions = (qatools_metrics, definitions) => {
  if (!definitions || Object.keys(definitions).length === 0) return qatools_metrics;
  const available_metrics = { ...qatools_metrics?.available_metrics };
  Object.entries(definitions).forEach(([key, definition]) => {
    available_metrics[key] = { ...available_metrics[key], ...definition };
  });
  return { ...qatools_metrics, available_metrics };
};


// A width from qaboard.yaml (e.g. outputs.style.width: 1180px), as a maximum: narrower when the page is, e.g. when
// the View options take room on the right
const at_most = width => width === undefined || width === null || width === ''
  ? undefined
  : `min(${typeof width === 'number' ? `${width}px` : width}, 100%)`;

const checked_cde_attrs = ["width", "height", "format", "imageType", "md5_data"]
const same_attrs = (meta_1, meta_2) => checked_cde_attrs
  .filter(attr => meta_1[attr] !== undefined && meta_2[attr] !== undefined)
  .every(attr => meta_1[attr] === meta_2[attr]);

// How two runs' files compare, from what their manifests say: 'same', 'different', or 'unknown' when a manifest lists
// the file without its hash, e.g. the run was killed before it saved its manifest, or it keeps files in its project's
// bucket. Never show 'unknown' as the same. qaboard/same_content.py has the same rule, except for images
const compare_data = (path, meta_1, meta_2) => {
  const both = key => !!meta_1[key] && !!meta_2[key];
  const equal = key => meta_1[key] === meta_2[key] ? 'same' : 'different';
  // a commit's artifacts sent to the server have a sha256, those in a shared storage a md5
  const hash = ['md5', 'sha256'].find(both);
  if (path.match(/\.(hex)$/)) {
    if (!same_attrs(meta_1, meta_2)) return 'different';
    if (both('md5_data')) return 'same';
    return hash ? equal(hash) : 'unknown';
  }
  // for images we ignore metadata, and only look at a hash of pixel values
  if (both('md5_data')) return equal('md5_data');
  if (hash) return equal(hash);
  return both('st_size') && meta_1.st_size !== meta_2.st_size ? 'different' : 'unknown';
}

const is_same_data = (path, meta_1, meta_2) => !!meta_1 && !!meta_2 && compare_data(path, meta_1, meta_2) === 'same';

// Images with the same pixels (md5_data) whose files differ, e.g. their metadata: the viewers show one image, but
// `qa check-bit-accuracy` compares the files' md5 and sees a difference (qaboard/bit_accuracy.py is_same_content)
const same_pixels_only = (path, meta_1, meta_2) => !path.match(/\.(hex)$/)
  && !!meta_1?.md5_data && meta_1.md5_data === meta_2?.md5_data
  && !!meta_1.md5 && !!meta_2.md5 && meta_1.md5 !== meta_2.md5;


// Moved to git.js, kept here for compatibility
export { git_hostname, default_git_hostname, setDefaultGitHostname } from './git';

export {
  average,
  median,
  format,
  with_thousands,
  groupBy,
  groupByObject,
  calendarStrings,
  shortId,
  pretty_label,
  filter_batch,
  match_query,
  make_output_filter,
  shows_only_failed,
  only_failed_filter,
  without_failed_filter,
  only_run_filter,
  run_ref,
  hash_numeric,
  project_avatar_style,
  hash_color,
  plotly_palette,
  linux_to_windows,
  setPathMappings,
  are_on_same_filesystem, extract_drive_and_folder,
  make_eval_templates_recursively,
  metrics_fill_defaults,
  metric_info,
  is_run_status,
  with_undeclared_metrics,
  merge_metrics_definitions,
  event_value,
  project_web_url,
  compare_data,
  is_same_data,
  same_pixels_only,
  at_most,
};
