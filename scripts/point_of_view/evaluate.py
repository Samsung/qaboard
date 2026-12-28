#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["qaboard", "pyyaml>=6"]
#
# [tool.uv.sources]
# qaboard = { path = "../../", editable = true }
# ///
"""
Does the commit page's glance name what matters? On the cases of cases/ (recorded from real runs of the stories in examples/, or
constructed), against the answers written in cases/expected.yaml. Regular expressions judge the texts: read them too.

  uv run scripts/point_of_view/evaluate.py
  uv run scripts/point_of_view/evaluate.py --write    # also keeps what it says for the web app's tests: it must say the same
"""
import json
import re
import sys

import yaml

from qaboard.point_of_view.rules import view_of
from replay import CASES, case_names, facts_of_case

# what the rules say of each case, in Python and in the web app (webapp/src/pointOfView)
ANSWERS = CASES.parent.parent.parent / 'tests' / 'fixtures' / 'point-of-view.json'
EXPECTED = yaml.safe_load((CASES / 'expected.yaml').read_text())


def judge(name, facts, view):
  """(what it doesn't say, what it says that's false)"""
  expected = EXPECTED[name]
  said = f"{f'{facts.failed} failed. ' if facts.failed else ''}{view.failures} {view.text}"
  missing = [p for p in expected['names'] if not re.search(p, said, re.IGNORECASE)]
  if view.tone not in expected['tone']:
    missing.append(f"tone {view.tone}")
  run = facts.run(view.start) if view.start else None
  if expected.get('start') and not (run and re.search(expected['start'], run.name)):
    missing.append("the right run to start with")
  return missing, [p for p in expected.get('false', []) if re.search(p, said, re.IGNORECASE)]


def answer(name):
  facts = facts_of_case(name)
  view = view_of(facts)
  start = facts.run(view.start) if view.start else None
  return {'tone': view.tone, 'text': view.text, 'failures': view.failures, 'details': view.details, 'start': start and {'name': start.name, 'what': start.what}}


def main():
  if '--write' in sys.argv:
    ANSWERS.write_text(json.dumps({name: answer(name) for name in case_names()}, indent=1, ensure_ascii=False) + '\n')
  for title, held_out in (('Cases the rules were written with', False), ('Held out', True)):
    names = [n for n in case_names() if bool(EXPECTED[n].get('held_out')) == held_out]
    named = false_ = 0
    print(f"\n{title}")
    for name in names:
      facts = facts_of_case(name)
      view = view_of(facts)
      missing, false = judge(name, facts, view)
      named, false_ = named + (not missing), false_ + bool(false)
      print(f"  {'ok ' if not missing and not false else '-> '} {name} [{view.tone}] {f'({facts.failed} failed) ' if facts.failed else ''}{view.failures} {view.text}"
            + (f"\n       doesn't say {missing}" if missing else '') + (f"\n       FALSE: {false}" if false else ''))
    print(f"  names what matters: {named}/{len(names)}, says something false: {false_}/{len(names)}")


if __name__ == '__main__':
  main()
