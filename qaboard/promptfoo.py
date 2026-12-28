"""
promptfoo's results (`promptfoo eval -o results.json`) as runs: `qa upload results.json` makes a run per test, with its
conversations, and how it did as metrics. https://www.promptfoo.dev/docs/configuration/outputs/

A run is a test, by its description or its variables, for one provider and one prompt: those are configurations when the
file has several. With `--repeat`, the run has every repeat: the metrics are their means, e.g. pass_rate 0.8.

We don't convert the conversations: a run's transcript.json is its part of promptfoo's file, that the transcript viewer
reads like the whole file (webapp/src/viewers/transcript/parse.js), a sample per repeat.

Like qaboard/benchmarks.py: only the standard library and qaboard.metrics.
Docs: /docs/upload-results#promptfoo
"""
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from collections.abc import Iterable

from .metrics import Metric

# promptfoo's ResultFailureReason: 1 when an assertion failed, 2 when the test couldn't run
ERROR = 2
MAX_NAME_LENGTH = 80


@dataclass
class EvalRun:
  """A test of the file for one provider and prompt"""
  name: str
  configuration: dict[str, str]
  # the test's own `metadata`, that describes the run's input
  metadata: dict[str, Any]
  metrics: dict[str, Any]
  # its part of promptfoo's file
  transcript: dict[str, Any]
  # why it has no result: every repeat had an error
  error: str | None = None


def is_promptfoo(path: Path) -> bool:
  """Whether a file is what promptfoo writes, from its content: people name it as they like"""
  if path.suffix.lower() != '.json' or not path.is_file():
    return False
  with path.open('rb') as f:
    if b'"evalId"' not in f.read(4096):
      return False
  try:
    return bool(_rows(json.loads(path.read_text(encoding='utf-8'))))
  except ValueError:
    return False


def _rows(data: Any) -> list[dict[str, Any]]:
  results = data.get('results') if isinstance(data, dict) else None
  rows = results.get('results') if isinstance(results, dict) else None
  return [row for row in rows if isinstance(row, dict) and isinstance(row.get('testCase'), dict)] if isinstance(rows, list) else []


def _number(value: Any) -> float | None:
  return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _mean(values: Iterable[float | None]) -> float | None:
  known = [value for value in values if value is not None]
  return sum(known) / len(known) if known else None


def _short(text: str) -> str:
  text = ' '.join(text.split())
  return text if len(text) <= MAX_NAME_LENGTH else text[:MAX_NAME_LENGTH - 1].rstrip() + '…'


def _test_name(row: dict[str, Any]) -> str:
  """Its description, else its variables: the same from a commit to the next. "/" would make folders of inputs"""
  test = row['testCase']
  variables = row.get('vars') or test.get('vars') or {}
  name = test.get('description') or ', '.join(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in variables.values())
  return _short(str(name).replace('/', '-').replace('..', '.')) or f"test {row.get('testIdx', 0) + 1}"


def _provider_name(row: dict[str, Any]) -> str:
  provider = row.get('provider')
  return str((provider.get('label') or provider.get('id')) if isinstance(provider, dict) else provider)


def _prompt_names(rows: list[dict[str, Any]]) -> dict[str, str]:
  """
  {prompt's label: its name}. promptfoo's default label is the prompt's text, that changes from a commit to the next:
  those are "prompt 1", "prompt 2"... in the file's order, or their file's name.
  """
  labels = sorted({(row.get('promptIdx') or 0, _prompt_label(row)) for row in rows})
  names: dict[str, str] = {}
  for _, label in labels:
    if label in names:
      continue
    file = re.match(r'([^\s:]+\.\w+): ', label)
    is_text = len(label) > 40 or '\n' in label or '{{' in label
    names[label] = file.group(1) if file else f"prompt {len(names) + 1}" if is_text else label
  return names


def _prompt_label(row: dict[str, Any]) -> str:
  prompt = row.get('prompt')
  return str((prompt.get('label') or prompt.get('raw') or '') if isinstance(prompt, dict) else prompt or '')


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
  metadata = row['testCase'].get('metadata')
  # promptfoo's own keys start with _
  return {k: v for k, v in metadata.items() if not k.startswith('_')} if isinstance(metadata, dict) else {}


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
  answered = [row for row in rows if row.get('failureReason') != ERROR]
  tokens = lambda row: _number((row.get('tokenUsage') or {}).get('total'))  # noqa: E731
  latency = _mean(_number(row.get('latencyMs')) for row in answered)
  common: dict[str, Any] = dict(group='Evals', aggregation='average')
  values: dict[str, tuple[float | None, dict[str, Any]]] = {
    'pass_rate': (_mean(1.0 if row.get('success') else 0.0 for row in rows), dict(label='Pass rate', scale=100, suffix='%', smaller_is_better=False)),
    'score': (_mean(_number(row.get('score')) for row in rows), dict(label='Score', smaller_is_better=False)),
    'cost': (_mean(_number(row.get('cost')) for row in answered), dict(label='Cost', suffix=' $', smaller_is_better=True)),
    'latency': (None if latency is None else latency / 1000, dict(label='Latency', suffix=' s', smaller_is_better=True)),
    'tokens': (_mean(tokens(row) for row in answered), dict(label='Tokens', smaller_is_better=True)),
  }
  metrics: dict[str, Any] = {key: Metric(value, **common, **definition) for key, (value, definition) in values.items() if value is not None}
  # the assertions' `metric` names
  for name in dict.fromkeys(name for row in rows for name in (row.get('namedScores') or {})):
    key = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')
    value = _mean(_number((row.get('namedScores') or {}).get(name)) for row in rows)
    if key and value is not None:
      metrics[f'score_{key}' if key in metrics else key] = Metric(value, label=_short(name), smaller_is_better=False, group='Evals/Scores', aggregation='average')
  return metrics


def read_runs(path: Path) -> list[EvalRun]:
  """The tests of `promptfoo eval -o results.json`: one run each, per provider and prompt when there are several"""
  data = json.loads(path.read_text(encoding='utf-8'))
  rows = _rows(data)
  results = data['results']
  prompt_names = _prompt_names(rows)
  several_providers = len({_provider_name(row) for row in rows}) > 1
  # the repeats of a test have the same group (promptfoo before it wrote it: each repeat is a test)
  groups: dict[Any, dict[tuple[str, str], list[dict[str, Any]]]] = {}
  for row in rows:
    test = row.get('repeatGroupId') or f"test {row.get('testIdx')}"
    groups.setdefault(test, {}).setdefault((_provider_name(row), _prompt_label(row)), []).append(row)
  runs = []
  names: dict[str, int] = {}
  for tests in groups.values():
    name = _test_name(next(iter(tests.values()))[0])
    names[name] = names.get(name, 0) + 1
    if names[name] > 1:  # another test with the same description
      name = f"{name} #{names[name]}"
    for (provider, prompt), repeats in tests.items():
      configuration = {}
      if several_providers:
        configuration['provider'] = provider
      if len(prompt_names) > 1:
        configuration['prompt'] = prompt_names[prompt]
      errors = [str(row.get('error') or 'error') for row in repeats if row.get('failureReason') == ERROR]
      failed = len(errors) == len(repeats)
      runs.append(EvalRun(
        name=name, configuration=configuration, metadata=_metadata(repeats[0]), metrics={} if failed else _metrics(repeats),
        # not promptfoo's `config`: it's the whole eval's
        transcript={'evalId': data.get('evalId'), 'results': {'version': results.get('version'), 'timestamp': results.get('timestamp'), 'results': repeats}},
        error=errors[0] if failed else None,
      ))
  return runs
