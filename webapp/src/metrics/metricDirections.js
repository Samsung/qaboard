// @ts-check
// Which way is better for metrics nobody declared, from names whose direction nobody disputes: rmse, psnr... The same as
// qaboard/metric_directions.py, which says why, and what isn't guessed. Both tested on tests/fixtures/metric-directions.json.
const lower_is_better = new Set(['rmse', 'mse', 'mae', 'mape', 'ate', 'rpe', 'wer', 'lpips']);
const higher_is_better = new Set(['psnr', 'ssim', 'iou', 'miou', 'auc', 'ndcg']);
// What can follow the metric's name without changing what it means: rmse_mean, psnr_y, ate_cm, rpe_rot, mae_val
const qualifiers = new Set(['mean', 'avg', 'average', 'median', 'min', 'max', 'all', 'overall', 'train', 'val', 'test', 'eval',
  'x', 'y', 'z', 'xy', 'xyz', 'r', 'g', 'b', 'u', 'v', 'trans', 'translation', 'rot', 'rotation',
  'm', 'cm', 'mm', 'px', 'deg', 'rad', 'db', 'pct', 'percent']);
// With one of these, it's not the metric's value anymore, or not this run's: neg_rmse, loss/ssim, std_psnr, baseline_mae
const otherwise = new Set(['neg', 'negative', 'inv', 'inverse', 'loss', 'delta', 'diff', 'std', 'var', 'num', 'nb', 'count',
  'target', 'baseline', 'reference', 'ref']);

// smaller_is_better as the metric's name says it, by whole words: its last one, qualifiers aside. null when it doesn't
/** @type {(metric: string) => boolean | null} */
export const guessed_direction = metric => {
  const words = metric.toLowerCase().split(/[^0-9a-z]+/).filter(Boolean);
  // "1-ssim"
  if (words.length === 0 || words[0] === '1' || words.some(word => otherwise.has(word))) return null;
  while (words.length > 1 && (qualifiers.has(/** @type {string} */ (words.at(-1))) || /^p?[0-9]+$/.test(/** @type {string} */ (words.at(-1))))) words.pop();
  return lower_is_better.has(/** @type {string} */ (words.at(-1))) ? true : higher_is_better.has(/** @type {string} */ (words.at(-1))) ? false : null;
};
