"""
The facts a point of view is made from. `facts_of()` reads the server's comparison through qaboard/evidence/answers.py (its numbers, its
new failures), and adds what a list of averages doesn't say:
- **slices**: the runs that get worse have something in common the others don't have (a folder of inputs, a configuration);
- **hidden regressions**: a metric whose summary is the same or better, and that gets much worse on some runs;
- **runs that are gone**: the reference has runs that nothing here matches;
- **other settings**: whether runs are compared with runs of the same settings, and if not, what changed.
For `qa gate`. The web app has the same in JavaScript, to follow filters without asking the server: webapp/src/pointOfView/facts.js,
tested on the same cases (tests/fixtures/point-of-view.json). Change one, change the other.
"""
import copy
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..evidence import answers as evidence
from ..key_metrics import AUTOMATIC_METRICS, with_key_metrics
from ..matching import is_comparable
from ..tolerance import within_tolerance
from ..evidence.base import Api, reference_ref, run_ref

# Relative changes up to this are small, like the web app's (small_change in webapp/src/selectors/attention.js)
SMALL_CHANGE = 0.002
# Times measured once move by themselves. For both: when the project gives no tolerance (qaboard/tolerance.py), else it decides
SMALL_TIME_CHANGE = 0.10
TIME_UNITS = {'s', 'ms', 'us', 'µs', 'μs', 'ns', 'min', 'fps', 'req/s'}
TIME_NAME = re.compile(r'(^|_)(runtime|latency|duration|time|elapsed|throughput|goodput|fps)(_|$)', re.IGNORECASE)
MAX_METRICS = 9
MAX_RUNS = 6
MAX_SLICES = 4
MAX_VALUE = 30


@dataclass
class MetricFacts:
  key: str
  label: str                       # short: "Overshoot"
  name: str                        # in full, once per text: "Edge overshoot (halos)"
  better: str                      # higher, lower
  main: bool                       # one of those the project summarizes its results with
  time: bool
  target: Optional[str]
  ref: str
  new: str
  change: str
  summary: str                     # better, worse, same: the summary's change, small changes are "same"
  aggregation: str
  compared: int
  better_runs: int
  worse_runs: int
  worst_change: Optional[str] = None    # of the run it gets worse on most
  worst_run: Optional[str] = None
  best_change: Optional[str] = None
  newly_missed: int = 0            # runs that met its target in the reference, and don't here
  newly_met: int = 0               # the other way
  mostly: Optional[str] = None     # the run, or the folder, where it's at least 3 times worse than on the others
  worst_size: float = 0.0          # of worst_change, relative
  # how much it matters, to order them: not shown
  severity: float = 0.0
  gain: float = 0.0


@dataclass
class SliceFacts:
  """Runs that get worse on a metric together, when the others don't"""
  name: str
  metric: str
  worse_runs: int
  runs: int
  change: str                      # the median change of those that get worse in the slice
  elsewhere_worse: int
  elsewhere_runs: int


@dataclass
class RunFacts:
  alias: str                       # r1, r2...
  run_id: Any
  reference_run_id: Any
  name: str
  what: str
  new: bool = False                # crashed, or misses its targets, when its reference run doesn't


@dataclass
class Facts:
  project: str
  commit: str
  batch: str
  reference: str
  reference_commit: Optional[str]
  status: str                      # complete, running, missing
  notes: List[str]
  runs: int
  unfinished: int
  failed: int
  new_failures: int
  known_failures: int              # that failed in the reference too
  misses: int
  new_misses: int
  new_miss_reasons: List[str]
  added: int                       # runs without a reference run
  removed: int                     # reference runs that nothing matches
  other_settings: int              # compared with a run of other settings
  passed_after_retry: int
  # the same batch on both sides, e.g. a project's first commit: nothing can differ
  itself: bool = False
  # of those of other settings, compared with a run that others are compared with too: a tuning's, or a new configuration's. Not the same test
  unlike: int = 0
  # that worked, like their reference run, and aren't compared with it: they didn't get the same annotations (is_comparable in qaboard/matching.py)
  not_compared: int = 0
  # what changed in the settings of the others, e.g. "prompt v3 instead of v2", or only their names: "prompt, model"
  settings_change: Optional[str] = None
  metrics: List[MetricFacts] = field(default_factory=list)
  others_worse: int = 0            # metrics left out of `metrics`, that get worse on some runs
  slices: List[SliceFacts] = field(default_factory=list)
  first: List[RunFacts] = field(default_factory=list)

  def metric(self, key: str) -> Optional[MetricFacts]:
    return next((m for m in self.metrics if m.key == key), None)

  def run(self, alias: str) -> Optional[RunFacts]:
    return next((r for r in self.first if r.alias == alias), None)


def is_time(key: str, suffix: str) -> bool:
  return suffix.strip().lower() in TIME_UNITS or bool(TIME_NAME.search(key))


def in_units(info: Dict[str, Any]) -> bool:
  """Whether changes read in the metric's unit: a relative change of a dB or of a percentage says little"""
  suffix = (info.get('suffix') or '').strip()
  return info.get('change') == 'absolute' or suffix in ('dB', '%')


def number_text(value: Optional[float], info: Dict[str, Any]) -> str:
  """Four digits, and counts in full"""
  suffix, scale = info.get('suffix') or '', info.get('scale') or 1.0
  if value is None or not isinstance(value, (int, float)) or not math.isfinite(value):
    return '-'
  shown = float(value * scale)
  size = abs(shown)
  if shown.is_integer() and size < 1e6:
    return f"{int(shown)}{suffix}"
  text = f"{shown:.4g}" if size < 1 or size >= 1e6 else f"{shown:.{max(0, 3 - int(math.log10(size)))}f}"
  # 4.000% says no more than 4%
  return (re.sub(r'\.?0+$', '', text) if '.' in text and 'e' not in text else text) + suffix


def rounded(value: float) -> float:
  """Three digits are enough for a change"""
  return float(f"{value:.3g}") if math.isfinite(value) else value


def change_text(new: float, ref: float, info: Dict[str, Any]) -> str:
  """In the metric's unit where it's how people think (dB, percentages, counts), else relative"""
  suffix, scale = info.get('suffix') or '', info.get('scale') or 1.0
  delta = (new - ref) * scale
  # counts, while they're small enough to picture: 24 fewer tests, but ×60 bytes
  if not suffix and float(new * scale).is_integer() and float(ref * scale).is_integer() and max(abs(new), abs(ref)) * scale < 10_000:
    return f"{int(delta):+d}"
  if in_units(info) or ref == 0:
    unit = ' pts' if suffix.strip() == '%' else suffix
    return f"{rounded(delta):+g}{unit}"
  relative = 100 * (new - ref) / abs(ref)
  if relative >= 900 and ref > 0:
    return f"×{rounded(new / ref):g}"
  return f"{relative:+.0f}%" if abs(relative) >= 10 else f"{relative:+.2g}%"


def size_of(new: float, ref: float, info: Dict[str, Any]) -> float:
  """How big a change is, to compare metrics: relative, capped. 1 dB is about 12% of an amplitude."""
  if (info.get('suffix') or '').strip() == 'dB':
    return min(3.0, abs(new - ref) * 0.12)
  if new > 0 and ref > 0:
    # five times faster is as big as five times slower: 80% less, and 400% more
    return min(3.0, abs(math.log(new / ref)))
  change = evidence.change_of(new, ref)
  return min(3.0, abs(change)) if change is not None else 0.0


def shown_size(change: 'Change', info: Dict[str, Any]) -> float:
  """What change_text() writes, to find the largest: 10 pts is more than 8 pts, whatever they were before"""
  delta = abs(change.new - change.ref)
  return delta if in_units(info) or change.ref == 0 else delta / abs(change.ref)


def attributes(test: Dict[str, Any]) -> Tuple[str, ...]:
  """What a run can share with others: the folders of its input, the input, its configurations"""
  path = str(test.get('test_input_path') or '')
  folders = path.split('/')[:-1]
  names = ['/'.join(folders[:i + 1]) + '/' for i in range(len(folders))]
  configs = [c for c in (test.get('configurations') or []) if isinstance(c, str)]
  # the words of its name: steady-high and bursty-high have "high" in common
  words = [w for w in re.split(r'[-_. ]+', path.split('/')[-1].rsplit('.', 1)[0]) if len(w) > 2 and not w.isdigit()]
  return tuple(dict.fromkeys([*names, *configs, path, *words]))


@dataclass
class Change:
  test: Dict[str, Any]
  new: float
  ref: float
  gain: float      # > 0: better
  size: float
  small: bool      # within the metric's tolerance
  traits: Sequence[str] = ()    # attributes() of its test


def is_small(new: Any, ref: Any, info: Dict[str, Any], threshold: float) -> bool:
  if info.get('tolerance') is not None:
    return within_tolerance(new, ref, info)
  change = evidence.change_of(new, ref)
  return change is None or abs(change) <= threshold


def changes_of(tests: Sequence[Dict[str, Any]], key: str, info: Dict[str, Any], threshold: float, traits: Dict[Any, Tuple[str, ...]]) -> List[Change]:
  changes = []
  for test in tests:
    cell = (test.get('metrics') or {}).get(key) or {}
    gain = evidence.improvement(cell, bool(info['smaller_is_better']))
    if gain is None or test.get('is_failed') or test.get('reference_is_failed'):
      continue
    changes.append(Change(test, cell['new'], cell['ref'], gain, size_of(cell['new'], cell['ref'], info), is_small(cell['new'], cell['ref'], info, threshold), traits[test['id']]))
  return changes


def misses(value: float, info: Dict[str, Any]) -> bool:
  target = info.get('target')
  if not isinstance(target, (int, float)) or isinstance(target, bool):
    return False
  return value > target if info['smaller_is_better'] else value < target


def value_text(value: Any) -> str:
  text = ' '.join(evidence.setting_text(value).split())
  return text if len(text) <= MAX_VALUE else text[:MAX_VALUE - 1] + '…'


def settings_change(test: Dict[str, Any]) -> Dict[str, str]:
  """How a run's settings differ from its reference run's: {"prompt": "prompt v3 instead of v2"}. Empty when they're the same"""
  other = test.get('reference_mismatch') or {}
  if not test.get('reference_id'):
    return {}
  found = {}
  if other.get('platform') is not None:
    found['the platform'] = f"{value_text(test.get('platform'))} instead of {value_text(other['platform'])}"
  # settings with a name, by their name: not the JSON of the configuration they're in
  named: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
  if other.get('configurations') is not None:
    configs = (test.get('configurations') or [], other['configurations'] or [])
    new, ref = ([value_text(c) for c in some if not isinstance(c, dict)] for some in configs)
    added, gone = [c for c in new if c not in ref], [c for c in ref if c not in new]
    if added and gone:
      found['the configurations'] = f"{', '.join(added)} instead of {', '.join(gone)}"
    elif added or gone:
      found['the configurations'] = f"{'with' if added else 'without'} {', '.join(added or gone)}"
    new, ref = ({k: v for c in some if isinstance(c, dict) for k, v in evidence.leaf_settings(c).items()} for some in configs)
    named.append((new, ref))
  if other.get('extra_parameters') is not None:
    named.append((evidence.leaf_settings(test.get('extra_parameters') or {}), evidence.leaf_settings(other['extra_parameters'])))
  for new, ref in named:
    for key in sorted({*new, *ref}):
      if key not in ref:
        found[key] = f"{key} {value_text(new[key])}"
      elif key not in new:
        found[key] = f"without {key}"
      elif new[key] != ref[key]:
        found[key] = f"{key} {value_text(new[key])} instead of {value_text(ref[key])}"
  return found


def common_change(changes: List[Dict[str, str]]) -> Optional[str]:
  """What changed in the settings of most runs: with the values when they all have the same"""
  if not changes:
    return None
  names = [name for name, count in Counter(name for change in changes for name in change).most_common(3) if count * 2 >= len(changes)]
  texts = {name: {change[name] for change in changes if name in change} for name in names}
  if names and len(names) <= 2 and all(len(t) == 1 for t in texts.values()):
    return ' and '.join(t for name in names for t in texts[name])
  return ', '.join(names) or None


def find_slices(changes: List[Change], key: str, info: Dict[str, Any]) -> List[Tuple[float, SliceFacts]]:
  worse = [c for c in changes if c.gain < 0 and not c.small]
  if not worse or len(worse) == len(changes):
    return []
  # only counts: there can be thousands of runs, and as many names
  runs, bad = (Counter(name for c in some for name in c.traits) for some in (changes, worse))
  found = []
  for name, inside in runs.items():
    outside, inside_worse, outside_worse = len(changes) - inside, bad[name], len(worse) - bad[name]
    if inside_worse < 2 or not outside:
      continue
    # fewer of them are enough when no other run gets worse, the more so when there are many
    enough = 0.75 if outside_worse else 0.5 if inside_worse < 4 else 0.25
    if inside_worse / inside < enough or outside_worse / outside > 0.25:
      continue
    ordered = sorted((c for c in worse if name in c.traits), key=lambda c: c.gain)
    typical = ordered[(len(ordered) - 1) // 2]
    slice_ = SliceFacts(name=name, metric=info.get('label') or key, worse_runs=inside_worse, runs=inside,
                        change=change_text(typical.new, typical.ref, info), elsewhere_worse=outside_worse, elsewhere_runs=outside)
    coverage = inside_worse / len(worse)
    # what has all the bad runs says more than what has only the worst of them
    found.append((coverage ** 2 * (inside_worse / inside - outside_worse / outside) * (1 + typical.size), slice_))
  return sorted(found, key=lambda f: -f[0])[:1]


def run_name(test: Dict[str, Any], index: Any) -> str:
  """Its input, with its named configurations when they're enough to tell it from the other runs of this input, else the settings they don't all have"""
  names = lambda t: tuple(c for c in t.get('configurations') or [] if isinstance(c, str))  # noqa: E731
  same = index.get(evidence.test_key(test), [])
  name = evidence.test_name(test)
  if len(same) <= 1:
    return name
  if sum(names(t) == names(test) for t in same) == 1:
    return f"{name} ({', '.join(names(test)) or 'no configuration'})"
  others = [set(evidence.settings_texts(t)) for t in same]
  details = [text for text in evidence.settings_texts(test) if not all(text in settings for settings in others)]
  if test.get('platform') and any(t.get('platform') != test['platform'] for t in same):
    details.insert(0, str(test['platform']))
  return f"{name} ({', '.join(details)})" if details else name


def concentrated(worse: List[Change], index: Any) -> Optional[str]:
  """Where a metric gets much worse than on the other runs it gets worse on (largest first): an input, or a folder"""
  if len(worse) < 3:
    return None
  most = [c for c in worse if c.size * 3 >= worse[0].size]
  if len(most) == len(worse):
    return None
  if len(most) == 1:
    return run_name(most[0].test, index)
  others = {name for c in worse if c.size * 3 < worse[0].size for name in c.traits}
  # the most precise thing they share, that the others don't
  only = [name for name in most[0].traits if name not in others and all(name in c.traits for c in most[1:])]
  return max(only, key=len) if only else None


def remembering(api: Api) -> Api:
  """The same API, asked once for each thing: the comparison is read here and by evidence.compare()"""
  api = copy.copy(api)
  ask, answers = api.get, {}

  def get(path: str, params: Optional[Dict[str, Any]] = None) -> Any:
    key = (path, json.dumps(params or {}, sort_keys=True))
    if key not in answers:
      answers[key] = ask(path, params)
    return answers[key]
  api.get = get
  return api


def key_metrics_of(metrics: Dict[str, Any]) -> List[str]:
  """
  The key metrics of a project: those its owners chose or its code marks (`with_key_metrics` made them the file's lists), else
  the file's, like attention_metrics in webapp/src/selectors/attention.js. None: we don't guess, as key_metrics() would.
  """
  for keys in (metrics.get('summary_metrics'), metrics.get('main_metrics'), [metrics.get('default_metric')]):
    if usable := [k for k in keys or [] if isinstance(k, str) and k not in AUTOMATIC_METRICS]:
      return usable
  return []


def facts_of(api: Api, selection: evidence.Selection, metrics: Optional[Dict[str, Any]] = None) -> Facts:
  """`metrics`: the metrics file of these results, with_key_metrics() applied. Without it, the project's latest."""
  api = remembering(api)
  data = evidence.compare(api, selection).data
  comparison, _ = evidence.fetch_comparison(api, selection)
  if data['reference'].get('batch') and (comparison.get('reference') or {}).get('id') != data['reference'].get('id'):
    # compare() fell back on the reference's CI runs: read the same
    selection = copy.copy(selection)
    selection.reference_label = data['reference']['batch']
    comparison, _ = evidence.fetch_comparison(api, selection)
  tests: List[Dict[str, Any]] = comparison.get('tests') or []
  index = evidence.tests_by_name(tests)
  traits = {t['id']: attributes(t) for t in tests}
  project = api.project(selection.project)
  if metrics is None:
    metrics = with_key_metrics({**(project.get('qatools_metrics') or {}), 'available_metrics': evidence.metric_definitions(project)}, project.get('metrics_settings'))
  main = key_metrics_of(metrics)
  commit, ref = data['commit'], data['reference']
  runs, ref_runs = commit.get('runs') or {}, ref.get('runs') or {}
  matched = {t['reference_id'] for t in tests if t.get('reference_id') is not None}
  complete = data['status'] == 'complete'
  # `qa --label smoke` runs fewer tests than the CI on purpose
  same_label = (ref.get('batch') or selection.label) == selection.label
  differences = {t['id']: change for t in tests if (change := settings_change(t))}
  shared = Counter(t.get('reference_id') for t in tests)
  unlike = {t['id'] for t in tests if t['id'] in differences and shared[t['reference_id']] > 1}
  not_compared = {t['id'] for t in tests if t['id'] not in unlike and not is_comparable(t) and not t.get('is_failed') and not t.get('reference_is_failed')}
  # the page asks for the commit it compares with, that can be a milestone or an old commit: its branch isn't its name, and the
  # page says above which it is
  ref_name = str(ref.get('name') or 'its reference')
  if evidence.is_sha(ref_name):
    ref_name = 'the reference'

  facts = Facts(
    project=selection.project, commit=commit.get('id') or selection.commit, batch=selection.label,
    reference=ref_name, reference_commit=ref.get('id'),
    status=data['status'], notes=[m for m in data['messages'] if not m.startswith('Some runs are still running')],
    runs=runs.get('total', len(tests)), unfinished=runs.get('pending', 0) + ref_runs.get('pending', 0),
    failed=data['failed'], new_failures=data['new_failures'],
    known_failures=sum(f['reference_failed'] is True for f in data['failures']), misses=data['missed'], new_misses=data['new_misses'],
    new_miss_reasons=list(dict.fromkeys(m['reason'] for m in data['misses'] if m['reference_missed'] is False))[:3],
    added=data['unmatched'], removed=max(0, ref_runs.get('total', 0) - len(matched)) if complete and same_label else 0,
    other_settings=len(differences), unlike=len(unlike), not_compared=len(not_compared), settings_change=common_change([change for id_, change in differences.items() if id_ not in unlike]),
    itself=same_label and commit.get('id') is not None and commit.get('id') == ref.get('id'),
    passed_after_retry=sum((commit.get('reruns') or {}).get(k, 0) for k in ('after_failure', 'after_unfinished')),
  )

  infos = comparison.get('metrics') or {}
  worst_runs: Dict[Any, List[Tuple[float, str]]] = {}
  slices: List[Tuple[float, SliceFacts]] = []
  for row in data['metrics']:
    key, info = row['metric'], infos.get(row['metric']) or {}
    if row['smaller_is_better'] is None or key in AUTOMATIC_METRICS:
      continue
    # with a tolerance, the project said which changes of this time matter
    time = is_time(key, info.get('suffix') or '') and info.get('tolerance') is None
    threshold = SMALL_TIME_CHANGE if time else SMALL_CHANGE
    changes = changes_of([t for t in tests if t['id'] not in unlike and t['id'] not in not_compared], key, info, threshold, traits)
    if not changes:
      continue
    worse = sorted((c for c in changes if c.gain < 0 and not c.small), key=lambda c: -c.size)
    better = sorted((c for c in changes if c.gain > 0 and not c.small), key=lambda c: -c.size)
    # by more than the tolerance: a value next to its target crosses it by chance
    newly_missed = [c for c in worse if misses(c.new, info) and not misses(c.ref, info)]
    newly_met = [c for c in better if misses(c.ref, info) and not misses(c.new, info)]
    worst = max(worse, key=lambda c: shown_size(c, info)) if worse else None
    best = max(better, key=lambda c: shown_size(c, info)) if better else None
    fmt = lambda v: number_text(v, info)  # noqa: E731
    new, reference = row['new'], row['ref']
    change = evidence.change_of(new, reference)
    summary = 'same' if change is None or is_small(new, reference, info, threshold) else 'better' if (change < 0) == row['smaller_is_better'] else 'worse'
    is_main = key in main
    weight = (1.0 if is_main else 0.3) * (0.5 if time else 1.0)
    share = lambda some: math.sqrt(len(some) / len(changes))  # noqa: E731
    target = info.get('target')
    facts.metrics.append(MetricFacts(
      key=key, label=info.get('short_label') or info.get('label') or key, name=info.get('label') or key,
      better='lower' if row['smaller_is_better'] else 'higher', main=is_main, time=time,
      target=f"{'≤' if row['smaller_is_better'] else '≥'} {fmt(target)}" if isinstance(target, (int, float)) else None,
      ref=fmt(reference), new=fmt(new), change=change_text(new, reference, info) if new is not None and reference is not None else '-',
      summary=summary, aggregation=row['aggregation'] or 'median', compared=len(changes), better_runs=len(better), worse_runs=len(worse),
      worst_change=change_text(worst.new, worst.ref, info) if worst else None,
      best_change=change_text(best.new, best.ref, info) if best else None,
      newly_missed=len(newly_missed), newly_met=len(newly_met), mostly=concentrated(worse, index),
      worst_size=worse[0].size if worse else 0.0,
      severity=weight * (worse[0].size * share(worse) + (1.0 if newly_missed else 0)) if worse else 0.0,
      gain=weight * (better[0].size * share(better) + (0.5 if newly_met else 0)) if better else 0.0,
    ))
    label = facts.metrics[-1].label
    for c in worse:
      worst_runs.setdefault(c.test['id'], []).append((weight * c.size, f"{label} {fmt(c.ref)} -> {fmt(c.new)} ({change_text(c.new, c.ref, info)})"))
    slices += [(score * weight, s) for score, s in find_slices(changes, key, {**info, 'label': label})]

  # what moves nowhere and isn't main says nothing. Of the others, what moved most, either way
  ordered = sorted((m for m in facts.metrics if m.main or m.worse_runs or m.better_runs), key=lambda m: (not m.main, -max(m.severity, m.gain)))
  facts.metrics, facts.others_worse = ordered[:MAX_METRICS], sum(1 for m in ordered[MAX_METRICS:] if m.worse_runs)
  facts.slices = [s for _, s in sorted(slices, key=lambda s: -s[0]) if any(m.label == s.metric for m in facts.metrics)][:MAX_SLICES]
  facts.first = first_runs(tests, index, data, worst_runs)
  for m in facts.metrics:
    m.worst_run = next((r.alias for r in facts.first if m.worst_change and f"{m.label} " in r.what and f"({m.worst_change})" in r.what), None)
  return facts


def first_runs(tests: List[Dict[str, Any]], index: Any, data: Dict[str, Any], worst_runs: Dict[Any, List[Tuple[float, str]]]) -> List[RunFacts]:
  """Crashes first, then missed targets, then what gets worse most. One run per kind before a second of the same"""
  by_ref = {str(run_ref(t)): t for t in tests}
  chosen: List[RunFacts] = []

  def add(test: Dict[str, Any], what: str, new: bool = False):
    if len(chosen) < MAX_RUNS and all(r.run_id != run_ref(test) for r in chosen):
      chosen.append(RunFacts(f"r{len(chosen) + 1}", run_ref(test), reference_ref(test), run_name(test, index), what, new))
  worse = sorted(worst_runs.items(), key=lambda w: -max(size for size, _ in w[1]))
  what_of = {id_: '; '.join(text for _, text in sorted(texts, key=lambda t: -t[0])[:3]) for id_, texts in worst_runs.items()}
  tests_by_id = {t['id']: t for t in tests}
  failures = sorted(data['failures'], key=lambda f: f['reference_failed'] is not False)
  for f in [f for f in failures if f['reference_failed'] is not True][:2]:
    add(by_ref[str(f['run_id'])], 'crashed' + ('' if f['reference_failed'] is False else ', no reference run'), f['reference_failed'] is False)
  for m in [m for m in data['misses'] if m['reference_missed'] is False][:2]:
    test = by_ref[str(m['run_id'])]
    add(test, '; '.join(filter(None, [f"now misses its target: {m['reason']}", what_of.get(test['id'])])), True)
  for id_, _ in worse[:MAX_RUNS]:
    add(tests_by_id[id_], what_of[id_])
  return chosen
