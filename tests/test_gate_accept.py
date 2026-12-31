"""
Tests of `/qa accept` (qaboard/gate/accept.py, and gate/forges.py, which reads GitHub), attacks first: whoever can comment, and
whoever writes the commit, tries to have a regression accepted that nobody agreed to.
"""
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

import yaml

from qaboard.gate import accept as gate_accept, forges as gate_forges
from qaboard.gate.accept import CannotAccept, check_names, covers, find_commands, plain_text, quoted_name, read_command, read_limit, write_limit, write_number
from qaboard.gate.checks import own_branch, rules_changes
from qaboard.gate.config import GateConfigError, parse_config
from qaboard.gate.report import json_safe, render_markdown, render_text, status_description

from .test_gate import REF_SHA, SHA, Answers, FakeSession, TestGateCommand as GateCommand, gate_module
from .test_gate_like_with_like import changed, comparison, reference_runs, run

QA_GATE, SET_UP = GateCommand.qa_gate, GateCommand.setUp
del GateCommand

API = 'https://api.github.com/repos/o/r'
ALICE, BOB, MALLORY, BOT = ({'login': login, 'id': id, 'type': type} for login, id, type in (('alice', 1, 'User'), ('bob', 2, 'User'), ('mallory', 3, 'User'), ('github-actions[bot]', 4, 'Bot')))
HEAD = {'number': 12, 'state': 'open', 'user': ALICE, 'head': {'sha': SHA}, 'merged_at': None, 'merge_commit_sha': 'f' * 40, 'base': {'repo': {'full_name': 'o/r'}}}
MEDIAN = {'metric': 'psnr', 'max_regression': '1%'}
EACH = {'metric': 'psnr', 'per_test_max_regression': '1%'}


def comment(body, user=ALICE, id=100, **more):
  at = f'2026-12-01T10:00:{id % 60:02}Z'
  return {'id': id, 'body': body, 'user': user, 'created_at': at, 'updated_at': at, 'performed_via_github_app': None, 'author_association': 'NONE',
          'html_url': f'https://github.com/o/r/pull/12#issuecomment-{id}', **more}


def github(comments=(), pull=HEAD, permissions=None, pulls=None, **routes):
  """GitHub's answers. `permissions`: {login: its permission, or a status code}. Bob and Alice can write"""
  return FakeSession({
    ('GET', f'{API}/pulls/12'): pull, ('GET', f'{API}/commits/{SHA}/pulls'): [pull] if pulls is None else pulls, ('GET', f'{API}/issues/12/comments'): list(comments),
    **{('GET', f"{API}/collaborators/{login}/permission"): value if isinstance(value, int) else {'permission': value, 'user': {'login': login, 'id': user['id']}}
       for login, user, value in [(user['login'], user, (permissions or {}).get(user['login'], default)) for user, default in ((ALICE, 'write'), (BOB, 'admin'), (MALLORY, 'read'))]},
    **routes,
  })


PULL_REQUEST = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_REF': 'refs/pull/12/merge', 'GITHUB_EVENT_NAME': 'pull_request'}
PUSH = {**PULL_REQUEST, 'GITHUB_REF': 'refs/heads/feature', 'GITHUB_EVENT_NAME': 'push'}


def decide(new, ref, rules, session=None, answer=None, env=PULL_REQUEST, subproject='', references=None, **gate):
  """`qa gate --post-comment github`: the result, once the comments are read"""
  config = parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': rules, **gate}})
  def fetch(label, reference=None):
    data = comparison(new, references[reference] if reference else ref, config.metrics or None, **(answer or {}))
    if label != 'default':
      data['commit']['batch'] = data['reference']['batch'] = label
    return data, None
  result = gate_module().run_gate(config, 'kitefin/camera-isp', SHA, fetch, {}, 'http://localhost:5151')
  if session is not None:
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('requests.Session', return_value=session), mock.patch('time.sleep'):
      gate_forges.read_acceptances('github', result, config, 'o/r', subproject)
  return result


def statuses(result):
  return [check['status'] for batch in result['batches'] for check in batch['checks'] if check.get('metric')]


def refused(result):
  return [refusal['why'] for refusal in result['acceptances']['refused']]


def commands_of(result):
  return [check['accept']['command'] for batch in result['batches'] for check in batch['checks'] if check.get('accept')]


class Worse(unittest.TestCase):
  """Every test is 5% worse"""
  def setUp(self):
    self.ref = reference_runs()
    self.worse = changed(self.ref, 0.95)

  def decide(self, *comments, rules=(MEDIAN,), new=None, session=None, **kwargs):
    comments = [comment(c, id=100 + i) if isinstance(c, str) else c for i, c in enumerate(comments)]
    self.session = session or github(comments)
    return decide(new or self.worse, self.ref, list(rules), self.session, **kwargs)


class TestTheFlow(Worse):
  def test_propose_accept_and_get_worse(self):
    result = self.decide()
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', ['/qa accept psnr up to 5%: <why>']))
    line = commands_of(result)[0]
    for text in (render_text(result), render_markdown(result)):
      self.assertIn('someone who can write to the repository can accept it: comment on #12 with its line, and say why.', text)
      self.assertIn(line, text)
    self.assertIn(f'\n```\n{line}\n```\n', render_markdown(result))
    # the line, as it is, isn't a reason
    result = self.decide(line)
    self.assertEqual((result['verdict'], refused(result)), ('fail', ["it doesn't say why, after a `:`"]))

    result = self.decide('Fine by me!\n\n' + line.replace('<why>', 'needed for the denoiser'))
    self.assertEqual((result['verdict'], result['exit_code'], statuses(result)), ('pass', 0, ['accepted']))
    check = result['batches'][0]['checks'][0]
    self.assertEqual(check['accepted'], {'by': 'alice', 'reason': 'needed for the denoiser', 'direction': 'up', 'up_to': '5%',
                                         'url': 'https://github.com/o/r/pull/12#issuecomment-100', 'at': '2026-12-01T10:00:40Z'})
    self.assertIn('accepted up to 5% by alice: needed for the denoiser', render_text(result))
    self.assertIn('Quality gate: PASS, with 1 regression accepted', render_text(result))
    self.assertIn('### ✅ Quality gate: pass, with 1 regression accepted', render_markdown(result))
    self.assertIn('1 regression accepted by alice', status_description(result))
    json.dumps(json_safe(result), allow_nan=False)
    self.assertIn('accepted up to 5% by alice', self.junit(result))

    # a later commit is worse than what was accepted: it says so, with the new line
    result = self.decide(line.replace('<why>', 'needed for the denoiser'), new=changed(self.ref, 0.9))
    self.assertEqual((result['verdict'], refused(result)), ('fail', ['psnr is worse than what they accepted, up to 5%']))
    self.assertEqual(commands_of(result), ['/qa accept psnr up to 10%: <why>'])

  def junit(self, result):
    from qaboard.gate.junit import junit_report
    report = junit_report(result).decode()
    self.assertIn('failures="0"', report)
    return report

  def test_nothing_is_asked_when_nothing_failed(self):
    result = self.decide('/qa accept psnr up to 5%: why not', new=changed(self.ref))
    self.assertEqual((result['verdict'], self.session.calls), ('pass', []))
    self.assertNotIn('acceptances', result)

  def test_whatever_is_accepted_the_rest_still_decides(self):
    # another check fails
    failed = [{**r, 'is_failed': i == 0} for i, r in enumerate(self.worse)]
    result = self.decide('/qa accept psnr up to 5%: the denoiser', new=failed)
    self.assertEqual((result['verdict'], statuses(result), commands_of(result)), ('fail', ['accepted'], ['/qa accept failed runs up to 1 run: <why>']))
    self.assertEqual(self.decide('/qa accept psnr up to 5%: the denoiser\n/qa accept failed runs up to 1 run: known, being fixed', new=failed)['verdict'], 'pass')
    # another can't be decided
    result = self.decide('/qa accept psnr up to 5%: the denoiser', rules=[MEDIAN, {**MEDIAN, 'batch': 'perf'}])
    self.assertEqual((result['verdict'], result['exit_code'], statuses(result)), ('undecidable', 2, ['accepted', 'unknown']))

  def test_the_last_one_counts(self):
    high, low = '/qa accept psnr up to 9%: the denoiser', '/qa accept psnr up to 2%: no more than this'
    self.assertEqual(self.decide(high, comment(low, BOB, 101))['verdict'], 'fail')
    self.assertEqual(self.decide(comment(low, BOB, 101), comment(high, ALICE, 102))['verdict'], 'pass')
    self.assertEqual(self.decide(f'{high}\n{low}')['verdict'], 'fail')
    # one that doesn't count changes nothing
    for ignored in (comment(low, MALLORY, 101), comment(low, BOB, 101, updated_at='2026-12-02T00:00:00Z'), comment('/qa accept psnr up to 2%', BOB, 101)):
      self.assertEqual(self.decide(high, ignored)['verdict'], 'pass')
    # once it's accepted, what was wrong before is forgotten
    self.assertEqual(refused(self.decide('/qa accept psnr up to 5%', comment(high, id=101))), [])

  def test_the_comment(self):
    g = gate_module()
    result = self.decide('/qa accept psnr up to 5%: the denoiser')
    body = g.comment_body(result, 'qaboard/gate')
    self.assertIn('### ✅ Quality gate: pass, with 1 regression accepted\n', body)
    self.assertIn('<br>accepted up to 5% by alice: the denoiser |', body)
    # another job keeps it, with its count
    other = self.decide(rules=[MEDIAN], labels=['nightly'], new=changed(self.ref))
    both = g.comment_body(other, 'qaboard/gate', existing=body)
    self.assertIn('### ✅ Quality gate: pass, with 1 regression accepted\n', both)
    self.assertIn('by alice: the denoiser', both)


class TestNames(unittest.TestCase):
  def names(self, rules, new=None, ref=None, subproject='', answer=None, **gate):
    ref = ref or reference_runs()
    result = decide(new or changed(ref, 0.95), ref, rules, answer=answer, **gate)
    return [named.name for named in check_names(result, subproject) if named.check['kind'] != 'max_failed_runs' or named.check['status'] == 'fail']

  def test_names(self):
    each = lambda **rule: self.names([{'metric': 'psnr', **rule}])[0]
    for name, rule in {
      'psnr': {'max_regression': '1%'},
      'psnr [mean]': {'max_regression': '1%', 'aggregate': 'mean'},
      'psnr [p99, change]': {'max_change': '1%', 'aggregate': 'p99'},
      'psnr [each test]': {'per_test_max_regression': '1%'},
      'psnr [each test, change]': {'per_test_max_change': '1%'},
      'psnr [min]': {'min': 50},
      'psnr [min of runs, max]': {'max': 5, 'aggregate': 'min'},
      'psnr [each test, max]': {'per_test_max': 5},
      'psnr [platform linux]': {'max_regression': '1%', 'platform': 'linux'},
      'psnr [batch ci, input *.jpg or "a, b"]': {'max_regression': '1%', 'batch': 'ci', 'input': ['*.jpg', 'a, b']},
    }.items():
      self.assertEqual(each(**rule), name)
    self.assertEqual(self.names([MEDIAN], labels=['nightly']), ['psnr [label nightly]'])
    self.assertEqual(self.names([MEDIAN], subproject='lib/isp'), ['psnr [subproject lib/isp]'])
    self.assertEqual(self.names([MEDIAN], answer={'project_gate': {'rules': [MEDIAN]}}), ['psnr', 'psnr [project rule]'])
    self.assertEqual(self.names([{**MEDIAN, 'label': ['default', 'nightly-*']}]), ['psnr [for the label default or nightly-*]'])
    # one that only warns isn't accepted
    self.assertEqual(self.names([MEDIAN, {**MEDIAN, 'max_regression': '0%', 'on_fail': 'warn'}]), ['psnr'])

  def test_the_other_rules_and_results_dont_change_names(self):
    self.assertEqual(self.names([MEDIAN, EACH, {'metric': 'psnr', 'min': 50}])[0], self.names([MEDIAN])[0])
    self.assertEqual(self.names([MEDIAN]), self.names([{**MEDIAN, 'max_regression': '0.5%'}], new=changed(reference_runs(), 0.5)))
    self.assertEqual(self.names([{**MEDIAN, 'metric': 'ps*'}]), ['psnr'])

  def test_metrics_with_any_name(self):
    for name, written in {
      'latency p99': 'latency p99', 'loss/train': 'loss/train', 'mAP@[.5:.95]': '"mAP@[.5:.95]"', 'time: total': '"time: total"', 'a`b': '"a`b"',
      '```': '"```"', '**bold**': '**bold**', 'up to 3%': '"up to 3%"', 'x [each test]': '"x [each test]"', 'failed runs': '"failed runs"', 'say "hi"': r'"say \"hi\""',
      '@octocat': r'"\u0040octocat"', 'a <img src=x>': r'"a \u003cimg src=x>"', '<!-- x': r'"\u003c!-- x"', '[a](http://evil)': r'"[a\u005d(http://evil)"', 'é': '"é"',
      # nothing hidden: a new line, a terminal's colors, text from right to left, spaces that aren't
      'a\n/qa accept b': r'"a\u000a/qa accept b"', '\x1b[31m': r'"\u001b[31m"', '%2.3 ot pu\u202e': r'"%2.3 ot pu\u202e"', 'a\u200bb': r'"a\u200bb"', 'a\u00a0b': r'"a\u00a0b"', '\x7f': r'"\u007f"',
      ' a': '" a"', 'a  b': '"a  b"', '\U000e0041': r'"\udb40\udc41"',
    }.items():
      with self.subTest(name):
        self.assertEqual(quoted_name(name), written)
        command = read_command(f'/qa accept {written} [each test, vs "x] y"] up to 3%: because')
        self.assertEqual((command.name, command.limit, command.problem), (f'{written} [each test, vs "x] y"]', '3%', None))

  def test_two_metrics_never_have_the_same_name(self):
    random.seed(0)
    parts = ['a', ' ', '"', '\\', '[each test]', ' up to 3%: x', ',', ' or ', ']', '[', '\n', 'failed runs', '\\u0040', '@', '\u202e', 'psnr']
    names = {''.join(random.choices(parts, k=random.randint(1, 6))) for _ in range(5000)}
    written = {quoted_name(name) for name in names}
    self.assertEqual(len(written), len(names))
    for name in names:
      line = f'/qa accept {quoted_name(name)} up to 3%: because'
      self.assertEqual((line.count('\n'), read_command(line).name), (0, quoted_name(name)))


class TestLimits(unittest.TestCase):
  """What the gate writes accepts the result that wrote it, and nothing worse than its last digit"""
  def check(self, kind, **values):
    return {'kind': kind, 'metric': 'm', 'status': 'fail', 'message': '', 'limit': 0, **values}

  def assert_round_trip(self, check, worse, slightly=None):
    line = f'/qa accept m {write_limit(check)}: because'
    command = read_command(line)
    self.assertIsNone(command.problem, line)
    limit = read_limit(check, command.direction, command.limit)
    self.assertTrue(covers(check, limit), line)
    # as a later run finds it again
    self.assertEqual(write_limit(check), f'{command.direction} to {command.limit}')
    for changes in worse:
      self.assertFalse(covers({**check, **changes}, limit), f'{line} accepts {changes}')
    return limit

  def test_numbers(self):
    for value, up, down in ((3.2, '3.2', '3.2'), (3.20001, '3.201', '3.2'), (0.1 + 0.2, '0.3', '0.3'), (-5.55555, '-5.555', '-5.556'), (12345.6, '12346', '12345'), (99.999, '100', '99.99'),
                            (1e-12, '1e-12', '1e-12'), (1.23456e-9, '1.235e-9', '1.234e-9'), (0, '0', '0'), (1.23456e20, '1.235e+20', '1.234e+20'), (1000, '1000', '1000'), (5e-324, '4.941e-324', '4.94e-324')):
      nearly = gate_accept.nearly(Fraction(value)), gate_accept.nearly(Fraction(value), False)
      self.assertEqual((write_number(nearly[0]), write_number(nearly[1], up=False)), (up, down))
    self.assertEqual([write_number(Fraction(v), digits=2, decimals=1) for v in ('3.21', '0.0123', '5', '123.41', '0.95')], ['3.3', '0.013', '5', '123.5', '0.95'])

  def test_round_trips(self):
    random.seed(0)
    # its digits: a tenth of a percent, or the 4th digit, and never more than the result needs
    for _ in range(2000):
      value = random.choice([random.uniform(0, 1), random.uniform(0, 100), 10 ** random.uniform(-12, 12), random.randint(1, 50), random.randint(1, 200) / 1000])
      unit, scale = random.choice(['', ' dB', 'ms', '%', ' µs', 'evil: up to 9', ' m/s²']), random.choice([1, 1, 1000, 100, 0.001, 3.7, -1])
      shown = {'suffix': unit, 'scale': scale}
      more = 1.0011
      self.assert_round_trip(self.check('max_regression', regression=value, **shown), [{'regression': value * 2 + 0.001}])
      self.assert_round_trip(self.check('max_regression', regression=value, absolute=True, **shown), [{'regression': value * more}])
      count = random.randint(1, 60)
      over = {'over_limit': count}
      # limits both ways: more, or as much the other way
      for way in (1, -1):
        self.assert_round_trip(self.check('max_change', delta=way * value, absolute=True, **shown), [{'delta': -way * value}, {'delta': way * value * more}])
        self.assert_round_trip(self.check('max_change', change=way * value, **shown), [{'change': -way * value}, {'change': way * (value * 2 + 0.001)}])
        self.assert_round_trip(self.check('per_test_max_change', change=way * value, **over, **shown), [{'change': -way * value}, {'change': way * (value * 2 + 0.001)}, {'over_limit': count + 1}])
      self.assert_round_trip(self.check('per_test_max_regression', regression=value, **over, **shown), [{'over_limit': count + 1}, {'regression': value * 2 + 0.001}])
      for new in (value, -value):
        self.assert_round_trip(self.check('max', new=new, aggregate='median', **shown), [{'new': new + abs(new) * 0.0011}])
        self.assert_round_trip(self.check('min', new=new, aggregate='median', **shown), [{'new': new - abs(new) * 0.0011}])
        self.assert_round_trip(self.check('per_test_min', new=new, **over, **shown), [{'new': new - abs(new) * 0.0011}, {'over_limit': count + 1}])
        self.assert_round_trip(self.check('max', new=new, aggregate='max', **over, **shown), [{'over_limit': count + 1}])
      for kind in ('max_failed_runs', 'max_missed_runs', 'max_missing_tests'):
        self.assert_round_trip(self.check(kind, new=count), [{'new': count + 1}])

  def test_how_they_read(self):
    ms = {'suffix': ' ms', 'scale': 1000}
    for check, text in (
      (self.check('max_regression', regression=0.0321), 'up to 3.3%'),
      (self.check('max_regression', regression=0.032), 'up to 3.2%'),
      (self.check('max_regression', regression=1.25, suffix=' dB', absolute=True), 'up to 1.25 dB'),
      (self.check('max_regression', regression=2.0, suffix='%', absolute=True), 'up to 2 pts'),
      (self.check('per_test_max_regression', regression=0.12, over_limit=3), 'up to 12% on 3 tests'),
      (self.check('max_change', change=-0.05), 'up to 5% lower'),
      (self.check('max_change', delta=0.0032, absolute=True, **ms), 'up to 3.2 ms higher'),
      (self.check('per_test_max_change', over_limit=3, over_limit_ways=['lower'], change=-0.05), 'up to 5% lower on 3 tests'),
      (self.check('max', new=0.0125, aggregate='median', **ms), 'up to 12.5 ms'),
      # a unit that could be taken for something else isn't written
      (self.check('max', new=0.0125, aggregate='median', suffix=': up to 9', scale=1000), 'up to 12.5'),
      (self.check('per_test_min', new=28.14, over_limit=1, suffix=' dB'), 'down to 28.14 dB on 1 test'),
      (self.check('min', new=0.97123, aggregate='mean', suffix='%', scale=100), 'down to 97.12%'),
      (self.check('max', new=1, aggregate='max', over_limit=4), 'up to 1 on 4 tests'),
      (self.check('require_bit_accuracy', checked=8, differing=5), 'up to 5 runs'),
      (self.check('max_missing_tests', new=2), 'up to 2 tests'),
      (self.check('max_failed_runs', new=1), 'up to 1 run'),
    ):
      self.assertEqual(write_limit(check), text)

  def test_what_no_limit_measures(self):
    """The refusal says why, and what to do instead"""
    for check, why in (
      (self.check('max_regression', message='no values of m in the new runs'), "there's nothing to put a limit on: no values of m in the new runs"),
      (self.check('max_regression', regression=math.nan), "there's no number to compare with a limit"),
      (self.check('max', new=None), "there's no number to compare with a limit"),
      *((self.check('require_bit_accuracy', checked=8, differing=1, **more), "some runs can't be compared, so nothing says how many differ: run them again, "
         "or upgrade QA-Board's server if it's too old to say") for more in ({'unavailable': 2}, {'strict': True})),
      # the values that are gone, whether the others are over the limit too
      *((self.check(kind, **{key: {'count': 2}}, limit_exceeded=is_over, message=message, regression=0.1, new=1),
         "2 runs returned no value for m, or NaN, and no limit says how bad that is: fix it, or set `missing_values: ignore` in the rule")
        for kind, key, message in (('max_regression', 'lost_values', ''), ('max', 'diverged', 'm ended NaN')) for is_over in (True, False)),
      *((self.check(kind, ref=0, new=2, regression=math.inf, change=None, over_limit=1),
         f"the reference is 0, and there's no percentage of it: fix it, or write the rule's `{kind}` in the metric's unit, not in %")
        for kind in ('max_regression', 'per_test_max_regression', 'max_change', 'per_test_max_change')),
      (self.check('per_test_max_change', change=-0.1, over_limit=3, over_limit_ways=['higher', 'lower']),
       "some tests are higher and others lower, and a command accepts one or the other: fix some, or change the rule's `per_test_max_change`"),
      (self.check('max', new=1, scale=1000, scale_changed=True), "the reference doesn't have the same `scale` for m, or QA-Board's server is too old to say, "
       "so the limit could mean something else later: fix it, or change the rule's `max`"),
    ):
      with self.subTest(check), self.assertRaises(CannotAccept) as refused:
        write_limit(check)
      self.assertEqual(str(refused.exception), why)
    # limits on values say which are lost, and don't fail for it. Percentages don't depend on the scale
    self.assertEqual(write_limit(self.check('max', new=1, lost_values={'count': 1})), 'up to 1')
    self.assertEqual(write_limit(self.check('max_regression', regression=0.1, scale=1000, scale_changed=True)), 'up to 10%')

  def test_limits_that_arent_ours(self):
    """Written by hand, or for something else: never read as more than what they say"""
    relative, unit = self.check('max_regression', regression=0.032, suffix=' ms', scale=1000), self.check('max_regression', regression=0.0032, suffix=' ms', scale=1000, absolute=True)
    each = self.check('per_test_max_regression', regression=0.032, over_limit=2)
    both, each_both = self.check('max_change', change=-0.032), self.check('per_test_max_change', over_limit=2, change=-0.032)
    floor = self.check('min', new=20, suffix=' dB', aggregate='median')
    for check, direction, text in (
      *((relative, 'up', text) for text in ('nan%', 'inf%', '', '%', '3,2%', '3.2', '3.2 ms', '1e9999%', '٣%', '3.2%%', '3/2%', '1_000%', '5% on 3 tests', '3% and 5%', '0x9%', '3.2% or 99%', '.5%', '+5%', '9' * 31 + '%', '5% 1')),
      (relative, 'down', '5%'), (each, 'up', '5%'), (each, 'up', '5% on 2'), (each, 'up', '5% on 2 tests on 3 tests'),
      *((unit, 'up', text) for text in ('3.2', '3.2 s', '0.0032', '3.2%', '3.2 ms (x)', '3.2 ms (0.0032)', '3.2 ms from 0', '3.2 ms and 2 lost values')),
      # nor which way
      *((both, 'up', text) for text in ('5%', '-5%', '5% LOWER', '5% lower or higher', '5% lower and 4% lower', 'lower', '5% lower higher', '5% from 0 lower', '5 lower', '5% lower on 2 tests')), (both, 'down', '5% lower'),
      *((each_both, 'up', text) for text in ('5% on 2 tests', '5% lower', '5% lower on 2 tests and 5% higher', '5% lower on 2 tests and 5% lower on 2 tests', '5% on 2 tests lower')),
      (relative, 'up', '5% higher'), (each, 'up', '5% lower on 2 tests'),
      (floor, 'up', '20 dB'), (floor, 'down', '20'),
    ):
      with self.subTest(text), self.assertRaises(CannotAccept):
        read_limit(check, direction, text)

class TestLimitsBothWays(Worse):
  """`max_change`: who accepts that it's lower doesn't accept that it's higher"""
  def test_which_way(self):
    for rule in ({'metric': 'psnr', 'max_change': '1%'}, {'metric': 'psnr', 'max_change': '0.1 dB', 'aggregate': 'mean'}, {'metric': 'psnr', 'per_test_max_change': '1%'}):
      for moved, back in ((0.95, 1.05), (1.05, 0.95)):
        way = 'lower' if moved < 1 else 'higher'
        with self.subTest(rule=rule, way=way):
          result = self.decide(rules=[rule], new=changed(self.ref, moved))
          line, = commands_of(result)
          self.assertIn(f' {way}', line)
          accept = line.replace('<why>', 'a new tone curve')
          result = self.decide(accept, rules=[rule], new=changed(self.ref, moved))
          self.assertEqual((result['verdict'], statuses(result)), ('pass', ['accepted']))
          self.assertIn(f'{way}', render_text(result))
          result = self.decide(accept, rules=[rule], new=changed(self.ref, back))
          self.assertEqual((result['verdict'], len(refused(result))), ('fail', 1))
          self.assertIn("is not what they accepted, up to", refused(result)[0])

  def test_tests_that_go_both_ways(self):
    rule = {'metric': 'psnr', 'per_test_max_change': '1%'}
    line, = commands_of(self.decide(rules=[rule]))
    self.assertEqual(line, f"/qa accept psnr [each test, change] up to 5% lower on {len(self.ref)} tests: <why>")
    # one is higher now, and the worst still isn't
    result = self.decide(line.replace('<why>', 'because'), rules=[rule], new=[*changed(self.ref[:1], 1.03), *changed(self.ref[1:], 0.95)])
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
    self.assertIn('some tests are higher and others lower', refused(result)[0])

  def test_an_older_line_says_how_to_write_it(self):
    result = self.decide('/qa accept psnr [change] up to 5%: because', rules=[{'metric': 'psnr', 'max_change': '1%'}])
    self.assertEqual((result['verdict'], refused(result)), ('fail', ["its limit isn't written like `up to 5% lower`"]))


class TestComments(Worse):
  COMMAND = '/qa accept psnr up to 5%: the denoiser needs it'

  def count(self, body):
    return len([command for command in find_commands(body) if not command.problem])

  def test_what_is_a_command(self):
    c = self.COMMAND
    for body in (c, f'Hello\n{c}\nbye', f'Hello\r\n{c}\r\nbye', f'> quoted\n\n{c}', f'```\ncode\n```\n{c}', f'- item\n{c}', f'<!-- x -->\n{c}', f'`code` ```x``` \n{c}', f'~~~\n```\n~~~\n{c}'):
      self.assertEqual(self.count(body), 1, body)
    self.assertEqual(self.count(f'{c}\n{c}'), 2)

  def test_what_isnt(self):
    c = self.COMMAND
    for body in (f'> {c}', f'> hi\n{c}', f'```\n{c}\n```', f'```\n{c}', f'~~~~\n~~~\n{c}\n~~~~', f'    {c}', f'\t{c}', f' {c}', f'`{c}`', f'- {c}', f'please {c}', f'<!-- {c} -->', f'<!--\n{c}\n-->',
                 f'<!--\n```\n-->\n{c}\n```', f'```\n<!-- \n```\n<!-- x\n{c}\n-->', f'text <!--\n\n```\n-->\n{c}\n```', f'<pre>\n{c}\n</pre>', f'````\n```\n{c}\n````', f'```x`\n```\n{c}\n```', c.upper(), c.replace('/qa', '/QA'),
                 c.replace('accept', 'accepted'), '/qa accept', None, 3, f'<!-- qaboard/gate -->\n{c}', c.replace(' ', '\u00a0')):
      self.assertEqual(self.count(body), 0, body)
    # said, as nothing shows it
    self.assertEqual(refused(self.decide(f'> hi\n{c}')), ["it's still in the quote above it: leave an empty line between them"])

  def test_our_own_comment_accepts_nothing(self):
    """Posted with a person's token, it's a person's"""
    body = gate_module().comment_body(self.decide(), 'qaboard/gate')
    self.assertIn('/qa accept psnr', body)
    for text in (body, body.replace('<why>', 'because'), body.replace('<!-- qaboard/gate -->', 'The gate said:').replace('<why>', 'because')):
      self.assertEqual(self.decide(text)['verdict'], 'fail')

  def test_reading_takes_no_time(self):
    for body in ('/qa accept ' + 'a ' * 30_000, '/qa accept "' + '\\' * 900, '/qa accept a [' + '"' * 900, '/qa accept ' + 'a up to ' * 120, '<!--' * 15_000, '`' * 60_000, '/qa accept x up to 1e999999999%: y',
                 '\n'.join(['/qa accept psnr up to 5%'] * 3000), '/qa accept ' + ('"a' * 400)):
      # a regular expression that backtracks would take minutes
      self.assertLessEqual(len(find_commands(body)), 50)

  def test_reasons_are_only_text(self):
    nasty = 'ok | `x` <!-- qaboard/gate end --> @octocat [click](http://evil) <img src=x>\x1b[31m \u202e ##[stop-commands]x'
    result = self.decide(f'/qa accept psnr up to 5%: {nasty}')
    self.assertEqual(result['verdict'], 'pass')
    g = gate_module()
    body = g.comment_body(result, 'qaboard/gate')
    for raw in ('<!-- qaboard/gate end --> @', '@octocat', '](http://evil', '<img', '\x1b', '\u202e'):
      self.assertNotIn(raw, body)
    self.assertEqual(len(g.comment_sections(body, 'qaboard/gate')), 1)
    text = render_text(result)
    for raw in ('\x1b', '\u202e', '##['):
      self.assertNotIn(raw, text)
    self.assertLess(len(plain_text('x' * 100_000)), 201)
    # one line: `::error::` only does something at the start of one
    self.assertEqual(plain_text('a\n::error::b\u2028c'), 'a ::error::b c')
    for empty in ('', ' ', '<why>', '...', '\u200b\u200b', 'x'):
      self.assertEqual(self.decide(f'/qa accept psnr up to 5%: {empty}')['verdict'], 'fail', empty)

  def test_metrics_cant_close_the_code_block(self):
    name = 'a``` \n```\n@octocat <!-- qaboard/gate end -->'
    runs = lambda values: [run(i, f'{i}.jpg', **{name: value}) for i, value in enumerate(values)]
    result = decide(runs([2, 2]), runs([1, 1]), [{'metric': name, 'max_change': '1%'}], github())
    command, = commands_of(result)
    body = gate_module().comment_body(result, 'qaboard/gate')
    self.assertIn(f'\n````\n{command}\n````\n', body)
    self.assertNotIn('@octocat', body)
    self.assertEqual(decide(runs([2, 2]), runs([1, 1]), [{'metric': name, 'max_change': '1%'}], github([comment(command.replace('<why>', 'because'))]))['verdict'], 'pass')

  def test_long_comments_close_the_code_block(self):
    for ticks in ('```', '`````'):
      cut = gate_forges.cut_text('\n'.join(['text', ticks, *['/qa accept x'] * 100, ticks]), 200)
      self.assertEqual(len(re.findall(f'^{ticks}$', cut, re.M)), 2)


class TestWho(Worse):
  COMMAND = '/qa accept psnr up to 5%: the denoiser needs it'

  def test_people_who_can_write(self):
    for permission, verdict in (('admin', 'pass'), ('write', 'pass'), ('read', 'fail'), ('none', 'fail'), ('triage', 'fail'), (None, 'fail'), (404, 'fail')):
      result = self.decide(session=github([comment(self.COMMAND, author_association='OWNER')], permissions={'alice': permission} if permission else {'alice': ''}))
      self.assertEqual(result['verdict'], verdict, permission)
      if verdict == 'fail':
        self.assertEqual(refused(result), ["they can't write to the repository"])

  def test_untrusted_comments(self):
    for changes in ({'user': BOT}, {'user': {**ALICE, 'type': 'Organization'}}, {'user': None}, {'user': {}}, {'performed_via_github_app': {'slug': 'claude'}},
                    {'updated_at': '2026-12-02T00:00:00Z'}, {'updated_at': None}, {'created_at': None, 'updated_at': None}, {'user': {**ALICE, 'id': None}}, {'user': {**ALICE, 'login': None}}):
      result = self.decide(comment(self.COMMAND, **{'user': ALICE, **changes}) if 'user' not in changes else {**comment(self.COMMAND), **changes})
      self.assertEqual((result['verdict'], len(refused(result))), ('fail', 1), changes)
    # nobody asked GitHub about them, when that was enough
    self.decide(comment(self.COMMAND, BOT))
    self.assertFalse(any('collaborators' in url for _, url, _ in self.session.calls))

  def test_a_name_taken_by_someone_else(self):
    """alice renamed her account, and someone who can write has her name now"""
    session = github([comment(self.COMMAND, {**ALICE, 'id': 99})])
    self.assertEqual(self.decide(session=session)['verdict'], 'fail')

  def test_each_person_is_asked_once(self):
    self.decide(*[comment(self.COMMAND, user, 100 + i) for i in range(20) for user in (ALICE, MALLORY)])
    self.assertEqual(sum('collaborators' in url for _, url, _ in self.session.calls), 2)

  def test_many_strangers(self):
    strangers = [comment(f'/qa accept psnr up to {i + 5}%: @everyone look [here](http://evil)', {'login': f's{i}', 'id': 1000 + i, 'type': 'User'}, i) for i in range(200)]
    session = github([*strangers, comment(self.COMMAND, id=500, author_association='MEMBER')])
    session.routes.update({('GET', f'{API}/collaborators/s{i}/permission'): {'permission': 'read'} for i in range(200)})
    session.routes['GET', f'{API}/issues/12/comments'] = session.routes['GET', f'{API}/issues/12/comments'][-90:]
    result = self.decide(session=session, rules=[MEDIAN, EACH])
    # they don't keep the others from accepting, and our comment only names a few
    self.assertEqual(statuses(result), ['accepted', 'fail'])
    self.assertLessEqual(sum('collaborators' in url for _, url, _ in session.calls), gate_forges.MAX_PEOPLE)
    self.assertEqual((len(result['acceptances']['refused']), result['acceptances']['refused_count']), (0, 0))
    result = self.decide(session=session, rules=[EACH], new=changed(self.ref, 0.5))
    body = gate_module().comment_body(result, 'qaboard/gate')
    self.assertNotIn('everyone', body)
    self.assertNotIn('evil', body)

  def test_refusals_are_capped_and_ours_come_first(self):
    strangers = [comment('/qa accept nothing', {'login': f's{i}', 'id': 1000 + i, 'type': 'User'}, i) for i in range(15)]
    session = github([*strangers, comment('/qa accept psnr up to 5%', id=59)])
    session.routes.update({('GET', f'{API}/collaborators/s{i}/permission'): {'permission': 'read'} for i in range(15)})
    result = self.decide(session=session)
    self.assertEqual((result['acceptances']['refused'][0]['by'], len(result['acceptances']['refused']), result['acceptances']['refused_count']), ('alice', 5, 16))
    self.assertIn('and 11 more', render_text(result))
    self.assertIn("- The `/qa accept` of alice wasn't accepted: it doesn't say why, after a `:` ([comment](https://github.com/o/r/pull/12#issuecomment-59))", render_markdown(result))

  def test_others(self):
    """`others`: not who opened the pull request"""
    result = self.decide(self.COMMAND, accept='others')
    self.assertEqual((result['verdict'], refused(result)), ('fail', ["someone who didn't open the pull request must accept it"]))
    self.assertIn("and didn't open the pull request can accept it", render_text(result))
    self.assertEqual(self.decide(comment(self.COMMAND, BOB), accept='others')['verdict'], 'pass')
    # GitHub doesn't say who opened it
    self.assertEqual(self.decide(session=github([comment(self.COMMAND, BOB)], pull={**HEAD, 'user': None}), accept='others')['verdict'], 'fail')
    # alice asks someone to open another one with her commit: checks are the commit's, green for both
    session = github([comment(self.COMMAND, ALICE)], pull={**HEAD, 'user': MALLORY}, pulls=[{**HEAD, 'user': MALLORY}, {**HEAD, 'number': 13}])
    self.assertEqual(self.decide(session=session, accept='others')['verdict'], 'fail')
    # without the event's number, it's found from the commit
    self.assertEqual(self.decide(session=github([comment(self.COMMAND, BOB)]), accept='others', env=PUSH)['verdict'], 'pass')

  def test_never(self):
    result = self.decide(self.COMMAND, accept='never')
    self.assertEqual((result['verdict'], commands_of(result), refused(result)), ('fail', [], ['qaboard.yaml has `accept: never`']))
    self.assertNotIn('comment on #12', render_markdown(result))


class TestTheProject(Worse):
  ACCEPT = '/qa accept psnr [project rule] up to 5%: the denoiser needs it\n/qa accept psnr up to 5%: the same'

  def test_its_rules_cant_be_accepted_until_its_owners_say_so(self):
    for level, by_alice, by_bob in ((None, 'fail', 'fail'), ('write', 'pass', 'pass'), ('others', 'fail', 'pass'), ('never', 'fail', 'fail')):
      answer = {'project_gate': {'rules': [MEDIAN], **({'accept': level} if level else {})}}
      for user, verdict in ((ALICE, by_alice), (BOB, by_bob)):
        result = self.decide(comment(self.ACCEPT, user), answer=answer)
        self.assertEqual(result['verdict'], verdict, (level, user['login']))
    # not set: the commit's own rules can be
    result = self.decide(self.ACCEPT, answer={'project_gate': {'rules': [MEDIAN]}})
    self.assertEqual((statuses(result), commands_of(result)), (['accepted', 'fail'], []))
    self.assertIn("it's a rule of the project", refused(result)[0])

  def test_the_stricter_wins(self):
    answer = lambda level: {'project_gate': {'rules': [], 'accept': level}}
    self.assertEqual(self.decide('/qa accept psnr up to 5%: denoiser', answer=answer('never'), accept='write')['verdict'], 'fail')
    self.assertEqual(self.decide('/qa accept psnr up to 5%: denoiser', answer=answer('write'), accept='never')['verdict'], 'fail')
    self.assertEqual(self.decide('/qa accept psnr up to 5%: denoiser', answer=answer('others'), accept='write')['verdict'], 'fail')

  def test_a_stricter_limit_of_the_commit_hides_the_projects(self):
    """The project allows 1 failed run. The commit says 0, so that it's its own limit that 3 failed runs break, and can be accepted"""
    failed = [{**r, 'is_failed': i < 3} for i, r in enumerate(changed(self.ref))]
    line = '/qa accept failed runs up to 3 runs: they are flaky'
    project = lambda **gate: {'answer': {'project_gate': {'rules': [], 'max_failed_runs': 1, **gate}}}
    result = self.decide(line, new=failed, **project())
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
    self.assertEqual(self.decide(line, new=failed, **project(accept='write'))['verdict'], 'pass')
    self.assertEqual(self.decide(line, new=failed)['verdict'], 'pass')
    # under the project's limit, it's the commit's business
    one = [{**r, 'is_failed': i < 1} for i, r in enumerate(changed(self.ref))]
    self.assertEqual(self.decide(line, new=one, **project())['verdict'], 'pass')
    # tests that didn't run, the same
    result = self.decide('/qa accept missing tests up to 4 tests: slow', new=changed(self.ref)[:2], max_missing_tests=0, answer={'project_gate': {'rules': [], 'max_missing_tests': 1}})
    self.assertEqual(result['verdict'], 'fail')
    self.assertEqual(self.decide('/qa accept missing tests up to 4 tests: slow', new=changed(self.ref)[:2], max_missing_tests=0)['verdict'], 'pass')

  def test_loosened_rules_cant_be_accepted(self):
    answer = {'project_gate': {'rules': [], 'on_looser_rules': 'fail', 'accept': 'write'}}
    data = comparison(self.worse, self.ref)
    answer['reference'] = {**data['reference'], 'gate': {'rules': [{**MEDIAN, 'max_regression': '0.5%'}]}}
    result = self.decide('/qa accept psnr up to 5%: the denoiser\n/qa accept the gate\'s rules up to 1: please', answer=answer)
    self.assertEqual((result['verdict'], statuses(result)), ('fail', ['accepted']))

  def test_settings(self):
    self.assertEqual(parse_config({'gate': {'accept': 'others'}}).accept, 'others')
    self.assertIsNone(parse_config({'gate': {}}).accept)
    for wrong in ('Write', True, ['write'], 'admins'):
      with self.assertRaises(GateConfigError):
        parse_config({'gate': {'accept': wrong}})
    changes = lambda before, after: [(c['text'], c['looser']) for c in rules_changes(parse_config({'gate': {'accept': after} if after else {}}), {'accept': before} if before else {'max_failed_runs': 0})]
    self.assertEqual(changes('others', 'write'), [("who may accept a regression: people who can write, but not the pull request's author → people who can write", True)])
    self.assertEqual(changes('never', None), [('who may accept a regression: nobody → people who can write', True)])
    self.assertEqual(changes(None, 'never'), [('who may accept a regression: people who can write → nobody', False)])
    self.assertEqual(changes(None, 'write'), [])


class TestAnotherCheck(Worse):
  """What was accepted for a check, used for another one"""
  def answered(self, config, answer, line):
    """The result when the server says `answer`, and alice `line`"""
    result = gate_module().run_gate(config, 'kitefin/camera-isp', SHA, lambda label, reference=None: (answer, None), {}, 'http://localhost:5151')
    with mock.patch.dict(os.environ, PULL_REQUEST, clear=True), mock.patch('requests.Session', return_value=github([comment(line)])):
      gate_forges.read_acceptances('github', result, config, 'o/r')
    return result

  def test_a_commit_that_changes_its_rules(self):
    line = '/qa accept psnr up to 5%: the denoiser needs it'
    for rule in (EACH, {**MEDIAN, 'aggregate': 'min'}, {**MEDIAN, 'input': '*'}, {'metric': 'psnr', 'max_change': '1%'}, {'metric': 'psnr', 'min': 50}):
      self.assertEqual(self.decide(line, rules=[rule])['verdict'], 'fail', rule)
    self.assertEqual(self.decide(line, rules=[MEDIAN, EACH])['verdict'], 'fail')

  def test_a_commit_that_changes_its_reference(self):
    """5% worse than main was accepted, not 5% worse than a commit that is itself bad"""
    line = '/qa accept psnr up to 5%: the denoiser needs it'
    data = comparison(self.worse, self.ref)
    def decide(reference, project='main', from_ci=None, rules=(MEDIAN,), line=line, **more):
      config = parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': list(rules), 'reference': reference}})
      config.reference = from_ci or config.reference
      answer = {**data, 'reference': {**data['reference'], 'project_reference_branch': project}, **more}
      return self.answered(config, answer, line)
    self.assertEqual(decide(None)['verdict'], 'pass')
    result = decide('bad')
    self.assertEqual((result['verdict'], refused(result)), ('fail', ['no check is named psnr. Did you mean psnr [vs bad]?']))
    self.assertEqual(commands_of(result), ['/qa accept psnr [vs bad] up to 5%: <why>'])
    self.assertEqual(decide('bad', line=commands_of(result)[0].replace('<why>', 'ok'))['verdict'], 'pass')
    # the owners' rules are compared with it too
    result = decide('bad', rules=[], project_gate={'rules': [MEDIAN], 'accept': 'write'}, line='/qa accept psnr [project rule] up to 5%: ok')
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', ['/qa accept psnr [vs bad, project rule] up to 5%: <why>']))
    # the same branch, what the CI's job says, and servers that don't know
    for same in (decide('origin/main'), decide('main', from_ci=REF_SHA), decide('bad', project=None), decide('bad', from_ci=REF_SHA)):
      self.assertEqual(same['verdict'], 'pass')
    # limits on values too, as the metric's scale is the reference's. Not failed runs
    floor = [{'metric': 'psnr', 'min': 50}]
    self.assertEqual(refused(decide('bad', rules=floor, line='/qa accept psnr [min] down to 28 dB: ok')), ['no check is named psnr [min]. Did you mean psnr [min, vs bad]?'])
    self.assertEqual(decide('bad', rules=floor, line='/qa accept psnr [min, vs bad] down to 28 dB: ok')['verdict'], 'pass')
    failed = comparison([{**r, 'is_failed': i == 0} for i, r in enumerate(changed(self.ref))], self.ref)
    self.assertEqual(commands_of(decide('bad', commit=failed['commit'], tests=failed['tests'])), ['/qa accept failed runs up to 1 run: <why>'])

  def test_a_commit_that_changes_the_scale(self):
    """`2 mdB` was accepted: a commit shows dB as mdB, and 2 dB looks the same"""
    unit = lambda scale: {'suffix': ' mdB', 'scale': scale}
    def decide(delta, scale, reference, line='', rule=None, **more):
      new = [{**r, 'metrics': {'psnr': r['metrics']['psnr'] - delta}} for r in changed(self.ref)]
      answer = comparison(new, self.ref)
      answer['metrics']['psnr'].update(unit(scale), **reference)
      answer['reference'].update(more)
      config = parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': [rule or {'metric': 'psnr', 'max_regression': '1 mdB'}]}})
      return self.answered(config, answer, line.replace('<why>', 'because'))
    same, other, unknown = {'reference_unit': unit(1000)}, {'reference_unit': unit(1)}, {'reference_unit': None}
    line, = commands_of(decide(0.002, 1000, same))
    self.assertEqual(line, '/qa accept psnr up to 2 mdB: <why>')
    self.assertEqual(decide(0.002, 1000, same, line)['verdict'], 'pass')
    self.assertEqual(decide(2, 1000, same, line)['verdict'], 'fail')
    # the attack: the values are 1000 times worse, and read the same
    result = decide(2, 1, same, line)
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
    self.assertIn("the reference doesn't have the same `scale` for psnr", refused(result)[0])
    # a reference that doesn't say, or an older server
    for reference in (other, unknown, {}):
      self.assertEqual(commands_of(decide(0.002, 1000, reference)), [])
      self.assertEqual(commands_of(decide(2, 1, reference)), [line])
    # it can choose its reference too, for limits on values: then the line isn't for them
    floor = {'metric': 'psnr', 'min': 100}
    branches = {'project_reference_branch': 'develop'}
    line, = commands_of(decide(2, 1000, same, rule=floor))
    self.assertEqual(line, '/qa accept psnr [min] down to 28000 mdB: <why>')
    self.assertEqual(commands_of(decide(2, 1, other, rule=floor, **branches)), ['/qa accept psnr [min, vs main] down to 28 mdB: <why>'])

  def test_values_that_are_gone(self):
    """A regression was accepted. Then the commit returns NaN where it's bad"""
    line = '/qa accept psnr up to 5%: the denoiser needs it'
    lost = [{**r, 'metrics': {} if i < 2 else r['metrics']} for i, r in enumerate(self.worse)]
    for by_hand in (line, '/qa accept psnr up to 5% and 2 lost values: ok for now', '/qa accept psnr up to 2 lost values: ok for now'):
      result = self.decide(by_hand, new=lost)
      self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
      self.assertIn('set `missing_values: ignore` in the rule', refused(result)[0])
    none = [{**r, 'metrics': {}} for r in self.worse]
    result = self.decide(line, new=none)
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
    self.assertIn("there's nothing to put a limit on", refused(result)[0])

  def test_references_of_zero(self):
    runs = lambda values: [run(i, f'{i}.jpg', unsafe=value) for i, value in enumerate(values)]
    ref, new = runs([0, 0, 10, 10] + [0] * 20), runs([2, 1, 11, 10] + [0] * 20)
    decided = lambda limit, *comments: decide(new, ref, [{'metric': 'unsafe', 'per_test_max_regression': limit}], github(comments))
    result = decided('1%', comment('/qa accept unsafe [each test] up to 10% on 3 tests: being fixed'))
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
    self.assertIn("write the rule's `per_test_max_regression` in the metric's unit, not in %", refused(result)[0])
    # so written, it can be
    line, = commands_of(decided(0.5))
    self.assertEqual(line, '/qa accept unsafe [each test] up to 2 on 3 tests: <why>')
    self.assertEqual(decided(0.5, comment(line.replace('<why>', 'being fixed')))['verdict'], 'pass')

  def test_names_that_two_checks_have(self):
    line = '/qa accept psnr up to 5%: the denoiser needs it'
    # only their limits differ, or nothing. The second can pass
    for other in ({'metric': 'psnr', 'max_regression': '1 dB'}, {'metric': 'psnr', 'max_regression': '90%'}, {**MEDIAN, 'metric': 'psn*'}):
      result = self.decide(line, rules=[MEDIAN, other])
      self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
      self.assertEqual(refused(result), ['nothing but their limits tells 2 rules named psnr apart: fix it, or keep one of them'])
    # one that only warns isn't in the way
    self.assertEqual(self.decide(line, rules=[MEDIAN, {**MEDIAN, 'max_regression': '0%', 'on_fail': 'warn'}])['verdict'], 'pass')

  def test_other_jobs_and_subprojects(self):
    """They read the same comments: they don't take what isn't for them, nor complain about it"""
    line = '/qa accept psnr up to 5%: the denoiser needs it'
    for kwargs in ({'labels': ['nightly']}, {'subproject': 'isp'}):
      result = self.decide(line, **kwargs)
      self.assertEqual((result['verdict'], refused(result)), ('fail', []))
      self.assertEqual(self.decide(commands_of(result)[0].replace('<why>', 'because'), **kwargs)['verdict'], 'pass')
    result = self.decide(line, labels=['ci', 'nightly'])
    self.assertEqual((statuses(result), result['verdict']), (['accepted', 'fail'], 'fail'))

  def test_unknown_names(self):
    self.assertEqual(refused(self.decide('/qa accept pnsr up to 5%: the denoiser')), ['no check is named pnsr. Did you mean psnr?'])
    # it passes: nothing to say
    self.assertEqual(refused(self.decide('/qa accept psnr [max] up to 100 dB: whatever', rules=[MEDIAN, {'metric': 'psnr', 'max': 100}])), [])

  def test_its_own_branch(self):
    """Compared with the commit before it: 5% would be accepted again for each one, each worse than the last"""
    data = comparison(self.worse, self.ref)
    answer = lambda branch, reference='feature', project='main': {
      'commit': {**data['commit'], 'branch': branch}, 'reference': {**data['reference'], 'requested': reference, 'project_reference_branch': project}}
    line = '/qa accept psnr up to 5%: the denoiser needs it'
    result = self.decide(line, answer=answer('feature'))
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
    self.assertIn('earlier ones of its own branch', refused(result)[0])
    # it's always said, also when it passes, for the develop branches that do it on purpose
    result = self.decide(answer=answer('develop', 'origin/develop'), new=changed(self.ref))
    self.assertEqual(result['verdict'], 'pass')
    note = 'compared with earlier commits of develop, not with main'
    self.assertIn(note, status_description(result))
    for text in (render_text(result), render_markdown(result)):
      self.assertIn(f'C{note[1:]}.', text)
    self.assertFalse(any(change['looser'] for change in result['rules_changes']))
    # limits on values can be accepted
    self.assertEqual(self.decide('/qa accept psnr [min, vs feature] down to 28 dB: ok', rules=[{'metric': 'psnr', 'min': 50}], answer=answer('feature'))['verdict'], 'pass')
    for same in (answer('main', 'main'), answer('feature', 'main'), answer('feature', 'feature', None), answer(None), {}):
      self.assertIsNone(own_branch({**data, **same}))
    self.assertEqual(self.decide(line, answer=answer('main', 'main'))['verdict'], 'pass')
    # a rule's own reference
    ours = answer('feature', 'feature')
    config = [{**MEDIAN, 'reference': 'feature'}]
    self.assertEqual(self.decide('/qa accept psnr [vs feature] up to 5%: ok', rules=config, answer=ours, references={'feature': self.ref})['verdict'], 'fail')


class TestGitHub(Worse):
  COMMAND = '/qa accept psnr up to 5%: the denoiser needs it'

  def test_errors_accept_nothing(self):
    import requests
    for url, what in ((f'{API}/issues/12/comments', 403), (f'{API}/issues/12/comments', requests.ConnectionError('refused: ghs_0123456789abcdef')), (f'{API}/pulls/12', 500), (f'{API}/collaborators/bob/permission', 403)):
      # alice's was read: bob's can be lower
      session = github([comment(self.COMMAND), comment('/qa accept psnr up to 2%: no more', BOB, 101)])
      session.routes['GET', url] = what
      result = self.decide(session=session, env={**PULL_REQUEST, 'GITHUB_TOKEN': 'ghs_0123456789abcdef'})
      self.assertEqual((result['verdict'], statuses(result), result['exit_code']), ('fail', ['fail'], 1), url)
      self.assertIn("GitHub didn't say", result['acceptances']['error'])
      self.assertIn('Nothing could be accepted', render_markdown(result))
      self.assertNotIn('ghs_', result['acceptances']['error'])

  def test_too_many_comments(self):
    many = [comment('hi', id=i) for i in range(100)]
    session = github(many)
    result = self.decide(session=session)
    self.assertEqual(result['verdict'], 'fail')
    self.assertIn('too many to read', result['acceptances']['error'])

  def test_without_a_token(self):
    result = decide(self.worse, self.ref, [MEDIAN], github([comment(self.COMMAND)]), env={'GITHUB_REPOSITORY': 'o/r'})
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))

  def test_pushes(self):
    other = {**HEAD, 'number': 13, 'head': {'sha': REF_SHA}}
    # pull requests on top of this one have the commit too, they aren't about it
    self.assertEqual(self.decide(session=github([comment(self.COMMAND)], pulls=[other, HEAD]), env=PUSH)['acceptances']['pull_requests'], ['#12'])
    # another repository's: #12 there isn't ours
    result = self.decide(session=github([comment(self.COMMAND)], pulls=[{**HEAD, 'base': {'repo': {'full_name': 'fork/r'}}}]), env=PUSH)
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', []))
    self.assertNotIn('acceptances', result)
    # no pull request, or a commit that GitHub doesn't know
    self.assertEqual(self.decide(session=github(pulls=[]), env=PUSH)['verdict'], 'fail')
    session = github()
    session.routes['GET', f'{API}/commits/{SHA}/pulls'] = 422
    self.assertEqual(self.decide(session=session, env=PUSH)['verdict'], 'fail')

  def test_after_the_merge(self):
    """The reference branch's commit has what the pull request had. Whether it was merged, squashed or rebased, it's its merge_commit_sha"""
    main = {**PUSH, 'GITHUB_REF': 'refs/heads/main'}
    merged = {**HEAD, 'state': 'closed', 'merged_at': '2026-12-02T00:00:00Z', 'merge_commit_sha': SHA, 'head': {'sha': 'a' * 40}}
    self.assertEqual(self.decide(session=github([comment(self.COMMAND)], pull=merged), env=main)['verdict'], 'pass')
    # closed without being merged, or a commit in the middle of it
    for pull in ({**merged, 'merged_at': None}, {**merged, 'merge_commit_sha': 'b' * 40}, {**merged, 'merge_commit_sha': None}):
      self.assertEqual(self.decide(session=github([comment(self.COMMAND)], pull=pull), env=main)['verdict'], 'fail')

  def test_events(self):
    queue = f'refs/heads/gh-readonly-queue/main/pr-12-{"a" * 40}'
    for env, verdict in (
      ({'GITHUB_EVENT_NAME': 'merge_group', 'GITHUB_REF': queue}, 'pass'),
      # a branch with this name isn't the queue
      ({'GITHUB_EVENT_NAME': 'push', 'GITHUB_REF': queue}, 'fail'),
      ({'GITHUB_EVENT_NAME': 'merge_group', 'GITHUB_REF': 'refs/heads/gh-readonly-queue/main/pr-12-x'}, 'fail'),
      ({'GITHUB_EVENT_NAME': 'pull_request_target', 'GITHUB_REF': 'refs/heads/main'}, 'pass'),
    ):
      with tempfile.TemporaryDirectory() as tmp:
        event = Path(tmp) / 'event.json'
        event.write_text(json.dumps({'pull_request': {'number': 12, 'state': 'open'}} if 'target' in env['GITHUB_EVENT_NAME'] else {}))
        result = self.decide(session=github([comment(self.COMMAND)], pulls=[]), env={**PULL_REQUEST, 'GITHUB_EVENT_PATH': str(event), **env})
        self.assertEqual(result['verdict'], verdict, env)

  def test_github_enterprise(self):
    session = github()
    session.routes = {(method, url.replace('https://api.github.com', 'https://ghe.example/api/v3')): answer for (method, url), answer in github([comment(self.COMMAND)]).routes.items()}
    self.assertEqual(self.decide(session=session, env={**PULL_REQUEST, 'GITHUB_API_URL': 'https://ghe.example/api/v3/'})['verdict'], 'pass')

  def test_links_are_githubs(self):
    for url in ('javascript:alert(1)', 'https://x/) [evil](http://evil', 'https://x/ y', None):
      result = self.decide(comment(self.COMMAND.split(':')[0], html_url=url))
      self.assertIsNone(result['acceptances']['refused'][0]['url'])


GITLAB = 'https://gitlab.example.com/api/v4'
GITLAB_PROJECT = f'{GITLAB}/projects/5'
GITLAB_PUSH = {'GITLAB_ACCESS_TOKEN': 'glpat-0123456789', 'CI_API_V4_URL': GITLAB, 'CI_PROJECT_ID': '5', 'CI_COMMIT_BRANCH': 'feature'}
GITLAB_PIPELINE = {'GITLAB_ACCESS_TOKEN': 'glpat-0123456789', 'CI_API_V4_URL': GITLAB, 'CI_PROJECT_ID': '5', 'CI_MERGE_REQUEST_IID': '7'}
OURS = {'id': 70, 'iid': 7, 'state': 'opened', 'sha': SHA, 'target_branch': 'main', 'author': {'id': 1}, 'merge_commit_sha': None, 'squash_commit_sha': None}


def note(body, user=ALICE, id=100, **more):
  return {'id': f'gid://gitlab/Note/{id}', 'body': body, 'url': f'https://gitlab.example.com/g/p/-/merge_requests/7#note_{id}', 'system': False,
          'createdAt': f'2026-12-01T10:00:{id % 60:02}Z', 'lastEditedBy': None, 'maxAccessLevelOfAuthor': 'Developer',
          'author': {'id': f"gid://gitlab/User/{user['id']}", 'username': user['login'], 'bot': user['type'] == 'Bot'}, **more}


def notes(*nodes, after=None):
  return {'data': {'mergeRequest': {'notes': {'pageInfo': {'hasNextPage': bool(after), 'endCursor': after}, 'nodes': list(nodes)}}}}


def gitlab(comments=(), mr=OURS, mrs=None, roles=None, branches=None, **routes):
  """GitLab's answers. main is protected, only maintainers merge into it: Bob is one, Alice a developer, Mallory isn't a member"""
  roles = {1: 30, 2: 40, 3: 404, 4: 40, **(roles or {})}
  branches = {'main': (True, False), 'develop': (False, False), **(branches or {})}
  return FakeSession({
    ('GET', f'{GITLAB_PROJECT}/merge_requests/7'): mr, ('GET', f'{GITLAB_PROJECT}/repository/commits/{SHA}/merge_requests'): [mr] if mrs is None else mrs,
    ('POST', 'https://gitlab.example.com/api/graphql'): notes(*comments),
    **{('GET', f'{GITLAB_PROJECT}/members/all/{id}'): role if role == 404 else {'id': id, 'state': 'active', 'access_level': role} for id, role in roles.items()},
    **{('GET', f"{GITLAB_PROJECT}/repository/branches/{name.replace('/', '%2F')}"): {'protected': protected, 'developers_can_merge': developers} for name, (protected, developers) in branches.items()},
    **routes,
  })


class TestGitLab(Worse):
  COMMAND = '/qa accept psnr up to 5%: the denoiser needs it'

  def accept(self, *comments, session=None, env=GITLAB_PIPELINE, new=None, **kwargs):
    self.session = session or gitlab(comments)
    result = decide(new or self.worse, self.ref, [MEDIAN], **kwargs)
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('qaboard.gate.forges.credentials_stay_on_host', return_value=self.session), mock.patch('time.sleep'):
      config = parse_config({'project': {'reference_branch': 'main'}, 'gate': {'rules': [MEDIAN], **kwargs}})
      gate_forges.read_acceptances('gitlab', result, config, 'g/p')
    return result

  def test_propose_and_accept(self):
    result = self.accept()
    self.assertEqual((result['verdict'], commands_of(result)), ('fail', ['/qa accept psnr up to 5%: <why>']))
    for text in (render_text(result), render_markdown(result)):
      self.assertIn("someone who can merge into the target branch can accept it: comment on !7 with its line, and say why. Then run the gate's job again.", text)
    result = self.accept(note(self.COMMAND, {**BOB, 'login': 'bob.smith'}))
    self.assertEqual((result['verdict'], statuses(result)), ('pass', ['accepted']))
    self.assertEqual(result['batches'][0]['checks'][0]['accepted'], {'by': 'bob.smith', 'reason': 'the denoiser needs it', 'direction': 'up', 'up_to': '5%',
                                                                     'url': 'https://gitlab.example.com/g/p/-/merge_requests/7#note_100', 'at': '2026-12-01T10:00:40Z'})
    self.assertEqual(self.accept(note(self.COMMAND, BOB), new=changed(self.ref, 0.9))['verdict'], 'fail')

  def test_who_can_merge(self):
    """Those who can merge into the target branch, now"""
    for branch, user, verdict in ((('main', (True, False)), BOB, 'pass'), (('main', (True, False)), ALICE, 'fail'), (('main', (True, True)), ALICE, 'pass'),
                                  (('main', (False, False)), ALICE, 'pass'), (('main', (False, False)), MALLORY, 'fail'), (('main', (True, True)), MALLORY, 'fail')):
      result = self.accept(session=gitlab([note(self.COMMAND, user)], branches=dict([branch])))
      self.assertEqual(result['verdict'], verdict, (branch, user))
      if verdict == 'fail':
        self.assertEqual(refused(result), ["they can't merge into the target branch"])
    # a reporter, whatever the branch; someone who was blocked, or whom GitLab confuses with someone else
    self.assertEqual(self.accept(session=gitlab([note(self.COMMAND)], roles={1: 20}, branches={'main': (False, False)}))['verdict'], 'fail')
    for member in ({'id': 2, 'state': 'blocked', 'access_level': 50}, {'id': 9, 'state': 'active', 'access_level': 50}):
      session = gitlab([note(self.COMMAND, BOB)])
      session.routes['GET', f'{GITLAB_PROJECT}/members/all/2'] = member
      self.assertEqual(self.accept(session=session)['verdict'], 'fail')

  def test_another_merge_request_to_an_easier_branch(self):
    """alice can't merge into main: she opens another merge request with the commit, to a branch where she can, and accepts it there"""
    easy = {**OURS, 'id': 80, 'iid': 8, 'target_branch': 'develop'}
    for env in (GITLAB_PUSH, {**GITLAB_PIPELINE, 'CI_MERGE_REQUEST_IID': '8'}):
      session = gitlab([note(self.COMMAND)], mrs=[easy, OURS])
      session.routes['GET', f'{GITLAB_PROJECT}/merge_requests/8'] = easy
      self.assertEqual(refused(self.accept(session=session, env=env)), ["they can't merge into the target branch"])
    # alone, that's what she can do
    self.assertEqual(self.accept(session=gitlab([note(self.COMMAND)], mr={**OURS, 'target_branch': 'develop'}), env=GITLAB_PUSH)['verdict'], 'pass')

  def test_branches_with_a_slash_and_what_we_say_of_them(self):
    name = 'release/@everyone'
    session = gitlab([note(self.COMMAND)], mr={**OURS, 'target_branch': name})
    session.routes['GET', f'{GITLAB_PROJECT}/repository/branches/release%2F%40everyone'] = {'protected': True, 'developers_can_merge': False}
    result = self.accept(session=session)
    self.assertEqual(result['verdict'], 'fail')
    self.assertNotIn('everyone', render_markdown(result))

  def test_untrusted_comments(self):
    for changes, why in (({'author': note('', BOT)['author']}, 'posted by an app'), ({'author': None}, 'posted by an app'), ({'lastEditedBy': {'id': 'gid://gitlab/User/2'}}, 'it was edited')):
      result = self.accept({**note(self.COMMAND, BOB), **changes})
      self.assertEqual(result['verdict'], 'fail', changes)
      self.assertIn(why, refused(result)[0])
    # what GitLab writes itself, e.g. the title of a commit
    self.assertEqual(self.accept(note(self.COMMAND, BOB, system=True))['acceptances']['refused_count'], 0)

  def test_others(self):
    """`others`: not who opened the merge request, nor another one with the commit"""
    mr = {**OURS, 'author': {'id': 2}}
    result = self.accept(session=gitlab([note(self.COMMAND, BOB)], mr=mr), accept='others')
    self.assertEqual(refused(result), ["someone who didn't open the merge request must accept it"])
    self.assertIn("can merge into the target branch and didn't open the merge request can accept it", render_text(result))
    self.assertEqual(self.accept(note(self.COMMAND, BOB), accept='others')['verdict'], 'pass')
    self.assertEqual(self.accept(session=gitlab([note(self.COMMAND, BOB)], mrs=[OURS, {**mr, 'iid': 8}]), accept='others')['verdict'], 'fail')

  def test_pages_and_many_strangers(self):
    strangers = [note(f'/qa accept psnr up to {i}%: x', {'login': f's{i}', 'id': 1000 + i, 'type': 'User'}, i, maxAccessLevelOfAuthor=None) for i in range(50)]
    session = gitlab()
    session.routes['POST', 'https://gitlab.example.com/api/graphql'] = Answers([notes(*strangers, after='next'), notes(note(self.COMMAND, BOB, 119))])
    session.routes.update({('GET', f'{GITLAB_PROJECT}/members/all/{1000 + i}'): 404 for i in range(50)})
    self.assertEqual(self.accept(session=session)['verdict'], 'pass')
    self.assertEqual([body['variables']['after'] for _, _, body in session.calls if body], [None, 'next'])
    self.assertLessEqual(sum('members' in url for _, url, _ in session.calls), gate_forges.MAX_PEOPLE)
    # a merge request with too many
    session.routes['POST', 'https://gitlab.example.com/api/graphql'] = notes(note(self.COMMAND, BOB), after='next')
    self.assertIn('too many to read', self.accept(session=session)['acceptances']['error'])

  def test_errors_accept_nothing(self):
    graphql = 'https://gitlab.example.com/api/graphql'
    for route, answer in ((('POST', graphql), 401), (('POST', graphql), {'errors': [{'message': "Field 'lastEditedBy' doesn't exist"}]}), (('POST', graphql), {'data': {'mergeRequest': None}}),
                          (('GET', f'{GITLAB_PROJECT}/members/all/2'), 403), (('GET', f'{GITLAB_PROJECT}/repository/branches/main'), 404), (('GET', f'{GITLAB_PROJECT}/repository/branches/main'), {}),
                          (('GET', f'{GITLAB_PROJECT}/merge_requests/7'), 404), (('GET', f'{GITLAB_PROJECT}/repository/commits/{SHA}/merge_requests'), 500)):
      session = gitlab([note(self.COMMAND, BOB)])
      session.routes[route] = answer
      result = self.accept(session=session)
      self.assertEqual((result['verdict'], statuses(result)), ('fail', ['fail']), route)
      self.assertIn("GitLab didn't say", result['acceptances']['error'])
      self.assertNotIn('glpat-', result['acceptances']['error'])

  def test_after_the_merge(self):
    """main's commit has what the merge request had, however it was merged"""
    main = {**GITLAB_PUSH, 'CI_COMMIT_BRANCH': 'main'}
    merged = {**OURS, 'state': 'merged', 'sha': 'a' * 40}
    for how in ({'merge_commit_sha': SHA}, {'squash_commit_sha': SHA}, {'sha': SHA}):
      self.assertEqual(self.accept(session=gitlab([note(self.COMMAND, BOB)], mr={**merged, **how}), env=main)['verdict'], 'pass', how)
      # the same commit, on another branch
      self.assertEqual(self.accept(session=gitlab([note(self.COMMAND, BOB)], mr={**merged, **how}), env=GITLAB_PUSH)['verdict'], 'fail', how)
    self.assertEqual(self.accept(session=gitlab([note(self.COMMAND, BOB)], mr={**merged, 'state': 'closed', 'sha': SHA}), env=main)['verdict'], 'fail')

  def test_pushes(self):
    # merge requests on top of this one have the commit too, they aren't about it
    other = {**OURS, 'id': 80, 'iid': 8, 'sha': REF_SHA}
    self.assertEqual(self.accept(session=gitlab([note(self.COMMAND, BOB)], mrs=[other, OURS]), env=GITLAB_PUSH)['acceptances']['pull_requests'], ['!7'])
    self.assertNotIn('acceptances', self.accept(session=gitlab(mrs=[]), env=GITLAB_PUSH))


class TestTheCommand(unittest.TestCase):
  """`qa gate --post-comment github`, with a server for QA-Board and GitHub"""
  qa_gate = QA_GATE

  def setUp(self):
    SET_UP(self)
    (self.dir / 'qaboard.yaml').write_text((self.dir / 'qaboard.yaml').read_text().replace('per_test_max_regression: 25%', 'per_test_max_regression: 5%'))
    from .test_gate import fixture_comparison
    self.server.responses = [(200, fixture_comparison())]
    self.server.pulls = [{'number': 12, 'state': 'open', 'user': ALICE, 'head': {'sha': SHA}}]
    self.server.routes['/collaborators/alice/permission'] = lambda query: (200, {'permission': 'write', 'user': ALICE})
    self.env = {'GITHUB_TOKEN': 'token', 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_API_URL': self.server.url, 'GITHUB_EVENT_NAME': 'push'}

  def test_from_red_to_green(self):
    process = self.qa_gate('--post-comment', 'github', '--post-status', 'github', '--junit', 'gate.xml', **self.env)
    self.assertEqual(process.returncode, 1, process.stderr)
    line = re.search(r'^/qa accept .*$', self.server.comments[0]['body'], re.M)[0]
    self.assertEqual(line, '/qa accept psnr [each test] up to 20% on 1 test: <why>')
    self.server.comments.append(comment(line.replace('<why>', 'the denoiser needs it'), id=200))
    process = self.qa_gate('--post-comment', 'github', '--post-status', 'github', '--junit', 'gate.xml', '--json', **self.env)
    self.assertEqual(process.returncode, 0, process.stderr)
    self.assertEqual(json.loads(process.stdout)['verdict'], 'pass')
    self.assertEqual([status['state'] for _, _, status in self.server.statuses], ['failure', 'success'])
    self.assertIn('1 regression accepted by alice', self.server.statuses[-1][2]['description'])
    self.assertIn('accepted up to 20% on 1 test by alice: the denoiser needs it', self.server.comments[0]['body'])
    self.assertIn('accepted up to 20%', (self.dir / 'gate.xml').read_text())
    # the rules are the same without the pull request
    self.assertEqual(self.qa_gate(**self.env).returncode, 1)

  def test_a_dry_run_reads_them(self):
    self.server.comments = [comment('/qa accept psnr [each test] up to 20% on 1 test: the denoiser', id=200)]
    process = self.qa_gate('--post-comment', 'github', qa_args=('--dryrun',), **self.env)
    self.assertEqual((process.returncode, self.server.commented), (0, []), process.stderr)

  def test_no_results(self):
    self.server.responses = [(404, {'error': 'unknown commit'})]
    process = self.qa_gate()
    self.assertEqual(process.returncode, 2)
    self.assertEqual(process.stdout, 'Quality gate: UNDECIDABLE\n\nkitefin/camera-isp c0ffee0000, batch CI\n  QA-Board has no results for c0ffee0000 in kitefin/camera-isp yet. '
                                     'Send some with `qa batch`, or wait for those that are coming with `qa gate --wait`\n')

  def test_allow_undecidable_posts_a_status_that_doesnt_block(self):
    self.server.responses = [(404, {'error': 'unknown commit'})]
    for options, code, state, says in (((), 2, 'error', 'undecidable: QA-Board has no results'), (('--allow-undecidable',), 0, 'success', 'Undecided, nothing was checked: QA-Board has no results')):
      self.server.statuses.clear()
      process = self.qa_gate('--post-status', 'github', '--post-comment', 'github', *options, **self.env)
      (_, _, status), = self.server.statuses
      self.assertEqual((process.returncode, status['state']), (code, state))
      self.assertTrue(status['description'].startswith(says), status)
      self.assertIn('### ⏳ Quality gate: undecidable', self.server.comments[0]['body'])

  def test_backtest_and_explain_ignore_them(self):
    """They're about the rules: neither reads the pull request"""
    from qaboard.gate import backtest as gate_backtest, explain as gate_explain
    for module in (gate_backtest, gate_explain):
      self.assertFalse([name for name in vars(module) if name in ('read_acceptances', 'apply_acceptances', 'gate_forges')])
    self.server.comments = [comment('/qa accept psnr [each test] up to 20% on 1 test: the denoiser', id=200)]
    # it also works without results
    self.server.responses = [(404, {'error': 'unknown commit'})]
    for level, says in ((None, None), ('others', "People who can write to the repository (GitLab: merge into the target branch), but not the pull request's author, can accept a regression with `/qa accept`"), ('never', 'Nobody can accept a regression')):
      path = self.dir / 'qaboard.yaml'
      config = yaml.safe_load(path.read_text())
      config['gate'].pop('accept', None)
      path.write_text(yaml.safe_dump({**config, 'gate': {**config['gate'], **({'accept': level} if level else {})}}))
      explained = self.qa_gate('--explain', **self.env).stdout
      self.assertEqual('/qa accept' in explained, level is not None, explained)
      self.assertIn(says or '', explained)


@unittest.skipUnless(shutil.which('jq') and shutil.which('bash'), 'needs jq and bash')
class TestTheWorkflow(unittest.TestCase):
  """website/snippets/ci/github-actions-accept.yml, that runs the gate again: its script, with a `gh` that answers from files"""
  def setUp(self):
    path = Path(__file__).resolve().parent.parent / 'website' / 'snippets' / 'ci' / 'github-actions-accept.yml'
    self.workflow = yaml.safe_load(path.read_text())
    self.step, = self.workflow['jobs']['rerun']['steps']
    self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
    gh = self.dir / 'gh'
    gh.write_text("""#!/bin/bash
set -e
echo "$@" >> calls
[ "$2" != --method ] || exit 0
[ "$1" = api ]; [ "$3" = --jq ]
jq -r --arg url "$2" '.[$url]' answers.json | jq -r "$4"
""")
    gh.chmod(0o755)
    (self.dir / 'sleep').write_text('#!/bin/bash\n')
    (self.dir / 'sleep').chmod(0o755)

  def rerun(self, comment='/qa accept psnr up to 5%: ok', permission='write', pull=None, runs=None, jobs=None):
    """The jobs that run again"""
    runs = [{'id': 7, 'event': 'push', 'run_number': 2, 'status': 'completed'}, {'id': 6, 'event': 'push', 'run_number': 1, 'status': 'completed'}] if runs is None else runs
    jobs = [{'id': 70, 'name': 'tests', 'conclusion': 'failure'}, {'id': 71, 'name': 'gate', 'conclusion': 'failure'}] if jobs is None else jobs
    (self.dir / 'calls').write_text('')
    (self.dir / 'answers.json').write_text(json.dumps({
      'repos/o/r/collaborators/alice/permission': {'permission': permission}, 'repos/o/r/pulls/12': pull or {'merged': False, 'head': {'sha': SHA}, 'merge_commit_sha': REF_SHA},
      **{f'repos/o/r/actions/workflows/qaboard.yml/runs?head_sha={sha}&per_page=100': {'workflow_runs': runs} for sha in (SHA, REF_SHA)},
      **{f'repos/o/r/actions/runs/{run}/jobs?per_page=100': {'jobs': jobs} for run in (6, 7, 8)}}))
    env = {'PATH': f"{self.dir}:{os.environ['PATH']}", 'GITHUB_SERVER_URL': 'https://github.com', 'WORKFLOW': self.step['env']['WORKFLOW'], 'GATE_JOB': self.step['env']['GATE_JOB'],
           'REPO': 'o/r', 'PULL': '12', 'LOGIN': 'alice', 'COMMENT': comment}
    process = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', self.step['run']], cwd=self.dir, env=env, capture_output=True, encoding='utf-8')
    self.assertEqual(process.returncode, 0, process.stderr)
    self.calls = (self.dir / 'calls').read_text().splitlines()
    return [call.split('/jobs/')[1] for call in self.calls if '--method' in call]

  def test_the_gate_runs_again_not_the_tests(self):
    self.assertEqual(self.rerun(), ['71/rerun'])
    self.assertEqual(self.rerun('Fine\r\n/qa accept psnr up to 5%: ok\r\n' + 'x' * 60_000), ['71/rerun'])
    # each event's latest
    both = [{'id': 7, 'event': 'push', 'run_number': 2, 'status': 'completed'}, {'id': 8, 'event': 'pull_request', 'run_number': 3, 'status': 'completed'}]
    self.assertEqual(len(self.rerun(runs=both)), 2)
    self.rerun(pull={'merged': True, 'head': {'sha': SHA}, 'merge_commit_sha': REF_SHA})
    self.assertTrue(any(REF_SHA in call for call in self.calls))

  def test_nothing_runs(self):
    for kwargs in ({'comment': 'try `/qa accept x`'}, {'comment': '/qa accepted'}, {'permission': 'read'}, {'permission': 'none'}, {'runs': []}, {'jobs': [{'id': 71, 'name': 'gate', 'conclusion': 'success'}]}):
      self.assertEqual(self.rerun(**kwargs), [], kwargs)

  def test_comments_are_never_code(self):
    self.rerun('/qa accept x $(touch pwned) `touch pwned` "; touch pwned; \'\ntouch pwned')
    self.assertFalse((self.dir / 'pwned').exists())
    # nor put in the script before the shell reads it
    self.assertNotIn('${{', self.step['run'])
    self.assertEqual(self.workflow['permissions'], {'actions': 'write', 'pull-requests': 'read'})
    self.assertFalse(any('uses' in step for step in self.workflow['jobs']['rerun']['steps']))


if __name__ == '__main__':
  unittest.main()
