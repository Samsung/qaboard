"""
Whether two runs' files have the same content, from what their manifests say (manifest.outputs.json, written by
`save_outputs_manifest` in manifests.py). `qa check-bit-accuracy` and the server (backend/backend/compare.py) share it;
the web app has the same rule in JavaScript, `compare_data` in webapp/src/utils/sameData.js.
"""
from collections.abc import Mapping
from typing import Any

# what the manifest says about images, besides their hashes
# (a site package's `file_info` gives them: manifests.py)
IMAGE_ATTRS = ("width", "height", "format", "imageType", "md5_data")
# those that raw images should have: without them we compare less than we could
EXPECTED_IMAGE_ATTRS = ("width", "height", "format", "md5_data")


def same_content(filename: str, meta_1: Mapping[str, Any], meta_2: Mapping[str, Any]) -> bool | None:
  """
  True or False, or None when the manifests can't tell: one of them lists the file without its hash, e.g. the run was
  killed before it saved its manifest. Never take None for "the same".
  """
  same_attrs = all(meta_1[a] == meta_2[a] for a in IMAGE_ATTRS if a in meta_1 and a in meta_2)
  md5s = meta_1.get('md5'), meta_2.get('md5')
  if not all(md5s):
    # a commit's artifacts sent to the server have another hash (commit_artifacts.py)
    md5s = meta_1.get('sha256'), meta_2.get('sha256')
  if filename.endswith('.hex'):
    # their footers can change: what counts is the hash of their pixels, and their critical attributes
    if not same_attrs:
      return False
    if meta_1.get('md5_data') and meta_2.get('md5_data'):
      return True
    return md5s[0] == md5s[1] if all(md5s) else None
  if all(md5s):
    # RAWs: their metadata counts too
    return md5s[0] == md5s[1] and (same_attrs or not filename.endswith('.raw'))
  sizes = meta_1.get('st_size'), meta_2.get('st_size')
  if None not in sizes and sizes[0] != sizes[1]:
    return False
  return None
