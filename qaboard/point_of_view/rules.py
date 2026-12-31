"""
What a reviewer who knows the usual traps would say of the facts, in this order: runs that crash, tests that are gone, what got
worse (where, and whether the summary hides it) and what it bought, else what got better, else that nothing notable changed.

Like webapp/src/pointOfView/rules.js, that the commit page uses, tested on the same cases: change one, change the other.

It describes and doesn't judge: no advice on what deserves people's time, no verdict on shipping. And it's short: the page has
the runs, in order, and ways to go through them.
"""
import re
from dataclasses import dataclass, field
from typing import List, Optional

from .facts import Facts, MetricFacts, SliceFacts
from ..words import plural

# look: something got worse. mixed: worse and better. fine: better, or nothing notable. wait: not finished. unknown: no comparison
TONES = ('look', 'mixed', 'fine', 'wait', 'unknown')
MAX_DETAILS = 4
# A run that gets this much worse is worth a sentence, even when most get better
LARGE_CHANGE = 0.25


@dataclass
class View:
  tone: str
  text: str = ''
  # of the runs that crashed, which are new: the page has it next to how many failed
  failures: str = ''
  # the facts' alias (r1...) of the run to open first
  start: Optional[str] = None
  # what the text doesn't say already
  details: List[str] = field(default_factory=list)


def runs_of(facts: Facts, m: MetricFacts, count: int) -> str:
  """"3 of 10 runs". A metric that only some runs have says so: "both runs" of 10 would read as all of them"""
  some = " that measure it" if m.compared < facts.runs - facts.failed - facts.added - facts.not_compared else ''
  if count == m.compared:
    return {1: "the only run" + (" that measures it" if some else ''), 2: "both runs" + some}.get(count, f"all {count} runs{some}")
  return f"{count} of {plural(m.compared, 'run')}{some}"


def slice_of(facts: Facts, m: MetricFacts) -> Optional[SliceFacts]:
  return next((s for s in facts.slices if s.metric == m.label), None)


def regressions(facts: Facts) -> List[MetricFacts]:
  worse = sorted((m for m in facts.metrics if m.worse_runs), key=lambda m: -m.severity)
  # counters beside what matters (a metric that isn't a main one) are for the details
  return [m for m in worse if m.main or not any(o.main for o in worse)]


def improvements(facts: Facts) -> List[MetricFacts]:
  # 4 better and 3 worse of 200 runs isn't an improvement, whatever the average says
  better = sorted((m for m in facts.metrics if m.better_runs and m.better_runs >= 2 * m.worse_runs and m.summary != 'worse'), key=lambda m: -m.gain)
  # beside the main metrics, only what is large: a benchmark that takes half the time
  return [m for m in better if m.main] or [m for m in better if m.gain >= 0.1 and m.better_runs >= 0.75 * m.compared]


def is_both_ways(facts: Facts, m: MetricFacts) -> bool:
  """
  About as many runs get worse as better, and about as much: coin tosses split like this. Not when runs miss their target since,
  or when those that get worse have something in common. And when the summary or most of those runs get worse, only if no run
  gets much worse: one that explodes isn't a coin toss.
  """
  if m.newly_missed or m.severity > 1.5 * m.gain or slice_of(facts, m):
    return False
  if m.summary != 'worse' and m.better_runs >= m.worse_runs:
    return True
  return m.worse_runs < 2 * m.better_runs and m.worst_size < LARGE_CHANGE


def is_only_noise(facts: Facts, m: MetricFacts) -> bool:
  """Times that move both ways, on a few runs, or beside what the project watches: nothing says it's the change"""
  if not m.time or m.newly_missed:
    return False
  return not m.main or m.worse_runs * 3 <= m.compared and not slice_of(facts, m) or m.better_runs * 2 >= m.worse_runs and m.severity < 0.35


def regression_text(facts: Facts, m: MetricFacts) -> str:
  s = slice_of(facts, m)
  by = f"up to {m.worst_change}" if m.worse_runs > 1 else str(m.worst_change)
  if m.newly_missed and m.key != 'failed':
    by += f", past its target {m.target}"
  # QA-Board's own name for the failed tests of a test report (qaboard/junit.py)
  what = "Tests now fail" if m.key == 'failed' and m.better == 'lower' and m.newly_missed else f"{m.name} got worse"
  if m.mostly:
    # the most precise: where it's much worse than on the others
    text = f"{what} on {runs_of(facts, m, m.worse_runs)}, mostly {clean(m.mostly)} ({by})"
  elif s and not (s.runs == m.worse_runs == m.compared):
    text = f"{what} {'mostly' if s.elsewhere_worse else 'only'} on {clean(s.name)} runs ({s.worse_runs} of {s.runs}, {by})"
  else:
    better = f", better on {m.better_runs}" if m.better_runs >= m.worse_runs and not m.time else ''
    text = f"{what} on {runs_of(facts, m, m.worse_runs)} ({by}){better}"
  return text


def clean(name: str) -> str:
  name = ' '.join(name.split())
  return f'"{name if len(name) <= 60 else name[:59] + "…"}"'


def tests_text(facts: Facts) -> Optional[str]:
  """Fewer tests than in the reference: a suite goes green too when its failing tests are deleted"""
  tests, failed = facts.metric('tests'), facts.metric('failed')
  if tests is None or not tests.worse_runs or tests.better != 'higher':
    return None
  green = failed is not None and failed.new.split()[0] in ('0', '0.0')
  start = "No test fails, but fewer tests ran" if green else "Fewer tests ran"
  s = slice_of(facts, tests)
  return f"{start}: {tests.ref} → {tests.new}" + (f", all on {clean(s.name)}" if s and not s.elsewhere_worse else '')


def hidden(m: MetricFacts) -> bool:
  """Not where as many runs get better: we say so, and the average is right"""
  return m.summary != 'worse' and m.compared > 2 and m.better_runs < m.worse_runs


def names(metrics: List[MetricFacts], most: int = 2) -> str:
  shown = [m.label for m in metrics[:most]]
  if len(metrics) > most:
    return ', '.join(shown) + f" and {len(metrics) - most} more"
  return ' and '.join(shown)


# improvements named in the text
MAX_GAINS = 2


def gains_text(facts: Facts, gains: List[MetricFacts]) -> str:
  """PSNR (+3.6 dB) and Noise (-33%) improved, or "PSNR (+3.6 dB), Noise (-33%) and 1 more improved": the details have the others"""
  shown = [f"{m.label} ({m.change if m.summary == 'better' else f'up to {m.best_change}'})" for m in gains[:MAX_GAINS]]
  more = len(gains) - len(shown)
  return (f"{', '.join(shown)} and {more} more" if more else ' and '.join(shown)) + " improved"


def capitalized(sentence: str) -> str:
  """But not names like mAP or p99"""
  first = sentence.split()[0]
  return sentence if any(c.isupper() or c.isdigit() for c in first[1:]) else sentence[0].upper() + sentence[1:]


def details_of(facts: Facts) -> List[str]:
  found: List[str] = []
  if facts.removed:
    found.append(f"{plural(facts.removed, 'run')} of {facts.reference} {'has' if facts.removed == 1 else 'have'} no counterpart here: removed, or renamed")
  tests = tests_text(facts)
  if tests:
    found.append(tests)
  worse = regressions(facts)
  # those of a metric are said with it, below
  if facts.new_misses and not any(m.newly_missed >= facts.new_misses for m in worse[:4]):
    found.append(f"{misses_text(facts)}: {'; '.join(facts.new_miss_reasons)}")
  for m in [m for m in worse if m.key != 'tests' or not tests][:4]:
    text = regression_text(facts, m)
    if hidden(m):
      text += f". The {aggregation_name(m)} doesn't show it: {m.ref} → {m.new}"
    if m.time and is_small(m):
      text += ". Measured times vary from run to run"
    found.append(text)
  for m in improvements(facts)[:3]:
    change = f"{m.ref} → {m.new} ({m.change})" if m.summary == 'better' else f"up to {m.best_change}"
    met = f". {plural(m.newly_met, 'run')} now {'meets' if m.newly_met == 1 else 'meet'} its target {m.target}" if m.newly_met else ''
    found.append(f"{m.name} improved on {runs_of(facts, m, m.better_runs)}: {change}{met}")
  if facts.others_worse:
    found.append(f"{plural(facts.others_worse, 'other metric')} got worse on some runs, none of the project's main ones")
  if facts.added:
    found.append(f"{plural(facts.added, 'run')} {'has' if facts.added == 1 else 'have'} nothing to compare with in {facts.reference}")
  if facts.passed_after_retry:
    found.append(f"{plural(facts.passed_after_retry, 'run')} only passed after another attempt")
  return found


def not_compared_text(facts: Facts) -> str:
  arent, their = ("isn't", 'its') if facts.not_compared == 1 else ("aren't", 'their')
  return f"{plural(facts.not_compared, 'run')} {arent} compared with {facts.reference}: {their} annotations are different."


def misses_text(facts: Facts) -> str:
  return f"{plural(facts.new_misses, 'run')} now {'misses its' if facts.new_misses == 1 else 'miss their'} targets"


def failures_text(facts: Facts) -> str:
  if not facts.failed or not facts.reference_commit:
    return ''
  if facts.new_failures == facts.failed:
    return f"{'It' if facts.failed == 1 else 'They'} worked in {facts.reference}."
  if facts.new_failures:
    return f"{facts.new_failures} of them worked in {facts.reference}."
  if facts.known_failures == facts.failed:
    return f"{'It' if facts.failed == 1 else 'They'} failed in {facts.reference} too."
  return ''


def is_small(m: MetricFacts) -> bool:
  """A time that noise could move that much: less than half as much again"""
  match = re.fullmatch(r'[+-](\d+)%', m.worst_change or '')
  return match is not None and int(match.group(1)) < 50


def aggregation_name(m: MetricFacts) -> str:
  return {'sum': 'total', 'mean': 'average', 'geomean': 'geometric mean'}.get(m.aggregation, m.aggregation)


def run_with(facts: Facts, key: str) -> Optional[str]:
  """The run to open about a metric: the worst"""
  m = facts.metric(key)
  if m is None:
    return None
  return m.worst_run or next((r.alias for r in facts.first if f"{m.label} " in r.what), None)


def both_ways_text(facts: Facts, m: MetricFacts) -> str:
  average = f"the {aggregation_name(m)} is about the same" if m.summary == 'same' else f"{m.change} for the {aggregation_name(m)}"
  return f"{m.name} moved both ways: worse on {runs_of(facts, m, m.worse_runs)}, better on {m.better_runs} ({average})."


def nothing_notable(facts: Facts, noisy: List[MetricFacts], both_ways: List[MetricFacts]) -> str:
  slower = [m for m in noisy if m.main and m.summary == 'worse']
  if slower:
    # the page shows these numbers in red
    return f"No notable change besides {' and '.join(f'{m.label} ({m.change})' for m in slower[:2])}: times vary from run to run."
  moved = [m for m in both_ways if m.main and not m.time]
  if moved:
    return both_ways_text(facts, moved[0])
  return "No notable change in the metrics."


def first_crash(facts: Facts) -> Optional[str]:
  return next((r.alias for r in facts.first if r.what.startswith('crashed')), None)


def view_of(facts: Facts) -> View:
  if facts.itself or not any(m.main for m in facts.metrics):
    if facts.not_compared and facts.status == 'complete' and not facts.itself:
      # nothing else is
      return View('unknown', not_compared_text(facts), failures_text(facts), first_crash(facts))
    # compared with itself, or without the project's key metrics (we don't know what matters): say nothing
    return View('unknown')
  failures, crashed = failures_text(facts), first_crash(facts)
  if facts.status == 'running':
    # the page says that runs aren't finished
    return View('wait', failures=failures, start=crashed)
  if facts.status == 'missing':
    return View('unknown', failures=failures, start=crashed)
  if facts.unlike * 2 >= facts.runs:
    # e.g. a tuning: each run is compared with the reference's only run of its input. Tuning analysis compares them
    return View('unknown')

  moved = regressions(facts)
  noisy = [m for m in moved if is_only_noise(facts, m)]
  balanced = [m for m in moved if m not in noisy and is_both_ways(facts, m)]
  worse = [m for m in moved if m not in noisy and m not in balanced]
  tests = tests_text(facts)
  # deleting the tests that fail isn't an improvement
  gains = [m for m in improvements(facts) if m not in worse and not (tests and m.key == 'failed')]
  bad: List[str] = []
  start = None
  both_ways = False
  if tests:
    bad.append(f"{tests}.")
    start = run_with(facts, 'tests')
  if facts.removed:
    bad.append(f"{plural(facts.removed, 'run')} of {facts.reference} {'is' if facts.removed == 1 else 'are'} gone.")
  if worse and not tests:
    first = worse[0]
    if facts.new_misses and not first.newly_missed:
      bad.append(f"{misses_text(facts)}.")
      start = next((r.alias for r in facts.first if r.new and r.alias != crashed), None)
    text = regression_text(facts, first)
    others = [m for m in worse[1:] if m.severity >= 0.25 * first.severity]
    if others:
      text += f". So did {names(others)}"
    if hidden(first):
      text += f". The {aggregation_name(first)} hides it"
    bad.append(f"{text}.")
    start = start or run_with(facts, first.key)
    both_ways = first.better_runs >= first.worse_runs and not first.time
  elif facts.new_misses and not tests:
    bad.append(f"{misses_text(facts)}.")
    start = next((r.alias for r in facts.first if r.new and r.alias != crashed), None)

  exception = next((m for m in balanced if m.main and m.worst_size >= LARGE_CHANGE and m in gains[:MAX_GAINS]), None)

  sentences = bad[:2]
  if gains and len(bad) < 2:
    text = gains_text(facts, gains)
    if not bad:
      nothing_worse = not facts.failed and not facts.not_compared and not facts.others_worse and not any(m.worse_runs for m in facts.metrics)
      sentences = [f"{text}, and nothing got worse." if nothing_worse else f"{text}."]
      if exception:
        # most of its runs get better: that's first
        sentences.append(f"Not on every run: {exception.label} got worse on {runs_of(facts, exception, exception.worse_runs)} ({'up to ' if exception.worse_runs > 1 else ''}{exception.worst_change}).")
        bad, start = sentences[1:], run_with(facts, exception.key)
    elif not worse:
      # runs that are gone didn't buy it
      sentences.append(f"{text}.")
    elif gains[0].gain > 2 * worse[0].severity:
      # what the change is about comes first
      sentences = [f"{text}.", *[f"But {b if any(c.isupper() for c in b.split()[0][1:]) else b[0].lower() + b[1:]}" for b in bad]]
    else:
      sentences.append(f"In exchange, {text}.")
  lower = next((m for m in balanced if m.main and not m.time and m.summary == 'worse'), None)
  if sentences and lower and len(sentences) < 2:
    # the page shows its average in red
    sentences.append(both_ways_text(facts, lower))
  if not sentences:
    sentences = [nothing_notable(facts, noisy, balanced)]
  if facts.settings_change and (facts.other_settings - facts.unlike) * 2 >= facts.runs:
    sentences.append(f"The settings changed too: {facts.settings_change}.")
  if facts.not_compared:
    sentences.append(not_compared_text(facts))
  text = ' '.join(capitalized(s) for s in sentences)
  tone = 'mixed' if bad and (gains or both_ways) else 'look' if bad or facts.new_failures else 'fine'
  return View(tone, text, failures, crashed or start, [d for d in details_of(facts) if d not in text][:MAX_DETAILS])
