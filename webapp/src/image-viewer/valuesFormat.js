// Pixels' values and shares, as text
export const formatInteger = n => Math.round(n).toLocaleString('en-US');

// Values as the image has them: integers as integers, floats with a few digits
export const formatValue = (value, integers, digits = 2) => {
  if (value === null || value === undefined || Number.isNaN(value)) return '–';
  if (value === Infinity) return '∞';
  if (integers && Number.isInteger(value)) return String(value);
  const abs = Math.abs(value);
  if (!integers && abs !== 0 && (abs < 0.01 || abs >= 1e6)) return value.toExponential(2);
  return value.toFixed(integers ? digits : abs < 10 ? 4 : 2);
};
export const formatShare = share => {
  if (share === null || share === undefined) return '–';
  if (share === 0) return '0%';
  const percent = 100 * share;
  if (percent < 0.01) return '<0.01%';
  return `${percent < 10 ? percent.toFixed(2) : percent.toFixed(1)}%`;
};
