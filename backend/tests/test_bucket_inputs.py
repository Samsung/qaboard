"""
Inputs in buckets (backend/bucket_inputs.py), without a bucket: which keys an input's sidecars are at. Listing,
signing and reading a real bucket: integration_tests/test_bucket_inputs.py.
"""
from backend.bucket_inputs import sidecar_patterns

DEFAULT = {"*": ["{stem}.metadata.yaml", "{stem}.yaml"]}


def test_the_default_sidecars_are_listed_with_the_input():
  # next to it and named <stem>.<anything>: input_objects lists them anyway, no request more
  assert sidecar_patterns('night/0001.raw', DEFAULT) == []
  assert sidecar_patterns('night/0001.raw', {**DEFAULT, ".raw": ["{stem}.imgprops", "{name}.xmp"]}) == []


def test_a_sites_sidecars_elsewhere_are_asked_for():
  rules = {**DEFAULT, ".raw": ["{stem}/{stem}.cde", "calib/*.json", "{stem}_*.png", "../shared/{name}.json", "{stem}.bmp"]}
  assert sidecar_patterns('night/0001.raw', rules) == ['night/0001/0001.cde', 'night/calib/*.json', 'night/0001_*.png', 'shared/0001.raw.json']
  # at the database's root: nothing above it
  assert sidecar_patterns('0001.raw', rules) == ['0001/0001.cde', 'calib/*.json', '0001_*.png']
  # other suffixes: only "*"'s rules
  assert sidecar_patterns('night/0001.png', rules) == []
  # glob characters in names are matched as themselves
  assert sidecar_patterns('night/a[1].raw', rules)[2] == 'night/a[[]1]_*.png'
