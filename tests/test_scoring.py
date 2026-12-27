"""qaboard/scoring.py: against published values, and those of the reference implementations"""
import json
import math
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

from qaboard.scoring import bd_rate, coco_metrics, ranking_metrics, x_at

# The example of the `bjontegaard` package (PyPI), whose values are those of the JVET's Excel sheet: (kbps, PSNR)
ANCHOR = [(9487.76, 40.037), (4593.60, 38.615), (2486.44, 36.845), (1358.24, 34.851)]
TEST = [(9787.80, 40.121), (4469.00, 38.651), (2451.52, 36.970), (1356.24, 34.987)]


class TestBdRate(unittest.TestCase):
  def test_reference_values(self):
    # bjontegaard 1.3.0: bd_rate(..., method="pchip") and method="cubic"
    self.assertAlmostEqual(bd_rate(ANCHOR, TEST), -4.417485350589, places=9)
    self.assertAlmostEqual(bd_rate(ANCHOR, TEST, method='cubic'), -4.4204627061, places=8)
    # curves of different lengths and ranges
    new = [(90, 30.4), (180, 33.1), (420, 37), (700, 38.8)]
    reference = [(100, 30), (210, 33.5), (390, 36.2), (800, 38.9), (1500, 41)]
    self.assertAlmostEqual(bd_rate(reference, new), -9.881411135590, places=9)
    self.assertAlmostEqual(bd_rate(reference, new, method='cubic'), -9.8420921566, places=8)

  def test_known_ratios(self):
    self.assertAlmostEqual(bd_rate(ANCHOR, ANCHOR), 0)
    self.assertAlmostEqual(bd_rate(ANCHOR, [(rate * 0.8, quality) for rate, quality in ANCHOR]), -20)
    # the order of the points doesn't matter, nor whether a larger quality is better
    self.assertAlmostEqual(bd_rate(ANCHOR[::-1], TEST[1:] + TEST[:1]), -4.417485350589, places=9)
    distances = [[(rate, -quality) for rate, quality in points] for points in (ANCHOR, TEST)]
    self.assertAlmostEqual(bd_rate(*distances), -4.417485350589, places=9)

  def test_how_it_shows(self):
    self.assertEqual({k: v for k, v in bd_rate(ANCHOR, TEST).definition.items() if k != 'description'},
                     {'label': 'BD-rate', 'suffix': '%', 'smaller_is_better': True})

  def test_curves_that_do_not_compare(self):
    self.assertIsNone(bd_rate([(1, 30), (2, 33)], [(1, 34), (2, 37)]))
    self.assertIsNone(bd_rate([(1, 30), (2, 33)], [(1, 33), (2, 37)]))
    with self.assertWarnsRegex(UserWarning, '14% of their quality range in common, from 32 to 33'):
      bd_rate([(1, 30), (2, 33)], [(1, 32), (2, 37)])
    with warnings.catch_warnings():
      warnings.simplefilter('error')
      bd_rate(ANCHOR, TEST)

  def test_saturated_quality(self):
    rate, quality = max(TEST)
    with warnings.catch_warnings():
      warnings.simplefilter('error')
      self.assertEqual(bd_rate(ANCHOR, [*TEST, (rate * 2, quality)]), bd_rate(ANCHOR, TEST))
      self.assertEqual(bd_rate(ANCHOR, [(rate * 2, quality), *TEST]), bd_rate(ANCHOR, TEST))

  def test_curves_that_are_not_monotonic(self):
    with self.assertWarnsRegex(UserWarning, 'new_points: a higher rate gives a worse quality'):
      bd_rate([(100, 30), (200, 33), (400, 36)], [(90, 30), (180, 33.5), (360, 33), (700, 37)])

  def test_wrong_points(self):
    for points, message in [
      ([(1, 30)], 'at least 2 points of different qualities, got 1'),
      ([(1, 30), (0, 33)], 'rates must be positive'),
      ([(1, 33), (2, 33)], 'at least 2 points of different qualities, got 1'),
      ([(1, 30), (2, math.inf)], "isn't a point of a curve"),
      ([(1, 30, 2), (2, 33, 2)], r'expected \(rate, quality\) pairs'),
    ]:
      with self.subTest(points), self.assertRaisesRegex(ValueError, message):
        bd_rate(ANCHOR, points)
    with self.assertRaisesRegex(ValueError, 'cubic needs at least 4 points of different qualities, got 3'):
      bd_rate(ANCHOR, TEST[:3], method='cubic')
    with self.assertRaisesRegex(ValueError, 'unknown method'):
      bd_rate(ANCHOR, TEST, method='akima')


class TestXAt(unittest.TestCase):
  def test_linear(self):
    self.assertEqual(x_at([(0, 0), (10, 100)], 25), 2.5)
    self.assertEqual(x_at([(10, 100), (0, 0)], 25), 2.5)
    self.assertEqual(x_at([(0, 5), (1, 25), (2, 50)], 25), 1)
    self.assertEqual(x_at([(0, 5), (1, 25)], 5), 0)

  def test_log(self):
    # 10^-x: 1 decade per dB
    curve = [(0, 1), (2, 0.01), (4, 0.0001)]
    self.assertAlmostEqual(x_at(curve, 0.1, log_y=True), 1)
    self.assertAlmostEqual(x_at(curve, 0.001, log_y=True), 3)
    # it's not where the straight line on a linear axis is
    self.assertAlmostEqual(x_at(curve, 0.1), 2 * 0.9 / 0.99)
    # the quality goes up by 1 when the bitrate doubles
    self.assertAlmostEqual(x_at([(100, 30), (400, 32)], 31, log_x=True), 200)

  def test_no_error_counted_is_not_an_error_rate_of_0(self):
    self.assertIsNone(x_at([(8, 0.5), (9, 0.3), (10, 0)], 0.1, log_y=True))
    self.assertAlmostEqual(x_at([(8, 1), (10, 0.01), (11, 0)], 0.1, log_y=True), 9)

  def test_not_reached(self):
    self.assertIsNone(x_at([(0, 0.5), (1, 0.2)], 0.1, log_y=True))
    self.assertIsNone(x_at([(0, 0.05), (1, 0.02)], 0.1))
    self.assertIsNone(x_at([], 0.1))
    self.assertIsNone(x_at([(0, 0.2)], 0.1))

  def test_first_of_several(self):
    self.assertEqual(x_at([(0, 0), (1, 10), (2, 0)], 5), 0.5)

  def test_wrong_values(self):
    with self.assertRaisesRegex(ValueError, 'y has negative values'):
      x_at([(0, -1), (1, 2)], 1, log_y=True)
    with self.assertRaisesRegex(ValueError, 'y=0 has no logarithm'):
      x_at([(0, 1), (1, 2)], 0, log_y=True)


class TestRankingMetrics(unittest.TestCase):
  # Wikipedia, "Discounted cumulative gain": DCG 6.861, ideal DCG 8.740 with two more documents of grades 3 and 2
  GRADES = {'d1': 3, 'd2': 2, 'd3': 3, 'd4': 0, 'd5': 1, 'd6': 2, 'd7': 3, 'd8': 2}
  RUN = ['d1', 'd2', 'd3', 'd4', 'd5', 'd6']

  def test_textbook(self):
    metrics = ranking_metrics({'q': self.RUN}, {'q': self.GRADES}, k=6)
    self.assertAlmostEqual(metrics['ndcg_6'], 0.785, places=3)
    self.assertAlmostEqual(metrics['recall_6'], 5 / 7)
    self.assertEqual(metrics['mrr_6'], 1)
    self.assertEqual((metrics['unjudged_6'], metrics['queries']), (0, 1))
    self.assertEqual(metrics['ndcg_6'].definition, {'label': 'NDCG@6', 'smaller_is_better': False, 'group': 'Ranking'})

  def test_exponential_gain(self):
    dcg = 7 + 3 / math.log2(3)
    ideal = 7 + 7 / math.log2(3)
    self.assertAlmostEqual(ranking_metrics({'q': ['d1', 'd2']}, {'q': self.GRADES}, k=2, gain='exponential')['ndcg_2'], dcg / ideal)

  def test_unjudged_and_missing(self):
    qrels = {'a': {'x': 1, 'y': 0}, 'b': {'x': 2}, 'no answer': {'x': 1}, 'nothing relevant': {'x': 0}}
    run = {'a': ['new', 'y', 'x'], 'b': ['new', 'newer'], 'nothing relevant': ['new'], 'not judged': ['new']}
    metrics = ranking_metrics(run, qrels, k=10)
    # over a, b, and "no answer", which scores 0
    self.assertEqual(metrics['queries'], 3)
    self.assertEqual(metrics['unjudged_10'], 3)
    self.assertAlmostEqual(metrics['mrr_10'], 1 / 9)
    self.assertAlmostEqual(metrics['recall_10'], 1 / 3)
    self.assertAlmostEqual(metrics['ndcg_10'], 0.5 / 3)
    only = ranking_metrics(run, qrels, queries=['a'], k=2)
    self.assertEqual((only['queries'], only['unjudged_2'], only['recall_2']), (1, 1, 0))
    self.assertEqual(ranking_metrics(run, qrels, queries=['b'], relevant_from=2)['queries'], 1)

  def test_equal_scores_are_ordered_like_trec_eval(self):
    # by document id, the last one first: pytrec_eval gives a reciprocal rank of 0.5 for "a", 1 for "b"
    run = {'q': {'a': 1.0, 'b': 1.0}}
    self.assertEqual(ranking_metrics(run, {'q': {'a': 1}})['mrr_10'], 0.5)
    self.assertEqual(ranking_metrics(run, {'q': {'b': 1}})['mrr_10'], 1)

  def test_trec_files(self):
    with tempfile.TemporaryDirectory() as tmp:
      run, qrels = Path(tmp) / 'run.txt', Path(tmp) / 'qrels.txt'
      # the order is the scores', not the ranks'
      run.write_text('q1 Q0 d1 1 0.2 bm25\nq1 Q0 d2 2 0.9 bm25\n\nq2\tQ0\td1\t1\t3\tbm25\n')
      qrels.write_text('q1 0 d2 1\nq1 0 d1 0\nq2 0 d7 2\n')
      metrics = ranking_metrics(run, str(qrels))
      self.assertEqual((metrics['mrr_10'], metrics['unjudged_10'], metrics['queries']), (0.5, 1, 2))
      run.write_text('q1 Q0 d1 1 0.2 bm25\nq1 d2 2\n')
      with self.assertRaisesRegex(ValueError, 'line 2: expected 6 columns, query Q0 document rank score tag'):
        ranking_metrics(run, qrels)
      run.write_text('q1 Q0 d1 1 0.2 bm25\nq1 Q0 d1 2 0.1 bm25\n')
      with self.assertRaisesRegex(ValueError, 'line 2: the document d1 is there twice'):
        ranking_metrics(run, qrels)
      run.write_text('q1 Q0 d1 1 high bm25\n')
      with self.assertRaisesRegex(ValueError, "line 1: 'high' isn't a number"):
        ranking_metrics(run, qrels)

  def test_wrong_ids(self):
    with self.assertRaisesRegex(ValueError, "None of the run's queries is in the judgments"):
      ranking_metrics({1: ['a']}, {'1': {'a': 1}})
    with self.assertRaisesRegex(ValueError, 'No query to score'):
      ranking_metrics({'q': ['a']}, {'q': {'a': 0}})
    with self.assertRaisesRegex(ValueError, 'twice'):
      ranking_metrics({'q': ['a', 'a']}, {'q': {'a': 1}})


def has_pycocotools():
  try:
    import pycocotools.cocoeval  # noqa: F401
    return True
  except ImportError:
    return False


def detection(box, score=0.9, category=1, image=1):
  return {'image_id': image, 'category_id': category, 'bbox': box, 'score': score}


@unittest.skipUnless(has_pycocotools(), "pycocotools is an extra: qaboard[coco]")
class TestCocoMetrics(unittest.TestCase):
  """Images whose scores can be computed by hand"""
  def setUp(self):
    # a small car and a medium one, without "area" nor "iscrowd", and an id of 0. No bus.
    self.truth = {
      'images': [{'id': 1, 'width': 100, 'height': 100}, {'id': 2, 'width': 100, 'height': 100}],
      'categories': [{'id': 1, 'name': 'car'}, {'id': 2, 'name': 'Potted plant'}, {'id': 3, 'name': 'bus'}],
      'annotations': [
        {'id': 0, 'image_id': 1, 'category_id': 1, 'bbox': [0, 0, 10, 10]},
        {'id': 1, 'image_id': 1, 'category_id': 1, 'bbox': [50, 50, 40, 40]},
      ],
    }
    self.small, self.medium = detection([0, 0, 10, 10]), detection([50, 50, 40, 40])

  def test_perfect(self):
    metrics = coco_metrics(self.truth, [self.small, self.medium])
    for key in ('map', 'map50', 'map75', 'ar', 'ap_small', 'ar_medium', 'ap_car', 'ar_car'):
      self.assertAlmostEqual(metrics[key], 1, msg=key)
    self.assertEqual((metrics['objects'], metrics['objects_small'], metrics['objects_medium'], metrics['objects_car']), (2, 1, 1, 2))

  def test_what_has_no_object_is_left_out(self):
    metrics = coco_metrics(self.truth, [self.small, self.medium])
    self.assertEqual([key for key in metrics if key.endswith(('large', 'bus', 'plant'))], [])

  def test_one_of_two_found(self):
    metrics = coco_metrics(self.truth, [self.small])
    # precision 1 up to a recall of 0.5: 51 of COCO's 101 recall points
    self.assertAlmostEqual(metrics['map'], 51 / 101)
    self.assertAlmostEqual(metrics['ar'], 0.5)
    # it's a real 0: there is a medium object, and it was missed
    self.assertEqual((metrics['ap_medium'], metrics['ar_medium']), (0, 0))

  def test_localization(self):
    # an IoU of 0.8 is a match at 7 of the 10 thresholds: 0.5, 0.55... 0.8
    metrics = coco_metrics(self.truth, [detection([0, 0, 10, 8]), self.medium])
    self.assertAlmostEqual(metrics['ap_small'], 0.7)
    self.assertAlmostEqual(metrics['ar_small'], 0.7)
    self.assertAlmostEqual(metrics['map50'], 1)

  def test_no_detection(self):
    metrics = coco_metrics(self.truth, [])
    self.assertEqual((metrics['map'], metrics['ar'], metrics['ap_car'], metrics['objects']), (0, 0, 0, 2))

  def test_crowds_are_not_objects(self):
    self.truth['annotations'].append({'id': 7, 'image_id': 2, 'category_id': 2, 'bbox': [0, 0, 50, 50], 'iscrowd': 1})
    metrics = coco_metrics(self.truth, [self.small, self.medium, detection([0, 0, 50, 50], category=2, image=2)])
    self.assertEqual(metrics['objects'], 2)
    self.assertNotIn('ap_potted_plant', metrics)
    self.assertAlmostEqual(metrics['map'], 1)

  def test_your_own_sizes_and_names(self):
    self.truth['categories'][0]['name'] = 'tiny'
    metrics = coco_metrics(self.truth, [self.small], area_ranges={'tiny': (0, 200), 'huge': (5000, math.inf)})
    self.assertAlmostEqual(metrics['ap_tiny'], 1)
    self.assertNotIn('ap_huge', metrics)
    # the class with a size's name
    self.assertAlmostEqual(metrics['ap_tiny_1'], 51 / 101)
    self.assertEqual(metrics['ap_tiny_1'].definition['group'], 'Detection/Classes')
    self.assertNotIn('ap_tiny_1', coco_metrics(self.truth, [self.small], per_class=False))

  def test_a_slice_of_the_images(self):
    self.truth['annotations'].append({'id': 7, 'image_id': 2, 'category_id': 2, 'bbox': [0, 0, 50, 50], 'area': 2500})
    detections = [self.small, detection([0, 0, 50, 50], category=2, image=2)]
    metrics = coco_metrics(self.truth, detections, images=[2])
    self.assertAlmostEqual(metrics['map'], 1)
    self.assertEqual((metrics['objects'], metrics['objects_potted_plant']), (1, 1))

  def test_files_and_what_is_given_is_not_changed(self):
    before = json.dumps(self.truth)
    detections = [self.small]
    from_values = coco_metrics(self.truth, detections)
    self.assertEqual((json.dumps(self.truth), detections), (before, [detection([0, 0, 10, 10])]))
    with tempfile.TemporaryDirectory() as tmp:
      truth, results = Path(tmp) / 'instances.json', Path(tmp) / 'results.json'
      truth.write_text(before)
      results.write_text(json.dumps(detections))
      self.assertEqual(coco_metrics(truth, str(results)), from_values)

  def test_masks(self):
    square = [[0, 0, 10, 0, 10, 10, 0, 10]]
    self.truth['annotations'] = [{'id': 1, 'image_id': 1, 'category_id': 1, 'bbox': [0, 0, 10, 10], 'segmentation': square, 'area': 100}]
    metrics = coco_metrics(self.truth, [{**self.small, 'segmentation': square}], iou_type='segm')
    self.assertAlmostEqual(metrics['map'], 1)
    del self.truth['annotations'][0]['area']
    with self.assertRaisesRegex(ValueError, 'has no area'):
      coco_metrics(self.truth, [], iou_type='segm')

  def test_wrong_ids(self):
    with self.assertRaisesRegex(ValueError, "images that aren't in the annotations: 9"):
      coco_metrics(self.truth, [detection([0, 0, 10, 10], image=9)])
    with self.assertRaisesRegex(ValueError, 'does your model number its classes differently'):
      coco_metrics(self.truth, [detection([0, 0, 10, 10], category=0)])
    with self.assertRaisesRegex(ValueError, "COCO's results format"):
      coco_metrics(self.truth, self.truth)
    with self.assertRaisesRegex(ValueError, "COCO's format"):
      coco_metrics([self.small], [self.small])


class TestIsolation(unittest.TestCase):
  """Projects import qaboard.scoring from their run(): importing it loads neither numpy, scipy nor pycocotools"""
  def test_imports_nothing_heavy(self):
    code = "import sys, qaboard.scoring; print([m for m in ('numpy', 'scipy', 'pycocotools', 'faster_coco_eval') if m in sys.modules])"
    self.assertEqual(subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True).stdout.strip(), '[]')

  def test_not_loaded_by_import_qaboard_or_the_cli(self):
    code = "import sys, qaboard, qaboard.qa; print('qaboard.scoring' in sys.modules)"
    self.assertEqual(subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True).stdout.strip(), 'False')

  def test_says_what_to_install(self):
    with mock.patch.dict(sys.modules, {'pycocotools.coco': None, 'faster_coco_eval': None}):
      with self.assertRaisesRegex(ImportError, r"pip install 'qaboard\[coco\]'"):
        coco_metrics({}, [])


if __name__ == '__main__':
  unittest.main()
