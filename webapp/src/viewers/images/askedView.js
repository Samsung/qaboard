// What a run asks of the image viewer, in its `view.images` (../runView.js, /docs/visualizations#per-test-views):
//   mode: difference           # how its images are compared
//   analysis: profiles         # the analysis panel
//   compare: gt/{name}         # what they are compared with instead of the reference: `input`, or a file of the run
//   target: input              # ...or what the image and its reference are both compared with. It wins over `compare`.
//   diff: {method: deltaE, max: 3, scale: log, aggregation: rms}   # the difference's settings
//   annotations: [noise/flat]  # the sets of annotations shown besides those the run used, or false: none
// These are where the viewer starts: what people pick in the page wins. Values that mean nothing are ignored.
import { ANALYSES } from '../../image-viewer/analysis';
import { AGGREGATIONS, DIFF_METHODS } from '../../image-viewer/metrics';
import { MODES } from '../../image-viewer/modes';
import { INPUT } from './compareWith';
import { is_object } from '../../utils/types';

const basename = path => path.slice(path.lastIndexOf('/') + 1);

// The file an image is compared with: `input` is the run's input, the rest a path in the run's folder, where {name},
// {stem} and {dir} are the shown image's file name, its name without extension and its folder (gt/{name}: the file
// of the same name in gt/). null: nothing asked, or the image itself.
// has_input: the input is an image the server reads (runInput). Else `input` is a file the run doesn't have: the
// viewer says there's none, and compares with the reference.
export const asked_file = (value, path, has_input) => {
  if (typeof value !== 'string' || !value.trim()) return null;
  if (value.trim() === 'input') return has_input ? INPUT : 'input';
  const name = basename(path);
  const file = value.trim()
    .replaceAll('{name}', name)
    .replaceAll('{stem}', name.replace(/\.[^.]*$/, ''))
    .replaceAll('{dir}', path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '.')
    .split('/').filter(part => part && part !== '.').join('/');
  return file && file !== path ? file : null;
};

const positive = value => typeof value === 'number' && Number.isFinite(value) && value > 0;
// Only what we know: the viewer's normalizeDiff does the rest (the setting of another method is dropped...)
const asked_diff = diff => {
  if (diff === null || typeof diff !== 'object' || Array.isArray(diff)) return undefined;
  const settings = {};
  if (Object.hasOwn(DIFF_METHODS, diff.method)) settings.method = diff.method;
  if (positive(diff.gain)) settings.gain = diff.gain;
  if (positive(diff.max)) settings.max = diff.max;
  if (diff.scale === 'log' || diff.scale === 'linear') settings.scale = diff.scale;
  if (Object.hasOwn(AGGREGATIONS, diff.aggregation)) settings.aggregation = diff.aggregation;
  return Object.keys(settings).length > 0 ? settings : undefined;
};

// false: open on no annotation. [{ set: name }]: these sets too. An entry is a mapping, a text is short for {set: text}. Those we
// don't know (a newer version's), and the keys we don't know, are ignored one by one: the others still show.
const asked_annotations = value => {
  if (value === false) return false;
  if (!Array.isArray(value)) return undefined;
  const sets = value.map(entry => is_object(entry) ? entry.set : entry).filter(set => typeof set === 'string' && set.trim());
  return sets.length > 0 ? sets.map(set => ({ set: set.trim() })) : undefined;
};

const nothing = Object.freeze({});
// the same answer for the same `view.images` (run_view keeps one per run): the viewer's settings keep their identity
const cache = new WeakMap();

// { mode?, analysis?, diff?, annotations?, file?: what `target` or `compare` names (see asked_file), as?: 'target' | 'image' }
export const asked_images = images => {
  if (images === null || typeof images !== 'object') return nothing;
  let asked = cache.get(images);
  if (!asked) {
    const is_target = typeof images.target === 'string' && !!images.target.trim();
    const file = is_target ? images.target : images.compare;
    asked = {
      mode: MODES.some(m => m.value === images.mode) ? images.mode : undefined,
      analysis: ANALYSES.some(a => a.value === images.analysis) ? images.analysis : undefined,
      diff: asked_diff(images.diff),
      annotations: asked_annotations(images.annotations),
      ...(typeof file === 'string' && file.trim() ? { file, as: is_target ? 'target' : 'image' } : {}),
    };
    cache.set(images, asked);
  }
  return asked;
};
