"""
What backend/buckets.py decides without a database or a bucket. With them: integration_tests/test_buckets.py.
"""
from types import SimpleNamespace

from backend import buckets


def test_endpoints_anyone_may_use_are_only_public(monkeypatch):
  """QABOARD_BUCKET_ENDPOINTS="*": never the server's own network, also through IPv6 forms that carry an IPv4 address"""
  public = ['93.184.216.34', '2606:4700::1', '::ffff:93.184.216.34']
  private = [
    '10.0.0.1', '127.0.0.1', '169.254.169.254', '::1', 'fe80::1%eth0',
    '::ffff:10.0.0.1', '::ffff:169.254.169.254',  # IPv4-mapped
    '64:ff9b::a9fe:a9fe', '64:ff9b::5db8:d822', '64:ff9b:1::1',  # NAT64: whatever IPv4 they reach, maybe the server's
    # 6to4 and Teredo of private addresses (Python's is_global already refuses these ranges whole: we check the
    # embedded address too, in case a version doesn't)
    '2002:a00:1::1', '2002:a9fe:a9fe::1', '2001:0:a00:1:0:f5ff:f5ff:fffe', '2001:0:5db8:d822:0:f5ff:f5ff:f5fe',
    'not an address',
  ]
  for address in public:
    assert buckets.is_public_address(address), address
  for address in private:
    assert not buckets.is_public_address(address), address
  # a host is public when all its addresses are
  resolved = {'s3.example.com': public, 'mixed.example.com': [public[0], '64:ff9b::a00:1']}
  monkeypatch.setattr(buckets, 'socket', SimpleNamespace(getaddrinfo=lambda host, port: [(None, None, None, None, (a, 0)) for a in resolved[host]]))
  assert buckets.is_public_host('s3.example.com') and not buckets.is_public_host('mixed.example.com')
