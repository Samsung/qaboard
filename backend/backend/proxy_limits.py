"""
The proxy's limits per client on runs' files and images (services/nginx/limits.sh), as the backend sees them: nginx
applies them, the backend gets the same variables (docker-compose.yml, the chart's `config`) to show them in
Admin → Security and Admin → Settings. All off unless set. Docs: website/docs/backend-admin/deployment.mdx#limits-per-client
"""
import os
import re
from typing import NamedTuple, Optional

VARIABLES = ('QABOARD_FILES_REQUESTS_PER_SECOND', 'QABOARD_FILES_REQUESTS_BURST', 'QABOARD_FILES_CONNECTIONS',
             'QABOARD_FILES_BYTES_PER_SECOND', 'QABOARD_FILES_THROTTLE_AFTER')
# nginx's sizes, as limits.sh accepts them
SIZE = re.compile(r'[0-9]+[kKmMgG]?')


class FilesLimits(NamedTuple):
  # 0 / None: no limit. Values nginx wouldn't start with count as unset: the proxy says why in its log
  requests_per_second: int
  burst: int
  connections: int
  bytes_per_second: Optional[str]
  throttle_after: Optional[str]
  trusted_proxy_hops: int


def _number(name: str) -> int:
  value = os.environ.get(name, '').replace(' ', '')
  return int(value) if value.isdigit() else 0


def _size(name: str) -> Optional[str]:
  value = os.environ.get(name, '').replace(' ', '')
  # 0, 0k...: no limit, for nginx too
  return value if SIZE.fullmatch(value) and not re.fullmatch(r'0+[kKmMgG]?', value) else None


def files_limits() -> FilesLimits:
  requests = _number('QABOARD_FILES_REQUESTS_PER_SECOND')
  rate = _size('QABOARD_FILES_BYTES_PER_SECOND')
  return FilesLimits(
    requests_per_second=requests,
    # like limits.sh: 10 seconds' worth by default
    burst=(_number('QABOARD_FILES_REQUESTS_BURST') or requests * 10) if requests else 0,
    connections=_number('QABOARD_FILES_CONNECTIONS'),
    bytes_per_second=rate,
    throttle_after=_size('QABOARD_FILES_THROTTLE_AFTER') if rate else None,
    trusted_proxy_hops=_number('QABOARD_TRUSTED_PROXY_HOPS'),
  )


def describe(limits: Optional[FilesLimits] = None) -> Optional[str]:
  """What is set, for people: "20 requests/s (bursts of 200), 8 downloads at once, 2m/s per download after 20m", or None"""
  limits = limits or files_limits()
  parts = []
  if limits.requests_per_second:
    parts.append(f"{limits.requests_per_second} requests/s (bursts of {limits.burst})")
  if limits.connections:
    parts.append(f"{limits.connections} downloads at once")
  if limits.bytes_per_second:
    parts.append(f"{limits.bytes_per_second}/s per download" + (f" after {limits.throttle_after}" if limits.throttle_after else ""))
  return ', '.join(parts) or None


def missing(limits: Optional[FilesLimits] = None) -> list:
  """The limits we recommend on servers open to people outside a trusted team that aren't set"""
  limits = limits or files_limits()
  return [name for name, value in (('QABOARD_FILES_REQUESTS_PER_SECOND', limits.requests_per_second),
                                   ('QABOARD_FILES_CONNECTIONS', limits.connections),
                                   ('QABOARD_FILES_BYTES_PER_SECOND', limits.bytes_per_second)) if not value]
