"""
`/qa accept latency_p99 up to 3.2%: <why>`, in a comment on the pull request: people accept a regression that they want.
Design, and why each rule: docs/rfcs/gate-accept.md.

What is said and decided, without the network: how checks are named (check_names), the line that accepts a result (proposal), the
commands in comments (find_commands), and which of them count (apply_acceptances). gate_forges.py reads the comments and says who can write.

All of this comes from people we don't trust: comments are anyone's, and the names of metrics, their units and scales are the commit's.
- In doubt, nothing is accepted: comments that can't be read, edited, from apps, in quotes, names that two checks have...
- The limit is in the command, as numbers that are read exactly. They're rounded up when we write them, never when we read them.
- A check's name says all that it checks: a commit that changes its rule can't use what was accepted for another one.
"""
import json
import math
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from difflib import get_close_matches
from fractions import Fraction
from typing import Any

from .gate_config import ABSOLUTE_KINDS, ACCEPT, CHANGE_KINDS, EPSILON, FLOOR_KINDS, PER_TEST_KINDS, GateConfig, section_label
from .gate_report import format_percent, plural

# ---------------------------------------------------------------------------------------------------------------- names

# The checks that aren't about a metric. Metrics with those names are quoted: see quoted_name
COUNT_NAMES = {'max_failed_runs': 'failed runs', 'max_missed_runs': 'missed runs', 'max_missing_tests': 'missing tests', 'require_bit_accuracy': 'bit accuracy'}
# What needs no quotes: words that can't be taken for something else in a command, nor hide what they are
WORDS = r'[A-Za-z0-9_./%+=*?-]+(?: [A-Za-z0-9_./%+=*?-]+)*'
KEYWORDS = re.compile(r'\b(?:up|down) to\b|\bor\b', re.IGNORECASE)
QUOTED = r'"(?:[^"\\]|\\.)*"'
MAX_NAME_LENGTH = 400


def is_hidden(char: str) -> bool:
  """Characters that don't show, or that change how the others do: controls, directions of text, unusual spaces..."""
  category = unicodedata.category(char)
  return category in ('Cc', 'Cf', 'Cs', 'Co', 'Cn', 'Zl', 'Zp') or (category == 'Zs' and char != ' ')


def quoted_name(text: str) -> str:
  """
  A name as commands write it: `latency_p99`, or a JSON string when it's more than simple words: `"mAP@[.5:.95]"`. What
  could change what people read when they copy it, or do something in their comment, is escaped: hidden characters, mentions,
  HTML, links.
  """
  if re.fullmatch(WORDS, text) and not KEYWORDS.search(text) and text not in COUNT_NAMES.values():
    return text
  quoted = []
  for i, char in enumerate(text):
    before, after = text[i - 1:i] if i else '', text[i + 1:i + 2] or ' '
    is_markup = (char == '@' and not before.isalnum() and after.isalnum()) or (char == ']' and after in '([') or (char == '<' and (after.isalpha() or after in '/!?'))
    if is_hidden(char) or is_markup:
      units = char.encode('utf-16-be', 'surrogatepass')
      quoted += [f"\\u{int.from_bytes(units[at:at + 2], 'big'):04x}" for at in range(0, len(units), 2)]
    else:
      quoted.append(f"\\{char}" if char in '"\\' else char)
  return f'"{"".join(quoted)}"'


def where_qualifiers(label: str, subproject: str) -> list[str]:
  """The gates of other labels and subprojects read the same comments: what's accepted for one isn't for the others"""
  return [*([f"label {quoted_name(label)}"] if section_label(label) != 'default' else []), *([f"subproject {quoted_name(subproject)}"] if subproject else [])]


def needs_reference(check: Mapping[str, Any]) -> bool:
  return check['kind'] not in ABSOLUTE_KINDS and check['kind'] not in ('max_failed_runs', 'max_missed_runs')


def check_qualifiers(check: Mapping[str, Any], label: str, subproject: str, chosen_reference: str | None = None) -> list[str]:
  """
  What a check's name says besides its metric, when it isn't the usual: `each test`, `p99`, `platform jetson-*`, `vs last-release`,
  `project rule`. All that makes it another check is there, so that names don't depend on the other rules, nor on results.
  `chosen_reference`: what the commit is compared with, when its qaboard.yaml says something else than the project's reference branch.
  5% worse than main isn't 5% worse than a bad commit.
  """
  kind, aggregate = check['kind'], check.get('aggregate') or 'median'
  names = lambda values: ' or '.join(quoted_name(str(value)) for value in values)
  qualifiers = []
  if kind in PER_TEST_KINDS:
    qualifiers.append('each test')
  elif kind not in COUNT_NAMES and aggregate != 'median':
    # not to be confused with limits: a `max` on the lowest value is [min of runs, max]
    qualifiers.append(f"{aggregate} of runs" if aggregate in ('min', 'max') else aggregate)
  if kind in CHANGE_KINDS:
    qualifiers.append('change')
  elif kind in ABSOLUTE_KINDS:
    qualifiers.append('min' if kind in FLOOR_KINDS else 'max')
  qualifiers += [f"{scope} {names(check[scope])}" for scope in ('batch', 'input', 'configuration', 'platform') if check.get(scope)]
  if check.get('scope_label'):
    qualifiers.append(f"for the label {names(check['scope_label'])}")
  if reference := check.get('reference') or (chosen_reference if needs_reference(check) else None):
    qualifiers.append(f"vs {names([reference])}")
  if check.get('source') == 'project':
    qualifiers.append('project rule')
  return qualifiers + where_qualifiers(label, subproject)


def with_qualifiers(name: str, qualifiers: list[str]) -> str:
  return f"{name} [{', '.join(qualifiers)}]" if qualifiers else name


@dataclass(eq=False)
class NamedCheck:
  check: dict[str, Any]
  batch: dict[str, Any]
  name: str
  # without its limit, for the rules that only their limit tells apart
  short_name: str


def limit_name(check: Mapping[str, Any]) -> str:
  """The limit of the rule, and how many tests may be over: `1%`, `1% on 2 tests`, `1% on 5% of tests`"""
  limit, allowed = check.get('limit'), check.get('allowed_tests')
  if not isinstance(limit, (int, float)):
    text = str(limit)
  elif is_relative(check):
    text = format_percent(limit)
  else:
    # once checked, limits are as runs return the metric: `unit` says that the rule has another one
    text = f"{limit * abs(scale_of(check)) if check.get('unit') else limit:.6g} {check.get('unit') or ''}".strip()
  return f"{text} on {f'{allowed} of tests' if isinstance(allowed, str) else plural(allowed, 'test')}" if allowed else text


def check_names(result: Mapping[str, Any], subproject: str = '') -> list[NamedCheck]:
  """
  The checks that can fail the gate, with their names. Rules on the same thing, like 5% and 1 dB, have their limit in
  their names. Those that still have the same name are the same rule twice: no command can say which one it's about.
  """
  named = []
  for batch in result['batches']:
    for check in batch['checks']:
      if check.get('on_fail') == 'warn' or not (check['kind'] in COUNT_NAMES or check.get('metric')):
        continue
      name = COUNT_NAMES.get(check['kind']) or quoted_name(str(check['metric']))
      qualifiers = check_qualifiers(check, str(batch['batch']), subproject, batch.get('chosen_reference'))
      named.append((check, batch, name, qualifiers))
  short_names = [with_qualifiers(name, qualifiers) for _, _, name, qualifiers in named]
  return [NamedCheck(check, batch, with_qualifiers(name, [*qualifiers, f"limit {quoted_name(limit_name(check))}"]) if short_names.count(short) > 1 else short, short)
          for (check, batch, name, qualifiers), short in zip(named, short_names)]


# --------------------------------------------------------------------------------------------------------------- limits

# Not more digits than we could write: `1e999999999` would take all the memory. No `nan`, `inf`, nor other alphabets' digits
NUMBER = r'-?[0-9]{1,30}(?:\.[0-9]{1,30})?(?:[eE][+-]?[0-9]{1,3})?'
COUNT = r'[0-9]{1,9}'
# Units come from the commit too. When they could be taken for something else, limits are numbers like those runs return
UNIT = re.compile(r"[^\W\d_][^\s:;,\"'`()\[\]<>{}@#*\\|&_-]{0,15}|[%°$€£¥‰]")
PER_TEST_CHANGES = tuple(kind for kind in CHANGE_KINDS if kind in PER_TEST_KINDS)
NOUNS = {'max_failed_runs': 'run', 'max_missed_runs': 'run', 'max_missing_tests': 'test', 'require_bit_accuracy': 'run'}


class CannotAccept(ValueError):
  """Why nothing can accept a check, or why a command isn't an acceptance. For people"""


def is_relative(check: Mapping[str, Any]) -> bool:
  """Whether the check limits a change relative to the reference, `5%`"""
  return check['kind'] not in ABSOLUTE_KINDS and check['kind'] not in COUNT_NAMES and not check.get('absolute')


def scale_of(check: Mapping[str, Any]) -> float:
  return check.get('scale') or 1


def unit_of(check: Mapping[str, Any]) -> str:
  """The unit of the metric's values, or of their changes: percentages change by `pts`. '' when it has none that we can write"""
  suffix = str(check.get('suffix') or '').strip()
  if suffix == '%' and check['kind'] not in ABSOLUTE_KINDS:
    return 'pts'
  return suffix if UNIT.fullmatch(suffix) and not any(is_hidden(char) for char in suffix) else ''


def in_scale(check: Mapping[str, Any]) -> bool:
  """
  Whether the values shown aren't those that runs return: `3.2 ms` is 0.0032. Limits then have both, `3.2 ms (0.0032)`: a later
  commit could change the scale, and 3.2 ms would be 3.2 s.
  """
  return bool(unit_of(check)) and scale_of(check) != 1


def is_down(check: Mapping[str, Any]) -> bool:
  """For limits on values, whether the worse ones are lower, as they're shown"""
  return (check['kind'] in FLOOR_KINDS) != (in_scale(check) and scale_of(check) < 0)


def counts_tests(check: Mapping[str, Any]) -> bool:
  """Limits that say how many tests may be over: those on each test, and a `max` on the highest value, that is one"""
  return check['kind'] in PER_TEST_KINDS or (check['kind'] in ('min', 'max') and check.get('aggregate') == check['kind'])


def nearly(value: Fraction, up: bool = True) -> Fraction:
  """The value without the noise of floating point numbers, like for the gate's limits: 3.2000000000001 is 3.2"""
  return value - abs(value) * Fraction(EPSILON) if up else value + abs(value) * Fraction(EPSILON)


def write_number(value: Fraction, up: bool = True, digits: int = 4, decimals: int = 0) -> str:
  """
  The value in decimal, rounded up (or down) to its first `digits`, and at least to `decimals`: once read back, it's never less
  than the value (or more).
  """
  if not value:
    return '0'
  size = abs(value)
  exponent = math.floor(math.log10(size.numerator) - math.log10(size.denominator))
  # close to powers of 10, floating point numbers can be wrong by one
  exponent += 1 if size >= Fraction(10) ** (exponent + 1) else -1 if size < Fraction(10) ** exponent else 0
  is_scientific = not -5 <= exponent < 15
  places = digits - 1 - exponent if is_scientific else max(digits - 1 - exponent, decimals)
  rounded = (math.ceil if up else math.floor)(value * Fraction(10) ** places)
  sign, figures = '-' if rounded < 0 else '', str(abs(rounded))
  if is_scientific:
    exponent = len(figures) - 1 - places
    figures = figures.rstrip('0')
    return f"{sign}{figures[0]}{'.' if len(figures) > 1 else ''}{figures[1:]}e{exponent:+03d}"
  if places <= 0:
    return f"{sign}{figures}{'0' * -places}"
  figures = figures.rjust(places + 1, '0')
  return f"{sign}{figures[:-places]}.{figures[-places:]}".rstrip('0').rstrip('.')


@dataclass
class Limit:
  """How bad a check's result is, or what a command accepts: the parts that aren't None"""
  # percentages of the reference
  percent: Fraction | None = None
  # as shown, and as runs return it when that's something else (in_scale)
  amount: Fraction | None = None
  raw: Fraction | None = None
  # how much it moved from references of 0: there's no percentage of them
  from_zero: Fraction | None = None
  from_zero_raw: Fraction | None = None
  # how many tests are over the limit, how many runs or tests a check counts, how many runs lost their value
  tests: int | None = None
  count: int | None = None
  lost: int | None = None
  # limits on changes both ways: each way has its own, as numbers are returned
  lower: 'Limit | None' = None
  higher: 'Limit | None' = None


def limit_needed(check: Mapping[str, Any]) -> Limit:
  """What accepts a check that failed must cover all of this. Raises CannotAccept"""
  kind = check['kind']
  def number(value: Any) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
      raise CannotAccept("there's no number to compare with a limit")
    return Fraction(value)
  if kind in COUNT_NAMES:
    count = check.get('new')
    if kind == 'require_bit_accuracy':
      if check.get('unavailable') or not check.get('checked') or (check.get('strict') and 'missing_files' not in check):
        raise CannotAccept("some runs can't be compared: nothing says how many differ")
      count = check.get('differing', check.get('mismatched'))
    return Limit(count=int(number(count)))

  # limits on values don't fail for lost values, but for the runs that diverged
  gone = check.get('diverged' if kind in ABSOLUTE_KINDS else 'lost_values')
  need = Limit(lost=gone['count'] if gone else None)
  if gone and not check.get('limit_exceeded', check['status'] == 'fail'):
    return need
  if check.get('message'):
    # no values, no metric with this name, no geometric mean: nothing measures it
    raise CannotAccept(f"there's nothing to put a limit on: {check['message']}")

  def amounts(raw: Fraction) -> tuple[Fraction, Fraction | None]:
    if not in_scale(check):
      return raw, None
    scale = number(scale_of(check))
    return raw * (scale if kind in ABSOLUTE_KINDS else abs(scale)), raw
  if kind in PER_TEST_CHANGES:
    ways = check.get('over_limit_ways') or {}
    if not ways:
      raise CannotAccept("nothing says which way the tests moved")
    for way, moved in ways.items():
      limit = Limit(tests=int(number(moved['count'])))
      if 'delta' in moved:
        limit.amount, limit.raw = amounts(number(moved['delta']))
      if 'change' in moved:
        limit.percent = number(moved['change']) * 100
      if 'from_zero' in moved:
        limit.from_zero, limit.from_zero_raw = amounts(number(moved['from_zero']))
      setattr(need, way, limit)
    return need
  if kind in CHANGE_KINDS:
    moved, limit = check.get('delta' if check.get('absolute') else 'change'), Limit()
    if moved is None and check.get('ref') == 0:
      size = number(check.get('new'))
      limit.from_zero, limit.from_zero_raw = amounts(abs(size))
    else:
      size = number(moved)
      if check.get('absolute'):
        limit.amount, limit.raw = amounts(abs(size))
      else:
        limit.percent = abs(size) * 100
    setattr(need, 'lower' if size < 0 else 'higher', limit)
    return need
  if counts_tests(check):
    need.tests = int(number(check.get('over_limit')))
  if kind in ABSOLUTE_KINDS:
    need.amount, need.raw = amounts(number(check.get('new')))
    return need
  moved = check.get('regression')
  if check.get('absolute'):
    need.amount, need.raw = amounts(abs(number(moved)))
  elif moved is not None and not math.isinf(moved):
    need.percent = abs(number(moved)) * 100
  elif kind in PER_TEST_KINDS:
    # the tests over the limit: how much they moved from 0, and the worst of the others
    from_zero = check.get('from_zero') or {}
    need.from_zero, need.from_zero_raw = amounts(abs(number(from_zero.get('delta'))))
    if from_zero.get('others') is not None:
      need.percent = abs(number(from_zero['others'])) * 100
  elif check.get('ref') == 0:
    need.from_zero, need.from_zero_raw = amounts(abs(number(check.get('new'))))
  else:
    raise CannotAccept("there's no number to compare with a limit")
  return need


def write_limit(check: Mapping[str, Any]) -> str:
  """The limit that accepts a check's result, and nothing worse: `up to 12% on 3 tests and 2 lost values`. Raises CannotAccept"""
  need, parts, unit = limit_needed(check), [], unit_of(check)
  values = check['kind'] in ABSOLUTE_KINDS
  up, raw_up = not (values and is_down(check)), check['kind'] not in FLOOR_KINDS
  def amount(shown: Fraction, raw: Fraction | None) -> str:
    text = f"{write_number(nearly(shown, up), up)}{'' if unit == '%' or not unit else ' '}{unit}"
    return text if raw is None else f"{text} ({write_number(nearly(raw, raw_up), raw_up)})"
  if need.count is not None:
    parts.append(plural(need.count, NOUNS[check['kind']]))
  for limit, way in ((need, ''), (need.lower, ' lower'), (need.higher, ' higher')):
    if limit is None:
      continue
    if limit.percent is not None:
      parts.append(f"{write_number(nearly(limit.percent), digits=2, decimals=1)}%{way}")
    if limit.amount is not None:
      parts.append(f"{amount(limit.amount, limit.raw)}{way}")
    if limit.from_zero is not None:
      parts.append(f"{amount(limit.from_zero, limit.from_zero_raw)}{way} from 0")
    if limit.tests is not None:
      parts[-1] += f" on {plural(limit.tests, 'test')}"
  if need.lost is not None:
    parts.append(plural(need.lost, 'lost value'))
  return f"{'up' if up or need.amount is None else 'down'} to {' and '.join(parts)}"


def read_limit(check: Mapping[str, Any], direction: str, text: str) -> Limit:
  """The limit of a command for this check: only what write_limit writes for it. Raises CannotAccept"""
  limit, unit, relative = Limit(), unit_of(check), is_relative(check)
  amount = rf"({NUMBER}){' ?' + re.escape(unit) if unit else ''}" + (rf" ?\(({NUMBER})\)" if in_scale(check) else '()')
  example = write_limit(check)
  misread = CannotAccept(f"its limit isn't written like `{example}`")
  for part in text.split(' and '):
    of, tests = limit, None
    if counts_tests(check) and (on_tests := re.fullmatch(rf'(.+) on ({COUNT}) tests?', part)):
      part, tests = on_tests[1], int(on_tests[2])
    if check['kind'] in CHANGE_KINDS and not re.fullmatch(rf'{COUNT} lost values?', part):
      if not (way := re.fullmatch(r'(.+) (lower|higher)( from 0)?', part)):
        raise misread
      part = f"{way[1]}{way[3] or ''}"
      if (of := getattr(limit, way[2])) is None:
        of = Limit()
        setattr(limit, way[2], of)
    def assign(**values: Any) -> None:
      for key, value in values.items():
        if getattr(of, key) is not None:
          raise misread
        setattr(of, key, value)
    if tests is not None:
      assign(tests=tests)
    if check['kind'] in COUNT_NAMES:
      if not (match := re.fullmatch(rf"({COUNT}) {NOUNS[check['kind']]}s?", part)):
        raise misread
      assign(count=int(match[1]))
    elif match := re.fullmatch(rf'({COUNT}) lost values?', part):
      assign(lost=int(match[1]))
    elif relative and (match := re.fullmatch(rf'({NUMBER}) ?%', part)):
      assign(percent=Fraction(match[1]))
    elif relative and (match := re.fullmatch(rf'{amount} from 0', part)):
      assign(from_zero=Fraction(match[1]), from_zero_raw=Fraction(match[2]) if match[2] else None)
    elif not relative and (match := re.fullmatch(amount, part)):
      assign(amount=Fraction(match[1]), raw=Fraction(match[2]) if match[2] else None)
    else:
      raise misread
  expected = 'down' if check['kind'] in ABSOLUTE_KINDS and is_down(check) and limit.amount is not None else 'up'
  if direction != expected:
    raise CannotAccept(f"it says `{direction} to`, and what's worse is `{expected} to`")
  if counts_tests(check) and any(of.tests is None and (of.percent, of.amount, of.from_zero) != (None, None, None) for of in (limit, limit.lower, limit.higher) if of):
    raise CannotAccept(f"it doesn't say on how many tests, like `{example}`")
  return limit


def covers(check: Mapping[str, Any], accepted: Limit) -> bool:
  """Whether what people accepted covers all that the check found"""
  return is_within(check, limit_needed(check), accepted)


def is_within(check: Mapping[str, Any], need: Limit, accepted: Limit) -> bool:
  for part in fields(Limit):
    value, limit = getattr(need, part.name), getattr(accepted, part.name)
    if value is None:
      continue
    if limit is None:
      return False
    if isinstance(value, Limit):
      if not is_within(check, value, limit):
        return False
      continue
    down = check['kind'] in ABSOLUTE_KINDS and ((part.name == 'amount' and is_down(check)) or (part.name == 'raw' and check['kind'] in FLOOR_KINDS))
    if nearly(Fraction(value), False) < limit if down else nearly(Fraction(value)) > limit:
      return False
  return True


# ------------------------------------------------------------------------------------------------------------- commands

COMMAND = '/qa accept'
WHY = '<why>'
MAX_COMMAND_LENGTH = 1000
MAX_COMMANDS_PER_COMMENT = 50
SYNTAX = re.compile(rf'(?P<name>{QUOTED}|{WORDS}?)(?: +(?P<qualifiers>\[(?:[^"\[\]]|{QUOTED})*\]))? +(?P<direction>[Uu]p|[Dd]own) to +(?P<limit>[^:]*)(?::(?P<reason>.*))?')


@dataclass
class Command:
  """A line of a comment that starts with /qa accept. `name` is None when it can't be read. `problem`: what's wrong with it"""
  name: str | None = None
  direction: str = 'up'
  limit: str = ''
  reason: str = ''
  problem: str | None = None


def plain_text(text: Any, length: int = 200) -> str:
  """
  What people wrote, on one line that a terminal shows as it is. In GitHub Actions' logs, `##[` anywhere in a line starts a command.
  """
  kept = ''.join(' ' if char.isspace() else char for char in str(text)[:10 * length] if char.isspace() or not is_hidden(char))
  kept = re.sub(r'##(?=\[)', '# #', ' '.join(kept.split()))
  return kept if len(kept) <= length else f"{kept[:length - 1].rstrip()}…"


def text_lines(body: str) -> list[tuple[str, bool]]:
  """
  The lines of a comment that people read as text, and whether each goes on with a quote. Not those in code blocks (people quote the
  gate's comment, and docs), nor in HTML comments, that GitHub doesn't show. When Markdown is ambiguous, they're left out.
  """
  text, fence, in_comment, in_pre, in_quote = [], '', False, False, False
  for line in re.split(r'\r\n|\r|\n', body):
    is_text, marker = not (fence or in_comment or in_pre), re.match(r' {0,3}(`{3,}|~{3,})(.*)', line)
    if fence:
      if marker and marker[1].startswith(fence) and not marker[2].strip():
        fence = ''
    elif marker and not (marker[1][0] == '`' and '`' in marker[2]):
      fence, is_text = marker[1], False
    # whatever the code blocks: one can have `-->`, and a comment can have ```
    for tag in re.findall(r'<!--|-->|<pre\b|</pre>', line, re.IGNORECASE):
      if tag in ('<!--', '-->'):
        in_comment = tag == '<!--'
      else:
        in_pre = tag.lower() == '<pre'
    # for Markdown, a line right after a quote is still in it
    in_quote = bool(line.strip()) and (in_quote or bool(re.match(r' {0,3}>', line)))
    if is_text:
      text.append((line, in_quote))
  return text


def find_commands(body: Any) -> list[Command]:
  """The commands of a comment, one per line that starts with /qa accept. The gate's own comments have none"""
  if not isinstance(body, str) or COMMAND not in body or body.lstrip().startswith('<!-- qaboard/gate'):
    return []
  lines = [line for line in text_lines(body) if re.match(rf'{COMMAND}(?:\s|$)', line[0])]
  return [Command(problem="it's still in the quote above it: leave an empty line between them") if in_quote else read_command(line)
          for line, in_quote in lines[:MAX_COMMANDS_PER_COMMENT]]


def read_command(line: str) -> Command:
  if len(line) > MAX_COMMAND_LENGTH:
    return Command(problem='it is too long')
  match = SYNTAX.fullmatch(line[len(COMMAND):].strip())
  if not match:
    return Command(problem=f"it isn't written like `{COMMAND} latency_p99 up to 3.2%: {WHY}`")
  name = match['name']
  if name.startswith('"'):
    try:
      # however it was escaped
      name = quoted_name(json.loads(name, strict=False))
    except ValueError:
      return Command(problem="its name isn't quoted like in the gate's comment")
  command = Command(f"{name}{' ' + match['qualifiers'] if match['qualifiers'] else ''}", match['direction'].lower(), ' '.join(match['limit'].split()), plain_text(match['reason'] or ''))
  if WHY in command.reason or sum(char.isalnum() for char in command.reason) < 2:
    command.problem = "it doesn't say why, after a `:`"
  return command


# -------------------------------------------------------------------------------------------------------- what's accepted

# Refusals that our comment lists: anyone can comment
MAX_REFUSED = 5


@dataclass
class Discussion:
  """What the forge says of the pull requests of the commit"""
  # like `#12`
  pull_requests: list[str] = field(default_factory=list)
  # every comment, the oldest first
  comments: list[dict[str, Any]] = field(default_factory=list)
  # Whether someone can write to the repository, now. None: too many people to ask for each. Raises when the forge doesn't say
  can_write: Callable[[Mapping[str, Any]], bool | None] = lambda user: False
  # The ids of those who opened the commit's pull requests, None when some aren't known. Raises when the forge doesn't say
  authors: Callable[[], set[int] | None] = lambda: None


def stricter_accept(*levels: str | None) -> str:
  return max((level for level in levels if level is not None), key=ACCEPT.index, default=ACCEPT[0])


def is_project_rule(check: Mapping[str, Any], gate: GateConfig) -> bool:
  """
  Whether a check is the project's owners', or breaks their limit too. When the commit's limit on failed runs is the stricter one, only
  that one is checked: accepting it must not accept more than the owners do.
  """
  project = gate.project
  if check.get('source') == 'project' or project is None:
    return check.get('source') == 'project'
  if check['kind'] == 'require_bit_accuracy':
    return bool(project.require_bit_accuracy)
  if check['kind'] not in ('max_failed_runs', 'max_missed_runs', 'max_missing_tests'):
    return False
  limit = getattr(project, check['kind'])
  return limit is not None and (check.get('new') is None or check['new'] > limit)


def who_may_accept(check: Mapping[str, Any], gate: GateConfig) -> str:
  """One of ACCEPT. Nobody can accept what breaks the owners' rules until they say who can"""
  project = gate.project.accept if gate.project else None
  return stricter_accept(gate.accept, project or ('never' if is_project_rule(check, gate) else None))


def why_never(check: Mapping[str, Any], gate: GateConfig) -> str:
  if gate.accept == 'never':
    return "qaboard.yaml has `accept: never`"
  if is_project_rule(check, gate):
    return "it's a rule of the project, and its owners don't let people accept those (`accept` in the project's settings)"
  return "the project's owners don't let people accept regressions (`accept` in the project's settings)"


def is_drifting(named: NamedCheck) -> bool:
  """
  Whether the check compares the commit with earlier ones of its own branch (own_branch, gate_checks.py). What's accepted once
  would then be accepted again for each commit, each worse than the one before.
  """
  check, batch = named.check, named.batch
  if not needs_reference(check):
    return False
  compared = (batch.get('references') or {}).get(check.get('reference')) or batch
  return bool(compared.get('own_branch'))


def proposal(named: NamedCheck, gate: GateConfig) -> str | None:
  """The line that accepts a check's result, None when none can"""
  if who_may_accept(named.check, gate) == 'never' or is_drifting(named) or len(named.name) > MAX_NAME_LENGTH:
    return None
  try:
    return f"{COMMAND} {named.name} {write_limit(named.check)}: {WHY}"
  except CannotAccept:
    return None


def is_for_us(name: str, result: Mapping[str, Any], subproject: str) -> bool:
  """Whether a name that we don't know is about our labels and subproject. Else another job may know it"""
  brackets = re.search(rf' \[((?:[^"\[\]]|{QUOTED})*)\]$', name)
  qualifiers = re.findall(rf'(?:[^",]|{QUOTED})+', brackets[1]) if brackets else []
  where = [qualifier.strip() for qualifier in qualifiers if qualifier.strip().startswith(('label ', 'subproject '))]
  return any(where == where_qualifiers(str(batch['batch']), subproject) for batch in result['batches'])


def login_of(comment: Mapping[str, Any]) -> str:
  """Who wrote it, for our comment and the API's URLs. GitHub's names are letters, digits, `-`, and `_` in some companies"""
  user = comment.get('user')
  login = user.get('login') if isinstance(user, Mapping) else None
  return login if isinstance(login, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', login) else 'someone'


def comment_url(comment: Mapping[str, Any]) -> str | None:
  url = comment.get('html_url')
  return url if isinstance(url, str) and re.fullmatch(r'https?://[A-Za-z0-9._~:/?#=&%-]{1,500}', url) else None


def why_untrusted(comment: Mapping[str, Any], discussion: Discussion) -> str | None:
  """Why a comment can't accept anything, whatever it says"""
  user = comment.get('user')
  if not isinstance(user, Mapping) or user.get('type') != 'User' or comment.get('performed_via_github_app'):
    return 'it was posted by an app, and only people can accept a regression'
  created = comment.get('created_at')
  if not created or created != comment.get('updated_at'):
    return 'it was edited: write a new comment instead'
  # the last: it's a request per person, and anyone can comment
  can_write = discussion.can_write(user)
  if can_write is None:
    return "too many people wrote commands to check who can write to the repository"
  return None if can_write else "they can't write to this repository"


@dataclass
class Refusal:
  by: str
  url: str | None
  why: str
  about: list[NamedCheck]
  # from people who can write: we show those first
  trusted: bool = True


def apply_acceptances(result: dict[str, Any], gate: GateConfig, discussion: Discussion, subproject: str = '') -> None:
  """
  Turns the checks that people accepted from `fail` to `accepted`, says in result['acceptances'] which commands weren't and why, and
  gives the others the line that accepts them. The caller then decides the verdict again.
  Raises when the forge doesn't say who can write: nothing is changed then.
  """
  every_check = check_names(result, subproject)
  failed = [named for named in every_check if named.check['status'] == 'fail' and named.batch['verdict'] == 'fail']
  refused: list[Refusal] = []

  def named_by(command: Command) -> list[NamedCheck]:
    return [named for named in every_check if named.name == command.name] or [named for named in every_check if named.short_name == command.name]

  def read(command: Command, author: Any) -> tuple[NamedCheck, Limit] | None:
    """The check and the limit of a command from someone who can write. None when it isn't for us, or not needed"""
    if command.name is None:
      raise CannotAccept(command.problem)
    about = named_by(command)
    if not about:
      if not is_for_us(command.name, result, subproject):
        return None
      names = [named.name for named in failed]
      close = [name for name in names if name.startswith(f"{command.name} [")] or get_close_matches(command.name, names, n=1, cutoff=0.5)
      raise CannotAccept(f"no check is named {plain_text(command.name, 100)}{f'. Did you mean {plain_text(close[0], 100)}?' if close else ''}")
    if not any(named in failed for named in about):
      # it passes, or isn't known yet
      return None
    if len(about) > 1:
      names = list(dict.fromkeys(plain_text(named.name, 100) for named in about))
      raise CannotAccept(f"several checks have this name: {', '.join(names)}" if len(names) > 1 else 'two rules check the same thing with the same limit: remove one')
    named = about[0]
    who = who_may_accept(named.check, gate)
    if who == 'never':
      raise CannotAccept(why_never(named.check, gate))
    if is_drifting(named):
      raise CannotAccept("the commit is compared with earlier ones of its own branch, so each could be worse than the one before")
    if who == 'others':
      authors = discussion.authors()
      if authors is None or author in authors:
        raise CannotAccept("someone who didn't open the pull request must accept it" + (", and GitHub doesn't say who did" if authors is None else ''))
    # when nothing can accept it, that's what to say
    limit_needed(named.check)
    if command.problem:
      raise CannotAccept(command.problem)
    return named, read_limit(named.check, command.direction, command.limit)

  # what each check was last accepted for
  accepted: dict[int, tuple[NamedCheck, Limit, Command, Mapping[str, Any]]] = {}
  for comment in discussion.comments:
    commands = find_commands(comment.get('body'))
    if not commands:
      continue
    by, url = login_of(comment), comment_url(comment)
    if why := why_untrusted(comment, discussion):
      # without what they wrote
      known = [named_by(command) for command in commands]
      refused.append(Refusal(by, url, why, [named for about in known for named in about] if all(known) else [], trusted=False))
      continue
    for command in commands:
      try:
        if done := read(command, comment['user'].get('id')):
          accepted[id(done[0])] = (*done, command, comment)
      except CannotAccept as e:
        refused.append(Refusal(by, url, str(e), named_by(command)))

  for named, limit, command, comment in accepted.values():
    by, url = login_of(comment), comment_url(comment)
    if not covers(named.check, limit):
      refused.append(Refusal(by, url, f"{plain_text(named.name, 100)} is {'not' if named.check['kind'] in CHANGE_KINDS else 'worse than'} what they accepted, {command.direction} to {command.limit}", [named]))
      continue
    named.check['status'] = 'accepted'
    named.check['accepted'] = {'by': by, 'reason': command.reason, 'up_to': command.limit, **({'direction': 'down'} if command.direction == 'down' else {}),
                               'url': url, 'at': comment['created_at']}

  still_failed = [named for named in failed if named.check['status'] == 'fail']
  for named in still_failed:
    if line := proposal(named, gate):
      named.check['accept'] = {'command': line, 'who': who_may_accept(named.check, gate), 'on': discussion.pull_requests}
  # Once a check is accepted, or passes, what was wrong with other commands doesn't matter
  refused = [refusal for refusal in refused if still_failed and (not refusal.about or any(named in still_failed for named in refusal.about))]
  refused = list({(refusal.by, refusal.why): refusal for refusal in sorted(refused, key=lambda refusal: not refusal.trusted)}.values())
  result['acceptances'] = {
    'pull_requests': discussion.pull_requests, 'error': None, 'refused_count': len(refused),
    'refused': [{'by': refusal.by, 'url': refusal.url, 'why': refusal.why} for refusal in refused[:MAX_REFUSED]],
  }
