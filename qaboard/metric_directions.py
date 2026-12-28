"""
Which way is better for metrics nobody declared, from names whose direction nobody disputes: `rmse`, `psnr`... Without it,
the first results people send (evo's, scikit-learn's...) are all in gray. The same as webapp/src/metrics/metricDirections.js, both
tested on tests/fixtures/metric-directions.json.

It's a guess, and must read as one: `direction_guessed: true` goes with it (metrics_info in backend/backend/compare.py, the
web app's metric_info), and what shows the direction says it's guessed. Anything the code, the metrics file or the
project's owners say wins, `smaller_is_better: null` too (neither way is better), and so does a definition that leaves it out.
Not guessed: `qa optimize`'s objective, as it would spend hours on the wrong goal; names whose direction depends on the
field (a robot's accuracy can be an error in meters).
"""
import re

LOWER_IS_BETTER = frozenset(('rmse', 'mse', 'mae', 'mape', 'ate', 'rpe', 'wer', 'lpips'))
HIGHER_IS_BETTER = frozenset(('psnr', 'ssim', 'iou', 'miou', 'auc', 'ndcg'))
# What can follow the metric's name without changing what it means: rmse_mean, psnr_y, ate_cm, rpe_rot, mae_val
QUALIFIERS = frozenset(('mean', 'avg', 'average', 'median', 'min', 'max', 'all', 'overall', 'train', 'val', 'test', 'eval',
                        'x', 'y', 'z', 'xy', 'xyz', 'r', 'g', 'b', 'u', 'v', 'trans', 'translation', 'rot', 'rotation',
                        'm', 'cm', 'mm', 'px', 'deg', 'rad', 'db', 'pct', 'percent'))
# With one of these, it's not the metric's value anymore, or not this run's: neg_rmse, loss/ssim, std_psnr, baseline_mae
OTHERWISE = frozenset(('neg', 'negative', 'inv', 'inverse', 'loss', 'delta', 'diff', 'std', 'var', 'num', 'nb', 'count',
                       'target', 'baseline', 'reference', 'ref'))


def guessed_direction(metric: str) -> bool | None:
  """smaller_is_better as the metric's name says it, by whole words: its last one, qualifiers aside. None when it doesn't."""
  words = [word for word in re.split(r'[^0-9a-z]+', metric.lower()) if word]
  # "1-ssim"
  if not words or words[0] == '1' or OTHERWISE.intersection(words):
    return None
  while len(words) > 1 and (words[-1] in QUALIFIERS or re.fullmatch(r'p?[0-9]+', words[-1])):
    words.pop()
  return True if words[-1] in LOWER_IS_BETTER else False if words[-1] in HIGHER_IS_BETTER else None


def undeclared_definition(metric: str) -> dict[str, bool | None]:
  """The direction of a metric nobody declared, as a definition"""
  direction = guessed_direction(metric)
  return {'smaller_is_better': None} if direction is None else {'smaller_is_better': direction, 'direction_guessed': True}
