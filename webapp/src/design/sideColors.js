// @ts-check
// The colors of what we compare: by default the new results are blue, the references purple, then magenta, teal, violet,
// orange, brown. Never green or red: they say what got better or worse.
// They keep their color wherever they go, even when they are swapped with the new results: those added get the first
// free color (see side_colors in src/comparison/references.js). Past 7, they are gray: their name tells them apart.
//
// Checked with the dataviz skill's validator (scripts/validate_palette.js, all pairs: new is next to every reference
// in viewers, references are next to each other in the header): no pair is closer than ΔE 15.6 for full color vision,
// and 6.5 for protanopia and deuteranopia: blue and purple are the closest, they always come with their names. Orange
// and brown were the two most distinct additions from the others (a search over sRGB, without greens and reds).
// In the app, use the CSS variables (App.css), they follow the theme. Viewers draw labels on images: they get the
// light theme's colors, whatever the theme, with the text color that reads on them. Plots can't use CSS variables:
// they pick the hex of the theme with plot_color.
/** @import { Labels, SideColor } from "../api/types" */

const light = ['#2d72d2', '#9752fe', '#cf0494', '#0ea2ac', '#5e17cd', '#ee5500', '#883300'];
const other = '#738091';
// the same as App.css's .bp6-dark
const dark = ['#4c90f0', '#9c4bf5', '#f438a6', '#12e0d8', '#dc96fe', '#dd9900', '#bb6633'];
const other_dark = '#8f99a8';
// on the colors above: teal is too light for white text
const text = ['#ffffff', '#ffffff', '#ffffff', '#111418', '#ffffff', '#111418', '#ffffff'];

// how many colors, the others are gray
export const side_color_count = light.length;

// slot n is the color number n, 0 (blue) for the new results by default, undefined: gray
// The same object for the same slot: what compares colors by identity doesn't change when the comparison is computed again
/** @type {Map<number | undefined, SideColor>} */
const side_colors_cache = new Map();
/** @type {(slot: number | undefined) => SideColor} */
export const side_color = slot => {
  if (!side_colors_cache.has(slot)) side_colors_cache.set(slot, Object.freeze(make_side_color(slot)));
  return /** @type {SideColor} */ (side_colors_cache.get(slot));
};
/** @type {(slot: number | undefined) => SideColor} */
const make_side_color = slot => ({
  slot,
  // for the app's UI
  css: slot !== undefined && slot < light.length ? `var(--qa-side-${slot})` : 'var(--qa-side-other)',
  // for labels on images
  hex: light[/** @type {number} */ (slot)] ?? other,
  // for plots in the dark theme
  hex_dark: dark[/** @type {number} */ (slot)] ?? other_dark,
  text: text[/** @type {number} */ (slot)] ?? '#ffffff',
});

// For plots (Plotly, canvases): the side's color in the theme, e.g. plot_color(labels.colors.new, useIsDark())
/** @type {(color: SideColor, is_dark: boolean) => string} */
export const plot_color = (color, is_dark) => is_dark ? color.hex_dark ?? color.hex : color.hex;

// The colors of the new and reference sides in plots, from the page's labels (useLabels()): { new, reference }. Without
// labels, the defaults: blue and purple
/** @type {(labels: Partial<Labels> | null | undefined, is_dark: boolean) => { new: string, reference: string }} */
export const plot_colors = (labels, is_dark) => ({
  new: plot_color(labels?.colors?.new ?? side_color(0), is_dark),
  reference: plot_color(labels?.colors?.reference ?? side_color(1), is_dark),
});

// The step the logged media show, wherever it is marked: their timeline, the series plots, histograms, filmstrips
export const STEP_CURSOR_COLOR = '#f5498b';
