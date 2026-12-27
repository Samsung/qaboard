"""
Reads trajectories, for `qa mcp` (evidence_outputs.py). The same reading as the web app's viewer
(webapp/src/viewers/slam/poses.js, which describes the formats: TUM, KITTI, tab-separated values with a header), both
tested on tests/fixtures/trajectories/.
"""
import math
import re
from bisect import bisect_left
from dataclasses import dataclass


TUM = ('x', 'y', 'z', 'q_x', 'q_y', 'q_z', 'q_w')
LEGACY = ('rX', 'rY', 'rZ', 'x', 'y', 'z', 't')


def is_trajectory(path: str) -> bool:
  """Files the trajectory viewer opens by their name (is_trajectory in webapp/src/viewers/fileTypes.js). Others need `type: 6dof/txt`"""
  return path.lower().endswith('.tum')


@dataclass
class Trajectory:
  kind: str                       # tum, kitti, tsv
  t: list[float]                  # seconds; kitti: the pose's number
  values: dict[str, list[float]]  # per column, in the file's order


def _numbers(words: list[str]) -> list[float] | None:
  try:
    values = [float(word) for word in words]
  except ValueError:
    return None
  return None if any(math.isinf(value) for value in values) else values


def parse_trajectory(text: str) -> Trajectory:
  """Raises ValueError when the file isn't a trajectory"""
  lines = [line for line in (line.strip() for line in re.split(r'\r\n|\r|\n', text)) if line and not line.startswith('#')]
  first = lines[0].split() if lines else []
  if len(first) in (8, 12) and _numbers(first) is not None:
    return _parse_numbers(lines, len(first))
  return _parse_tsv(text)


def _parse_numbers(lines: list[str], width: int) -> Trajectory:
  rows = [line.split() for line in lines]
  # a run that's still writing: its last line may be cut
  if len(rows) > 1 and len(rows[-1]) < width:
    rows.pop()
  poses = []
  for i, row in enumerate(rows):
    numbers = _numbers(row)
    if numbers is None or len(numbers) != width:
      raise ValueError(f"pose {i + 1} isn't {width} numbers")
    poses.append(numbers)
  if width == 12:
    return Trajectory('kitti', [float(i) for i in range(len(poses))], {name: [p[at] for p in poses] for name, at in (('x', 3), ('y', 7), ('z', 11))})
  values = {name: [p[i + 1] for p in poses] for i, name in enumerate(TUM)}
  # q and -q are the same rotation: from q_w >= 0, stay on the side of the pose before
  parts = [values[name] for name in ('q_w', 'q_x', 'q_y', 'q_z')]
  for i in range(len(poses)):
    side = parts[0][0] if i == 0 else sum(part[i] * part[i - 1] for part in parts)
    if side < 0:
      for part in parts:
        part[i] = -part[i]
  return Trajectory('tum', [p[0] for p in poses], values)


def _number(cell: str) -> float:
  try:
    return float(cell)
  except ValueError:
    return math.nan


def _parse_tsv(text: str) -> Trajectory:
  rows = [line.split('\t') for line in re.split(r'\r\n|\r|\n', text) if line.strip()]
  header = [name.strip() for name in rows[0]] if rows else []
  legacy = 't' not in header
  if legacy:
    words = '\t'.join(header).strip().split('\t')
    if len(words) < len(LEGACY) or _numbers(words) is None:
      raise ValueError("not a trajectory: neither a header with `t`, nor 8 or 12 numbers a line")
    header, rows = list(LEGACY), [[], *rows]
  # the web app ignores the first pose, often far away in time
  poses = [dict(zip(header, map(_number, row))) for row in rows[2:]]
  return Trajectory('tsv', [p.get('t', math.nan) / (1000 if legacy else 1) for p in poses],
                    {name: [p.get(name, math.nan) for p in poses] for name in header if name != 't'})


def from_start(trajectory: Trajectory, new: Trajectory) -> Trajectory:
  """TUM's times are often dates: from the new run's first pose, or from its own when it's about another time"""
  if trajectory.kind != 'tum':
    return trajectory
  t, base = trajectory.t, new.t if new.kind == 'tum' else trajectory.t
  start = base[0] if t[0] <= base[-1] and base[0] <= t[-1] else t[0]
  return Trajectory(trajectory.kind, [value - start for value in t], trajectory.values)


def at_times(t: list[float], values: list[float], times: list[float]) -> list[float | None]:
  """A column at other times, between the poses around them. None outside of the trajectory"""
  known = sorted((time, value) for time, value in zip(t, values) if math.isfinite(time) and math.isfinite(value))
  t, values = [time for time, _ in known], [value for _, value in known]
  found: list[float | None] = []
  for time in times:
    i = bisect_left(t, time)
    if i < len(t) and t[i] == time:
      found.append(values[i])
    elif 0 < i < len(t):
      weight = (time - t[i - 1]) / (t[i] - t[i - 1])
      found.append(values[i - 1] + weight * (values[i] - values[i - 1]))
    else:
      found.append(None)
  return found
