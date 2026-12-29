"""
backend/metrics_aggregation.py: the metrics the web app asks to aggregate. What PostgreSQL computes for each batch is
tested in integration_tests/test_batches_stats.py.
"""
import pytest

from backend.metrics_aggregation import metric_names, parse_metrics_arg


def test_metric_names():
  assert metric_names({'loss': 0.1, 'recall': None}) == ['loss', 'recall']
  assert metric_names(['loss', 'loss', 3, '', None]) == ['loss']
  assert metric_names('loss') == []
  assert metric_names(None) == []


def test_the_query_parameter():
  assert parse_metrics_arg('{"loss": 0.1}') == {'loss': 0.1}
  assert parse_metrics_arg('') == parse_metrics_arg(None) == {}
  with pytest.raises(ValueError, match='must be JSON'):
    parse_metrics_arg('{loss}')
