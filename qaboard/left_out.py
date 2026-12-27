"""
Files of a run's folder that aren't sent to the server, since another file of the run has all they hold: the ROS bags
that `qa run` converted to MCAP (qaboard/recordings.py). They stay in the folder: they may be links to the run's input, or
files the project's code reads later. Only for runs that send their files: in a storage shared with the server, they are saved.

Written in the run's folder, so that the uploader (qaboard/upload.py), the manifest (utils.outputs_manifest) and
`qa sync`, maybe days later, agree. A file that changed since is sent: it isn't the one that was converted.
"""
import json
import os
from pathlib import Path
from collections.abc import Mapping

FILE = '.qaboard/left-out.json'

Stat = tuple[int, int]  # size, mtime_ns


def stat_of(file: Path) -> Stat:
  stat = os.stat(file)
  return stat.st_size, stat.st_mtime_ns


def save(run_dir: Path, files: Mapping[str, Stat]) -> None:
  """`files`: {path in the run's folder: its size and date when it was read}. Raises OSError"""
  path = Path(run_dir) / FILE
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(json.dumps(files, sort_keys=True))


def paths(run_dir: Path) -> set[str]:
  """The files to leave out, by their path in the run's folder. Never raises"""
  try:
    saved = json.loads((Path(run_dir) / FILE).read_text())
  except (OSError, ValueError):
    return set()
  unchanged = set()
  for name, stat in saved.items() if isinstance(saved, dict) else ():
    try:
      if list(stat_of(Path(run_dir) / name)) == stat:
        unchanged.add(name)
    except (OSError, ValueError):
      pass
  return unchanged
