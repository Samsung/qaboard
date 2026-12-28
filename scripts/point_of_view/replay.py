"""The API's answers of a recorded case, for qaboard/evidence/answers.py: no server"""
import json
from pathlib import Path
from typing import Any, Dict, Optional

from qaboard.evidence import answers as evidence
from qaboard.point_of_view.facts import Facts, facts_of

CASES = Path(__file__).parent / 'cases'


class ReplayApi(evidence.Api):
  in_checkout = False

  def __init__(self, case: Dict[str, Any]):
    super().__init__('http://qaboard.test', 'no-token')
    self.case = case

  def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
    if path.endswith('/compare'):
      return self.case['compare']
    if path == 'project':
      return self.case['metrics']
    if path.startswith('commit/'):
      return {'batches': {self.case['compare']['reference']['batch']: {'outputs': self.case['reference_outputs']}}}
    return {}


def case_names():
  return sorted(p.stem for p in CASES.glob('*.json'))


def facts_of_case(name: str) -> Facts:
  case = json.loads((CASES / f'{name}.json').read_text())
  return facts_of(ReplayApi(case), evidence.Selection(project=case['project'], commit=case['commit'], label=case.get('label', 'default')))
