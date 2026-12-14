// Names, colors and sizes shown by the recording viewer
export const SIDES = ['new', 'reference'];
// light and dark theme colors, like the app's for the new and reference sides
const COLORS = { new: ['#2d72d2', '#4c90f0'], reference: ['#9752fe', '#9c4bf5'] };
export const colorOf = (labels, side, dark) => {
  const color = labels?.colors?.[side];
  if (typeof color === 'string') return color;
  if (color?.css) return color.css;
  if (color?.hex) return dark ? color.hex_dark ?? color.hex : color.hex;
  return COLORS[side][dark ? 1 : 0];
};
export const nameOf = (labels, side) => labels?.[side] ?? side;
export const fileName = url => decodeURIComponent((url ?? '').split('?')[0].split('/').pop() || 'recording');

export const formatSize = bytes => {
  if (bytes === undefined || bytes === null || Number.isNaN(Number(bytes))) return undefined;
  const units = ['B', 'kB', 'MB', 'GB', 'TB'];
  let value = Number(bytes), unit = 0;
  while (value >= 1000 && unit < units.length - 1) { value /= 1000; unit += 1; }
  return `${value >= 100 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
};
