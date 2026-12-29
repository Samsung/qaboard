// Visualizations people add from the web app, before they're in qaboard.yaml: typed in the View options
// (e.g. `:frame/output.jpg`), or picked among suggestions made from the runs' files. They are kept with the view
// options, in the URL (controls.added), so a link shares them, and "Copy for qaboard.yaml" makes them the project's.
//
// The suggestions don't guess: they group the runs' files that differ only by their numbers, or by one folder, into
// the paths visualizations use (`frame_:frame.png`, `:folder/output.jpg`), and rank them by how many runs have them.
import { matchPath } from "../routing/router";
import { config_visualizations } from "./controls";
import { is_audio, is_benchmarks, is_csv, is_field, is_flame_graph, is_test_report, is_recording, is_touchstone, is_trajectory, is_transcript, is_surely_volume } from "./fileTypes";

// what the viewers show well, by how much people want them: images first
// (not .exr: the image viewer doesn't open it by its name, and Cantaloupe, our image server, doesn't read it)
const KINDS = [
  { kind: 'image', is: path => /\.(png|jpe?g|bmp|avif|tiff?|pdf|dng)$/i.test(path) },
  { kind: 'video', is: path => /\.(mp4|m4v|mov|webm|mkv|gif|webp)$/i.test(path) },
  { kind: 'plot', is: path => /plotly\.(json|html)$/i.test(path) || /\.(html?|svg)$/i.test(path) },
  { kind: 'report', is: path => is_test_report(path) || is_benchmarks(path) || is_flame_graph(path) || is_transcript(path) },
  { kind: 'audio', is: is_audio },
  { kind: 'point cloud', is: path => /\.(pcd|ply|las)$/i.test(path) },
  { kind: 'recording', is: is_recording },
  { kind: 'trajectory', is: is_trajectory },
  { kind: 'volume', is: is_surely_volume },
  { kind: 'field', is: is_field },
  { kind: 'table', is: path => is_csv(path) || is_touchstone(path) },
];
export const kind_of = path => KINDS.find(({ is }) => is(path))?.kind;
const kind_rank = kind => KINDS.findIndex(k => k.kind === kind);

// What QA-Board writes itself, or shows elsewhere
const IGNORED = [
  /(^|\/)\./,                             // hidden files
  /(^|\/)(log|run|metrics|manifest)[^/]*\.(txt|json)$/i,
  /\.log$/i,
  /(^|\/)system\.series\.json$/,
  /^media\//,                             // the logged media's files: the "Logged media" view shows them
];

// Characters that mean something in visualizations' paths (path-to-regexp): cards can't show such files
const SPECIAL = /[\\()*+?:{}]/;

// A view's path matches a run's file the way cards find them (see generateViewPaths): static paths exactly
const is_pattern = path => /[:(*]/.test(path.replace(/\\./g, ''));
export const matches = (view_path, file) => {
  if (!is_pattern(view_path)) return view_path === file;
  try {
    return !!matchPath(file, { path: view_path });
  } catch {
    return false;
  }
};

// "frame_" -> "frame", "img" -> "img", "" -> undefined
const name_before = literal => literal.match(/([A-Za-z]+)[_-]?$/)?.[1]?.toLowerCase();

// One template per file: its numbers marked, e.g. frame_001/out.png -> ["frame_", 0, "/out.png"] with numbers ["001"]
const split_numbers = path => {
  const parts = path.split(/(\d+)/);
  return { literals: parts.filter((_, i) => i % 2 === 0), numbers: parts.filter((_, i) => i % 2 === 1) };
};

const unique_name = (wanted, taken) => {
  let name = wanted;
  for (let i = 2; taken.has(name); i++) name = `${wanted}${i}`;
  taken.add(name);
  return name;
};

// The path of a group of files that differ only by some of their numbers: those that vary become options
const numbers_template = (literals, varying) => {
  const taken = new Set();
  let path = '';
  literals.forEach((literal, i) => {
    path += literal;
    if (i === literals.length - 1) return;
    const value = varying[i];
    if (typeof value === 'string') {
      path += value;
      return;
    }
    const name = unique_name(name_before(literals[i]) ?? (literals[i].endsWith('/') || i === 0 ? 'frame' : 'index'), taken);
    // a name stops at the first character that can't be in one: else we say where the number ends
    const next = literals[i + 1];
    path += /^\w/.test(next) ? `:${name}(\\d+)` : `:${name}`;
  });
  return path;
};

// "frame_:frame.png" -> "Frame"; ":camera/output.jpg" -> "Output"
const label_of = path => {
  const file = path.split('/').pop();
  const stem = file.replace(/\.[^.]+$/, '').replace(/:\w+(\(\\d\+\))?/g, '').replace(/[_-]+/g, ' ').trim();
  const folder = path.split('/').slice(-2, -1)[0]?.replace(/:\w+/g, '').replace(/[_-]+/g, ' ').trim();
  const words = stem || folder || 'Files';
  return words.charAt(0).toUpperCase() + words.slice(1);
};

// Suggestions of visualizations from the files of some runs (their manifests: {path: info}): the paths of the files
// that the views don't show yet, most common first.
// -> [{ name, path, kind, nb_runs, nb_files, examples }]
export const suggest_views = (manifests, views = [], { max = 6 } = {}) => {
  const runs = manifests.filter(Boolean).map(manifest => Object.keys(manifest));
  const shown = views.map(view => view.path).filter(Boolean);
  // by their shape: the same file names but for their numbers
  const shapes = new Map();
  runs.forEach((paths, run) => {
    for (const path of paths) {
      if (SPECIAL.test(path) || IGNORED.some(re => re.test(path)) || !kind_of(path) || shown.some(view_path => matches(view_path, path)))
        continue;
      const { literals, numbers } = split_numbers(path);
      const key = literals.join('\0');
      if (!shapes.has(key)) shapes.set(key, { literals, files: [] });
      shapes.get(key).files.push({ path, numbers, run });
    }
  });

  // numbers that are the same in all the files stay, the others are options
  let groups = [...shapes.values()].map(({ literals, files }) => {
    const varying = literals.slice(0, -1).map((_, i) => {
      const values = new Set(files.map(file => file.numbers[i]));
      return values.size === 1 ? [...values][0] : null;
    });
    return { path: numbers_template(literals, varying), files };
  });

  // the same files in several folders (cameras, algorithms...): one folder option. Folders with numbers are done.
  const by_folder = new Map();
  groups.forEach(group => {
    const segments = group.path.split('/');
    for (let i = 0; i < segments.length - 1; i++) {
      if (segments[i].includes(':')) continue;
      const key = [...segments.slice(0, i), '\0', ...segments.slice(i + 1)].join('/');
      if (!by_folder.has(key)) by_folder.set(key, { at: i, groups: [] });
      by_folder.get(key).groups.push(group);
    }
  });
  const merged = new Set();
  const folder_groups = [...by_folder.entries()]
    .filter(([, { groups }]) => groups.length > 1)
    .sort((a, b) => b[1].groups.length - a[1].groups.length)
    .flatMap(([key, { at, groups }]) => {
      const free = groups.filter(group => !merged.has(group));
      if (free.length < 2) return [];
      free.forEach(group => merged.add(group));
      const segments = key.split('/');
      const taken = new Set(segments.flatMap(segment => [...segment.matchAll(/:(\w+)/g)].map(m => m[1])));
      const parent = at > 0 ? name_before(segments[at - 1]) : undefined;
      segments[at] = `:${unique_name(parent && parent !== 'output' ? parent : 'folder', taken)}`;
      return [{ path: segments.join('/'), files: free.flatMap(group => group.files) }];
    });
  groups = [...groups.filter(group => !merged.has(group)), ...folder_groups];

  const names = new Set(views.map(view => view.name));
  return groups
    .map(({ path, files }) => ({
      path,
      kind: kind_of(files[0].path),
      nb_runs: new Set(files.map(file => file.run)).size,
      nb_files: new Set(files.map(file => file.path)).size,
      examples: [...new Set(files.map(file => file.path))].slice(0, 3),
    }))
    .sort((a, b) => b.nb_runs - a.nb_runs || kind_rank(a.kind) - kind_rank(b.kind) || b.nb_files - a.nb_files || a.path.localeCompare(b.path))
    .slice(0, max)
    .map(suggestion => ({ ...suggestion, name: unique_name(label_of(suggestion.path), names) }));
};

// What a path typed in the View options shows in some runs: { nb_runs, nb_files, examples }, or { error }
export const preview_path = (path, manifests) => {
  const runs = manifests.filter(Boolean);
  if (!path.trim()) return { nb_runs: 0, nb_files: 0, examples: [] };
  if (is_pattern(path)) {
    try {
      matchPath('', { path });
    } catch (error) {
      return { error: error.message };
    }
  }
  const files = runs.map(manifest => Object.keys(manifest).filter(file => matches(path, file)));
  const all = [...new Set(files.flat())];
  return { nb_runs: files.filter(found => found.length > 0).length, nb_files: all.length, examples: all.slice(0, 3) };
};

// A visualization to add, named after its files unless people name it
export const added_view = (path, name, views = []) => ({
  name: unique_name(name?.trim() || label_of(path), new Set(views.map(view => view.name))),
  path,
  added: true,
});

// The project's configuration, with the visualizations people added. The same object without any.
const with_added_cache = new WeakMap();
export const with_added_views = (config, added) => {
  if (!config || !Array.isArray(added) || added.length === 0) return config;
  const key = JSON.stringify(added);
  const cached = with_added_cache.get(config);
  if (cached?.key === key) return cached.config;
  const outputs = config.outputs ?? {};
  const views = added
    .filter(view => view && typeof view.path === 'string' && typeof view.name === 'string')
    .map(({ name, path }) => ({ name, path, added: true }));
  const result = { ...config, outputs: { ...outputs, visualizations: [...config_visualizations(outputs), ...views], detailed_views: undefined } };
  with_added_cache.set(config, { key, config: result });
  return result;
};

// What to paste under qaboard.yaml's outputs.visualizations
export const yaml_snippet = views => [
  'outputs:',
  '  visualizations:',
  ...views.flatMap(view => [`    - name: ${JSON.stringify(view.name)}`, `      path: ${JSON.stringify(view.path)}`]),
].join('\n') + '\n';
