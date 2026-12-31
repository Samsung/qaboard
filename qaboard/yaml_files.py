"""
Reads YAML with libyaml, 5 to 15 times faster than PyYAML's own parser: each `qa` reads qaboard.yaml, and batches
files can have thousands of inputs. PyYAML is imported when there is something to read (10 ms).
"""
import re
from typing import Any


# libyaml accepts tabs, and "? " in [...] or {...}, where PyYAML's parser doesn't, and ignores byte order marks.
# Questions in comments are fine: qa init's qaboard.yaml has some
_DISAGREE = re.compile(r'\t|\ufeff|^(?! *#).*\? ', re.MULTILINE)


def safe_load(source: Any) -> Any:
  """
  yaml.safe_load(): `source` is a text, or a file open at its start. A file is valid, or not, whatever reads it (the
  server, a `qa` without libyaml): PyYAML's parser reads those with what the two don't read alike (`_DISAGREE`), and those
  libyaml refuses, so that errors are the same too.
  """
  import yaml
  # None: PyYAML was built without libyaml
  fast = getattr(yaml, 'CSafeLoader', None)
  is_file = hasattr(source, 'read')
  if fast is not None:
    try:
      text = source.read() if is_file else source
      if isinstance(text, str) and not _DISAGREE.search(text):
        return yaml.load(text, Loader=fast)
    except Exception:
      pass
    if is_file:
      source.seek(0)
  return yaml.load(source, Loader=yaml.SafeLoader)
