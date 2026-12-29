// The cover of a run in Tiles and Rows: which of its images stands for it. Pure functions.
// People scan the tiles: they must show the same thing for every run. So one order of the images is decided for the whole
// list, once (useCoverFacts.js), from their names and the files of a few runs, and each run shows the first one it has:
// 1. those the project marks with `cover: true` in qaboard.yaml
// 2. results before masks, inputs, ground truths, debug images and plots, by their names (coverNames.js). An image that
//    is the reference's in every run, while others change, is something given whatever its name
// 3. images before videos; what most runs have; what's named like a result; then the order of the
//    visualizations: people's (viewers/viewOrder.js), else the project's
// Only what the runs' cards show: hiding a visualization in the View options goes to the next one.
import { config_visualizations } from "../viewers/controls";
import { MEDIA_INDEX } from "../viewers/media/media";
import { is_visualization_shown, run_shown, started_from_code, with_run_files } from "../viewers/runView";
import { order_views } from "../viewers/viewOrder";
import { is_image, run_image_urls } from "../viewers/images/utils";
import { compute_options, parseVisualizationOptions, resolveOptionValue } from "../utils/dynamicOptions";
import { matchPath } from "../routing/router";
import { is_same_data } from "../utils/sameData";
import { run_file_url } from "../utils/paths";
import { pick_frame, role_of, roles } from "./coverNames";

// The same file in a run: projects that changed the format of their images still show them, like the cards do
const formats = { new: [/\.png$/i, '.tiff'], reference: [/\.png$/i, '.tiff', '.bmp'] };
export const file_in = (manifest, path, side = 'new') => {
  if (!path || !manifest) return null;
  if (manifest[path]) return path;
  const [png, ...others] = formats[side];
  return png.test(path) ? others.map(extension => path.replace(png, extension)).find(other => manifest[other]) ?? null : null;
};

const browser_images = /\.(gif|webp|avif)$/i;
const videos = /\.(mp4|m4v|mov|webm|mkv|ogv)$/i;
// 'image', 'video', or null: a view without a cover
const cover_kind = view => {
  if (view.path === undefined) return null;
  if (is_image(view) || (browser_images.test(view.path) && !view.type?.startsWith('video'))) return 'image';
  return view.type?.startsWith('video') || (!view.type && videos.test(view.path)) ? 'video' : null;
};
const is_media = view => view.type === 'media' || view.path === MEDIA_INDEX;
const is_pattern = view => view.display !== 'viewer' && /[:(*]/.test(view.path.replace(/\\./g, ''));

const is_number = value => /^\d+$/.test(value);
const by_value = (a, b) => a.localeCompare(b, undefined, { numeric: true });

// The files of a pattern (frames/:frame.png), as one image per value of what isn't a number: [{ values, path }]
const images_of_pattern = (view, manifest, chosen) => {
  const options = Object.values(parseVisualizationOptions([view]).options).map(option => ({ name: option.name, param: option.unnamed_group ?? option.name }));
  let files = [];
  for (const path of Object.keys(manifest)) {
    const match = matchPath(path, { path: view.path, exact: true });
    if (match) files.push({ path, params: options.map(({ param }) => match.params[param] ?? '') });
  }
  // what people chose for the page, or the closest the run has
  options.forEach(({ name }, index) => {
    const wanted = [].concat(chosen?.[name] ?? [])[0];
    if (wanted === undefined) return;
    const { value } = resolveOptionValue({ values: [...new Set(files.map(file => file.params[index]))] }, wanted);
    if (value !== undefined) files = files.filter(file => file.params[index] === value);
  });
  const numbered = options.map((_, index) => files.every(file => is_number(file.params[index])));
  const groups = new Map();
  for (const { path, params } of files) {
    const values = params.filter((_, index) => !numbered[index]);
    const key = values.join('\0');
    if (!groups.has(key)) groups.set(key, { values, frames: [] });
    const numbers = Object.fromEntries(options.flatMap(({ name }, index) => numbered[index] ? [[name, params[index]]] : []));
    groups.get(key).frames.push({ path, numbers, size: manifest[path]?.st_size });
  }
  return [...groups.values()].map(({ values, frames }) => ({ values, path: pick_frame(frames) }));
};

// The images a run logged (qaboard/media.py): media/<key>/<step>_<index>.png. The last step's, or the one chosen for the
// page, as in the cards
const media_file = /^media\/(.+)\/(\d+)_(\d+)\.(png|jpe?g|webp|gif|bmp)$/i;
const logged_images = (manifest, media_step) => {
  const keys = new Map();
  for (const path of Object.keys(manifest)) {
    const [, key, step, index] = path.match(media_file) ?? [];
    if (key === undefined) continue;
    if (!keys.has(key)) keys.set(key, []);
    keys.get(key).push({ path, numbers: { step, index }, size: manifest[path]?.st_size });
  }
  return [...keys].map(([key, files]) => {
    const until = files.filter(file => !(Number(file.numbers.step) > media_step));
    return { values: [key], path: pick_frame(until.length > 0 ? until : files) };
  });
};

/**
 * The images and videos that can stand for a run, in the project's order, and what the page's View options need:
 * { covers, views, options, should_register }
 * covers: [{ id, path, kind: 'image' | 'video', marked, role, place }]. id: the same for all the runs. path: as its
 * visualization names it. marked: `cover: true`. place: of its visualization in `views_order` (people's), else in the project's.
 */
export const covers_of = ({ output, manifest, config, controls = {}, views_order }) => {
  const views = order_views(with_run_files(config_visualizations(config?.outputs), manifest, output), views_order);
  const { options, should_register } = compute_options(views, manifest);
  const asked = run_shown(output, views);
  const shown = view => view.automatic ? controls.show?.[view.name] !== false : is_visualization_shown(view, controls, asked);
  const covers = [];
  views.forEach((view, place) => {
    const marked = view.cover === true;
    const kind = is_media(view) ? 'media' : cover_kind(view);
    // a small image made for the tiles can be hidden in the cards
    if (!kind || !(shown(view) || marked)) return;
    const images = kind === 'media' ? logged_images(manifest, controls.media_step)
      : is_pattern(view) ? images_of_pattern(view, manifest, controls.dynamic_options)
      : file_in(manifest, view.path) !== null ? [{ values: [], path: view.path }] : [];
    for (const { values, path } of images.sort((a, b) => by_value(a.values.join('/'), b.values.join('/')))) covers.push({
      id: [view.path, ...values].join('\0'),
      path, marked, place,
      kind: kind === 'media' ? 'image' : kind,
      role: role_of([...values.toReversed(), ...(view.automatic ? [] : [view.name])], path),
    });
  });
  return { covers, views, options, should_register };
};

/**
 * What the files of some runs say about each image: Map of id => { common, still }
 * samples: [{ covers, manifest, manifest_ref }]. common: half of the runs have it, or more. still: always the reference's
 * file, while other images of these runs changed.
 */
export const cover_facts = samples => {
  const facts = new Map();
  for (const { covers, manifest, manifest_ref } of samples) {
    const same = covers.map(({ path }) => {
      const [file, file_ref] = [file_in(manifest, path), file_in(manifest_ref, path, 'reference')];
      return file_ref === null ? null : is_same_data(file, manifest[file], manifest_ref[file_ref]);
    });
    const something_changed = same.includes(false);
    covers.forEach(({ id }, index) => {
      const fact = facts.get(id) ?? { runs: 0, changed: false, stayed: false };
      fact.runs += 1;
      if (same[index] === false) fact.changed = true;
      if (same[index] === true && something_changed) fact.stayed = true;
      facts.set(id, fact);
    });
  }
  return new Map([...facts].map(([id, { runs, changed, stayed }]) => [id, { common: runs * 2 >= samples.length, still: stayed && !changed }]));
};

const no_facts = new Map();
// The same order for all the runs: it depends on what's the same for all of them
export const rank_covers = (covers, facts = no_facts) => {
  const order = ({ id, kind, marked, role, place }) => {
    const { common = false, still = false } = facts.get(id) ?? {};
    const rank = Math.max(roles.indexOf(role), still ? roles.indexOf('given') : 0);
    return [marked ? 0 : 1, rank > roles.indexOf('unknown') ? 1 : 0, kind === 'image' ? 0 : 1, common ? 0 : 1, rank, place];
  };
  return covers.map(cover => [order(cover), cover]).sort(([a], [b]) => {
    const at = a.findIndex((value, index) => value !== b[index]);
    return at < 0 ? 0 : a[at] - b[at];
  }).map(([, cover]) => cover);
};

// Whether the project declares images or videos
export const has_covers = config => config_visualizations(config?.outputs).some(cover_kind);

// Whether names and files matter: not when all the runs can only have one image
export const needs_facts = (config, outputs) => {
  const views = config_visualizations(config?.outputs).filter(view => cover_kind(view) || is_media(view));
  if (views.some(view => view.cover === true && !is_pattern(view))) return false;
  return views.length > 1 || views.some(view => is_media(view) || is_pattern(view)) || outputs.some(started_from_code);
};

// The runs whose files we look at to decide, the same whatever the order of the page: `count` finished ones, spread over
// the batch. Half of them changed, when there are enough: only they tell what stays the same from what changes
const spread = (items, count) => items.length <= count ? items : Array.from({ length: count }, (_, index) => items[Math.floor((index + 0.5) * items.length / count)]);
const changes = new Set(['missed', 'regressed', 'changed', 'improved']);
export const sample_of = (outputs, attention, count = 6) => {
  const finished = outputs.filter(output => output.output_dir_url && !output.is_failed && !output.is_pending).sort((a, b) => a.id < b.id ? -1 : 1);
  const [changed, others] = [true, false].map(wanted => finished.filter(output => changes.has(attention?.[output.id]?.kind) === wanted));
  const half = Math.max(count / 2, count - others.length);
  const picked = spread(changed, half);
  return [...picked, ...spread(others, count - picked.length)];
};

// A file shown as it is when no image server can make it smaller: not large ones, a page has hundreds of covers
export const max_full_size = 4 * 1024 * 1024;

const same_stem = ['.jpg', '.png', '.webp'];
// What shows a cover: { urls, video }. urls: images to try, in order: `side` pixels wide or high from the image server,
// else the file itself; for a video, the image saved next to it (clip.jpg for clip.mp4). video: else, one of its frames
export const cover_sources = ({ output, path, kind = 'image' }, manifest, image_servers, side) => {
  if (kind === 'video') {
    const poster = same_stem.map(extension => path.replace(/\.[^./]+$/, extension)).find(file => manifest?.[file]);
    if (poster) return cover_sources({ output, path: poster }, manifest, image_servers, side);
    return { urls: [], video: run_file_url(output, path) };
  }
  const { iiif, url } = run_image_urls(output.output_dir_url, path, manifest, image_servers);
  const size = manifest?.[path]?.st_size ?? 0;
  return { urls: [`${iiif}/full/!${side},${side}/0/default.jpg`, ...(url && size <= max_full_size ? [url] : [])], video: null };
};
