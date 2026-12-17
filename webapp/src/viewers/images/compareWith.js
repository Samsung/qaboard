// The other images the image viewer offers to compare a run's image with (src/image-viewer/compareWith.jsx): the run's
// input (runInput), then its other files, e.g. the ground truth next to an output. The likeliest come first: the same
// name in another folder (gt/0001.png for out/0001.png), names that start alike in the same folder (0001_gt.png)...
// The video viewer offers the run's other videos the same way (isVideoFile), and shares what's picked (useComparedStore).
import { useLocation } from 'react-router';
import { create } from 'zustand';

import { useComparison } from '../../hooks';
import { is_image } from './utils';

const dirname = path => path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '';
const basename = path => path.slice(path.lastIndexOf('/') + 1);
const stem = path => basename(path).replace(/\.[^.]*$/, '');
const commonPrefix = (a, b) => {
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  return i;
};
// Names of files that are usually compared with outputs
const USUAL = /(^|[^a-z])(gt|ground[ _-]?truth|input|target|expected|golden|label)([^a-z]|$)/i;

// How likely users want to compare `path` with `other`, and why. 0: no reason.
export const closeness = (path, other) => {
  if (stem(path) === stem(other)) return { score: 100, reason: dirname(path) === dirname(other) ? 'Same name, another format' : `Same name, in ${dirname(other) || 'the run'}/` };
  if (dirname(path) !== dirname(other)) return { score: 0 };
  const prefix = commonPrefix(stem(path), stem(other));
  if (prefix < 2) return { score: 0 };
  return { score: 10 + Math.min(prefix, 40) + (USUAL.test(stem(other)) ? 50 : 0), reason: 'Next to it' };
};

const SUGGESTED = 6;

// Images are the usual formats, and those the site's image servers open, e.g. { 'raw,hex,dng': '/iiif/cde/' }
const extension = path => path.slice(path.lastIndexOf('.') + 1).toLowerCase();
export const isImageFile = (path, image_servers) => is_image({ path }) || Object.keys(image_servers ?? {})
  .filter(extensions => extensions !== 'default')
  .some(extensions => extensions.toLowerCase().split(',').map(e => e.trim()).includes(extension(path)));

// Videos the video viewer compares frame by frame. Not animated images (.gif, .webp): browsers play them on their own.
export const isVideoFile = path => /\.(mp4|m4v|mov|webm|mkv|ogv)$/i.test(path);

// The run's images (or the files `is` picks, e.g. isVideoFile) but `path`: [{ path, suggested, reason? }], the suggested first
export const compareCandidates = (path, manifest, image_servers, is = isImageFile) => {
  if (!manifest) return [];
  const paths = Object.keys(manifest)
    .filter(other => other !== path && is(other, image_servers))
    // the TIFF the viewer shows for a PNG (build_image_name) isn't listed twice
    .filter(other => !(/\.tiff$/i.test(other) && manifest[other.replace(/\.tiff$/i, '.png')] !== undefined))
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  const suggested = paths
    .map(other => ({ path: other, ...closeness(path, other) }))
    .filter(({ score }) => score > 0)
    .sort((a, b) => b.score - a.score)
    .slice(0, SUGGESTED)
    .map(({ path, reason }) => ({ path, reason, suggested: true }));
  const is_suggested = new Set(suggested.map(candidate => candidate.path));
  return [...suggested, ...paths.filter(other => !is_suggested.has(other)).map(other => ({ path: other, suggested: false }))];
};

// The run's input, offered first: the viewer shows it like a run's file, by its absolute path under /s/ and the image
// server, which read the data folders where datasets are (website/docs/backend-admin/storage.mdx). Its id can't be a
// file of the run: those are relative paths.
export const INPUT = 'qaboard:input';

// { file, dir_url, name } of a run's input when it's an image (or what `is` picks), else null. Like the server's
// input_file: inputs in the project's repository (a relative database) aren't files the server reads.
export const runInput = (output, image_servers, is = isImageFile) => {
  const database = String(output?.test_input_database ?? ''), path = String(output?.test_input_path ?? '');
  if (!database.startsWith('/') || !path) return null;
  const file = `${database.replace(/\/+$/, '')}/${path.replace(/^\/+/, '')}`;
  if (!is(file, image_servers)) return null;
  const slash = file.lastIndexOf('/');
  return {
    file,
    // like the server's dir_to_url
    dir_url: `/s${file.slice(0, slash).split('/').map(encodeURIComponent).join('/')}`,
    name: file.slice(slash + 1),
  };
};

// What the viewers of a visualization compare with: { page, all?: path | null, runs: { [output id]: path | null } }.
// A pick applies to every run of the page (and undoes the runs picked alone), or to one run, e.g. to spot-check it.
// It's for the page it was picked on (its commit and batch): on another, the images are compared with their reference.
// null is a pick too: the reference. Nothing picked (no entry, or `all` undefined) leaves what the run asks for
// (comparedChoice).
export const COMPARE_SCOPES = [
  { value: 'all', label: 'All runs', title: 'Every run compares with its own file of that name', phrase: 'in every run' },
  { value: 'run', label: 'This run', title: 'Only this run: the others keep what they compare with', phrase: 'in this run only' },
];

// What is picked is the file, or its role with the reference: each has its keys in the entry (FILE, ROLE)
const pick = (entry, output_id, value, scope, page, [all, runs]) => {
  if (entry?.page !== page) entry = undefined;
  return scope === 'run'
    ? { ...entry, page, [all]: entry?.[all], [runs]: { ...entry?.[runs], [output_id]: value } }
    : { ...entry, page, [all]: value, [runs]: {} };
};
const picked = (entry, output_id, page, [all, runs]) => {
  if (entry?.page !== page) entry = undefined;
  const own = entry?.[runs] && Object.hasOwn(entry[runs], output_id) ? entry[runs][output_id] : undefined;
  return { own, all: entry?.[all] };
};
const FILE = ['all', 'runs'];
// What the file picked is when there's a reference too: 'image' (in its place) or 'target' (the image and its
// reference are both compared with it: image-viewer/compareWith.jsx). It goes with the pick: for the page, for all
// the runs or for one. The video viewer has no target.
const ROLE = ['as', 'as_runs'];

export const pickCompared = (entry, output_id, other, scope, page) => pick(entry, output_id, other, scope, page, FILE);
export const pickComparedAs = (entry, output_id, as, scope, page) => pick(entry, output_id, as, scope, page, ROLE);

// What a run compares with, and whether it differs from the other runs
export const comparedFor = (entry, output_id, page) => {
  const { own, all = null } = picked(entry, output_id, page, FILE);
  return { compared: own !== undefined ? own : all, alone: own !== undefined && own !== all };
};

// ...when the run asks for something too (its `view.images`, askedView.js): `asked` is { file, as } or nothing.
// People keep the last word: what they picked in the page wins, the reference included. The file and its role are
// each what was picked, else what the run asks for: switching the role of the run's target keeps its file.
// { compared, as: 'image' | 'target', alone, from_run: the file is the run's ask }
export const comparedChoice = (entry, output_id, page, asked) => {
  const file = picked(entry, output_id, page, FILE);
  const role = picked(entry, output_id, page, ROLE);
  const chosen = file.own !== undefined ? file.own : file.all;
  const from_run = chosen === undefined && asked?.file != null;
  return {
    compared: from_run ? asked.file : chosen ?? null,
    as: (role.own !== undefined ? role.own : role.all) ?? (asked?.as === 'target' ? 'target' : 'image'),
    // unlike the other runs, which show what was picked for all, else what they ask for
    alone: file.own !== undefined && file.own !== (file.all !== undefined ? file.all : asked?.file ?? null),
    from_run,
  };
};

// The file picked to compare with is the same for the viewers of a visualization: each run's viewer compares with its
// own file of that name, e.g. every run with its ground truth. Or users pick for one run, to spot-check it. Like the
// adjustments, it's not saved, and it's for the page: another commit or batch compares with the reference again.
// Images and videos share it: their paths differ.
export const useComparedStore = create(set => ({
  // { [path]: { page, all, runs, as, as_runs } }
  by_path: {},
  scope: 'all',
  setScope: scope => set({ scope }),
  set: (path, output_id, other, page) => set(state => ({
    by_path: { ...state.by_path, [path]: pickCompared(state.by_path[path], output_id, other, state.scope, page) },
  })),
  setAs: (path, output_id, as, page) => set(state => ({
    by_path: { ...state.by_path, [path]: pickComparedAs(state.by_path[path], output_id, as, state.scope, page) },
  })),
}));

// The page a pick is for: its commit and batch. Switching references keeps it.
export const useNewPageKey = () => {
  const comparison = useComparison();
  return [useLocation().pathname, comparison?.new_batch?.id].join(' ');
};
