"""
What a robot's recording says: `qa upload log.mcap` (upload_command.py), and `qa run` with `outputs.recordings` in
qaboard.yaml (qa.py), read the recordings among a run's files. Design: docs/design/recordings.md.

    log.mcap   ->  log.events.jsonl   what went wrong and when: the log's warnings and errors, bad diagnostics, events
                   log.series.json    plots of the topics that qaboard.yaml names
                   metrics            events/errors, events/warnings, and those asked of the topics

- MCAP files with ROS 1, ROS 2, protobuf or JSON messages. ROS bags (.bag, .db3) are converted to MCAP first: the viewer
  only opens that, so it's what the run saves. The bag too when its MCAP misses some topics, or when `qa run` writes in a
  storage shared with the server: we never delete it (qaboard/left_out.py).
- Times are the recorder's (`log_time`), in seconds since the recording's first message, like in the recording viewer.
- Counts are only given for what was recorded: without a log, diagnostics or events, there is no `events/errors`, not 0.
- The same message again and again is one event, with a `count`: see `EventLog`.

Reading needs `pip install "qaboard[recordings]"`. Events files that people write (events.jsonl, drive.events.jsonl) need
nothing, and give the same metrics: their format, read by qaboard/events.py, is in the design.

    rec = qaboard.read_recording("log.mcap", topics={"speed": "/odom.twist.twist.linear.x"})
    rec.events, rec.metrics
    times, values = rec.values("speed")
"""
import contextlib
import difflib
import io
import json
import math
import os
import re
import tempfile
from array import array
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, NamedTuple

from . import left_out
from .events import Event, is_events, parse_events
from .metrics import Metric

INSTALL = 'pip install "qaboard[recordings]"'
DOCS = 'https://samsung.github.io/qaboard/docs/robot-recordings'
# The formats of the viewer, and those we convert to it
EXTENSIONS = ('.mcap', '.bag', '.db3')
# The same message this soon after the last one is the same event. Logs repeat every second or so what they throttle
MERGE_SECONDS = 5
# `qa` says that it reads files larger than this: it can take a while
LARGE_FILE = 200e6
# Events in a file: the metrics count all of them
MAX_EVENTS = 1000
MAX_TEXT = 500
# A recording longer than this has a clock that jumped, e.g. a robot that started in 1970
MAX_DAYS = 30
SEVERITIES = ('error', 'warning', 'info')
# The name of the events that aren't the robot's: what the file doesn't have
NOTE = 'recording'


class RecordingError(ValueError):
  """A recording, or what to read from it, that we can't read: the message is for the user"""


class NotInstalled(RecordingError):
  """The optional dependencies aren't there"""


def is_recording(path: str | Path) -> bool:
  return str(path).lower().endswith(EXTENSIONS)


def clock(seconds: float) -> str:
  """00:12.4, 1:02:12.4: like the web app's list of events"""
  tenths = math.floor(abs(seconds) * 10 + 0.5)
  minutes, rest = divmod(tenths, 600)
  hours, minutes = divmod(minutes, 60)
  return ('-' if seconds < 0 and tenths else '') + (f"{hours}:" if hours else '') + f"{minutes:02}:{rest // 10:02}.{rest % 10}"


# ---------------------------------------------------------------------------- events

# Digits, and the hexadecimal ids around them: they change each time the same message is logged
NUMBERS = re.compile(r'(0x)?[0-9a-fA-F]*[0-9][0-9a-fA-F.]*')


class _Open:
  """An event that may go on. Times in nanoseconds"""
  __slots__ = ('start', 'end', 'count', 'name', 'severity', 'text')

  def __init__(self, start: int, end: int, name: str, severity: str, text: str):
    self.start, self.end, self.count, self.name, self.severity, self.text = start, end, 1, name, severity, text


class EventLog:
  """
  Makes events of what a recording says: messages of a log, statuses of diagnostics, events.
  - The same message of the same node within MERGE_SECONDS is one event, that lasts until the last one. Numbers in the
    text don't count: "loop rate is 12.1 Hz" and "loop rate is 11.8 Hz" are the same.
  - A diagnostic is one event from the first bad status until it changes. Diagnostics are published all the time: how
    many times says nothing.
  """
  def __init__(self) -> None:
    self.found: list[_Open] = []
    self.last: dict[tuple[str, str, str], _Open] = {}
    self.bad: dict[str, _Open] = {}

  def add(self, time: int, name: str, severity: str, text: str, end: int | None = None) -> None:
    end = time if end is None else max(time, end)
    key = (name, severity, NUMBERS.sub('#', text))
    event = self.last.get(key)
    if event is not None and time - event.end <= MERGE_SECONDS * 1e9 and event.start - end <= MERGE_SECONDS * 1e9:
      event.start, event.end, event.count = min(event.start, time), max(event.end, end), event.count + 1
      return
    self.last[key] = event = _Open(time, end, name, severity, text)
    self.found.append(event)

  def diagnostic(self, time: int, name: str, severity: str | None, text: str) -> None:
    event = self.bad.get(name)
    if event is not None:
      event.end = max(event.end, time)
      if event.severity == severity and NUMBERS.sub('#', event.text) == NUMBERS.sub('#', text):
        return
      self._close(event)
    if severity is not None:
      self.bad[name] = _Open(time, time, name, severity, text)

  def _close(self, event: _Open) -> None:
    del self.bad[event.name]
    self.add(event.start, event.name, event.severity, event.text, end=event.end)

  def events(self, start: int) -> list[Event]:
    """All of them by time, in seconds since `start`"""
    for event in list(self.bad.values()):
      self._close(event)
    events = []
    for found in sorted(self.found, key=lambda event: event.start):
      # (Foxglove's events say when they started, maybe before the recording)
      begin = max(found.start, start)
      event: Event = {'time': round((begin - start) / 1e9, 3), 'name': found.name, 'severity': found.severity}
      if found.text:
        event['text'] = found.text if len(found.text) <= MAX_TEXT else f"{found.text[:MAX_TEXT - 1]}…"
      if (duration := round((found.end - begin) / 1e9, 3)) > 0:
        event['duration'] = duration
      if found.count > 1:
        event['count'] = found.count
      events.append(event)
    return events


def write_events(path: str | Path, events: Iterable[Mapping[str, Any]]) -> None:
  """
  An events file, that the web app lists next to the reference's: events.jsonl or <name>.events.jsonl. Each event has a `time`
  in seconds since the start and a `name`, and if you want `severity` (info, warning, error), `text`, `duration`, `count`.
  """
  if not is_events(path):
    raise ValueError(f"{path}: events files are named events.jsonl or <name>.events.jsonl")
  # NaN isn't JSON: better an error here than an event that silently doesn't show
  Path(path).write_text(''.join(json.dumps(dict(event), ensure_ascii=False, allow_nan=False) + '\n' for event in events), encoding='utf-8')


def kept_events(events: list[Event]) -> list[Event]:
  """At most MAX_EVENTS, the worst first, and an event at the end that says how many there were"""
  if len(events) <= MAX_EVENTS:
    return events
  kept = sorted(sorted(events, key=lambda event: SEVERITIES.index(event['severity']))[:MAX_EVENTS], key=lambda event: event['time'])
  return [*kept, {'time': events[-1]['time'], 'name': NOTE, 'severity': 'info', 'text': f"{MAX_EVENTS:,} of its {len(events):,} events are listed, errors first"}]


def events_metrics(events: Sequence[Event], names: Iterable[str] = ()) -> dict[str, Metric]:
  """events/errors and events/warnings, and events/<name> for the `names` asked, zeros included"""
  def count(n: int, **definition: Any) -> Metric:
    return Metric(n, aggregation='sum', smaller_is_better=True, **definition)
  severities = [event['severity'] for event in events]
  metrics = {
    'events/errors': count(severities.count('error'), label='Error events', short_label='Errors'),
    'events/warnings': count(severities.count('warning'), label='Warning events', short_label='Warnings'),
  }
  found = [event['name'] for event in events]
  return {**metrics, **{f"events/{name}": count(found.count(name), label=name) for name in names}}


# ---------------------------------------------------------------------------- topics

NUMBERED = re.compile(r'\[(\d+)\]')


class Topic(NamedTuple):
  """What qaboard.yaml asks of a topic"""
  path: str
  metrics: tuple[Any, ...] = ()
  abs: bool = False


def as_topics(topics: Any) -> dict[str, Topic]:
  """`topics` of qaboard.yaml or read_recording(): a path, or {topic, metrics, abs}. Raises RecordingError"""
  if not isinstance(topics or {}, Mapping):
    raise RecordingError("recordings.topics: give a name to each, like `speed: /odom.twist.twist.linear.x`")
  found = {}
  for name, asked in (topics or {}).items():
    asked = {'topic': asked} if isinstance(asked, str) else asked
    if not isinstance(asked, Mapping) or not isinstance(asked.get('topic'), str):
      raise RecordingError(f"recordings.topics: {name}: give a topic and its field, like /odom.twist.twist.linear.x")
    metrics = asked.get('metrics') or []
    found[str(name)] = Topic(asked['topic'], tuple(metrics if isinstance(metrics, list) else [metrics]), bool(asked.get('abs')))
    for metric in found[str(name)].metrics:
      topic_metric(str(name), metric, [])
  return found


def _time_past(series: Sequence[Any], is_past: Callable[[Any], Any]) -> float:
  """Seconds during which values are past a limit: each lasts until the next one"""
  return sum(float(((times[1:] - times[:-1])[is_past(values[:-1])]).sum()) for times, values in series)


def topic_metric(name: str, metric: Any, series: Sequence[tuple[Any, Any]]) -> tuple[str, Metric | None]:
  """
  The name and value of a metric asked of a topic, `max`, `p95` or `{time_over: 0.5}`. `series`: its (times, values) in
  each recording of the run. None without values. Raises RecordingError when we don't know the metric.
  """
  import numpy as np
  series = [(times[np.isfinite(values)], values[np.isfinite(values)]) for times, values in series]
  values = np.concatenate([values for _, values in series]) if series else np.array([])
  if isinstance(metric, Mapping) and len(metric) == 1:
    (how, limit), = metric.items()
    if how in ('time_over', 'time_under') and isinstance(limit, (int, float)) and not isinstance(limit, bool):
      label = f"{name}/{how.replace('_', ' ')} {limit:g}"
      seconds = _time_past(series, lambda v: v > limit if how == 'time_over' else v < limit)
      return label, Metric(round(seconds, 3), suffix=' s', smaller_is_better=True) if len(values) else None
  computed: dict[str, Callable[[Any], Any]] = {'min': np.min, 'max': np.max, 'mean': np.mean, 'rms': lambda v: np.sqrt(np.mean(v ** 2)), 'last': lambda v: v[-1]}
  if isinstance(metric, str) and metric in computed:
    return f"{name}/{metric}", Metric(computed[metric](values)) if len(values) else None
  if isinstance(metric, str) and (percentile := re.fullmatch(r'p(\d{1,2}(\.\d+)?)', metric)):
    return f"{name}/{metric}", Metric(np.percentile(values, float(percentile[1]))) if len(values) else None
  raise RecordingError(f"recordings.topics: {name}: unknown metric {json.dumps(metric, default=str)}. There are {', '.join(computed)}, p95 (any percentile), "
                       "and {time_over: 0.5} or {time_under: 0.5} (seconds)")


def _split(path: str, topic: str) -> list[str] | None:
  """The fields of a path in this topic, None if the path isn't about it: /a.b[0].c -> b, 0, c for /a"""
  rest = path[len(topic):]
  if not path.startswith(topic) or (rest and rest[0] not in '.['):
    return None
  return [field for field in NUMBERED.sub(r'.\1', rest).split('.') if field]


def _fields(message: Any) -> list[str]:
  if isinstance(message, Mapping):
    return [str(key) for key in message]
  if hasattr(message, 'DESCRIPTOR'):  # protobuf
    return [field.name for field in message.DESCRIPTOR.fields]
  return [name for name in getattr(message, '__dataclass_fields__', {}) if not name.startswith('_')]


def _get(message: Any, field: str) -> Any:
  if field.isdigit():
    return message[int(field)]
  return message[field] if isinstance(message, Mapping) else getattr(message, field)


def _number(message: Any, path: str, fields: list[str]) -> float:
  """The value at a path in a message. Raises RecordingError, that says what is there instead"""
  value = message
  for i, field in enumerate(fields):
    try:
      value = _get(value, field)
    except IndexError:  # e.g. the first of an empty list: it has no value now
      return math.nan
    except (AttributeError, KeyError, TypeError):
      there = _fields(value)
      where = f"after {path[:-len(field)].rstrip('.[')}" if i else 'in its messages'
      raise RecordingError(f"{path}: no {field} {where}" + (f", but {', '.join(there[:12])}" if there else '')) from None
  if hasattr(value, 'item') and getattr(value, 'ndim', 0) == 0:
    value = value.item()
  if isinstance(value, (int, float)):
    return float(value)
  if (seconds := _seconds(value)) is not None:
    return seconds
  there = _fields(value)
  raise RecordingError(f"{path} isn't a number" + (f": add one of its fields, {', '.join(there[:12])}" if there else f", but {type(value).__name__}"))


def _seconds(value: Any) -> float | None:
  """A time of ROS, protobuf or Foxglove's JSON"""
  for seconds, nanoseconds in (('sec', 'nanosec'), ('sec', 'nsec'), ('seconds', 'nanos')):
    with contextlib.suppress(AttributeError, KeyError, TypeError, ValueError):
      return float(_get(value, seconds)) + float(_get(value, nanoseconds)) / 1e9
  return None


# ---------------------------------------------------------------------------- messages

def _bare(schema_name: str) -> str:
  """rcl_interfaces/msg/Log -> rcl_interfaces/Log, and foxglove's ROS messages like its protobuf ones"""
  return schema_name.replace('/msg/', '/').replace('foxglove_msgs/', 'foxglove.')


def _ros_severity(level: int) -> str | None:
  """ROS 2: 30 is WARN, 40 ERROR, 50 FATAL"""
  return 'error' if level >= 40 else 'warning' if level >= 30 else None


def _ros1_severity(level: int) -> str | None:
  """ROS 1: 4 is WARN, 8 ERROR, 16 FATAL"""
  return 'error' if level >= 8 else 'warning' if level >= 4 else None


def _foxglove_severity(level: int) -> str | None:
  return 'error' if level >= 4 else 'warning' if level == 3 else None


def _diagnostic_severity(level: Any) -> str | None:
  """0 is OK, 1 WARN, 2 ERROR, 3 STALE: it stopped reporting, an error for ROS' own aggregator"""
  level = level[0] if isinstance(level, bytes) else int(level)
  return {0: None, 1: 'warning'}.get(level, 'error')


# The type of the messages of a log: (its text's field, its levels)
LOGS: dict[str, tuple[str, Callable[[int], str | None]]] = {
  'rcl_interfaces/Log': ('msg', _ros_severity),
  'rosgraph_msgs/Log': ('msg', _ros1_severity),
  'foxglove.Log': ('message', _foxglove_severity),
}
DIAGNOSTICS = 'diagnostic_msgs/DiagnosticArray'
FOXGLOVE_EVENT = 'foxglove.Event'
FOXGLOVE_SEVERITIES = {'critical': 'error', 'fatal': 'error', 'warn': 'warning'}


def _name(value: Any, fallback: str) -> str:
  return str(value or '').strip().lstrip('/') or fallback


def _log_reader(log: EventLog, topic: str, text: str, severity_of: Callable[[int], str | None]) -> Callable[[Any, int], None]:
  def read(message: Any, time: int) -> None:
    severity = severity_of(int(_get(message, 'level')))
    if severity:
      log.add(time, _name(_get(message, 'name'), topic), severity, str(_get(message, text)).strip())
  return read


def _diagnostics_reader(log: EventLog, topic: str) -> Callable[[Any, int], None]:
  def read(message: Any, time: int) -> None:
    for status in _get(message, 'status'):
      log.diagnostic(time, _name(_get(status, 'name'), topic), _diagnostic_severity(_get(status, 'level')), str(_get(status, 'message')).strip())
  return read


def _foxglove_event_reader(log: EventLog, topic: str) -> Callable[[Any, int], None]:
  def read(message: Any, time: int) -> None:
    pairs = message.get('metadata') or [] if isinstance(message, Mapping) else message.metadata
    metadata = {str(_get(pair, 'key')): str(_get(pair, 'value')) for pair in pairs}
    first = next(iter(metadata.items()), None)
    name = metadata.get('name') or (first[1] or first[0] if first else topic)
    severity = metadata.get('severity', 'info').lower()
    severity = FOXGLOVE_SEVERITIES.get(severity, severity)
    # what else it says, e.g. "zone: dock 3"
    others = [f"{key}: {value}" for key, value in metadata.items() if key not in ('name', 'severity', 'text') and value != name]
    start, end = (_seconds(_get(message, field)) for field in ('start_time', 'end_time'))
    duration = round(max(0, end - start) * 1e9) if start and end else 0
    if start and 0 < time - start * 1e9 <= duration + 1e9:
      time = round(start * 1e9)  # it was logged once it ended
    log.add(time, name, severity if severity in SEVERITIES else 'info', metadata.get('text') or ', '.join(others), end=time + duration)
  return read


def _ros_decoder(schema: Any, is_ros1: bool) -> Callable[[bytes], Any]:
  from rosbags.typesys import Stores, get_types_from_idl, get_types_from_msg, get_typestore
  name = schema.name if '/msg/' in schema.name or schema.name.count('/') != 1 else schema.name.replace('/', '/msg/')
  definition = schema.data.decode('utf-8', errors='replace')
  # a store of its own: files can have two versions of a type
  store = get_typestore(Stores.EMPTY)
  if not definition.strip():
    # recorders write this when they don't find the type's definition: we know ROS' own
    store = get_typestore(Stores.ROS1_NOETIC if is_ros1 else Stores.ROS2_HUMBLE)
    if name not in store.fielddefs:
      raise RecordingError(f"the recording doesn't have the definition of {schema.name}")
  elif schema.encoding == 'ros2idl':
    separator = '=' * 80 + '\n'
    files = [part.split('\n', 1)[1] for part in definition.split(separator)[1:]] if definition.startswith(separator) else [definition]
    for idl in files:
      store.register(get_types_from_idl(idl))
  else:
    store.register(get_types_from_msg(definition, name))
  deserialize = store.deserialize_ros1 if is_ros1 else store.deserialize_cdr
  return lambda data: deserialize(data, name)


def _decoder(schema: Any, channel: Any) -> Callable[[bytes], Any]:
  """What makes objects of a channel's messages. Raises RecordingError when we can't read them"""
  encoding = channel.message_encoding
  if encoding == 'json':
    return json.loads
  try:
    if schema is not None and encoding in ('cdr', 'ros1'):
      return _ros_decoder(schema, encoding == 'ros1')
    if schema is not None and encoding == 'protobuf':
      from mcap_protobuf.decoder import DecoderFactory
      if (decoder := DecoderFactory().decoder_for(encoding, schema)) is not None:
        return decoder
  except RecordingError:
    raise
  except Exception as e:
    raise RecordingError(f"its type {schema.name} can't be read: {e!r}") from e
  raise RecordingError(f"its messages can't be read ({encoding or 'no encoding'})")


class Recording:
  """What was read from a recording: see read_recording()"""
  def __init__(self, path: Path, topics: Mapping[str, Topic], names: Sequence[str]):
    self.path = path
    self.topics = dict(topics)
    self.names = list(names)
    # the topics with a log, diagnostics or events. Without one, we know nothing of what went wrong
    self.sources: list[str] = []
    self.events: list[Event] = []
    self.duration = 0.0
    self.is_cut = False
    # what the user should know: a topic that isn't there, a clock that jumps...
    self.warnings: list[str] = []
    # those about a topic without values, {its name: why}: a run's other recordings may have it
    self._missing: dict[str, str] = {}
    self._start = 0
    self._values: dict[str, tuple[array, array]] = {name: (array('q'), array('d')) for name in topics}

  def values(self, name: str) -> tuple[Any, Any]:
    """The times, in seconds since the recording's start, and the values of a topic, as numpy arrays"""
    import numpy as np
    if name not in self._values:
      raise KeyError(f"{name}: not one of the topics read, {', '.join(self._values) or 'there are none'}")
    times, values = self._values[name]
    return (np.array(times, dtype=np.int64) - self._start) / 1e9, np.array(values, dtype=np.float64)

  def metric_values(self, name: str) -> tuple[Any, Any]:
    times, values = self.values(name)
    return times, abs(values) if self.topics[name].abs else values

  @property
  def metrics(self) -> dict[str, Metric]:
    return recordings_metrics([self], self.names)

  def __repr__(self) -> str:
    return f"<Recording {self.path.name}, {clock(self.duration)}, {len(self.events)} events>"


def recordings_metrics(recordings: Sequence[Recording], names: Sequence[str], events: Sequence[Event] | None = None) -> dict[str, Metric]:
  """The metrics of a run: of its recordings together, and of the `events` it wrote itself (None: it wrote no such file)"""
  metrics: dict[str, Metric] = {}
  measured = [recording for recording in recordings if recording.sources]
  if measured or events is not None:
    metrics.update(events_metrics([*(events or []), *(event for recording in measured for event in recording.events)], names))
  for name, topic in (recordings[0].topics if recordings else {}).items():
    for asked in topic.metrics:
      label, value = topic_metric(name, asked, [recording.metric_values(name) for recording in recordings])
      if value is not None:
        metrics[label] = value
  return metrics


class _Reader:
  """Reads the messages of an MCAP that something wants, once"""
  def __init__(self, recording: Recording):
    self.recording = recording
    self.log = EventLog()
    self.start: int | None = None
    self.end = 0
    self.read_until = 0
    # what reads the messages of a channel: (decode, what to do with them), None for nothing
    self.wanted: dict[int, tuple[Callable[[bytes], Any], list[Callable[[Any, int], None]]] | None] = {}
    self.topics: set[str] = set()      # those of the file
    self.failed: dict[str, str] = {}   # those with a message we couldn't read
    self.unread: dict[str, str] = {}   # the topics asked that have no value, and why

  def readers_of(self, topic: str, type: str) -> list[Callable[[Any, int], None]]:
    readers: list[Callable[[Any, int], None]] = []
    # ROS sends /rosout again in /rosout_agg, /diagnostics in /diagnostics_agg
    if not (topic.endswith('_agg') and topic.removesuffix('_agg') in self.topics):
      if type in LOGS:
        readers.append(_log_reader(self.log, topic, *LOGS[type]))
      elif type == DIAGNOSTICS:
        readers.append(_diagnostics_reader(self.log, topic))
      elif type == FOXGLOVE_EVENT:
        readers.append(_foxglove_event_reader(self.log, topic))
      if readers:
        self.recording.sources.append(topic)
    for name, asked in self.recording.topics.items():
      # the longest topic wins: /a.b is a topic of its own for some
      if (fields := _split(asked.path, topic)) is not None and not any(len(other) > len(topic) and _split(asked.path, other) is not None for other in self.topics):
        readers.append(self._values_reader(name, asked.path, fields))
    return readers

  def _values_reader(self, name: str, path: str, fields: list[str]) -> Callable[[Any, int], None]:
    times, values = self.recording._values[name]
    def read(message: Any, time: int) -> None:
      if name in self.unread:
        return
      try:
        value = _number(message, path, fields)
      except RecordingError as e:
        self.unread[name] = str(e)
        return
      times.append(time)
      values.append(value)
    return read

  def want(self, channel: Any, schema: Any) -> bool:
    if channel.id not in self.wanted:
      readers = self.readers_of(channel.topic, _bare(schema.name) if schema is not None else '')
      self.wanted[channel.id] = None
      if readers:
        try:
          self.wanted[channel.id] = (_decoder(schema, channel), readers)
        except RecordingError as e:
          self.failed[channel.topic] = str(e)
    return self.wanted[channel.id] is not None

  def read(self, channel: Any, message: Any) -> None:
    self.read_until = max(self.read_until, message.log_time)
    wanted = self.wanted[channel.id]
    if wanted is None:
      return
    try:
      decoded = wanted[0](message.data)
      for reader in wanted[1]:
        reader(decoded, message.log_time)
    except Exception as e:  # what recordings hold is anyone's: one bad message doesn't lose the others
      self.failed.setdefault(channel.topic, f"some of its messages can't be read: {e!r}")

  def see(self, start: int, end: int) -> None:
    self.start = start if self.start is None else min(self.start, start)
    self.end = max(self.end, end)

  def read_file(self, file: Any) -> None:
    from mcap.reader import make_reader
    reader = make_reader(file)
    try:
      summary = reader.get_summary()
    except Exception:  # cut before its end, where the summary is
      summary = None
    if summary is not None and summary.statistics is not None and summary.channels and summary.chunk_indexes:
      if summary.statistics.message_count:
        self.see(summary.statistics.message_start_time, summary.statistics.message_end_time)
      self.topics = {channel.topic for channel in summary.channels.values()}
      wanted = {channel.topic for channel in summary.channels.values() if self.want(channel, summary.schemas.get(channel.schema_id))}
      if wanted:
        for _, channel, message in reader.iter_messages(topics=wanted):
          self.read(channel, message)
    else:
      self.read_through(file)

  def read_through(self, file: Any) -> None:
    """From the start to where it's cut, without the index at its end"""
    from mcap.records import Channel, Message, Schema
    from mcap.stream_reader import StreamReader
    file.seek(0)
    schemas, channels = {}, {}
    for record in StreamReader(file).records:
      if isinstance(record, Schema):
        schemas[record.id] = record
      elif isinstance(record, Channel):
        channels[record.id] = record
        self.topics.add(record.topic)
        self.want(record, schemas.get(record.schema_id))
      elif isinstance(record, Message) and record.channel_id in channels:
        self.see(record.log_time, record.log_time)
        self.read(channels[record.channel_id], record)


def _check_installed() -> None:
  try:
    import mcap.reader, mcap_protobuf.decoder, rosbags.typesys  # noqa: E401, F401
  except ImportError as e:
    raise NotInstalled(f"reading recordings needs {INSTALL} ({e})") from e


def _names(names: Any) -> list[str]:
  if isinstance(names, str) or not isinstance(names or [], Sequence):
    raise RecordingError("recordings.events: give a list of names, like [collision, disengagement]")
  return [str(name) for name in names or []]


def read_recording(path: str | Path, topics: Mapping[str, Any] | None = None, events: Sequence[str] | None = None) -> Recording:
  """
  The events of a robot's recording (.mcap, .bag, .db3), and the values of the topics you name:

      rec = qaboard.read_recording("log.mcap", topics={"speed": "/odom.twist.twist.linear.x"})
      rec.events                      # the log's warnings and errors, bad diagnostics, Foxglove's events
      rec.metrics                     # to return from run()
      times, values = rec.values("speed")

  - topics, events: like `outputs.recordings` in qaboard.yaml. A path is a topic, its fields, and [0].
  - .bag and .db3 files are converted to a temporary MCAP: `qaboard.recordings.convert_recording("log.bag", "log.mcap")` keeps it.
  Raises RecordingError when the file isn't a recording. What it doesn't have is in `rec.warnings`.
  """
  path = Path(path)
  recording = Recording(path, as_topics(topics), _names(events))
  _check_installed()
  if path.suffix.lower() in ('.bag', '.db3'):
    with tempfile.TemporaryDirectory(prefix='qa-recording-') as folder:
      left_out = convert_recording(path, mcap := Path(folder) / f"{path.stem}.mcap")
      recording = read_recording(mcap, topics, events)
    recording.path = path
    recording.warnings[:0] = left_out
    return recording
  reader = _Reader(recording)
  with open(path, 'rb') as file:
    if file.read(5) != b'\x89MCAP':
      raise RecordingError(f"{path.name} isn't an MCAP file")
    file.seek(0)
    try:
      reader.read_file(file)
    except Exception:  # mcap raises its own exceptions, struct's, its decompressors'...
      recording.is_cut = True
      reader.end = reader.read_until
  start = recording._start = reader.start or 0
  recording.duration = max(0, reader.end - start) / 1e9 if reader.start is not None else 0.0
  recording.sources = sorted(topic for topic in set(recording.sources) if not (topic in reader.failed and not reader.log.found and not reader.log.bad))
  recording.events = reader.log.events(start)
  _say_what_is_missing(recording, reader)
  return recording


def _say_what_is_missing(recording: Recording, reader: _Reader) -> None:
  say = recording.warnings.append
  if recording.is_cut:
    say(f"{recording.path.name} is damaged or cut short: read until {clock(recording.duration)}")
    if recording.sources:
      # not the robot's error: the metrics don't count it
      recording.events.append({'time': round(recording.duration, 3), 'name': NOTE, 'severity': 'info', 'text': 'The file is damaged or cut short: nothing was read after this'})
  if recording.duration > MAX_DAYS * 86400:
    say(f"{recording.path.name} lasts {recording.duration / 86400:,.0f} days: its clock was set while it recorded, times are off by that much")
  for topic, why in reader.failed.items():
    say(f"{topic} in {recording.path.name}: {why}")
  for name, asked in recording.topics.items():
    if name in reader.unread:
      recording._missing[name] = f"{name}: {reader.unread[name]}"
    elif not recording._values[name][0] and not any(_split(asked.path, topic) is not None for topic in reader.failed):
      there = [topic for topic in reader.topics if _split(asked.path, topic) is not None]
      close = difflib.get_close_matches(asked.path.split('.')[0], sorted(reader.topics), n=1)
      wanted = asked.path.split('.')[0]
      why = f"{max(there, key=len)} has no message" if there else f"no topic {wanted}"
      hint = f". Did you mean {close[0]}?" if close and not there else ''
      recording._missing[name] = f"{name}: {why} in {recording.path.name}{hint}"
  recording.warnings.extend(recording._missing.values())


def write_series(recording: Recording, output_dir: Path, name: str) -> Path | None:
  """The plots of the topics read, <name>.series.json, by time since the recording's start. None without values"""
  from .series import SeriesWriter
  writer = SeriesWriter(output_dir, name=name, history=False, by_time_since=0.0)
  for topic in recording.topics:
    times, values = recording.values(topic)
    for time, value in zip(times.tolist(), values.tolist()):
      writer.append({topic: value}, time=time)
  return output_dir / writer.summary_name if writer.flush() else None


# ---------------------------------------------------------------------------- ROS bags

def convert_recording(path: str | Path, destination: str | Path) -> list[str]:
  """
  A ROS bag, .bag or .db3, as MCAP. Returns what to tell the user: topics left out since nobody knows their type, as in
  old .db3 files, that don't have the definitions of custom messages. Raises RecordingError.
  """
  _check_installed()
  from rosbags.convert.converter import convert
  from rosbags.highlevel import AnyReader
  from rosbags.typesys import Stores, get_typestore
  path, destination = Path(path), Path(destination)
  default = get_typestore(Stores.ROS1_NOETIC if path.suffix.lower() == '.bag' else Stores.ROS2_HUMBLE)
  try:
    with AnyReader([path], default_typestore=default) as reader:
      unknown = {connection.msgtype for connection in reader.connections if connection.msgtype not in reader.typestore.fielddefs}
      left_out = sorted({connection.topic for connection in reader.connections if connection.msgtype in unknown and connection.msgcount})
      if not any(connection.msgtype not in unknown for connection in reader.connections):
        raise RecordingError("no message that we can read")
    # on the same disk: it's as large as the recording
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.recording-') as folder, contextlib.redirect_stdout(io.StringIO()):
      convert([path], Path(folder) / 'converted', dst_storage='mcap', dst_version=9, compress='zstd', compress_mode='storage',
              default_typestore=default, typestore=None, exclude_topics=(), include_topics=(), exclude_msgtypes=tuple(unknown), include_msgtypes=())
      os.replace(Path(folder) / 'converted' / 'converted.mcap', destination)
  except RecordingError:
    raise
  except Exception as e:  # files are anyone's, and rosbags raises many kinds
    repair = f". `rosbag reindex {path.name}` may repair it" if path.suffix.lower() == '.bag' and 'index' in str(e).lower() else ''
    raise RecordingError(f"{e or repr(e)}{repair}") from e
  if not left_out:
    return []
  more = f" and {len(left_out) - 3} more" if len(left_out) > 3 else ''
  return [f"{path.name} doesn't say what the messages of {_plural(len(left_out), 'topic')} are, left out: {', '.join(left_out[:3])}{more}. "
          "To keep them, convert it where their types are installed, with `ros2 bag convert`"]


# ---------------------------------------------------------------------------- a run's files

class Read(NamedTuple):
  """What the recordings of a run gave"""
  files: dict[str, Path]              # the run's files, with those we made
  metrics: dict[str, Metric]
  said: list[str]                     # what we told the user, for the run's log


def _plural(n: int, name: str) -> str:
  return f"{n:,} {name}{'' if n == 1 else 's'}"


def _count_text(events: Sequence[Event]) -> str:
  """2 errors, 1 warning, 3 other events"""
  severities = [event['severity'] for event in events if event['name'] != NOTE]
  others = severities.count('info')
  return ', '.join([_plural(severities.count('error'), 'error'), _plural(severities.count('warning'), 'warning'), *([_plural(others, 'other event')] if others else [])])


# `qa` shows this many kinds of errors
SHOWN_KINDS = 3


def describe(recording: Recording, name: str) -> list[str]:
  """What `qa` says of a recording: how much went wrong, and first what"""
  if not recording.sources:
    return [f"{name}: {clock(recording.duration)} long, without a log or diagnostics to count errors from",
            *([] if recording.topics else [f"  for plots and metrics of its topics: {DOCS}#topics"])]
  lines = [f"{name}: {_count_text(recording.events)} in {clock(recording.duration)} ({', '.join(recording.sources[:3])}{', …' if len(recording.sources) > 3 else ''})"]
  severity = next((severity for severity in ('error', 'warning') if any(event['severity'] == severity for event in recording.events)), None)
  # the first of each kind: one that repeats doesn't hide the others
  kinds: dict[tuple[str, str], list[Event]] = {}
  for event in recording.events:
    if event['severity'] == severity:
      kinds.setdefault((event['name'], NUMBERS.sub('#', event.get('text', ''))), []).append(event)
  for same in list(kinds.values())[:SHOWN_KINDS]:
    text = ' '.join(same[0].get('text', '').split())
    lines.append(f"  {clock(same[0]['time'])}  {same[0]['name']}{': ' if text else ''}{text[:100]}{'…' if len(text) > 100 else ''}{f' (×{len(same)})' if len(same) > 1 else ''}")
  if len(kinds) > SHOWN_KINDS:
    lines.append(f"  … and {_plural(len(kinds) - SHOWN_KINDS, 'other kind')} of {severity}s")
  return lines


def read_recordings(files: Mapping[str, Path], folder: Path, config: Any = None, *, overwrite: bool = False) -> Read:
  """
  Reads the recordings and the events files of a run. `files`: {path in the run's folder: file}, `folder`: where to write
  what we make of them, under the same names. `config`: `outputs.recordings` of qaboard.yaml, False
  reads nothing. Says what it finds on stderr. Never fails: what can't be read is said, and the files are saved as they are.
  - A file of the user's wins over ours: log.events.jsonl next to log.mcap has the recording's events.
  - A bag we converted isn't in the run's files anymore, unless the MCAP misses some of its topics.
  - overwrite: the plots there may be ours, from an earlier time.
  """
  from . import ui
  said: list[str] = []
  def tell(line: str, **style: Any) -> None:
    said.append(line)
    ui.echo(line, **style)
  def warn(line: str) -> None:
    said.append(f"warning: {line}")
    ui.warning(line)
  if config is False:
    return Read(dict(files), {}, said)
  config = config if isinstance(config, Mapping) else {}
  try:
    topics, names = as_topics(config.get('topics')), _names(config.get('events'))
  except RecordingError as e:
    warn(f"qaboard.yaml: outputs.{e}")
    topics, names = {}, []
  kept, recordings, missing = dict(files), [], False
  written = {}
  for name, file in files.items():
    if is_events(name):
      if (events := _events_in(file)) is None:
        warn(f'{name} has no event that we can read: write one per line, like {{"time": 12.4, "name": "collision", "severity": "error"}}')
      else:
        written[name] = events
  for name, file in files.items():
    stem = name.rpartition('.')[0]
    mcap_name, events_name, plots_name = f"{stem}.mcap", f"{stem}.events.jsonl", f"{stem}.series.json"
    if not is_recording(name) or (name != mcap_name and mcap_name in kept):
      continue
    converted = None
    try:
      _check_installed()
      (folder / name).parent.mkdir(parents=True, exist_ok=True)
      if not name.lower().endswith('.mcap'):
        tell(f"qaboard: converting {name} to MCAP, for the viewer ({file.stat().st_size / 1e6:,.0f} MB)", dim=True)
        notes = convert_recording(file, folder / mcap_name)
        for note in notes:
          warn(note)
        if notes:
          tell(f"{name} is saved too: it has what the MCAP doesn't")
        else:
          converted = name
        kept[mcap_name] = file = folder / mcap_name
        name = mcap_name
      if (size := file.stat().st_size) > LARGE_FILE:
        ui.echo(f"qaboard: reading {name} ({size / 1e6:,.0f} MB)", dim=True)
      recording = read_recording(file, config.get('topics') if topics else None, names)
      if converted:  # the MCAP has it all, and we could read it
        del kept[converted]
      if (own := written.pop(events_name, None)) is not None and own != kept_events(recording.events):
        recording.events, recording.sources = own, [events_name]
      elif recording.sources and own is None and events_name not in kept:
        write_events(folder / events_name, kept_events(recording.events))
        kept[events_name] = folder / events_name
      if topics and (overwrite or plots_name not in kept) and (plots := write_series(recording, (folder / name).parent, Path(stem).name)):
        kept[plots_name] = plots
    except NotInstalled:
      missing = True
      continue
    except Exception as e:  # the file is anyone's: it's worth more than what we'd say of it
      warn(f"{name} is saved as it is, we couldn't read it: {e if isinstance(e, RecordingError) else repr(e)}")
      continue
    recordings.append(recording)
    first, *others = describe(recording, name)
    tell(first, bold=True)
    for line in others:
      tell(line)
    if len(recording.events) > SHOWN_KINDS and events_name in kept:
      tell(f"  all of them, to compare with the reference's: {events_name}")
    if plotted := [topic for topic in topics if len(recording._values[topic][0])]:
      tell(f"  plots of {', '.join(plotted)}: {plots_name}")
    for warning in recording.warnings:
      if warning not in recording._missing.values():
        warn(warning)
  for topic in topics if recordings else ():
    if not any(len(recording._values[topic][0]) for recording in recordings):
      # the recording that is the closest to having it: the others only say that they don't
      whys = [recording._missing[topic] for recording in recordings if topic in recording._missing]
      for why in sorted(whys, key=lambda why: 'no topic' in why)[:1]:
        warn(why)
  if missing:
    ui.show_hint(f"{INSTALL} to also get the errors and warnings in the recording's log"
                 + ('' if any(name.lower().endswith('.mcap') for name in files) else ', and open it in the web app: it needs MCAP, we convert it'))
  for name, events in written.items():
    tell(f"{name}: {_count_text(events)}", bold=True)
  own_events = [event for events in written.values() for event in events] if written else None
  metrics = recordings_metrics(recordings, names, own_events)
  if asked := [f"{key} {float(value):.4g}{value.definition.get('suffix', '')}" for key, value in metrics.items() if key not in ('events/errors', 'events/warnings')]:
    tell(f"  {', '.join(asked)}")
  return Read(kept, metrics, said)


def _events_in(file: Path) -> list[Event] | None:
  try:
    return parse_events(file.read_text(encoding='utf-8', errors='replace'))
  except OSError:
    return None


def _iter_output_files(output_dir: Path) -> Iterator[tuple[str, Path]]:
  for path in sorted(output_dir.rglob('*')):
    name = path.relative_to(output_dir).as_posix()
    if (is_recording(name) or is_events(name)) and path.is_file():
      yield name, path


def read_run_recordings(output_dir: Path, outputs: Mapping[str, Any], *, sends_files: bool = False) -> dict[str, Metric]:
  """
  At the end of `qa run`, with `outputs.recordings`: writes the events and plots next to the recordings, returns the metrics.
  `sends_files`: the run's files are sent to the server. Then the bags we converted aren't, unless `outputs.live` asks for them.
  """
  from . import ui
  files = dict(_iter_output_files(output_dir))
  stats = {name: left_out.stat_of(file) for name, file in files.items()}
  read = read_recordings(files, output_dir, outputs.get('recordings'), overwrite=True)
  converted = [name for name in files if name not in read.files]
  live = outputs.get('live') or ()
  live = (live,) if isinstance(live, str) else live
  not_sent = [name for name in converted if sends_files and not any(fnmatchcase(name, str(pattern)) for pattern in live)]
  if not_sent:
    try:
      left_out.save(output_dir, {name: stats[name] for name in not_sent})
    except OSError:
      not_sent = []
  for name in converted:
    if name in not_sent:
      ui.echo(f"qaboard: {name} isn't sent to QA-Board: its MCAP has all its messages", dim=True)
    else:
      ui.echo(f"qaboard: {name} is saved too, next to its MCAP. To save only the MCAP, write the bag outside the run's folder", dim=True)
  return read.metrics
