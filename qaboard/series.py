"""
The values a run logs while it runs, e.g. a training's loss at each step: its series.

A run saves two files in its output directory:

    series.jsonl   everything logged, one line per call, appended as the run goes:
                     {"_step": 120, "_time": 1731500000.5, "train/loss": 0.31, "lr": 0.001}
    series.json    the same, with at most ~1000 points per series: what the web app plots. It is small whatever
                   the length of the run, and replaced atomically, so it can be read while the run writes.

`series.jsonl` is the record: `read_series()` (and `run.series(key)`) read it. Programs in any language can write it,
the web app reads it too when there is no series.json. Values are numbers; NaN and infinities are the texts "NaN",
"Infinity" and "-Infinity", since JSON has no numbers for them.

`series.json` keeps, for each series, buckets of consecutive points: their last step and time, the mean of their
values, and their minimum and maximum, so that a spike between two plotted points still shows. When a series has
twice the points we keep, neighbor buckets are merged: memory and the file stay bounded, and old and recent values
have the same resolution.

    {"format": "qaboard-series", "version": 1, "started_at": 1731500000.5, "updated_at": 1731503600.1,
     "series": {"train/loss": {"points": 120000, "step": [...], "time": [...], "value": [...], "min": [...], "max": [...]}}}

`time` is in seconds since `started_at`. `min` and `max` are there once buckets hold several points.

A series can have another series as its horizontal axis, e.g. "val/loss" by "epoch" (`SeriesWriter.set_axis`, from
`start_run(x=...)` or wandb's `define_metric(step_metric=...)`). Its buckets then also keep the value of that series at
their last point: the one logged with it, else the last one logged before. Exact whatever the downsampling, unlike
matching the two series' steps once they are downsampled. The declarations are kept for `resume`:

    {..., "axes": {"val/*": "epoch"},
     "series": {"val/loss": {..., "axis": "epoch", "x": [1, 2, ...]}}}

Values that are about a moment rather than a step, a robot's speed, have the axis "time" (`SeriesWriter(by_time_since=...)`):
`x` is then the same as `time`.

The web app reads both files into the same model (webapp/src/viewers/series/series.js): both are tested on
tests/fixtures/series/. Change one, change the other.

This module only needs the standard library, and imports nothing from qaboard.
"""
import contextlib
import json
import math
import os
import re
import threading
import time as time_module
import uuid
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, ContextManager, IO, NamedTuple
from collections.abc import Iterable, Iterator, Mapping

HISTORY = 'series.jsonl'
SUMMARY = 'series.json'
FORMAT = 'qaboard-series'
VERSION = 1
# In each line of series.jsonl
STEP = '_step'
TIME = '_time'
# Series keep between MAX_POINTS and 2 x MAX_POINTS buckets in series.json
MAX_POINTS = 500
NON_FINITE = {'NaN': math.nan, 'Infinity': math.inf, '-Infinity': -math.inf}
# What the web app calls the steps and the time on its horizontal axis: not names of axes
NOT_AXES = ('step', 'time')
# Like the web app (is_series in webapp/src/viewers/series/series.js, both tested on tests/fixtures/file-types.json):
# series.json, results/series.jsonl, train.series.json... Other names need `type: series`
FILE_PATTERN = re.compile(r'(^|/)([^/]*[._-])?series\.(json|jsonl|ndjson)$', re.IGNORECASE)


def is_series(path: str | Path) -> bool:
  """Whether a file is named like series, as the web app's series viewer recognizes them"""
  return bool(FILE_PATTERN.search(Path(path).as_posix()))


class Point(NamedTuple):
  step: int
  value: float
  time: float   # seconds since the epoch


def flatten(values: Mapping[str, Any], prefix: str = '') -> dict[str, Any]:
  """{"train": {"loss": 1}} -> {"train/loss": 1}"""
  flat: dict[str, Any] = {}
  for key, value in values.items():
    name = f"{prefix}{key}"
    if isinstance(value, Mapping):
      flat.update(flatten(value, f"{name}/"))
    else:
      flat[name] = value
  return flat


def as_number(value: Any) -> float:
  """
  A logged value as a Python number: numbers, booleans, and what has an `.item()` that gives one (numpy scalars,
  0-d arrays, PyTorch and TensorFlow scalars). Raises TypeError for anything else.
  """
  if isinstance(value, bool):
    return int(value)
  if isinstance(value, (int, float)):
    return value
  if not isinstance(value, (str, bytes)) and hasattr(value, 'item'):
    try:
      item = value.item()
    except Exception as e:
      raise TypeError(f"expected a number, got {type(value).__name__} ({e})") from e
    if isinstance(item, bool):
      return int(item)
    if isinstance(item, (int, float)):
      return item
  raise TypeError(f"expected a number, got {type(value).__name__}")


def _encode(value: float) -> int | float | str:
  if isinstance(value, float) and not math.isfinite(value):
    return 'NaN' if math.isnan(value) else ('Infinity' if value > 0 else '-Infinity')
  return value


def _decode(value: Any) -> float | None:
  """A value of series.jsonl as a number, None if it isn't one"""
  if isinstance(value, bool):
    return None
  if isinstance(value, (int, float)):
    return value
  if isinstance(value, str):
    return NON_FINITE.get(value)
  return None


def _round(value: float) -> float:
  """6 significant digits: plenty for a plot, and series.json stays small"""
  return float(f"{value:.6g}")


def _round_time(seconds: float) -> float:
  """To the millisecond, halves up like Math.round() in the web app: round() takes them to the even one"""
  milliseconds = seconds * 1000
  if not math.isfinite(milliseconds):
    return seconds
  below = math.floor(milliseconds)
  return (below + (milliseconds - below >= 0.5)) / 1000


def _round_x(value: float) -> float:
  """Values of an axis: whole numbers as they are (step 1234567 is not 1234570), others like values"""
  if isinstance(value, int) or value == int(value):
    return int(value)
  return _round(value)


class Downsampled:
  """A series with a bounded number of points: buckets of `stride` consecutive values."""
  __slots__ = ('max_points', 'stride', 'points', 'buckets', 'axis')

  def __init__(self, max_points: int = MAX_POINTS):
    self.max_points = max(2, max_points)
    self.stride = 1
    self.points = 0
    # [last step, last time, sum of the finite values, how many are finite, min, max, how many values, last x]
    self.buckets: list[list[Any]] = []
    # the name of the series that is its horizontal axis, if it has one: x is its value at each bucket's last point
    self.axis: str | None = None

  def add(self, step: int, value: float, time: float, x: float | None = None) -> None:
    self.points += 1
    finite = math.isfinite(value)
    bucket = self.buckets[-1] if self.buckets else None
    if bucket is None or bucket[6] >= self.stride:
      self.buckets.append([step, time, value if finite else 0.0, int(finite), value if finite else None, value if finite else None, 1, x])
      if len(self.buckets) > 2 * self.max_points:
        self._halve()
      return
    bucket[0], bucket[1], bucket[7] = step, time, x
    bucket[6] += 1
    if finite:
      bucket[2] += value
      bucket[3] += 1
      bucket[4] = value if bucket[4] is None else min(bucket[4], value)
      bucket[5] = value if bucket[5] is None else max(bucket[5], value)

  def _halve(self) -> None:
    merged = []
    for i in range(0, len(self.buckets) - 1, 2):
      a, b = self.buckets[i], self.buckets[i + 1]
      lows = [v for v in (a[4], b[4]) if v is not None]
      highs = [v for v in (a[5], b[5]) if v is not None]
      merged.append([b[0], b[1], a[2] + b[2], a[3] + b[3], min(lows) if lows else None, max(highs) if highs else None, a[6] + b[6], b[7]])
    if len(self.buckets) % 2:
      merged.append(self.buckets[-1])
    self.buckets = merged
    self.stride *= 2

  def to_dict(self, started_at: float = 0.0) -> dict[str, Any]:
    series: dict[str, Any] = {
      'points': self.points,
      'step': [b[0] for b in self.buckets],
      'time': [_round_time(b[1] - started_at) for b in self.buckets],
      # buckets without a finite value (NaN, infinities) are null: a gap in the plot
      'value': [_round(b[2] / b[3]) if b[3] else None for b in self.buckets],
    }
    if self.stride > 1:
      series['min'] = [_round(b[4]) if b[4] is not None else None for b in self.buckets]
      series['max'] = [_round(b[5]) if b[5] is not None else None for b in self.buckets]
    if self.axis is not None:
      # null before the axis has a value, or before it was declared
      series['axis'] = self.axis
      series['x'] = [_round_x(b[7]) if b[7] is not None else None for b in self.buckets]
    return series

  @classmethod
  def from_dict(cls, series: dict[str, Any], started_at: float, max_points: int = MAX_POINTS) -> 'Downsampled':
    """to_dict() read back, to add points to it (without its axis). Raises ValueError or TypeError"""
    self = cls(max_points)
    steps, values, self.points = series['step'], series['value'], int(series['points'])
    if not steps or not len(steps) <= self.points:
      raise ValueError("not a series' points")
    # all the buckets but the last are full
    while self.stride * len(steps) < self.points:
      self.stride *= 2
    lows, highs = series.get('min', values), series.get('max', values)
    for i, (step, time, value) in enumerate(zip(steps, series['time'], values)):
      count = min(self.stride, self.points - i * self.stride)
      if count < 1:
        raise ValueError("not a series' points")
      finite = count if value is not None else 0
      self.buckets.append([int(step), started_at + float(time), value * finite if finite else 0.0, finite, lows[i], highs[i], count, None])
    return self


def _not_json(constant: str) -> float:
  raise ValueError(f"{constant} is not JSON")


def read_history(path: str | Path) -> Iterator[tuple[int, float, dict[str, float]]]:
  """The lines of a series.jsonl file, see parse_history. Nothing if there is no file."""
  try:
    file = open(path, encoding='utf-8')
  except OSError:
    return
  with file:
    yield from parse_history(file)


def parse_history(lines: Iterable[str]) -> Iterator[tuple[int, float, dict[str, float]]]:
  """
  The lines of a series.jsonl: (step, time, {key: value}). Lines that aren't objects are skipped, like a last line
  cut by a run that was killed, and values that aren't numbers. Lines without "_step" count from the previous one.
  """
  step = -1
  for line in lines:
    line = line.strip()
    if not line:
      continue
    try:
      # NaN and Infinity as bare words are not JSON: browsers refuse the line, so do we
      row = json.loads(line, parse_constant=_not_json)
    except ValueError:
      continue
    if not isinstance(row, dict):
      continue
    row_step = row.get(STEP)
    # 5 or 5.0, like JavaScript, where they are the same number
    if isinstance(row_step, (int, float)) and not isinstance(row_step, bool) and row_step == int(row_step):
      step = int(row_step)
    else:
      step += 1
    row_time = row.get(TIME)
    values = {}
    for key, value in row.items():
      if key in (STEP, TIME):
        continue
      number = _decode(value)
      if number is not None:
        values[key] = number
    yield step, float(row_time) if isinstance(row_time, (int, float)) and not isinstance(row_time, bool) else 0.0, values


def parse_series(text: str, max_points: int = MAX_POINTS) -> dict[str, Any]:
  """
  The content of a series.json or of a series.jsonl, as one model, like parse_series in the web app (both tested on
  tests/fixtures/series/): {"started_at": ..., "series": {key: {points, step, time, value, min?, max?}}}, with at
  most ~2 x max_points points per series. Raises ValueError when it is neither.
  """
  if not text.strip():
    raise ValueError('empty file')
  try:
    data = json.loads(text)
  except ValueError:
    data = None  # several lines
  # series.json is one JSON object on one line... like the only line of a short series.jsonl: the format says which
  if isinstance(data, dict) and 'format' in data:
    return _parse_summary(data)
  series: dict[str, Downsampled] = {}
  started_at: float | None = None
  rows = 0
  for step, time, values in parse_history(text.splitlines()):
    rows += 1
    if started_at is None:
      started_at = time
    for key, value in values.items():
      series.setdefault(key, Downsampled(max_points)).add(step, value, time)
  if rows == 0:
    raise ValueError('no line is a JSON object')
  # e.g. another program's series.json: an object, but not lines of values
  if not series:
    raise ValueError('no line has a number')
  return {'started_at': _round_time(started_at or 0.0), 'series': {key: s.to_dict(started_at or 0.0) for key, s in series.items()}}


def _is_finite(value: Any) -> bool:
  return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_list(value: Any, length: int | None = None) -> bool:
  return isinstance(value, list) and (length is None or len(value) == length)


def _numbers(values: list[Any]) -> list[Any]:
  """Values of a series.json: finite numbers, else None (a gap), as series.json has them unless written by hand"""
  return [value if _is_finite(value) else None for value in values]


def _parse_summary(data: dict[str, Any]) -> dict[str, Any]:
  if data.get('format') != FORMAT:
    raise ValueError(f'not a {FORMAT} file')
  if not isinstance(data.get('series'), dict):
    raise ValueError('no series')
  series = {}
  for key, s in data['series'].items():
    if not isinstance(s, dict) or not _is_list(s.get('step')) or not _is_list(s.get('value'), len(s['step'])):
      continue
    length = len(s['step'])
    series[key] = {
      'points': s['points'] if _is_finite(s.get('points')) else length,
      'step': s['step'],
      'time': s['time'] if _is_list(s.get('time'), length) else [0] * length,
      'value': _numbers(s['value']),
      **({'min': _numbers(s['min']), 'max': _numbers(s['max'])} if _is_list(s.get('min'), length) and _is_list(s.get('max'), length) else {}),
      **({'axis': s['axis'], 'x': _numbers(s['x'])} if isinstance(s.get('axis'), str) and _is_list(s.get('x'), length) else {}),
    }
  return {'started_at': data['started_at'] if _is_finite(data.get('started_at')) else 0, 'series': series}


def read_series(output_dir: str | Path, key: str) -> list[Point]:
  """Everything a run logged for `key`, in the order it was logged"""
  return [Point(step, values[key], time) for step, time, values in read_history(Path(output_dir) / HISTORY) if key in values]


def series_keys(output_dir: str | Path) -> list[str]:
  """The names of the series a run logged, in the order they first appear"""
  keys: dict[str, None] = {}
  for _, _, values in read_history(Path(output_dir) / HISTORY):
    for key in values:
      keys.setdefault(key)
  return list(keys)


def _saved_axes(path: Path) -> dict[str, str]:
  """The axes declared in a series.json, to resume its run"""
  try:
    axes = json.loads(path.read_text(encoding='utf-8')).get('axes')
  except (OSError, ValueError, AttributeError):
    return {}
  if not isinstance(axes, dict):
    return {}
  return {k: v for k, v in axes.items() if isinstance(k, str) and isinstance(v, str) and k and v and not v.startswith('_') and v not in NOT_AXES}


class SeriesWriter:
  """
  Appends to a run's series.jsonl, and keeps its series.json up to date: `append()` buffers, `flush()` writes.
  With `resume`, continues the files that are there: steps go on from the last one. Without `history`, only the
  plots continue: `aggregate()` knows what is added from then on.
  Not thread-safe: callers hold a lock, which `flush(lock)` holds only while it copies what to write, not while it
  writes (slow on some network file systems): `append()` doesn't wait for the files.
  """
  def __init__(self, output_dir: str | Path, resume: bool = False, max_points: int = MAX_POINTS,
               name: str = '', history: bool = True, axes: Mapping[str, str] | None = None, by_time_since: float | None = None):
    """
    - name: the files are <name>.series.jsonl and <name>.series.json, e.g. system.series.json (qaboard/system_metrics.py)
    - history: whether to write the .jsonl with every point, or only the .json, whose size is bounded
    - axes: the horizontal axis of series, see set_axis. With `resume`, those of the files are kept, under these.
    - by_time_since: plots the series by time instead of by step, in seconds since this one: a recording's start
    """
    self.output_dir = Path(output_dir)
    self.max_points = max_points
    self.history_name = f"{name}.{HISTORY}" if name else HISTORY
    self.summary_name = f"{name}.{SUMMARY}" if name else SUMMARY
    self.history = history
    self.series: dict[str, Downsampled] = {}
    self.last: dict[str, float] = {}       # the last finite value of each series
    self.not_finite: dict[str, int] = {}   # the series that are NaN or infinite now, and since which step
    self.stats: dict[str, list[float]] = {}  # of its finite values: [min, max, sum, how many]
    self.last_step = -1
    self.started_at: float | None = by_time_since
    self.by_time = by_time_since is not None
    self.rows = 0
    self._dirty = False
    self._file: IO[str] | None = None
    self._pending: list[str] = []          # lines of the .jsonl appended since the last flush
    # held while the files are written: flushes don't interleave, and what one writes is never older than the last's
    self._write_lock = threading.Lock()
    self.axes: dict[str, str] = {}
    if resume:
      for pattern, key in _saved_axes(self.output_dir / self.summary_name).items():
        self.set_axis(pattern, key)
    for pattern, key in (axes or {}).items():
      self.set_axis(pattern, key)
    if resume and history:
      for step, time, values in read_history(self.output_dir / self.history_name):
        self._add(step, time, values)
    elif resume:
      self._resume_summary()
    else:
      for file_name in (self.history_name, self.summary_name):
        try:
          (self.output_dir / file_name).unlink()
        except OSError:
          pass

  def _resume_summary(self) -> None:
    """Continues the points of the .json, all there is without a history. What can't be read starts over"""
    try:
      saved = _parse_summary(json.loads((self.output_dir / self.summary_name).read_text(encoding='utf-8')))
      started_at = float(saved['started_at'])
      series = {key: Downsampled.from_dict(s, started_at, self.max_points) for key, s in saved['series'].items()}
    except (OSError, ValueError, TypeError, AttributeError, OverflowError):
      return
    if series:
      self.series, self.started_at = series, started_at
      self.last_step = max(s.buckets[-1][0] for s in series.values())

  def set_axis(self, pattern: str, key: str) -> None:
    """
    Plots the series named `pattern` ("val/loss", or "val/*", "*") by the series `key` ("epoch") instead of by step.
    From then on, their points keep the value of `key` logged with them, else the last one logged before.
    A series' own name wins over patterns, "*" comes last; a series is never its own axis.
    """
    if not isinstance(pattern, str) or not isinstance(key, str) or not pattern or not key:
      raise TypeError(f"the axis of series is the name of a series, e.g. {{'val/*': 'epoch'}}: got {{{pattern!r}: {key!r}}}")
    if key.startswith('_') or key in NOT_AXES:
      raise ValueError(f"{key!r} can't be an axis: series are plotted by step or time by default; an axis is a series the run logs, e.g. 'epoch'")
    self.axes[pattern] = key
    for name, series in self.series.items():
      axis = self.axis_of(name)
      if axis != series.axis:
        # the values of another axis, or none: earlier points have no value of this one
        series.axis = axis
        for bucket in series.buckets:
          bucket[7] = None
    self._dirty = True

  def axis_of(self, key: str) -> str | None:
    """The series that is the axis of `key`, None for its steps"""
    if self.by_time:
      return 'time'
    axis = self.axes.get(key)
    if axis is None:
      axis = next((how for pattern, how in self.axes.items() if pattern != '*' and fnmatchcase(key, pattern)), None)
    if axis is None:
      axis = self.axes.get('*')
    return axis if axis != key else None

  def _add(self, step: int, time: float, values: Mapping[str, float]) -> None:
    if self.started_at is None:
      self.started_at = time
    self.last_step = max(self.last_step, step)
    self.rows += 1
    for key, value in values.items():
      series = self.series.get(key)
      if series is None:
        series = self.series[key] = Downsampled(self.max_points)
        series.axis = self.axis_of(key) if self.axes or self.by_time else None
      x = None
      if self.by_time:
        x = _round_time(time - self.started_at)
      elif series.axis is not None:
        # logged with it, else the last value before, like wandb's step_sync
        x = values.get(series.axis)
        if x is None or not math.isfinite(x):
          x = self.last.get(series.axis)
      series.add(step, value, time, x)
      if not math.isfinite(value):
        self.not_finite.setdefault(key, step)
      else:
        self.not_finite.pop(key, None)
        self.last[key] = value
        stats = self.stats.get(key)
        if stats is None:
          self.stats[key] = [value, value, value, 1]
        else:
          stats[0], stats[1], stats[2], stats[3] = min(stats[0], value), max(stats[1], value), stats[2] + value, stats[3] + 1

  def aggregate(self, key: str, how: str = 'last') -> float | None:
    """A series as one number: its last finite value, or their `min`, `max` or `mean`. None before it has one."""
    stats = self.stats.get(key)
    if stats is None:
      return None
    if how == 'min':
      return stats[0]
    if how == 'max':
      return stats[1]
    if how == 'mean':
      return stats[2] / stats[3]
    return self.last[key]

  def append(self, values: Mapping[str, float], step: int | None = None, time: float | None = None) -> int:
    """Adds a point to each series. Without `step`, the step after the last one. Returns the step."""
    if step is None:
      step = self.last_step + 1
    if time is None:
      time = time_module.time()
    if self.history:
      row = {STEP: step, TIME: round(time, 3), **{key: _encode(value) for key, value in values.items()}}
      self._pending.append(json.dumps(row, separators=(',', ':')) + '\n')
    self._add(step, time, values)
    self._dirty = True
    return step

  def summary(self) -> dict[str, Any]:
    started_at = self.started_at or 0.0
    return {
      'format': FORMAT,
      'version': VERSION,
      'started_at': _round_time(started_at),
      'updated_at': round(time_module.time(), 3),
      **({'axes': dict(self.axes)} if self.axes else {}),
      'series': {key: series.to_dict(started_at) for key, series in self.series.items()},
    }

  def _open_history(self) -> IO[str]:
    if self._file is None:
      self.output_dir.mkdir(parents=True, exist_ok=True)
      path = self.output_dir / self.history_name
      # a run that was killed can leave a line cut short: we don't write ours at its end
      cut = False
      try:
        with open(path, 'rb') as existing:
          existing.seek(-1, os.SEEK_END)
          cut = existing.read(1) != b'\n'
      except OSError: # no file, or empty
        pass
      self._file = open(path, 'a', encoding='utf-8')
      if cut:
        self._file.write('\n')
    return self._file

  def flush(self, lock: ContextManager[Any] | None = None) -> bool:
    """
    Writes what was appended since the last flush. Returns whether there was anything to write.
    `lock`: what callers of `append()` hold, held here only while we copy what to write.
    """
    with self._write_lock:
      with lock if lock is not None else contextlib.nullcontext():
        if not self._dirty:
          return False
        lines, self._pending = self._pending, []
        summary = self.summary()
        self._dirty = False
      written = not lines
      try:
        if lines:
          file = self._open_history()
          file.write(''.join(lines))
          file.flush()
          written = True
        # atomic: the web app reads the file while the run goes on
        temporary = self.output_dir / f".{self.summary_name}.{uuid.uuid4().hex}.tmp"
        try:
          temporary.write_text(json.dumps(summary, separators=(',', ':')), encoding='utf-8')
          os.replace(temporary, self.output_dir / self.summary_name)
        except OSError:
          try:
            temporary.unlink()
          except OSError:
            pass
          raise
      except BaseException:
        # written again by the next flush
        with lock if lock is not None else contextlib.nullcontext():
          if not written:
            self._pending[:0] = lines
          self._dirty = True
        raise
    return True

  def close(self, lock: ContextManager[Any] | None = None) -> None:
    try:
      self.flush(lock)
    finally:
      with self._write_lock:
        if self._file is not None:
          self._file.close()
          self._file = None
