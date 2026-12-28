"""
`/qa accept latency_p99 up to 3.2%: <why>`, in a comment on the pull request: people accept a regression that they want.
Design, and why each rule: docs/rfcs/gate-accept.md.

What is said and decided, without the network: how checks are named (check_names), the line that accepts a result (proposal), the
commands in comments (find_commands), and which of them count (apply_acceptances). gate_forges.py reads the comments and says who can accept.

All of this comes from people we don't trust: comments are anyone's, and the names of metrics, their units and scales are the commit's.
- In doubt, nothing is accepted: comments that can't be read, edited, from apps, in quotes, names that two checks have...
- The limit is in the command, as numbers that are read exactly. They're rounded up when we write them, never when we read them.
- A check's name says all that it checks: a commit that changes its rule can't use what was accepted for another one.
- A limit is one number with its unit. What needs more can't be accepted: people fix it, or change the rule (limit_needed).
"""
import json
import math
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from decimal import ROUND_CEILING, ROUND_FLOOR, Context, Decimal
from difflib import get_close_matches
from fractions import Fraction
from typing import Any

from .gate_config import ABSOLUTE_KINDS, ACCEPT, CHANGE_KINDS, EPSILON, FLOOR_KINDS, PER_TEST_KINDS, GateConfig, section_label
from .gate_report import plural

# ---------------------------------------------------------------------------------------------------------------- names

# The checks that aren't about a metric. Metrics with those names are quoted: see quoted_name
COUNT_NAMES = {
  'max_failed_runs': 'failed runs', 'max_missed_runs': 'missed runs', 'max_missing_tests': 'missing tests', 'require_bit_accuracy': 'bit accuracy',
}
# ...and those that are about the commit alone
RUN_COUNTS = ('max_failed_runs', 'max_missed_runs')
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
    is_markup = (char == '@' and not before.isalnum() and after.isalnum()) or (char == ']' and after in '([') or \
                (char == '<' and (after.isalpha() or after in '/!?'))
    if is_hidden(char) or is_markup:
      units = char.encode('utf-16-be', 'surrogatepass')
      quoted += [f"\\u{int.from_bytes(units[at:at + 2], 'big'):04x}" for at in range(0, len(units), 2)]
    else:
      quoted.append(f"\\{char}" if char in '"\\' else char)
  return f'"{"".join(quoted)}"'


def where_qualifiers(label: str, subproject: str) -> list[str]:
  """The gates of other labels and subprojects read the same comments: what's accepted for one isn't for the others"""
  labels = [f"label {quoted_name(label)}"] if section_label(label) != 'default' else []
  return [*labels, *([f"subproject {quoted_name(subproject)}"] if subproject else [])]


def check_qualifiers(check: Mapping[str, Any], label: str, subproject: str, chosen_reference: str | None = None) -> list[str]:
  """
  What a check's name says besides its metric, when it isn't the usual: `each test`, `p99`, `platform jetson-*`, `vs last-release`,
  `project rule`. All that makes it another check is there, so that names don't depend on the other rules, nor on results.
  `chosen_reference`: see compared_with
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
  qualifiers += [f"vs {names([reference])}" for reference in (check.get('reference'), chosen_reference) if reference]
  if check.get('source') == 'project':
    qualifiers.append('project rule')
  return qualifiers + where_qualifiers(label, subproject)


def compared_with(check: Mapping[str, Any], batch: Mapping[str, Any]) -> str | None:
  """
  What the commit's qaboard.yaml chose to compare with, when it isn't the project's reference branch: 5% worse than main isn't 5% worse
  than a bad commit. Limits on values depend on it too, for the metric's scale (scale_changed, gate_checks.py).
  """
  if check['kind'] in RUN_COUNTS:
    return None
  # only them: when it's the commit's own branch, the other checks can't be accepted (is_drifting)
  own_branch = batch.get('own_branch') if check['kind'] in ABSOLUTE_KINDS else None
  return own_branch['branch'] if own_branch else batch.get('chosen_reference')


@dataclass(eq=False)
class NamedCheck:
  check: dict[str, Any]
  batch: dict[str, Any]
  name: str


def check_names(result: Mapping[str, Any], subproject: str = '') -> list[NamedCheck]:
  """
  The checks that can fail the gate, with their names. Rules that only their limit tells apart, like 5% and 1 dB, have the same name:
  no command can say which one it's about.
  """
  named = []
  for batch in result['batches']:
    for check in batch['checks']:
      if check.get('on_fail') == 'warn' or not (check['kind'] in COUNT_NAMES or check.get('metric')):
        continue
      name = COUNT_NAMES.get(check['kind']) or quoted_name(str(check['metric']))
      qualifiers = check_qualifiers(check, str(batch['batch']), subproject, compared_with(check, batch))
      named.append(NamedCheck(check, batch, f"{name} [{', '.join(qualifiers)}]" if qualifiers else name))
  return named


# --------------------------------------------------------------------------------------------------------------- limits

# Not more digits than we could write: `1e999999999` would take all the memory. No `nan`, `inf`, nor other alphabets' digits
NUMBER = r'-?[0-9]{1,30}(?:\.[0-9]{1,30})?(?:[eE][+-]?[0-9]{1,3})?'
COUNT = r'[0-9]{1,9}'
# Units come from the commit too: we only write those that can't be taken for something else
UNIT = re.compile(r"[^\W\d_][^\s:;,\"'`()\[\]<>{}@#*\\|&_-]{0,15}|[%°$€£¥‰]")
NOUNS = {'max_failed_runs': 'run', 'max_missed_runs': 'run', 'max_missing_tests': 'test', 'require_bit_accuracy': 'run'}


class CannotAccept(ValueError):
  """Why nothing can accept a check, or why a command isn't an acceptance. For people"""


@dataclass
class Limit:
  """How bad a check's result is, or what a command accepts: `up to 5% lower on 3 tests`"""
  # as people read it: percentages of the reference, or in the metric's unit
  number: Fraction
  unit: str
  # `down` for the values that are worse when they're lower
  direction: str = 'up'
  # of limits on changes: who accepts that it's lower doesn't accept that it's higher
  way: str = ''
  # how many are over a limit on each test
  tests: int | None = None


def unit_of(check: Mapping[str, Any]) -> str:
  """The unit of the metric's values, or of their changes: percentages change by `pts`. '' when it has none that we can write"""
  suffix = str(check.get('suffix') or '').strip()
  if suffix == '%' and check['kind'] not in ABSOLUTE_KINDS:
    return 'pts'
  return suffix if UNIT.fullmatch(suffix) and not any(is_hidden(char) for char in suffix) else ''


def exact(value: Any) -> Fraction:
  if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
    raise CannotAccept("there's no number to compare with a limit")
  return Fraction(value)


def limit_needed(check: Mapping[str, Any]) -> Limit:
  """What accepts a check that failed must cover this. Raises CannotAccept, with what to do instead"""
  kind = check['kind']
  if kind in COUNT_NAMES:
    count = check.get('new')
    if kind == 'require_bit_accuracy':
      if check.get('unavailable') or not check.get('checked') or (check.get('strict') and 'missing_files' not in check):
        raise CannotAccept("some runs can't be compared, so nothing says how many differ: run them again, "
                           "or upgrade QA-Board's server if it's too old to say")
      count = check.get('differing', check.get('mismatched'))
    return Limit(exact(count), NOUNS[kind])

  # limits on values don't fail for lost values, but for the runs that diverged
  if gone := check.get('diverged' if kind in ABSOLUTE_KINDS else 'lost_values'):
    raise CannotAccept(f"{plural(gone['count'], 'run')} returned no value for {plain_text(check['metric'], 100)}, or NaN, "
                       "and no limit says how bad that is: fix it, or set `missing_values: ignore` in the rule")
  if check.get('message'):
    # no values, no metric with this name, no geometric mean: nothing measures it
    raise CannotAccept(f"there's nothing to put a limit on: {check['message']}")
  if len(check.get('over_limit_ways') or []) > 1:
    raise CannotAccept("some tests are higher and others lower, and a command accepts one or the other: "
                       f"fix some, or change the rule's `{kind}`")

  tests = check.get('over_limit')
  in_unit = kind in ABSOLUTE_KINDS or check.get('absolute')
  if in_unit and check.get('scale_changed'):
    # `up to 3.2 ms`: a later commit could show seconds as milliseconds, and it would be 3.2 s
    raise CannotAccept(f"the reference doesn't have the same `scale` for {plain_text(check['metric'], 100)}, or QA-Board's server is too old "
                       f"to say, so the limit could mean something else later: fix it, or change the rule's `{kind}`")
  if not in_unit and check.get('ref') == 0:
    raise CannotAccept("the reference is 0, and there's no percentage of it: "
                       f"fix it, or write the rule's `{kind}` in the metric's unit, not in %")
  scale = exact(check.get('scale') or 1)
  if kind in ABSOLUTE_KINDS:
    # as they're shown: a negative scale turns them over
    is_down = (kind in FLOOR_KINDS) != (scale < 0)
    return Limit(exact(check.get('new')) * scale, unit_of(check), direction='down' if is_down else 'up', tests=tests)
  if kind in CHANGE_KINDS:
    moved = exact(check.get('delta' if in_unit else 'change'))
    way = 'lower' if moved < 0 else 'higher'
  else:
    moved, way = exact(check.get('regression')), ''
  number, unit = (abs(moved * scale), unit_of(check)) if in_unit else (abs(moved) * 100, '%')
  return Limit(number, unit, way=way, tests=tests)


def nearly(value: Fraction, up: bool = True) -> Fraction:
  """The value without the noise of floating point numbers, like for the gate's limits: 3.2000000000001 is 3.2"""
  return value - abs(value) * Fraction(EPSILON) if up else value + abs(value) * Fraction(EPSILON)


def write_number(value: Fraction, up: bool = True, digits: int = 4, decimals: int = 0) -> str:
  """
  The value in decimal, rounded up (or down) to its first `digits`, and at least to `decimals`: once read back, it's never less
  than the value (or more).
  """
  whole = len(str(abs(int(value)))) if abs(value) >= 1 else 0
  context = Context(prec=max(digits, whole + decimals) if whole <= 15 else digits, rounding=ROUND_CEILING if up else ROUND_FLOOR)
  number = context.divide(Decimal(value.numerator), Decimal(value.denominator)).normalize(context)
  return f"{number:f}" if -5 <= number.adjusted() < 15 else f"{number:e}"


def write_limit(check: Mapping[str, Any]) -> str:
  """The limit that accepts a check's result, and nothing worse: `up to 12% on 3 tests`. Raises CannotAccept"""
  need = limit_needed(check)
  up = need.direction == 'up'
  if check['kind'] in COUNT_NAMES:
    text = plural(int(need.number), need.unit)
  else:
    is_change_in_percent = need.unit == '%' and check['kind'] not in ABSOLUTE_KINDS
    number = write_number(nearly(need.number, up), up, **({'digits': 2, 'decimals': 1} if is_change_in_percent else {}))
    text = f"{number}{'' if need.unit in ('', '%') else ' '}{need.unit}"
  if need.way:
    text += f" {need.way}"
  if need.tests is not None:
    text += f" on {plural(need.tests, 'test')}"
  return f"{need.direction} to {text}"


def read_limit(check: Mapping[str, Any], direction: str, text: str) -> Limit:
  """The limit of a command for this check: only what write_limit writes for it. Raises CannotAccept"""
  need = limit_needed(check)
  unit = f"{need.unit}s?" if check['kind'] in COUNT_NAMES else re.escape(need.unit)
  way = ' (lower|higher)' if need.way else '()'
  tests = rf' on ({COUNT}) tests?' if need.tests is not None else '()'
  match = re.fullmatch(f'({NUMBER}) ?{unit}{way}{tests}', text)
  if not match or direction != need.direction:
    raise CannotAccept(f"its limit isn't written like `{write_limit(check)}`")
  return replace(need, number=Fraction(match[1]), way=match[2], tests=int(match[3]) if match[3] else None)


def covers(check: Mapping[str, Any], accepted: Limit) -> bool:
  """Whether what people accepted covers what the check found"""
  need = limit_needed(check)
  if need.way != accepted.way or (need.tests or 0) > (accepted.tests or 0):
    return False
  return nearly(need.number) <= accepted.number if need.direction == 'up' else nearly(need.number, False) >= accepted.number


# ------------------------------------------------------------------------------------------------------------- commands

COMMAND = '/qa accept'
WHY = '<why>'
MAX_COMMAND_LENGTH = 1000
MAX_COMMANDS_PER_COMMENT = 50
SYNTAX = re.compile(
  rf'(?P<name>{QUOTED}|{WORDS}?)(?: +(?P<qualifiers>\[(?:[^"\[\]]|{QUOTED})*\]))?'
  r' +(?P<direction>[Uu]p|[Dd]own) to +(?P<limit>[^:]*)(?::(?P<reason>.*))?')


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
  if match['qualifiers']:
    name = f"{name} {match['qualifiers']}"
  command = Command(name, match['direction'].lower(), ' '.join(match['limit'].split()), plain_text(match['reason'] or ''))
  if WHY in command.reason or sum(char.isalnum() for char in command.reason) < 2:
    command.problem = "it doesn't say why, after a `:`"
  return command


# -------------------------------------------------------------------------------------------------------- what's accepted

# Refusals that our comment lists: anyone can comment
MAX_REFUSED = 5


@dataclass
class Discussion:
  """What the forge says of the pull requests of the commit"""
  # What people read: our words only, never a branch's name
  forge: str = 'GitHub'
  kind: str = 'pull request'
  can: str = 'write to the repository'
  # like `#12`
  pull_requests: list[str] = field(default_factory=list)
  # every comment, the oldest first
  comments: list[dict[str, Any]] = field(default_factory=list)
  # Whether someone can do that, now. None: too many people to ask for each. Raises when the forge doesn't say
  is_trusted: Callable[[Mapping[str, Any]], bool | None] = lambda user: False
  # The ids of those who opened the commit's pull requests, None when some aren't known. Raises when the forge doesn't say
  authors: Callable[[], set[int] | None] = lambda: None


def is_project_rule(check: Mapping[str, Any], gate: GateConfig) -> bool:
  """
  Whether a check is the project's owners', or breaks their limit too. When the commit's limit on failed runs is the stricter one, only
  that one is checked: accepting it must not accept more than the owners do.
  """
  if check.get('source') == 'project' or gate.project is None or check['kind'] not in COUNT_NAMES:
    return check.get('source') == 'project'
  limit = getattr(gate.project, check['kind'])
  if check['kind'] == 'require_bit_accuracy':
    return bool(limit)
  return limit is not None and (check.get('new') is None or check['new'] > limit)


def who_may_accept(check: Mapping[str, Any], gate: GateConfig) -> str:
  """One of ACCEPT, the stricter of the commit's and the owners'. Nobody can accept what breaks the owners' rules until they say who can"""
  owners = (gate.project.accept if gate.project else None) or ('never' if is_project_rule(check, gate) else ACCEPT[0])
  return max(gate.accept or ACCEPT[0], owners, key=ACCEPT.index)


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
  if check['kind'] in ABSOLUTE_KINDS or check['kind'] in RUN_COUNTS:
    return False
  compared = (batch.get('references') or {}).get(check.get('reference')) or batch
  return bool(compared.get('own_branch'))


def limit_to_accept(about: list[NamedCheck], gate: GateConfig) -> str:
  """The limit that accepts the check with a name, `up to 5%`. Raises CannotAccept when nothing can. `about`: all those with this name"""
  named = about[0]
  if who_may_accept(named.check, gate) == 'never':
    raise CannotAccept(why_never(named.check, gate))
  if is_drifting(named):
    raise CannotAccept("the commit is compared with earlier ones of its own branch, so each could be worse than the one before")
  if len(about) > 1:
    raise CannotAccept(f"nothing but their limits tells {len(about)} rules named {plain_text(named.name, 100)} apart: "
                       "fix it, or keep one of them")
  return write_limit(named.check)


def is_for_us(name: str, result: Mapping[str, Any], subproject: str) -> bool:
  """Whether a name that we don't know is about our labels and subproject. Else another job may know it"""
  brackets = re.search(rf' \[((?:[^"\[\]]|{QUOTED})*)\]$', name)
  qualifiers = re.findall(rf'(?:[^",]|{QUOTED})+', brackets[1]) if brackets else []
  where = [qualifier.strip() for qualifier in qualifiers if qualifier.strip().startswith(('label ', 'subproject '))]
  return any(where == where_qualifiers(str(batch['batch']), subproject) for batch in result['batches'])


def login_of(comment: Mapping[str, Any]) -> str:
  """Who wrote it, for our comment. GitHub's names are letters, digits, `-`, and `_` in some companies. GitLab's have dots too, but `www.` would make a link"""
  user = comment.get('user')
  login = user.get('login') if isinstance(user, Mapping) else None
  return login if isinstance(login, str) and re.fullmatch(r'(?!www\.)[A-Za-z0-9_.-]{1,255}', login) else 'someone'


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
  is_trusted = discussion.is_trusted(user)
  if is_trusted is None:
    return f"too many people wrote commands to check who can {discussion.can}"
  return None if is_trusted else f"they can't {discussion.can}"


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
  by_name: dict[str | None, list[NamedCheck]] = {}
  for named in check_names(result, subproject):
    by_name.setdefault(named.name, []).append(named)
  failed = [named for about in by_name.values() for named in about if named.check['status'] == 'fail' and named.batch['verdict'] == 'fail']
  refused: list[Refusal] = []

  def read(command: Command, author: Any) -> tuple[NamedCheck, Limit] | None:
    """The check and the limit of a command from someone who can write. None when it isn't for us, or not needed"""
    if command.name is None:
      raise CannotAccept(command.problem)
    about = by_name.get(command.name)
    if not about:
      if not is_for_us(command.name, result, subproject):
        return None
      names = [named.name for named in failed]
      close = [name for name in names if name.startswith(f"{command.name} [")] or get_close_matches(command.name, names, n=1, cutoff=0.5)
      hint = f". Did you mean {plain_text(close[0], 100)}?" if close else ''
      raise CannotAccept(f"no check is named {plain_text(command.name, 100)}{hint}")
    if not any(named in failed for named in about):
      # it passes, or isn't known yet
      return None
    # when nothing can accept it, that's what to say
    limit_to_accept(about, gate)
    check = about[0].check
    if who_may_accept(check, gate) == 'others':
      authors = discussion.authors()
      if authors is None or author in authors:
        unknown = f", and {discussion.forge} doesn't say who did" if authors is None else ''
        raise CannotAccept(f"someone who didn't open the {discussion.kind} must accept it{unknown}")
    if command.problem:
      raise CannotAccept(command.problem)
    return about[0], read_limit(check, command.direction, command.limit)

  # what each check was last accepted for
  accepted: dict[str, tuple[NamedCheck, Limit, Command, Mapping[str, Any]]] = {}
  for comment in discussion.comments:
    commands = find_commands(comment.get('body'))
    if not commands:
      continue
    by, url = login_of(comment), comment_url(comment)
    if why := why_untrusted(comment, discussion):
      # without what they wrote
      refused.append(Refusal(by, url, why, [named for command in commands for named in by_name.get(command.name, [])], trusted=False))
      continue
    for command in commands:
      try:
        if done := read(command, comment['user'].get('id')):
          accepted[done[0].name] = (*done, command, comment)
      except CannotAccept as e:
        refused.append(Refusal(by, url, str(e), by_name.get(command.name, [])))

  for named, limit, command, comment in accepted.values():
    by, url = login_of(comment), comment_url(comment)
    if not covers(named.check, limit):
      is_worse = 'not' if named.check['kind'] in CHANGE_KINDS else 'worse than'
      why = f"{plain_text(named.name, 100)} is {is_worse} what they accepted, {command.direction} to {command.limit}"
      refused.append(Refusal(by, url, why, [named]))
      continue
    named.check['status'] = 'accepted'
    named.check['accepted'] = {'by': by, 'reason': command.reason, 'direction': command.direction, 'up_to': command.limit,
                               'url': url, 'at': comment['created_at']}

  still_failed = [named for named in failed if named.check['status'] == 'fail']
  for named in still_failed:
    if len(named.name) > MAX_NAME_LENGTH:
      continue
    try:
      line = f"{COMMAND} {named.name} {limit_to_accept(by_name[named.name], gate)}: {WHY}"
    except CannotAccept:
      continue
    named.check['accept'] = {'command': line, 'who': who_may_accept(named.check, gate), 'on': discussion.pull_requests, 'forge': discussion.forge,
                             'kind': discussion.kind, 'can': discussion.can}
  # Once a check is accepted, or passes, what was wrong with other commands doesn't matter
  refused = [refusal for refusal in refused if still_failed and (not refusal.about or any(named in still_failed for named in refusal.about))]
  refused = list({(refusal.by, refusal.why): refusal for refusal in sorted(refused, key=lambda refusal: not refusal.trusted)}.values())
  result['acceptances'] = {
    'pull_requests': discussion.pull_requests, 'error': None, 'refused_count': len(refused),
    'refused': [{'by': refusal.by, 'url': refusal.url, 'why': refusal.why} for refusal in refused[:MAX_REFUSED]],
  }
