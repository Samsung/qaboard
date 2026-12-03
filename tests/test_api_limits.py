"""What `qa` says when the server takes no more new runs of the project today (backend/limits.py, 429 rate_limited)"""
import unittest
from unittest import mock

from qaboard._testing import reset_process_state


class Response:
  def __init__(self, status, body):
    self.status_code, self.body = status, body

  def json(self):
    if self.body is None:
      raise ValueError('not JSON')
    return self.body


class TestLimitRefusal(unittest.TestCase):
  def setUp(self):
    reset_process_state()
    self.addCleanup(reset_process_state)

  def test_said_once(self):
    from qaboard import api
    refusal = Response(429, {"error": "group/repo created 2 runs today, the most this server allows per project and day.", "reason": "rate_limited", "limit": 2})
    with mock.patch('qaboard.ui.warning') as warning:
      self.assertTrue(api.print_limit_refusal(refusal))
      # a batch: each run is refused
      self.assertTrue(api.print_limit_refusal(refusal))
    warning.assert_called_once()
    self.assertIn("created 2 runs today", warning.call_args[0][0])
    # nothing the sender fixes: the CI's job doesn't fail for it
    self.assertIsNone(api.results_refused)

  def test_other_answers_are_not_limits(self):
    from qaboard import api
    for response in (Response(429, None), Response(429, {"error": "slow down"}), Response(429, ["x"]), Response(400, {"reason": "rate_limited"}), Response(200, {"id": 1})):
      self.assertFalse(api.print_limit_refusal(response))
