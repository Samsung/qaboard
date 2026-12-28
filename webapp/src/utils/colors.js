// @ts-check
// Colors for what has none of its own
// @ts-expect-error the package has no types
import { interpolateRainbow } from "d3-scale-chromatic";
import md5 from "js-md5";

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
/** @type {(idx: number) => string} */
export const plotly_palette = idx => plotly_palette_colors[idx % plotly_palette_colors.length]

/** @type {(str: string) => number} */
export const hash_numeric = str => {
  // its types don't say that it exports it by default
  const md5_array = /** @type {typeof import("js-md5").md5} */ (/** @type {unknown} */ (md5)).array(str);
  const md5_value = md5_array.reduce(
    (accumulator, current, current_idx) =>
      accumulator + (current >> 7) / Math.pow(2, current_idx + 1),
    0
  );
  const correction = 1 + Math.pow(2, -16);
  return md5_value * correction
}

/** @type {(str: string) => string} */
export const hash_color = str => {
  return interpolateRainbow(hash_numeric(str));
};

/** @type {(project_id: string) => { filter: string }} */
export const project_avatar_style = project_id => {
  const hue_rotate = hash_numeric(project_id) * 360;
  const saturate = hash_numeric(`saturate-${project_id}`);
  // const invert = hash_numeric(`invert-${project_id}`);
  return {
    filter: `hue-rotate(${hue_rotate}deg) saturate(${1-Math.log(saturate)})`,
  }
};
