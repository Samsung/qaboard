// The cover of a run in Tiles and Rows: its first image, of the visualizations its card would show. Pure functions.
import { config_visualizations } from "../viewers/controls";
import { is_visualization_shown, run_shown, with_run_files } from "../viewers/runView";
import { is_image, run_image_urls } from "../viewers/images/utils";
import { compute_options, generateViewPaths, resolveOptionValue } from "../utils/dynamicOptions";

// The same file in a run: projects that changed the format of their images still show them, like the cards do
const formats = { new: [/\.png$/i, '.tiff'], reference: [/\.png$/i, '.tiff', '.bmp'] };
export const file_in = (manifest, path, side = 'new') => {
  if (!path || !manifest) return null;
  if (manifest[path]) return path;
  const [png, ...others] = formats[side];
  return png.test(path) ? others.map(extension => path.replace(png, extension)).find(other => manifest[other]) ?? null : null;
};

// { path, views, options }: the image's path as its visualization names it, or null without one; the run's
// visualizations and their options (frames...), for the page's View options
export const cover_of = ({ output, manifest, config, controls = {} }) => {
  const views = with_run_files(config_visualizations(config?.outputs), manifest, output);
  const { options, should_register } = compute_options(views, manifest);
  const selected = {};
  for (const [name, option] of Object.entries(options)) {
    const { value } = resolveOptionValue(option, [].concat(controls.dynamic_options?.[name] ?? [])[0]);
    if (value !== undefined) selected[name] = [value];
  }
  const asked = run_shown(output, views);
  const shown = view => view.automatic ? controls.show?.[view.name] !== false : is_visualization_shown(view, controls, asked);
  let path = null;
  for (const view of views) {
    if (!is_image(view) || !shown(view)) continue;
    path = generateViewPaths(view, selected, { new: manifest }).find(candidate => file_in(manifest, candidate) !== null) ?? null;
    if (path) break;
  }
  return { path, views, options, should_register };
};

// A file shown as it is when no image server can make it smaller: not large ones, a page has hundreds of covers
export const max_full_size = 4 * 1024 * 1024;

// The URLs to try, in order: `side` pixels wide or high from the image server, else the file itself
export const cover_urls = (output, path, manifest, image_servers, side) => {
  const { iiif, url } = run_image_urls(output.output_dir_url, path, manifest, image_servers);
  const size = manifest?.[path]?.st_size ?? 0;
  return [`${iiif}/full/!${side},${side}/0/default.jpg`, ...(url && size <= max_full_size ? [url] : [])];
};
