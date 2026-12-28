// What a run asks the web app to show: its "view" hint. Tests say what matters for them, so that each card of a
// batch opens on it, instead of the same visualizations for every run.
//
// The hint is a `view` mapping, given where regions of interest (`roi`) always were: in the input's metadata, or in
// a mapping of the run's configurations. The run's code can also find it out: run() returns it in its `params`.
//   view:
//     show: [Histogram]        # the visualizations shown by default, by their name in qaboard.yaml
//     images:                  # options of the viewers, per kind of file: they also apply to files opened from
//       analysis: profiles     # the output files, which have no visualization
//       roi: [{x, y, w, h, label}]
//     videos:
//       first_frame: 1200      # how their frames are numbered (videos/numbering.js)
// A top-level `roi` is the same as `view.images.roi`.
// When several hints apply: the input's metadata first, then the configurations in order, then what run() returned. The
// last wins, key by key, and lists of regions add up. Docs: /docs/visualizations#per-test-views

import { is_flame_graph, is_test_report, is_benchmarks, is_transcript, is_recording, is_trajectory, is_events, is_groundtruth_name, is_surely_volume, is_volume } from "./fileTypes";
import { is_series } from "./series/series";
import { recording_name } from "./moment";
import { suggest_views } from "./addedViews";

const is_object = value => value !== null && typeof value === 'object' && !Array.isArray(value);

// `view` is also a plausible name for a project's own parameter (view: left): only mappings are hints
export const is_view_hint = value => is_object(value);

const empty = Object.freeze({ images: Object.freeze({ roi: Object.freeze([]) }) });
const cache = new WeakMap();

// { show?: [names], images: { roi: [...], ...options }, videos?: {...}, ... }
export const run_view = output => {
  if (!output || typeof output !== 'object') return empty;
  const cached = cache.get(output);
  if (cached) return cached;

  const sources = [output.test_input_metadata, ...(Array.isArray(output.configurations) ? output.configurations : [])].filter(is_object);
  // code that returns all its parameters gives back the view of its configuration: its regions would show twice
  const returned = output.data?.params?.view;
  if (is_view_hint(returned) && !sources.some(({ view }) => JSON.stringify(view) === JSON.stringify(returned)))
    sources.push({ view: returned });
  const view = { images: { roi: [] } };
  const add_regions = regions => {
    if (Array.isArray(regions)) view.images.roi.push(...regions.filter(is_object));
  };
  for (const source of sources) {
    add_regions(source.roi);
    if (!is_view_hint(source.view)) continue;
    for (const [key, value] of Object.entries(source.view)) {
      if (key === 'show') {
        if (Array.isArray(value)) view.show = value.filter(name => typeof name === 'string');
      } else if (is_object(value)) {
        const { roi, ...options } = value;
        view[key] = { ...view[key], ...options };
        if (key === 'images') add_regions(roi);
      }
    }
  }
  cache.set(output, view);
  return view;
};

// `roi` also has the regions of sounds, { label, start, end } in seconds, without coordinates (audio-viewer.jsx)
export const is_time_region = ({ x, start, end }) => x === undefined && start !== undefined && end !== undefined;

// The names of the visualizations the run asks to show by default, among those of qaboard.yaml: a Set, or null when
// it doesn't say (or names none of them: we don't hide everything because of a typo).
export const run_shown = (output, visualizations) => {
  const { show } = run_view(output);
  if (!show) return null;
  const known = new Set(visualizations.map(view => view.name));
  const names = show.filter(name => known.has(name));
  return names.length > 0 ? new Set(names) : null;
};

// Whether the run asks for more than regions: what the "Each test's own view" switch of the view options turns off.
// Not the numbers of its videos' frames: they say what the frames are, not how to show them, and always apply.
export const has_run_view = output => {
  const { show, images, videos: { first_frame: _first, frame_step: _step, ...videos } = {}, ...others } = run_view(output);
  return !!show || Object.keys(images).length > 1 || Object.keys(videos).length > 0 || Object.keys(others).length > 0;
};

// Is a visualization shown on a run's card? What users chose in the view options wins, then what the run asks for,
// then the project's default. controls.show also holds the project's defaults (see controls_defaults): users chose
// when it differs from them.
export const is_visualization_shown = (view, controls, shown_by_run) => {
  const by_default = !view.default_hidden;
  const choice = controls?.show?.[view.name];
  if (choice !== undefined && choice !== by_default) return choice;
  if (shown_by_run && controls?.run_views !== false) return shown_by_run.has(view.name);
  return by_default;
};

// What runs created from code (`qaboard.start_run()`, `qa upload`) show without anything in qaboard.yaml, before the
// project's visualizations: there is often no project configuration to speak of when a CI job uploads a test report.
// - the series they logged (run.log() in Python, qaboard/series.py): the file made for plots, else the full history
// - the media they logged at their steps (images, audio, tables, histograms...: qaboard/media.py), with a step slider
// - what they used of their machine: memory, CPU, GPUs (qaboard/system_metrics.py). `qa run` writes it too: projects
//   list it in their visualizations to see it, e.g. hidden by default
// - the files viewers recognize by their name: test reports, benchmark files, profiles, robotics recordings, trajectories
// - what happened and when (events.jsonl), above the rest: also for the runs of `qa run`, see event_views
// - the plots of the recordings' topics, also for the runs of `qa run`, see topics_views
// - 3D volumes (run.log_volume(), qaboard/volumes.py), with the label map and the ground truth next to them drawn over: volume_views
// - when qaboard.yaml lists no visualization: the images, videos, plots, fields of numbers and HTML pages they saved (`qa upload <folder>`,
//   run.log_artifact()), see run_file_views
// Projects that list such files themselves, by path or by type, choose where they go and whether they start hidden.
const SERIES_FILES = ['series.json', 'series.jsonl'];
export const SERIES_VIEW_NAME = 'Logged series';
const MEDIA_FILE = 'media.jsonl';
export const MEDIA_VIEW_NAME = 'Logged media';
export const SYSTEM_METRICS_FILE = 'system.series.json';
export const SYSTEM_METRICS_VIEW_NAME = 'System metrics';
const RECOGNIZED_FILES = [
  { name: 'Tests', is: is_test_report, types: ['junit'] },
  { name: 'Benchmarks', is: is_benchmarks, types: ['benchmarks'] },
  { name: 'Flame graph', is: is_flame_graph, types: ['flame'] },
  { name: 'Transcript', is: is_transcript, types: ['transcript'] },
  { name: 'Recording', is: is_recording, types: ['recording'] },
  // the viewer draws the ground truth with the trajectories next to it
  { name: 'Trajectory', is: is_trajectory, types: ['6dof'], select: paths => {
    const folder_of = path => path.slice(0, path.lastIndexOf('/') + 1);
    const estimates = paths.filter(path => !is_groundtruth_name(path)), folders = new Set(estimates.map(folder_of));
    return paths.filter(path => !is_groundtruth_name(path) || !folders.has(folder_of(path)));
  } },
];
// a run with a report per test class has hundreds: the rest is in the output files
const MAX_RECOGNIZED_FILES = 4;

// The run's 3D volumes. Label maps and ground truths are volumes too: named *label*, *seg* or *truth*, they are drawn
// over the volume of their folder, as `path_labels` and `path_groundtruth`. With several volumes, over the one they're
// named after: case-1.seg.nii over case-1.nii, not case-2.nii. Those with no volume to go over show by themselves.
const MAP_NAME = /^(.*?)(ground[-_. ]?truth|truth|label|seg)/i;
const volume_views = paths => {
  const files = paths.filter(is_surely_volume).map(path => {
    const at = path.lastIndexOf('/') + 1;
    const name = path.slice(at).toLowerCase();
    const map = MAP_NAME.exec(name);
    return {
      path,
      folder: path.slice(0, at),
      name,
      // labels.truth.nii is a ground truth
      map: map && (name.includes('truth') ? 'path_groundtruth' : 'path_labels'),
      of: map?.[1].replace(/[-_. ]+$/, ''),
    };
  });
  const scans = files.filter(file => !file.map);
  const used = new Set();
  const views = scans.map(({ path, folder, name }) => {
    const view = { path };
    const siblings = scans.filter(scan => scan.folder === folder);
    for (const option of ['path_labels', 'path_groundtruth']) {
      const [found] = files
        .filter(file => file.map === option && file.folder === folder && (name.startsWith(file.of) || !siblings.some(scan => scan.name.startsWith(file.of))))
        .map(file => ({ path: file.path, score: name.startsWith(file.of) ? file.of.length : 0 }))
        .sort((a, b) => b.score - a.score);
      if (!found) continue;
      view[option] = found.path;
      used.add(found.path);
    }
    return view;
  });
  const alone = files.filter(file => file.map && !used.has(file.path) && !scans.some(scan => scan.folder === file.folder));
  return [...views, ...alone.map(({ path }) => ({ path }))];
};
// The run's files of events (collisions, errors...: events/events.js), before everything else: they say what to look at in the
// rest. All runs have them, those of `qa run` too: `qa` writes these files from the recordings it reads.
export const EVENTS_VIEW_NAME = 'Events';
export const event_views = (views, manifest) => {
  if (!manifest || views.some(view => view.type === 'events' || is_events(view.path))) return [];
  const files = Object.keys(manifest).filter(is_events).sort().slice(0, MAX_RECOGNIZED_FILES);
  return files.map(path => ({ name: files.length > 1 ? `${EVENTS_VIEW_NAME}: ${path}` : EVENTS_VIEW_NAME, path, automatic: true }));
};

// not_events: the paths of files named like events that are something else, for who read them (useEventFiles.js)
export const with_run_files = (views, manifest, output, not_events = []) => {
  const events = event_views(views, manifest).filter(view => !not_events.includes(view.path));
  const others = with_files_from_code(views, manifest, output);
  return events.length > 0 ? [...events, ...others] : others;
};
// The plots of a recording's topics, that `qa` writes next to it (qaboard/recordings.py): drive.series.json for drive.mcap.
// For the runs of `qa run` too: qaboard.yaml names the topics.
const is_topics = path => is_series(path) && !SERIES_FILES.includes(path) && path !== SYSTEM_METRICS_FILE;
const topics_views = (views, manifest) => {
  if (!manifest || views.some(view => is_topics(view.path))) return [];
  const recordings = new Set(Object.keys(manifest).filter(is_recording).map(recording_name));
  const files = Object.keys(manifest).filter(path => is_topics(path) && recordings.has(recording_name(path))).sort().slice(0, MAX_RECOGNIZED_FILES);
  return files.map(path => ({ name: files.length > 1 ? `Topics: ${path}` : 'Topics', path, automatic: true }));
};
const with_files_from_code = (views, manifest, output) => {
  // other projects' runs can have a series.json of their own, that isn't ours
  const topics = topics_views(views, manifest);
  if (!manifest || !started_from_code(output))
    return topics.length > 0 ? [...topics, ...views] : views;
  const added = [];
  const series = SERIES_FILES.find(file => manifest[file]);
  // the projects' own series: what they plot of system.series.json (below) isn't the series the run logged
  if (series && !views.some(view => (view.type === 'series' && view.path !== SYSTEM_METRICS_FILE) || SERIES_FILES.includes(view.path)))
    added.push({ name: SERIES_VIEW_NAME, path: series, type: 'series', automatic: true });
  if (manifest[MEDIA_FILE] && !views.some(view => view.type === 'media' || view.path === MEDIA_FILE))
    added.push({ name: MEDIA_VIEW_NAME, path: MEDIA_FILE, type: 'media', automatic: true });
  if (manifest[SYSTEM_METRICS_FILE] && !views.some(view => view.path === SYSTEM_METRICS_FILE))
    added.push({ name: SYSTEM_METRICS_VIEW_NAME, path: SYSTEM_METRICS_FILE, type: 'series', automatic: true });
  const paths = Object.keys(manifest).sort();
  for (const { name, is, types, select = found => found } of RECOGNIZED_FILES) {
    if (views.some(view => is(view.path) || types.some(type => view.type === type || view.type?.startsWith(`${type}/`))))
      continue;
    const files = select(paths.filter(is)).slice(0, MAX_RECOGNIZED_FILES);
    files.forEach(path => added.push({ name: files.length > 1 ? `${name}: ${path}` : name, path, automatic: true }));
  }
  added.push(...topics);
  if (!views.some(view => is_volume(view.path) || view.type === 'volume' || view.type?.startsWith('volume/'))) {
    const volumes = volume_views(paths).slice(0, MAX_RECOGNIZED_FILES);
    volumes.forEach(view => added.push({ name: volumes.length > 1 ? `Volume: ${view.path}` : 'Volume', ...view, automatic: true }));
  }
  // people who add visualizations from the View options keep these: they add what these don't show
  if (views.every(view => view.added)) {
    const taken = new Set([...added, ...views].map(view => view.name));
    for (const view of run_file_views(manifest, views)) {
      let name = view.name;
      for (let i = 2; taken.has(name); i++) name = `${view.name} ${i}`;
      taken.add(name);
      added.push({ ...view, name });
    }
  }
  return added.length > 0 ? [...added, ...views] : views;
};

// The run's images, videos, plots and HTML pages, as visualizations: { name, path, automatic: true }, compared with the
// reference's files at the same paths like the project's visualizations. Grouped like the View options suggest them
// (addedViews.js suggest_views): files that differ by their numbers (frame_001.png...) are one visualization with a
// slider, the same file in several folders one with a menu. At most MAX_FILE_VIEWS: when there are more groups, the
// files of a folder with the same extension (cat.png, dog.png...) become one visualization with a menu of their names.
// The rest are in the output files.
export const MAX_FILE_VIEWS = 4;
const FILE_KINDS = new Set(['image', 'video', 'plot', 'audio', 'point cloud', 'field']);
const OPTION_NAMES = { image: 'image', video: 'video', plot: 'plot', audio: 'audio', 'point cloud': 'cloud', field: 'field' };
export const run_file_views = (manifest, views = []) => {
  // the test reports, benchmarks and profiles are added above, by their name. Not the files views show already.
  let groups = suggest_views([manifest], views, { max: Infinity }).filter(group => FILE_KINDS.has(group.kind));
  if (groups.length > MAX_FILE_VIEWS) {
    const by_folder = new Map();
    for (const group of groups) {
      const at = group.path.lastIndexOf('/');
      const extension = group.path.match(/\.[^./]+$/)?.[0] ?? '';
      const key = `${group.path.slice(0, at + 1)}\0${extension}`;
      if (!by_folder.has(key)) by_folder.set(key, []);
      by_folder.get(key).push(group);
    }
    const taken = new Set();
    groups = [...by_folder.values()].map(same => {
      if (same.length === 1) return same[0];
      const [first] = same;
      const folder = first.path.slice(0, first.path.lastIndexOf('/') + 1);
      const extension = first.path.match(/\.[^./]+$/)?.[0] ?? '';
      const wanted = OPTION_NAMES[first.kind];
      let option = wanted;
      for (let i = 2; taken.has(option); i++) option = `${wanted}${i}`;
      taken.add(option);
      const folder_name = folder.split('/').slice(-2, -1)[0];
      return {
        kind: first.kind,
        name: folder_name ? folder_name.charAt(0).toUpperCase() + folder_name.slice(1) : `${first.kind.charAt(0).toUpperCase()}${first.kind.slice(1)}s`,
        path: `${folder}:${option}${extension}`,
        nb_files: same.reduce((total, group) => total + group.nb_files, 0),
      };
    }).sort((a, b) => b.nb_files - a.nb_files || a.path.localeCompare(b.path));
  }
  // arrays can be anything, e.g. a model's weights: they don't take the place of the others
  const is_field_group = ({ kind }) => kind === 'field';
  groups = [...groups.filter(group => !is_field_group(group)), ...groups.filter(is_field_group)];
  return groups.slice(0, MAX_FILE_VIEWS).map(({ name, path }) => ({ name, path, automatic: true }));
};

// Runs created from code with qaboard.start_run() (qaboard/active_run.py), not by `qa run`: the SDK says so
export const started_from_code = output => !!output?.data?.sdk;
