// The colormaps of fields: the volume viewer's, with the same names, and the image viewer's diverging one, for values
// around 0 and for differences: blue below, red above, the same lightness at the same distance.
import { colormap as image_colormap, cssGradient } from '../../image-viewer/colormaps';
import { COLORMAPS as VOLUME_COLORMAPS, gradient_css, lut_of } from '../volume/slices';

export const DIVERGING = 'diverging';
export const DEFAULT_COLORMAP = 'viridis';
const { viridis, gray, ...others } = VOLUME_COLORMAPS;
export const COLORMAPS = Object.fromEntries(
  Object.entries({ viridis, gray, ...others, [DIVERGING]: { label: 'Diverging' } }).map(([name, { label }]) => [name, label]));

export const known_colormap = name => (COLORMAPS[name] ? name : DEFAULT_COLORMAP);
export const colors_of = name => (name === DIVERGING ? image_colormap('diverging') : lut_of(known_colormap(name)));
export const gradient_of = name => (name === DIVERGING ? cssGradient('diverging') : gradient_css(known_colormap(name)));
