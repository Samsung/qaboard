"""What `qa` says when the server takes no more new runs (backend/limits.py, 429 rate_limited): of the project today, of the person this month..."""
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

  def test_limits_of_the_month_are_not_waited_for(self):
    # the end of a run is tried again for minutes (FINAL_RETRY_DELAYS): not when the server says to come back in days
    from qaboard import api
    month = Response(429, {"error": "alice created 500 new runs this month.", "reason": "rate_limited", "limit": 500, "per": "month", "retry_after": 1728000})
    month.headers = {'Retry-After': '1728000'}
    with mock.patch('qaboard.api.check_destination'), mock.patch('requests.Session.post', return_value=month) as post, mock.patch('time.sleep') as sleep:
      self.assertIs(api._post_results('http://qa/api/v1/output/', '{}', ends=True), month)
    self.assertEqual(post.call_count, 1)
    sleep.assert_not_called()
    with mock.patch('qaboard.ui.warning') as warning:
      self.assertTrue(api.print_limit_refusal(month))
    self.assertIn("500 new runs this month", warning.call_args[0][0])

  def test_limits_of_the_minute_are_waited_for(self):
    from qaboard import api
    minute = Response(429, {"error": "Too many requests", "reason": "rate_limited", "limit": 100, "per": "minute", "retry_after": 20})
    minute.headers = {'Retry-After': '20'}
    minute.close = lambda: None
    done = Response(200, {"id": 1})
    with mock.patch('qaboard.api.check_destination'), mock.patch('requests.Session.post', side_effect=[minute, done]) as post, \
         mock.patch('time.sleep') as sleep, mock.patch('qaboard.ui.warning'):
      self.assertIs(api._post_results('http://qa/api/v1/output/', '{}', ends=True), done)
    self.assertEqual(post.call_count, 2)
    sleep.assert_called_once_with(20.0)

  def test_other_answers_are_not_limits(self):
    from qaboard import api
    for response in (Response(429, None), Response(429, {"error": "slow down"}), Response(429, ["x"]), Response(400, {"reason": "rate_limited"}), Response(200, {"id": 1})):
      self.assertFalse(api.print_limit_refusal(response))


class TestMaintenance(unittest.TestCase):
  """`qa run`'s end outlasts a short maintenance (backend/backend/maintenance.py): longer than FINAL_RETRY_DELAYS"""
  def setUp(self):
    reset_process_state()
    self.addCleanup(reset_process_state)

  def test_the_end_of_a_run_waits(self):
    from qaboard import api
    def maintenance():
      answer = Response(503, {"error": "QA-Board is in maintenance.", "reason": "maintenance", "retry_after": 30})
      answer.headers, answer.text, answer.close = {'Retry-After': '30'}, '{}', lambda: None
      return answer
    done = Response(200, {"id": 1})
    done.headers = {}
    with mock.patch('qaboard.api.check_destination'), mock.patch('requests.Session.post', side_effect=[*(maintenance() for _ in range(9)), done]) as post, \
         mock.patch('time.sleep') as sleep, mock.patch('qaboard.ui.warning') as warning:
      self.assertIs(api._post_results('http://qa/api/v1/output/', '{}', ends=True), done)
    self.assertEqual(post.call_count, 10)
    self.assertEqual({c.args[0] for c in sleep.call_args_list}, {30.0})
    warning.assert_called_once()
    self.assertIn("QA-Board is in maintenance: trying again for up to 10 min", warning.call_args[0][0])
    # what doesn't end a run isn't tried again
    with mock.patch('qaboard.api.check_destination'), mock.patch('requests.Session.post', side_effect=[maintenance(), done]):
      self.assertEqual(api._post_results('http://qa/api/v1/output/', '{}', ends=False).status_code, 503)
