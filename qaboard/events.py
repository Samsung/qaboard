"""
What happened during a run and when, e.g. a robot's collisions or its planner's errors: a line of JSON per event, in
`events.jsonl` or `<name>.events.jsonl`. This module reads such files and says which events are new, gone or in both runs.
Format: docs/design/recordings.md.

The web app reads and compares them the same way (webapp/src/viewers/events/events.js): both are tested on
tests/fixtures/events/. Projects can import this module: it uses only the standard library.
"""
import heapq
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

Event = Dict[str, Any]

# How bad, the worst first
SEVERITIES = ('error', 'warning', 'info')
NUMBERS = re.compile(r'[0-9]+(\.[0-9]+)*')
FILE_PATTERN = re.compile(r'(^|/)([^/]+\.)?events\.jsonl$', re.IGNORECASE)


def is_events(path: Union[str, Path]) -> bool:
  """Whether a file is named like events. Projects had files of that name for something else: parse_events says if it's ours"""
  return bool(FILE_PATTERN.search(Path(path).as_posix()))


def _is_number(value: Any) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_text(value: Any) -> bool:
  return isinstance(value, str) and value.strip() != ''


def _refuse(constant: str) -> None:
  raise ValueError(f"{constant} isn't JSON")  # Python reads NaN, browsers don't


def _parse_line(line: str) -> Optional[Event]:
  """A line's event, or None: only the fields we know, those of the wrong type left out"""
  try:
    data = json.loads(line, parse_constant=_refuse)
    if not isinstance(data, dict) or not _is_number(data.get('time')) or not _is_text(data.get('name')):
      return None
    severity = data['severity'].lower() if isinstance(data.get('severity'), str) else 'info'
    event: Event = {'time': data['time'], 'name': data['name'], 'severity': severity if severity in SEVERITIES else 'info'}
    if _is_text(data.get('text')):
      event['text'] = data['text']
    if _is_number(data.get('duration')) and data['duration'] > 0:
      event['duration'] = data['duration']
    if _is_number(data.get('count')) and data['count'] > 1 and data['count'] == int(data['count']):
      event['count'] = int(data['count'])
    return event
  except (ValueError, RecursionError, OverflowError):  # not JSON, or nested or large beyond reason
    return None


def parse_events(text: str) -> Optional[List[Event]]:
  """
  The file's events, by time: `time` (seconds since the start), `name`, `severity`, and `text`, `duration`, `count` when they
  are there. Other lines are skipped. None: no line is an event, it's another kind of file that has this name. An empty
  file is a run without events.
  """
  lines = [line for line in text.removeprefix('\ufeff').split('\n') if line.strip()]
  events = [event for event in map(_parse_line, lines) if event]
  if lines and not events:
    return None
  return sorted(events, key=lambda event: event['time'])


Compared = Tuple[List[Event], List[Event], List[Tuple[Event, Event]]]


def _pair_closest(new: Sequence[Event], ref: Sequence[Event]) -> Compared:
  """
  Pairs events closest in time first, until a side has none left. Sorted by time, the closest two are always next to each
  other: we look at neighbours only, and stay fast with thousands of them.
  """
  # a stable sort: at the same time, the new run's first
  nodes = sorted([*((event, True) for event in new), *((event, False) for event in ref)], key=lambda node: node[0]['time'])
  before, after = [i - 1 for i in range(len(nodes))], [i + 1 for i in range(len(nodes))]
  alone = [True] * len(nodes)
  heap: List[Tuple[float, int, int]] = []

  def add(left: int, right: int) -> None:
    if left >= 0 and right < len(nodes) and nodes[left][1] != nodes[right][1]:
      heapq.heappush(heap, (nodes[right][0]['time'] - nodes[left][0]['time'], left, right))

  for i in range(1, len(nodes)):
    add(i - 1, i)
  pairs = []
  while heap:
    _, left, right = heapq.heappop(heap)
    if not alone[left] or not alone[right]:
      continue
    alone[left] = alone[right] = False
    first, second = nodes[left][0], nodes[right][0]
    pairs.append((first, second) if nodes[left][1] else (second, first))
    left, right = before[left], after[right]
    if left >= 0:
      after[left] = right
    if right < len(nodes):
      before[right] = left
    add(left, right)
  return ([event for (event, is_new), left in zip(nodes, alone) if left and is_new],
          [event for (event, is_new), left in zip(nodes, alone) if left and not is_new], pairs)


def words_of(event: Event) -> str:
  """What an event says without its numbers, 3 or 3.2: which error it is"""
  return NUMBERS.sub('0', event.get('text', ''))


def is_changed(new: Event, ref: Event) -> bool:
  """
  Whether a pair is another error than the reference's: a collision with a person, not with a pallet. Their numbers can
  differ. A text only one has is a change. Warnings and infos never are.
  """
  return new['severity'] == 'error' and words_of(new) != words_of(ref)


def _pair(new: Sequence[Event], ref: Sequence[Event]) -> Compared:
  """Pairs events that say the same first, then what is left"""
  texts: Dict[str, Tuple[List[Event], List[Event]]] = {}
  for side, events in enumerate((new, ref)):
    for event in events:
      texts.setdefault(words_of(event), ([], []))[side].append(event)
  left_new: List[Event] = []
  left_ref: List[Event] = []
  pairs: List[Tuple[Event, Event]] = []
  for of_new, of_ref in texts.values():
    only_new, only_ref, both = _pair_closest(of_new, of_ref)
    left_new += only_new
    left_ref += only_ref
    pairs += both
  only_new, only_ref, both = _pair_closest(left_new, left_ref)
  return only_new, only_ref, pairs + both


def compare_events(new: Sequence[Event], ref: Sequence[Event]) -> Compared:
  """
  (new, gone, pairs of the new run's event and the reference's), each by time. Events of the same name and severity are
  paired: first those with the same text, numbers aside, then the others, the closest in time first. No limit on how far
  apart: a slower run doesn't make everything new. A pair can be another error: is_changed.
  """
  kinds: Dict[Tuple[str, str], Tuple[List[Event], List[Event]]] = {}
  for side, events in enumerate((new, ref)):
    for event in events:
      kinds.setdefault((event['severity'], event['name']), ([], []))[side].append(event)
  added: List[Event] = []
  gone: List[Event] = []
  pairs: List[Tuple[Event, Event]] = []
  for of_new, of_ref in kinds.values():
    only_new, only_ref, both = _pair(of_new, of_ref)
    added += only_new
    gone += only_ref
    pairs += both
  return (sorted(added, key=lambda event: event['time']), sorted(gone, key=lambda event: event['time']),
          sorted(pairs, key=lambda pair: pair[0]['time']))


def format_time(seconds: float) -> str:
  """00:12.4, 1:02:12.4: like format_time in webapp/src/viewers/events/events.js"""
  tenths = math.floor(abs(seconds) * 10 + 0.5)
  minutes, rest = divmod(tenths, 600)
  hours, minutes = divmod(minutes, 60)
  return ('-' if seconds < 0 and tenths else '') + (f"{hours}:" if hours else '') + f"{minutes:02}:{rest // 10:02}.{rest % 10}"
