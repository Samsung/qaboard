"""
`qa gate --junit gate.xml`: the gate's checks as a JUnit report, for the pages GitLab, Jenkins, Azure DevOps... make of them on pull requests.

A test suite per label, a test case per check: failed with its message and the runs to open, skipped when it can't be checked or has
nothing to compare with. Warnings pass, with what they say as their output, and so do regressions that people accepted.
CIs find a test in earlier reports by its class and name, to say which ones are new failures: names have no value, limit or run.
Text goes in the elements' content: GitLab doesn't show the `message` attribute.
"""
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from .gate_config import section_label
from .gate_report import accepted_text, by_status, check_label, check_limit, describe_check, details_lines, undecidable_reasons

# What XML 1.0 can't have, even escaped
NOT_XML = re.compile('[^\\t\\n\\r\\x20-\\ud7ff\\ue000-\\ufffd\\U00010000-\\U0010ffff]')


def clean(text: Any) -> str:
  return NOT_XML.sub('�', str(text))


def runs_to_open(check: dict[str, Any], run_url: Callable[[dict[str, Any]], str | None]) -> list[str]:
  """The runs a check names, with their links"""
  lists = [check.get(key) for key in ('worst_tests', 'over_limit_tests', 'failed_tests', 'missed_tests', 'differing_tests')]
  lists += [(check.get(key) or {}).get('tests') for key in ('lost_values', 'diverged')]
  named = [test for tests in lists for test in tests or []]
  links = {test['test']: url for test in named if (url := run_url(test))}
  return [f"{test}: {url}" for test, url in links.items()]


def case_names(checks: list[dict[str, Any]]) -> list[str]:
  """`psnr, median [perf]`. With the limit for rules that only it tells apart"""
  names = [check_label({k: v for k, v in check.items() if k != 'worst'}) for check in checks]
  named: list[str] = []
  for name, check in zip(names, checks):
    if names.count(name) > 1:
      name = f"{name}, {check_limit(check)}"
    same = sum(other == name or other.startswith(f"{name} (") for other in named)
    named.append(f"{name} ({same + 1})" if same else name)
  return named


def junit_report(result: dict[str, Any], qaboard_url: str = '') -> bytes:
  """The report of `run_gate`'s result"""
  suites = ET.Element('testsuites', name='qa gate')
  totals = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
  for batch in result['batches']:
    label = 'ci' if section_label(batch['batch']) == 'default' else batch['batch']
    commit = str((batch.get('commit') or {}).get('id') or result.get('commit') or '')
    def run_url(test: dict[str, Any]) -> str | None:
      from .results import run_filter
      which = run_filter(test.get('id'), test.get('public_id'))
      if not which:
        return None
      query = urlencode({'batch': batch['batch'], 'filter': which})
      return f"{qaboard_url}/{quote(str(result.get('project')), safe='/')}/commit/{commit}?{query}"

    suite = ET.SubElement(suites, 'testsuite', name=clean(f"qa gate, {label}"))
    counts = dict.fromkeys(totals, 0)
    def case(name: str) -> ET.Element:
      counts['tests'] += 1
      return ET.SubElement(suite, 'testcase', classname=clean(f"qa-gate.{label}"), name=clean(name), time='0')
    if batch.get('url'):
      ET.SubElement(ET.SubElement(suite, 'properties'), 'property', name='metrics diff', value=clean(batch['url']))
    checks = by_status(batch['checks'])
    for name, check in zip(case_names(checks), checks):
      element = case(name)
      message = describe_check(check)
      more = [*details_lines({'checks': [check]}), *runs_to_open(check, run_url)]
      if batch.get('url'):
        more.append(f"Metrics diff: {batch['url']}")
      if check['status'] == 'fail' and batch['verdict'] == 'undecidable':
        # Some runs are still to come: a red report next to a verdict that isn't `fail` would be read as one
        counts['skipped'] += 1
        ET.SubElement(element, 'skipped', message=clean(f"undecidable, so far: {message}"))
      elif check['status'] == 'fail':
        counts['failures'] += 1
        ET.SubElement(element, 'failure', message=clean(message), type=check['kind']).text = clean('\n'.join([message, *more]))
      elif check['status'] in ('skip', 'unknown'):
        counts['skipped'] += 1
        ET.SubElement(element, 'skipped', message=clean(message))
      elif check['status'] == 'warn':
        ET.SubElement(element, 'system-out').text = clean('\n'.join([f"Warning: {message}", *more]))
      elif check['status'] == 'accepted':
        accepted = [f"{message}, {accepted_text(check)}", *([check['accepted']['url']] if check['accepted']['url'] else [])]
        ET.SubElement(element, 'system-out').text = clean('\n'.join([*accepted, *more]))
    # e.g. no results: a report without tests would look like nothing was checked
    if batch['verdict'] == 'undecidable' and not any(check['status'] == 'unknown' for check in checks):
      counts['skipped'] += 1
      reasons = ' '.join(undecidable_reasons(batch)) or 'the reference or the runs are missing'
      ET.SubElement(case('the results to check'), 'skipped', message=clean(f"undecidable: {reasons}"))
    for key, count in counts.items():
      suite.set(key, str(count))
      totals[key] += count
  for key, count in totals.items():
    # the schema that Jenkins checks reports with has no `skipped` there
    if key != 'skipped':
      suites.set(key, str(count))
  return to_bytes(suites)


def config_error_report(message: str) -> bytes:
  """When the gate's configuration can't be read, the CI's page says it too"""
  suites = ET.Element('testsuites', name='qa gate', tests='1', failures='1', errors='0')
  suite = ET.SubElement(suites, 'testsuite', name='qa gate', tests='1', failures='1', errors='0', skipped='0')
  case = ET.SubElement(suite, 'testcase', classname='qa-gate', name='gate: in qaboard.yaml', time='0')
  ET.SubElement(case, 'failure', message=clean(message), type='configuration').text = clean(message)
  return to_bytes(suites)


def to_bytes(root: ET.Element) -> bytes:
  ET.indent(root)
  return ET.tostring(root, encoding='utf-8', xml_declaration=True) + b'\n'


def write_junit(path: str | Path, report: bytes) -> str | None:
  """Returns why it can't be written, None when it was"""
  try:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(report)
  except OSError as e:
    return f"Could not write the JUnit report {path}: {e.strerror or e}"
  return None
