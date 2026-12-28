"""
Scores that several fields compute the same way, from the curves and files your code already has, as metrics to return
from run() or to log:

    from qaboard.scoring import bd_rate, x_at, ranking_metrics, coco_metrics

    bd_rate(reference_points, new_points)     codecs: how much smaller at equal quality, in % (Bjøntegaard)
    x_at(points, y=0.1, log_y=True)           where a curve reaches a value, e.g. the SNR at 10% block errors
    ranking_metrics(run, qrels, k=10)         search: NDCG, recall and MRR, and how many documents nobody judged
    coco_metrics(annotations, results)        detection: AP, recall and objects, per size and per class

What isn't measured is None or left out, never 0 and never extrapolated: no object of a size, curves that don't
overlap, a value the curve doesn't reach. A 0 there would read as a regression.

They need nothing to be imported, and are not loaded by `import qaboard`. `bd_rate` uses scipy, which comes with
qaboard; `coco_metrics` needs pycocotools (`pip install 'qaboard[coco]'`) or faster-coco-eval.
Docs: /docs/scoring
"""
import json
import math
import re
import warnings
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from .metrics import Metric

Points = Iterable[Sequence[float]]


# ---- Curves

def _points(points: Points, name: str, columns: str) -> list[tuple[float, float]]:
  """The points as pairs of finite numbers"""
  pairs = []
  for point in points:
    if len(point) != 2:
      raise ValueError(f"{name}: expected {columns} pairs, got {point!r}")
    x, y = float(point[0]), float(point[1])
    if not (math.isfinite(x) and math.isfinite(y)):
      raise ValueError(f"{name}: {point!r} isn't a point of a curve, leave it out")
    pairs.append((x, y))
  return pairs


def bd_rate(reference_points: Points, new_points: Points, *, method: Literal['pchip', 'cubic'] = 'pchip') -> Metric | None:
  """
  The Bjøntegaard delta rate: how much more bitrate, or bytes, the new codec needs for the same quality, in percent, on
  average over the qualities both curves cover. -5 means 5% smaller files at equal quality.
  - reference_points, new_points: (rate, quality) pairs, one per quality setting, in any order. Rates in any unit, the
    same for both. Qualities in dB or another scale that is about linear with the log of the rate: PSNR, SSIM in dB,
    VMAF, SSIMULACRA 2. Distances, where smaller is better, work too.
  - method: how log(rate) is interpolated between the points, as a function of the quality. "pchip", piecewise cubic
    and monotonic, is what the common test conditions of JVET (VVC) use. "cubic" is the original method of
    VCEG-M33 (2001), one polynomial of degree 3 fitted to at least 4 points: use it to compare with older papers.
  When several rates give the same quality, e.g. at the top of a scale, the smallest one counts.
  None when the curves have no quality in common: nothing can be compared. A warning says when the common range is small,
  or when a curve isn't monotonic: the result is then less reliable.
  """
  if method not in ('pchip', 'cubic'):
    raise ValueError(f"unknown method {method!r}, expected pchip or cubic")
  needed = 2 if method == 'pchip' else 4
  curves = []
  for name, points in (('reference_points', reference_points), ('new_points', new_points)):
    pairs = _points(points, name, '(rate, quality)')
    if any(rate <= 0 for rate, _ in pairs):
      raise ValueError(f"{name}: rates must be positive. The points are (rate, quality) pairs, in this order")
    # Sorted from the highest rate: for each quality, the smallest rate is the one that stays
    by_quality = sorted({quality: rate for rate, quality in sorted(pairs, reverse=True)}.items())
    if len(by_quality) < needed:
      raise ValueError(f"{name}: {method} needs at least {needed} points of different qualities, got {len(by_quality)}")
    qualities, rates = [quality for quality, _ in by_quality], [rate for _, rate in by_quality]
    if rates != sorted(rates) and rates != sorted(rates, reverse=True):
      warnings.warn(f"bd_rate: {name}: a higher rate gives a worse quality somewhere on the curve. Look at its points: "
                    "is one from another setting, or measured on another input?", stacklevel=2)
    curves.append((qualities, [math.log(rate) for rate in rates]))

  low = max(qualities[0] for qualities, _ in curves)
  high = min(qualities[-1] for qualities, _ in curves)
  if high <= low:
    return None
  covered = (high - low) / (max(qualities[-1] for qualities, _ in curves) - min(qualities[0] for qualities, _ in curves))
  if covered < 0.5:
    warnings.warn(f"bd_rate: the curves have only {covered:.0%} of their quality range in common, from {low:g} to {high:g}: "
                  "add points, so that both cover the same qualities", stacklevel=2)

  def mean_log_rate(qualities: list[float], log_rates: list[float]) -> float:
    if method == 'pchip':
      from scipy.interpolate import PchipInterpolator
      total = PchipInterpolator(qualities, log_rates).integrate(low, high)
    else:
      import numpy as np
      integral = np.polynomial.Polynomial.fit(qualities, log_rates, 3).integ()
      total = integral(high) - integral(low)
    return float(total) / (high - low)
  reference, new = (mean_log_rate(*curve) for curve in curves)
  return Metric(math.expm1(new - reference) * 100, label='BD-rate', suffix='%', smaller_is_better=True,
                description='Bitrate needed for the same quality, compared with the reference codec: negative is smaller files')


def x_at(points: Points, y: float, *, log_x: bool = False, log_y: bool = False) -> float | None:
  """
  Where a curve reaches the value y: the SNR at 10% block errors, the bitrate at 40 dB, the load at a 100 ms p99.
      snr = x_at([(0, 0.52), (1, 0.21), (2, 0.043), (3, 0.0031)], y=0.1, log_y=True)
  - points: (x, y) pairs, in any order.
  - log_x, log_y: interpolate on the logarithm of x or y, for what is drawn on log axes: error rates, bitrates. Points
    with a 0 there are left out: no error counted doesn't mean that the error rate is 0.
  Between two points, the interpolation is linear. When the curve reaches y several times, the first one in x counts.
  None when the measured points don't reach y: we never extrapolate. Measure more points, or say it in the run.
  """
  curve = _points(points, 'points', '(x, y)')
  for axis, is_log in enumerate((log_x, log_y)):
    if is_log and any(point[axis] < 0 for point in curve):
      raise ValueError(f"points: {'xy'[axis]} has negative values, which have no logarithm")
  if log_y and y <= 0:
    raise ValueError(f"y={y:g} has no logarithm: with log_y, look for a positive value")
  curve = sorted((x, y) for x, y in curve if not (log_x and x == 0) and not (log_y and y == 0))
  xs = [math.log(x) if log_x else x for x, _ in curve]
  gaps = [(math.log(value) - math.log(y)) if log_y else value - y for _, value in curve]
  for i, gap in enumerate(gaps):
    if gap == 0:
      return curve[i][0]
    if i + 1 < len(gaps) and (gap < 0) != (gaps[i + 1] < 0) and gaps[i + 1] != 0:
      x = xs[i] + (xs[i + 1] - xs[i]) * gap / (gap - gaps[i + 1])
      return math.exp(x) if log_x else x
  return None


# ---- Search

def _trec_lines(path: str | Path, columns: str) -> Iterable[tuple[int, list[str]]]:
  expected = len(columns.split())
  with Path(path).open(encoding='utf-8') as f:
    for i, line in enumerate(f, start=1):
      fields = line.split()
      if not fields:
        continue
      if len(fields) != expected:
        raise ValueError(f"{path}, line {i}: expected {expected} columns, {columns}, got {line.strip()[:100]!r}")
      yield i, fields


def _read_trec(path: str | Path, columns: str, value_column: int, value_type: type) -> dict[str, dict[str, float]]:
  """A TREC file as {query: {document: value}}"""
  queries: dict[str, dict[str, float]] = {}
  for i, fields in _trec_lines(path, columns):
    documents = queries.setdefault(fields[0], {})
    if fields[2] in documents:
      raise ValueError(f"{path}, line {i}: the document {fields[2]} is there twice for the query {fields[0]}")
    try:
      documents[fields[2]] = value_type(fields[value_column])
    except ValueError:
      raise ValueError(f"{path}, line {i}: {fields[value_column]!r} isn't a number ({columns})") from None
  return queries


def _ranked(query: str, documents: Mapping[str, float] | Sequence[str]) -> list[str]:
  """The documents, best first. Like trec_eval, equal scores are ordered by document id, the last one first"""
  if isinstance(documents, Mapping):
    return sorted(documents, key=lambda d: (documents[d], d), reverse=True)
  if isinstance(documents, str):
    raise TypeError(f"run: expected the query {query}'s documents as a list or as {{document: score}}, got a text")
  ranked = list(documents)
  if len(set(ranked)) != len(ranked):
    raise ValueError(f"run: a document is there twice for the query {query}")
  return ranked


def ranking_metrics(run: str | Path | Mapping[str, Mapping[str, float] | Sequence[str]], qrels: str | Path | Mapping[str, Mapping[str, float]],
                    k: int = 10, *, queries: Collection[str] | None = None, gain: Literal['linear', 'exponential'] = 'linear',
                    relevant_from: float = 1, group: str = 'Ranking') -> dict[str, Metric]:
  """
  How good a search engine's, a recommender's or a retriever's first k results are, as metrics to return from run():
  - ndcg_10, recall_10 and mrr_10: means over the queries,
  - unjudged_10: how many of the first 10 results nobody judged, over all the queries. They count as not relevant: when a
    change adds many, its scores fall because the judgments are incomplete, not because its results are worse,
  - queries: how many queries the means are over.
  The arguments:
  - run: a TREC run file (query Q0 document rank score tag; the order is the scores', like in trec_eval), or
    {query: {document: score}}, or {query: [documents, best first]}.
  - qrels: a TREC qrels file (query 0 document grade), or {query: {document: grade}}.
  - queries: only those, e.g. for a run per class of queries.
  - gain: "linear" is the grade, like in trec_eval. "exponential" is 2^grade - 1, of many papers and libraries.
  - relevant_from: the lowest grade of a relevant document, for recall and MRR.
  Queries with no relevant document have no score: they are left out. Those with some, and no result, score 0 (it's
  trec_eval's -c option): a search that answers fewer queries doesn't get a better mean.
  """
  if gain not in ('linear', 'exponential'):
    raise ValueError(f"unknown gain {gain!r}, expected linear or exponential")
  if k < 1:
    raise ValueError(f"k is a number of results, got {k}")
  results = _read_trec(run, 'query Q0 document rank score tag', 4, float) if isinstance(run, (str, Path)) else run
  judged = _read_trec(qrels, 'query 0 document grade', 3, int) if isinstance(qrels, (str, Path)) else qrels
  asked = None if queries is None else set(queries)

  def value(grade: float) -> float:
    return 0 if grade <= 0 else 2 ** grade - 1 if gain == 'exponential' else grade
  ndcgs, recalls, reciprocal_ranks, unjudged = [], [], [], 0
  for query, grades in judged.items():
    n_relevant = sum(grade >= relevant_from for grade in grades.values())
    if (asked is not None and query not in asked) or not n_relevant:
      continue
    first = _ranked(query, results.get(query, []))[:k]
    unjudged += sum(document not in grades for document in first)
    found = [grades.get(document, 0) for document in first]
    best = sorted(grades.values(), reverse=True)[:k]
    dcg, ideal = (sum(value(grade) / math.log2(rank + 1) for rank, grade in enumerate(row, start=1)) for row in (found, best))
    hits = [rank for rank, document in enumerate(first, start=1) if document in grades and grades[document] >= relevant_from]
    ndcgs.append(dcg / ideal if ideal else 0)
    recalls.append(len(hits) / n_relevant)
    reciprocal_ranks.append(1 / hits[0] if hits else 0)
  if not ndcgs:
    raise ValueError("No query to score: no query has a relevant document in the judgments. "
                     "Are the queries' ids the same, and of the same type?" if asked is not None else
                     f"No query to score: no query has a document of grade {relevant_from:g} or more in the judgments")
  if not any(query in judged for query in results):
    raise ValueError("None of the run's queries is in the judgments: are the queries' ids the same, and of the same type?")

  def mean(values: list[float]) -> float:
    return math.fsum(values) / len(values)
  return {
    f'ndcg_{k}': Metric(mean(ndcgs), label=f'NDCG@{k}', smaller_is_better=False, group=group),
    f'recall_{k}': Metric(mean(recalls), label=f'Recall@{k}', smaller_is_better=False, group=group,
                          description=f'Share of the relevant documents in the first {k} results'),
    f'mrr_{k}': Metric(mean(reciprocal_ranks), label=f'MRR@{k}', smaller_is_better=False, group=group,
                       description='1 / the rank of the first relevant result, 0 without one'),
    f'unjudged_{k}': Metric(unjudged, label=f'Unjudged@{k}', smaller_is_better=True, aggregation='sum', group=group,
                            description=f'Documents in the first {k} results that nobody judged: they count as not relevant'),
    'queries': Metric(len(ndcgs), label='Queries', smaller_is_better=None, aggregation='sum', group=group),
  }


# ---- Detection

# COCO's sizes, in pixels of the image: an object's area is its segmentation's
COCO_SIZES = {'small': (0, 32 ** 2), 'medium': (32 ** 2, 96 ** 2), 'large': (96 ** 2, math.inf)}
# pycocotools' "all": larger than any image
_ANY_AREA = 1e10


def _coco_tools() -> tuple[Any, Any]:
  """The COCO and COCOeval classes: pycocotools', the reference, else faster-coco-eval's, which gives the same numbers"""
  try:
    from pycocotools.coco import COCO
    from pycocotools.cocoeval import COCOeval
    return COCO, COCOeval
  except ImportError:
    pass
  try:
    from faster_coco_eval import COCO, COCOeval_faster
    return COCO, COCOeval_faster
  except ImportError:
    raise ImportError("coco_metrics() needs pycocotools: pip install 'qaboard[coco]' (or faster-coco-eval, which gives the same numbers)") from None


def _read_json(path_or_content: Any) -> Any:
  if isinstance(path_or_content, (str, Path)):
    return json.loads(Path(path_or_content).read_text(encoding='utf-8'))
  return path_or_content


def coco_metrics(annotations: str | Path | Mapping[str, Any], results: str | Path | Sequence[Mapping[str, Any]], *,
                 iou_type: Literal['bbox', 'segm'] = 'bbox', area_ranges: Mapping[str, tuple[float, float]] | None = None,
                 images: Collection[Any] | None = None, max_detections: int = 100, per_class: bool = True, group: str = 'Detection') -> dict[str, Metric]:
  """
  COCO's scores of a detector, computed by pycocotools, as metrics to return from run():
  - map, map50, map75: the average precision over IoU 0.50:0.95, at 0.5 and at 0.75, means over the classes,
  - ar: the average recall, over IoU 0.50:0.95, with up to `max_detections` detections per image,
  - objects: how many objects there are to find, without the crowds,
  - ap_small, ar_small, objects_small...: the same for each size,
  - ap_person, ar_person, objects_person...: the same for each class.
  Sizes and classes with no object are left out: pycocotools gives them -1, and a 0 would read as "it found none".
  The arguments:
  - annotations: the ground truth in COCO's format, a JSON file or its content: {"images", "annotations", "categories"}.
  - results: the detections in COCO's results format, a JSON file or its content:
    [{"image_id", "category_id", "bbox": [x, y, width, height], "score"}], with a "segmentation" for iou_type="segm".
  - area_ranges: your own sizes, {"tiny": (0, 16**2), "small": (16**2, 32**2)}, in pixels of the image (default: COCO's).
  - images: the ids of the images to score, e.g. for a run per slice of the test set. By default, all: images without
    detections count, their objects were missed.
  """
  if iou_type not in ('bbox', 'segm'):
    raise ValueError(f"unknown iou_type {iou_type!r}, expected bbox or segm")
  COCO, COCOeval = _coco_tools()
  import contextlib
  import io

  sizes = dict(COCO_SIZES if area_ranges is None else area_ranges)
  truth, detections = _read_json(annotations), _read_json(results)
  if not isinstance(truth, Mapping) or not all(key in truth for key in ('images', 'annotations', 'categories')):
    raise ValueError('annotations: expected COCO\'s format, {"images": [...], "annotations": [...], "categories": [...]}')
  if isinstance(detections, Mapping) or not all(isinstance(d, Mapping) for d in detections):
    raise ValueError('results: expected COCO\'s results format, a list of {"image_id", "category_id", "bbox", "score"}')

  known = {image['id'] for image in truth['images']}
  asked = known if images is None else set(images)
  if asked - known:
    raise ValueError(f"images: {_some(asked - known)} not in the annotations")
  unknown = {d['image_id'] for d in detections} - known
  if unknown:
    raise ValueError(f"results: there are detections on images that aren't in the annotations: {_some(unknown)}")
  classes = {category['id']: str(category['name']) for category in truth['categories']}
  # pycocotools writes in what it's given: it gets copies
  detections = [dict(d) for d in detections if d['image_id'] in asked]
  if detections and not any(d['category_id'] in classes for d in detections):
    raise ValueError(f"results: no detection has a category_id of the annotations. They have {_some({d['category_id'] for d in detections})}, "
                     f"the annotations {_some(classes)}: does your model number its classes differently?")
  objects = []
  for i, annotation in enumerate(truth['annotations'], start=1):
    if annotation['image_id'] not in asked:
      continue
    # an id of 0 or none would count as "not matched"
    found = {**annotation, 'id': i, 'iscrowd': annotation.get('iscrowd', 0)}
    if 'area' not in found:
      if iou_type == 'segm':
        raise ValueError(f"annotations: the annotation {annotation.get('id', i)} has no area, which says the size of the object")
      found['area'] = found['bbox'][2] * found['bbox'][3]
    objects.append(found)

  ranges = {'all': (0, _ANY_AREA), **{name: (low, min(high, _ANY_AREA)) for name, (low, high) in sizes.items() if name != 'all'}}
  shown_images = [dict(image) for image in truth['images'] if image['id'] in asked]
  categories = [dict(category) for category in truth['categories']]
  with contextlib.redirect_stdout(io.StringIO()):  # it prints its progress
    coco = COCO()
    coco.dataset = {'info': {}, 'images': shown_images, 'annotations': objects, 'categories': categories}
    coco.createIndex()
    if detections:
      found_by_model = coco.loadRes(detections)
    else:  # loadRes fails without detections
      found_by_model = COCO()
      found_by_model.dataset = {'info': {}, 'images': shown_images, 'annotations': [], 'categories': categories}
      found_by_model.createIndex()
    evaluation = COCOeval(coco, found_by_model, iou_type)
    evaluation.params.areaRng = [list(area) for area in ranges.values()]
    evaluation.params.areaRngLbl = list(ranges)
    evaluation.params.maxDets = [max_detections]
    evaluation.evaluate()
    evaluation.accumulate()
  # [IoU, recall, class, size, max detections] and [IoU, class, size, max detections]: -1 when there's no object
  precision, recall = evaluation.eval['precision'][..., 0], evaluation.eval['recall'][..., 0]
  class_ids, ious = list(evaluation.params.catIds), [round(float(iou), 2) for iou in evaluation.params.iouThrs]

  def mean(values: Any) -> float | None:
    measured = values[values > -1]
    return float(measured.mean()) if measured.size else None

  def count(area: str, class_id: Any = None) -> int:
    low, high = ranges[area]
    return sum(not o['iscrowd'] and low <= o['area'] <= high and (class_id is None or o['category_id'] == class_id) for o in objects)

  metrics: dict[str, Metric] = {}

  def add(key: str, value: float | None, label: str, *, within: str = group, description: str | None = None) -> None:
    if value is not None:
      fields: dict[str, Any] = {'description': description} if description else {}
      metrics[key] = Metric(value, label=label, smaller_is_better=False, group=within, **fields)

  def add_count(key: str, value: int, label: str, *, within: str = group) -> None:
    metrics[key] = Metric(value, label=label, smaller_is_better=None, aggregation='sum', group=within)

  add('map', mean(precision[:, :, :, 0]), 'mAP', description="COCO's AP: the average precision over IoU 0.50:0.95 and over the classes")
  add('map50', mean(precision[ious.index(0.5), :, :, 0]), 'AP50')
  add('map75', mean(precision[ious.index(0.75), :, :, 0]), 'AP75')
  add('ar', mean(recall[:, :, 0]), 'AR', description=f"COCO's average recall over IoU 0.50:0.95 and over the classes, with up to {max_detections} detections per image")
  add_count('objects', count('all'), 'Objects')
  for i, size in enumerate(ranges):
    if size == 'all' or not count(size):
      continue
    slug = _slug(size)
    add(f'ap_{slug}', mean(precision[:, :, :, i]), f'AP {size}', within=f'{group}/Sizes')
    add(f'ar_{slug}', mean(recall[:, :, i]), f'AR {size}', within=f'{group}/Sizes')
    add_count(f'objects_{slug}', count(size), f'Objects {size}', within=f'{group}/Sizes')
  if per_class:
    taken = {_slug(size) for size in sizes}
    for i, class_id in enumerate(class_ids):
      if not count('all', class_id):
        continue
      name, slug = classes[class_id], _slug(classes[class_id])
      if not slug or slug in taken:  # a class called "small", two names with the same letters
        slug = f'{slug}_{class_id}'.strip('_')
      taken.add(slug)
      add(f'ap_{slug}', mean(precision[:, :, i, 0]), f'AP {name}', within=f'{group}/Classes')
      add(f'ar_{slug}', mean(recall[:, i, 0]), f'AR {name}', within=f'{group}/Classes')
      add_count(f'objects_{slug}', count('all', class_id), f'Objects {name}', within=f'{group}/Classes')
  return metrics


def _slug(name: str) -> str:
  return re.sub(r'\W+', '_', name.lower()).strip('_')


def _some(values: Iterable[Any]) -> str:
  values = sorted(values, key=str)
  return ', '.join(str(value) for value in values[:5]) + (f' and {len(values) - 5} others' if len(values) > 5 else '')
