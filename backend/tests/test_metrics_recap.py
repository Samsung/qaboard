"""What the Quality page says about a project's metrics: backend/metrics_recap.py"""
from backend.metrics_recap import MAX_METRICS, describe_metric, describe_metrics, usual_change


def test_a_metric_over_the_runs():
  assert describe_metric('psnr', [30, 32.0, 40], {'label': 'PSNR'}) == \
    {'metric': 'psnr', 'definition': {'label': 'PSNR'}, 'kind': 'number', 'runs': 3, 'aggregation': 'average', 'value': 34.0}
  assert describe_metric('failed', [1, 2, None], {'aggregation': 'sum'})['value'] == 3
  assert describe_metric('time', [1, 2, 9], {'aggregation': 'median'})['value'] == 2
  # checks and labels aren't numbers
  assert describe_metric('ok', [True, False, True, True], None) == {'metric': 'ok', 'definition': None, 'kind': 'check', 'runs': 4, 'value': 0.75}
  verdict = describe_metric('verdict', ['ship', 'hold', 'ship'], None)
  assert (verdict['kind'], verdict['runs'], verdict['values']) == ('label', 3, [{'value': 'ship', 'runs': 2}, {'value': 'hold', 'runs': 1}])
  # free text isn't listed
  notes = describe_metric('note', [f'text {i}' for i in range(30)], None)
  assert (notes['distinct'], notes['values']) == (30, None)
  assert describe_metric('nested', [{'a': 1}, None], None) is None


def test_who_chose_the_metrics_shown_first():
  runs = [{'psnr': 30, 'runtime': 1.5, 'size': 3, 'is_failed': False, 'compute_time': 4}]
  available = {'psnr': {'smaller_is_better': False, 'target': 30}, 'runtime': {}}
  automatic = describe_metrics(runs, {'available_metrics': available})
  assert automatic['default_key'] == {'source': 'automatic', 'metrics': ['psnr', 'runtime', 'size']}
  # what every run has comes last
  assert [m['metric'] for m in automatic['metrics']] == ['psnr', 'runtime', 'size', 'compute_time'] and automatic['total'] == 4
  file = describe_metrics(runs, {'main_metrics': ['size', 'gone'], 'available_metrics': available})
  assert file['default_key'] == {'source': 'file', 'metrics': ['size', 'gone']}
  assert [m['metric'] for m in file['metrics']] == ['size', 'psnr', 'runtime', 'compute_time']
  code = describe_metrics(runs, {'main_metrics': ['size'], 'available_metrics': {**available, 'runtime': {'key': True}}})
  assert code['default_key'] == {'source': 'code', 'metrics': ['runtime']}


def test_projects_with_thousands_of_metrics():
  recap = describe_metrics([{f'bench/{i}': i for i in range(MAX_METRICS + 10)}], {})
  assert len(recap['metrics']) == MAX_METRICS and recap['total'] == MAX_METRICS + 10


def test_how_much_a_metric_usually_moves():
  # one commit really changed it: the others say what's usual
  usual = usual_change([100, 101, 100, 101, 150, 149])
  assert usual['changes'] == 5 and usual['absolute'] == 1 and usual['relative'] == 0.01
  # too few commits to say
  assert usual_change([100, 101, 100, 101]) is None and usual_change([]) is None
  # a None is where the runs changed: nothing is compared across it
  assert usual_change([1, 1, 1, None, 5, 5, 5]) == {'relative': 0, 'absolute': 0, 'changes': 4}
  assert usual_change([0, 1, 0, 1, 0]) == {'relative': None, 'absolute': 1, 'changes': 4}
