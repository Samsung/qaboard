"""
How different runs' configurations are, to find a run's closest reference run.

It's a port of the web app's `config_distance` (webapp/src/configurations/tokens.js), so that `qa check-bit-accuracy
--reference-match closest` and the server's comparisons (backend/backend/compare.py) pick the reference run the
web app shows. Both are tested against the same cases, tests/fixtures/config-distance.json: change one, change the other.

A configuration is a list of items: strings ("base", "conf/night.yaml") or objects ({"gain": 4, "isp": {"awb": "auto"}}).
Each string is a setting, and so is each leaf of an object, keyed by its path ("isp.awb").
"""
import json
import math
import re
from decimal import Decimal
from dataclasses import dataclass
from typing import Any, TypeGuard
from collections.abc import Iterable, Mapping, Sequence


# ---------------------------------------------------------------------------- JavaScript's JSON

def _is_number(value) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool)

def js_number(value) -> str:
  """String(number) in JavaScript (Number::toString in ECMAScript): 1.0 is "1", 1.5e-05 is "0.000015", 1e21 is "1e+21" """
  if isinstance(value, int) and abs(value) < 1e21:
    return str(value)
  try:
    value = float(value)
  except OverflowError: # an integer that no float can be
    return 'null'
  if math.isnan(value) or math.isinf(value):
    return 'null' # like JSON.stringify
  if value == 0:
    return '0'
  # the shortest digits that round-trip, like JavaScript's: value = 0.digits * 10**n
  sign, digits_tuple, exponent = Decimal(repr(abs(value))).normalize().as_tuple()
  digits = ''.join(map(str, digits_tuple))
  k, n = len(digits), len(digits_tuple) + int(exponent)
  if k <= n <= 21:
    text = digits + '0' * (n - k)
  elif 0 < n <= 21:
    text = f'{digits[:n]}.{digits[n:]}'
  elif -6 < n <= 0:
    text = f"0.{'0' * -n}{digits}"
  else:
    text = f"{digits[0]}{'.' + digits[1:] if k > 1 else ''}e{'+' if n - 1 > 0 else '-'}{abs(n - 1)}"
  return f'-{text}' if value < 0 else text

def js_keys(value: dict) -> list:
  """The order of Object.keys(): integer-like keys first, in ascending order, then the others in insertion order"""
  integer_like = sorted((k for k in value if re.fullmatch(r'0|[1-9][0-9]*', str(k))), key=int)
  return [*integer_like, *(k for k in value if k not in integer_like)]

def js_stringify(value) -> str:
  """JSON.stringify(): no spaces, JavaScript's numbers and key order"""
  if isinstance(value, dict):
    return '{' + ','.join(f'{json.dumps(str(k), ensure_ascii=False)}:{js_stringify(value[k])}' for k in js_keys(value)) + '}'
  if isinstance(value, (list, tuple)):
    return '[' + ','.join(js_stringify(v) for v in value) + ']'
  if _is_number(value):
    return js_number(value)
  return json.dumps(value, ensure_ascii=False)


# ---------------------------------------------------------------------------- settings

# Some configuration keys are used and shown by viewers: they're not settings
HIDDEN_KEYS = ("badges", "roi", "auto_rois", "view", "input_region")

def _is_hidden(key, value) -> bool:
  # `view` is what a run asks the web app to show when it's a mapping: else it's a project's own parameter
  # and `input_region` is the region of its input a run is about (area_of): it says what ran on, not with which settings
  return key in HIDDEN_KEYS and (key != "view" or isinstance(value, dict)) and (key != INPUT_REGION or is_region(value))

@dataclass(frozen=True)
class Token:
  kind: str   # 'string' or 'param'
  id: str     # identifies the setting: the string, or the key of the parameter
  full: str   # identifies the setting and its value
  text: str   # the value, as JSON
  value: Any = None

def _string_token(text: str) -> Token:
  return Token('string', f's\0{text}', f's\0{text}', text)

def _param_token(key: str, value) -> Token:
  text = js_stringify(value)
  return Token('param', f'p\0{key}', f'p\0{key}\0{text}', text, value)

def _visit(value, path: str, tokens: list[Token]):
  # Lists of objects have a setting per leaf ("layers[0].type"), lists of values are one setting
  if isinstance(value, dict) and value:
    for key in js_keys(value):
      if not path and _is_hidden(key, value[key]):
        continue
      # which annotations its batch asked for (qaboard/run_annotations.py): one setting
      if not path and key == INPUT_ANNOTATIONS and isinstance(value[key], dict) and isinstance(value[key].get('sets'), list):
        tokens.append(_param_token(key, value[key]))
        continue
      _visit(value[key], f'{path}.{key}' if path else str(key), tokens)
  elif isinstance(value, list) and any(isinstance(v, dict) and v for v in value):
    for i, v in enumerate(value):
      _visit(v, f'{path}[{i}]', tokens)
  else:
    tokens.append(_param_token(path, value))

def config_tokens(configurations) -> list[Token]:
  """The settings of a configuration: a list of items, or a single object"""
  if configurations is None:
    return []
  if not isinstance(configurations, list):
    configurations = [configurations]
  tokens: list[Token] = []
  for c in configurations:
    if isinstance(c, dict):
      if c:
        _visit(c, '', tokens)
    else:
      tokens.append(_string_token(c if isinstance(c, str) else js_stringify(c)))
  return tokens


# ---------------------------------------------------------------------------- distances

# The same as string_separator in webapp/src/configurations/tokens.js, also how the web app cuts runs' names in parts
# to pair them (webapp/src/matching/names.js): change one, change the other
STRING_SEPARATOR = re.compile(r'''[\s/\\.,:;=_\-@|+()\[\]{}"']''')

def _at(s: str, i: int) -> str | None:
  return s[i] if 0 <= i < len(s) else None

def string_change(before: str, after: str, separator=STRING_SEPARATOR) -> dict[str, str]:
  """Where two strings differ, cut at separators: "conf/day.yaml" and "conf/night.yaml" => "conf/", "day", "night", ".yaml" """
  p = 0
  while p < len(before) and p < len(after) and before[p] == after[p]:
    p += 1
  s = 0
  while s < len(before) - p and s < len(after) - p and before[len(before) - 1 - s] == after[len(after) - 1 - s]:
    s += 1
  def in_word(left, right):
    return left is not None and right is not None and not separator.match(left) and not separator.match(right)
  while p > 0 and (in_word(_at(before, p - 1), _at(before, p)) or in_word(_at(after, p - 1), _at(after, p))):
    p -= 1
  b, a = len(before), len(after)
  while s > 0 and (in_word(_at(before, b - s - 1), _at(before, b - s)) or in_word(_at(after, a - s - 1), _at(after, a - s))):
    s -= 1
  return {'prefix': before[:p], 'before': before[p:b - s], 'after': after[p:a - s], 'suffix': before[b - s:]}

def string_distance(a: str, b: str) -> float:
  """How different two strings are, from 0 (equal) to 1"""
  if a == b:
    return 0
  n, m = len(a), len(b)
  if n == 0 or m == 0:
    return 1
  if n * m > 100_000:
    change = string_change(a, b)
    return 1 - (len(change['prefix']) + len(change['suffix'])) / max(n, m)
  row = list(range(m + 1))
  for i in range(1, n + 1):
    next_row = [i]
    for j in range(1, m + 1):
      next_row.append(min(row[j] + 1, next_row[j - 1] + 1, row[j - 1] + (0 if a[i - 1] == b[j - 1] else 1)))
    row = next_row
  return row[m] / max(n, m)

def _value_distance(a: Token, b: Token) -> float:
  """How different two values of a setting are, from 0 to 1: 3 is closer to 4 than to 100"""
  if _is_number(a.value) and _is_number(b.value):
    total = abs(a.value) + abs(b.value)
    return abs(a.value - b.value) / total if total else 0
  return string_distance(a.text, b.text)

def _only_in(tokens: Sequence[Token], other: Sequence[Token]) -> list[Token]:
  """The settings of `tokens` that `other` doesn't have (as a multiset)"""
  left: dict[str, int] = {}
  for t in other:
    left[t.full] = left.get(t.full, 0) + 1
  out = []
  for t in tokens:
    if left.get(t.full, 0) > 0:
      left[t.full] -= 1
    else:
      out.append(t)
  return out

def tokens_distance(a: Sequence[Token], b: Sequence[Token]) -> float:
  """
  How different two lists of settings are:
  - the integer part is the number of settings added, removed or changed. A changed value, or a string replaced by
    another, counts as one.
  - the fractional part breaks ties: how different the changed values are.
  """
  only_a, only_b = _only_in(a, b), _only_in(b, a)
  # the same settings, maybe in another order
  if not only_a and not only_b:
    return 0.5 if any(t.full != (b[i].full if i < len(b) else None) for i, t in enumerate(a)) else 0

  pair_distances: list[float] = []
  # changed values
  params_b = {t.id: t for t in only_b if t.kind == 'param'}
  keys_a = {t.id for t in only_a if t.kind == 'param'}
  changed = 0
  for t in only_a:
    other = params_b.get(t.id) if t.kind == 'param' else None
    if not other:
      continue
    changed += 1
    pair_distances.append(_value_distance(t, other))
    del params_b[t.id]
  # strings replaced by the most similar ones
  strings_a = [t.text for t in only_a if t.kind == 'string']
  strings_b = [t.text for t in only_b if t.kind == 'string']
  fewer, more = (strings_a, strings_b) if len(strings_a) <= len(strings_b) else (strings_b, strings_a)
  left = list(more)
  for s in fewer:
    best = 0
    for k, o in enumerate(left):
      if string_distance(s, o) < string_distance(s, left[best]):
        best = k
    pair_distances.append(string_distance(s, left[best]))
    left.pop(best)
  keys_b = {t.id for t in only_b if t.kind == 'param'}
  settings = len(more) + len(keys_a) + len(keys_b) - changed
  tie = sum(pair_distances) / len(pair_distances) if pair_distances else 1
  return settings + 0.9 * min(tie, 1)

def config_distance(configurations_a, configurations_b) -> float:
  """How different two configurations (or tuning parameters) are"""
  return tokens_distance(config_tokens(configurations_a), config_tokens(configurations_b))

def settings_key(value: Any) -> tuple:
  """
  The same for configurations (or tuning parameters) that are the same: config_distance() is 0, or their objects list their
  keys in another order. The order of the items counts, as the last ones usually win.
  """
  items = value if isinstance(value, list) else [value]
  return tuple(key for key in (tuple(sorted(token.full for token in config_tokens([item]))) for item in items if item is not None) if key)


# ---------------------------------------------------------------------------- runs about a region of their input

# The parameter that says which (run() reads RunContext.annotation, qaboard/run.py): a collection's member about a region (a crop), or an annotation of a batch with
# `one_run_per: annotation`
INPUT_REGION = 'input_region'
# The parameter with the annotations that the run's batch asked for (qaboard/run_annotations.py): {"sets": [...], "labels": [...]}
INPUT_ANNOTATIONS = 'input_annotations'
# What a region is, its `type`: a box in a picture, or some time of a sound or a video, maybe with a box
# (docs/design/annotations-editor.md). backend/backend/inputs/annotations.py checks what each has. A key that says less of the input than the
# others alone (an angle, a frame, a mask) comes with a new type: those that don't know it stop, instead of using too much of the input (knows_region)
REGION_TYPES = ('bbox', 'interval')
# seconds: 115 days, where floats still have the microseconds. Later times are refused (iterators.region_of, the server's clean_times)
MAX_TIME = 10_000_000

def is_box(value) -> TypeGuard[Mapping]:
  """{x, y, w, h}: where in the picture. Intervals can have one too"""
  return isinstance(value, Mapping) and all(_is_number(value.get(key)) for key in ('x', 'y', 'w', 'h'))

def is_interval(value) -> TypeGuard[Mapping]:
  """{type: 'interval', start, end}, in seconds, and maybe a box"""
  return isinstance(value, Mapping) and value.get('type') == 'interval' and _is_number(value.get('start')) and _is_number(value.get('end'))

def is_region(value) -> TypeGuard[Mapping]:
  """A box ({type?, x, y, w, h}) or an interval: else `input_region` is a project's own parameter"""
  return is_interval(value) or (is_box(value) and value.get('type') != 'interval')

def knows_region(value) -> bool:
  """Whether we know what the region is: a newer server can have other types, that say more than their box (REGION_TYPES)"""
  return isinstance(value, Mapping) and (value.get('type') or 'bbox') in REGION_TYPES

@dataclass(frozen=True)
class Area:
  """The region of its input a run is about"""
  box: tuple                    # its type, start and end if it has them, x, y, w, h, and 'not read' when the run ran on the whole input
  annotation: Any = None        # the id of the annotation, when the run says which it's about (`annotations`, qaboard/payloads.py)

def _box(region: Mapping) -> tuple:
  box = tuple(region[key] for key in ('x', 'y', 'w', 'h')) if is_box(region) else ()
  return ('interval', region['start'], region['end'], *box) if is_interval(region) else (region.get('type') or 'bbox', *box)

def _annotation(run: Mapping) -> Mapping | None:
  """The annotation whose region is the run's: a crop's run has one, and maybe the others that its batch gave it, after it"""
  data = run.get('data')
  said = data.get('annotations') if isinstance(data, Mapping) else None
  found = [a for a in said if isinstance(a, Mapping)] if isinstance(said, list) else []
  if len(found) > 1 or (found and is_region(found[0].get('region'))):
    box = _box(run['extra_parameters'][INPUT_REGION])
    found = [a for a in found if is_region(a.get('region')) and _box(a['region']) == box]
  return found[0] if found else None

def area_of(run: Mapping) -> Area | None:
  """The area a run (a dict like the API's) is about, None for the whole input. Like webapp/src/utils/runArea.js"""
  region = (run.get('extra_parameters') or {}).get(INPUT_REGION)
  if not is_region(region):
    return None
  # its code never read which region (region_use.py): its results are the whole input's, so not the same area's
  data = run.get('data')
  not_read = isinstance(data, Mapping) and data.get('region_not_read') is True
  return Area((*_box(region), 'not read') if not_read else _box(region), (_annotation(run) or {}).get('id'))

def area_rank(area: Area | None, reference: Area | None) -> int | None:
  """
  Whether a reference run on the same input can be compared with a run: 0 for the same annotation, even redrawn since, then 1 for
  the same box. Never another area, however close: None. Nor a whole input with a region of it. 0 for two whole inputs
  """
  if area is None or reference is None:
    return 0 if area is reference else None
  if area.annotation is not None and area.annotation == reference.annotation:
    return 0
  return 1 if area.box == reference.box else None

def is_redrawn(area: Area | None, reference: Area | None) -> bool:
  """Whether two runs about an annotation (area_rank 0) aren't about the same area: it was moved or resized, or one of them never read it"""
  return area is not None and reference is not None and area.box != reference.box

def regions_overlap(a: Mapping, b: Mapping) -> bool:
  """Whether two regions of an input have something in common. What one of them doesn't say (no box: the whole picture, no times: all of it) is no limit"""
  apart = lambda start, end, other_start, other_end: end <= other_start or other_end <= start  # noqa: E731
  if is_interval(a) and is_interval(b) and apart(a['start'], a['end'], b['start'], b['end']):
    return False
  return not (is_box(a) and is_box(b) and any(apart(a[x], a[x] + a[size], b[x], b[x] + b[size]) for x, size in (('x', 'w'), ('y', 'h'))))

def is_comparable(test: Mapping) -> bool:
  """
  Whether a run of a comparison (backend/backend/compare.py) and its reference run measured the same thing: about the same area, with the same annotations.
  Else their numbers aren't compared: they'd differ with the same code. Like compared_run in webapp/src/utils/annotationsChange.js
  """
  return not is_other_area(test) and test.get('annotations_changed') is None

def is_other_area(test: Mapping) -> bool:
  """Whether a run of a comparison goes with a reference run about another area: its annotation was redrawn since, or one of the two never read its region. Their numbers aren't compared"""
  return bool((test.get('reference_mismatch') or {}).get('region'))

def box_text(region: Mapping) -> str:
  """Its size and position: 256×128 at (120, 64)"""
  return f"{js_number(region['w'])}×{js_number(region['h'])} at ({js_number(region['x'])}, {js_number(region['y'])})"

def time_text(seconds: float) -> str:
  """0:12.4, 1:02:03.5: minutes, seconds to the millisecond, and hours when there are some. 1e+300 s for what can't be a time"""
  if not 0 <= seconds <= MAX_TIME:
    return f"{js_number(seconds)} s" # sent by an SDK that didn't refuse them
  ms = math.floor(seconds * 1000 + 0.5) # not round(): JavaScript's
  minutes, ms = divmod(ms, 60_000)
  hours, minutes = divmod(minutes, 60)
  text = f"{ms // 1000:02}.{ms % 1000:03}".rstrip('0').rstrip('.') if ms % 1000 else f"{ms // 1000:02}"
  return f"{hours}:{minutes:02}:{text}" if hours else f"{minutes}:{text}"

def interval_words(region: Mapping) -> str:
  """0:12.4–0:15"""
  return f"{time_text(region['start'])}–{time_text(region['end'])}"

def region_words(region: Mapping) -> str:
  """Where it is: 256×128 at (120, 64), 0:12.4–0:15, or 0:12.4–0:15, 256×128 at (120, 64)"""
  return ', '.join([*([interval_words(region)] if is_interval(region) else []), *([box_text(region)] if is_box(region) else [])])

def _own_label(run: Mapping) -> str | None:
  if area_of(run) is None:
    return None
  labels = (_annotation(run) or {}).get('labels')
  named = ', '.join(label for label in labels if isinstance(label, str) and label) if isinstance(labels, list) else ''
  return named or region_words(run['extra_parameters'][INPUT_REGION])

def area_label(run: Mapping) -> str | None:
  """
  What to call the region of its input a run is about, after the input's name: its annotation's labels ("flat-dark, sky"), else its
  time, size and position. None for the whole input. `area`: as the server says it for the runs of a comparison, see area_labels
  """
  area = run.get('area')
  return area if isinstance(area, str) and area else _own_label(run)

def area_labels(runs: Sequence[Mapping]) -> list[str | None]:
  """area_label() of each run. Two areas of an input that have the same labels are told apart by their time, size and position.
  Like the web app's (webapp/src/utils/runArea.js), both tested on tests/fixtures/area-labels.json"""
  labels = [_own_label(run) for run in runs]
  boxes: dict[tuple, set] = {}
  keys = [(run.get('test_input_database'), run.get('test_input_path'), label) for run, label in zip(runs, labels)]
  for run, key in zip(runs, keys):
    if (area := area_of(run)) is not None:
      boxes.setdefault(key, set()).add(area.box)
  return [f"{label} {region_words(run['extra_parameters'][INPUT_REGION])}" if label is not None and len(boxes[key]) > 1 else label
          for run, label, key in zip(runs, labels, keys)]

def with_area(name: str, run: Mapping) -> str:
  """street.png · flat-dark, sky"""
  label = area_label(run)
  return f"{name} · {label}" if label else name

def without_region(parameters: Any) -> Any:
  """A run's parameters, but which region of the input it's about: that isn't one of its settings"""
  if isinstance(parameters, Mapping) and is_region(parameters.get(INPUT_REGION)):
    return {key: value for key, value in parameters.items() if key != INPUT_REGION}
  return parameters


# ---------------------------------------------------------------------------- runs

def run_distance(run: dict, reference: dict) -> tuple[float, float, int]:
  """
  How different a reference run is from a run, to sort them like the web app (`matching_output` in webapp/src/matching/match.js):
  first by configurations, then by tuning parameters, then same platform first.
  Runs are dicts with `configurations`, `extra_parameters` and `platform`.
  """
  return (
    config_distance(reference.get('configurations'), run.get('configurations')),
    config_distance(reference.get('extra_parameters'), run.get('extra_parameters')),
    0 if reference.get('platform') == run.get('platform') else 1,
  )

def closest(run: dict, references: Iterable[dict]) -> list[dict]:
  """The references sorted from the closest to the run, ties in their order"""
  return sorted(references, key=lambda reference: run_distance(run, reference))
