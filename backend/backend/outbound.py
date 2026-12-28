"""
HTTP requests to hosts that projects choose (qaboard.yaml's webhooks and `recreate_artifacts.webhook`), checked
where they connect: hosts that resolve to addresses the server shouldn't reach for a project are refused.

- Never: link-local addresses (cloud metadata services such as 169.254.169.254, fe80::/10), unspecified and
  multicast ones, also when an IPv6 address carries such an IPv4 one.
- With `actions.webhooks_private_networks` off (saved on new servers, first_admin.NEW_SERVER_SETTINGS): every
  address that isn't on the internet either (loopback, private networks, the server's own: buckets.is_public_address).
- Hosts admins configured are trusted whatever their address (`trusted`): web.proxy_hosts, git hosts, Jenkins
  servers, QA-Board's own URL, and the proxies of the environment (HTTP_PROXY...), which connections to go through
  a proxy reach first.

The check is made on the addresses the connection uses, so that a host can't answer a public address to a first
lookup and a private one to the connection (DNS rebinding). `check_url` is made before too: requests that go through a
proxy connect to the proxy, which resolves the host itself, and refusals say what was refused.

Buckets projects bring use the same checks (buckets.address_checks): their boto3 clients' connections
(`checked_pools`) and the requests the server makes with URLs it signed, for endpoints that QABOARD_BUCKET_ENDPOINTS
allows with `*`.
"""
import ipaddress
import socket
import urllib.request
from dataclasses import dataclass
from socket import timeout as SocketTimeout
from typing import FrozenSet, Iterable, Optional
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, NameResolutionError, NewConnectionError
from urllib3.util.connection import create_connection

from .buckets import is_public_address


def private_networks_allowed() -> bool:
  from .settings import setting
  return bool(setting('actions.webhooks_private_networks'))


def embedded_ipv4(ip: ipaddress.IPv6Address):
  """The IPv4 addresses an IPv6 address carries (mapped, 6to4, Teredo)"""
  return [v4 for v4 in (ip.ipv4_mapped, ip.sixtofour, *(ip.teredo or ())) if v4 is not None]


def never_reached(ip) -> bool:
  return ip.is_link_local or ip.is_unspecified or ip.is_multicast


def is_address_allowed(address: str, private_networks: bool) -> bool:
  try:
    ip = ipaddress.ip_address(address.split('%')[0])
  except ValueError:
    return False
  if never_reached(ip) or (isinstance(ip, ipaddress.IPv6Address) and any(never_reached(v4) for v4 in embedded_ipv4(ip))):
    return False
  return private_networks or is_public_address(address)


def environment_proxy_hosts() -> set:
  hosts = set()
  for scheme, url in urllib.request.getproxies().items():
    if scheme not in ('http', 'https', 'all'):
      continue
    hostname = urlsplit(url if '//' in url else f"//{url}").hostname
    if hostname:
      hosts.add(hostname.lower())
  return hosts


class AddressRefused(NewConnectionError):
  """The host resolves to an address that projects' requests don't reach"""
  def __init__(self, conn, refusal: str):
    self.refusal = refusal
    super().__init__(conn, refusal)


WEBHOOKS_ADVICE = ("Its administrators can add the host to QABOARD_PROXY_HOSTS, or let webhooks reach private networks "
                   "(actions.webhooks_private_networks).")


@dataclass(frozen=True)
class Policy:
  trusted: FrozenSet[str]
  private_networks: bool
  # how administrators allow a host the policy refuses
  advice: str = WEBHOOKS_ADVICE

  def trusts(self, host: str) -> bool:
    return host.strip('[]').lower().rstrip('.') in self.trusted

  def refusal(self, host: str, addresses: Iterable[str]) -> Optional[str]:
    """Why a connection to this host, at these addresses, is refused, else None"""
    if self.trusts(host):
      return None
    addresses = list(addresses)
    if not addresses:
      return f"{host} has no address"
    if all(is_address_allowed(a, self.private_networks) for a in addresses):
      return None
    if self.private_networks:
      return f"{host} resolves to a link-local address, e.g. a cloud metadata service: the server doesn't send projects' requests there"
    return f"{host} isn't on the internet: the server only sends projects' requests to public addresses. {self.advice}"


def policy(trusted: Iterable[str] = ()) -> Policy:
  hosts = {h.strip('[]').lower().rstrip('.') for h in trusted if h} | environment_proxy_hosts()
  return Policy(frozenset(hosts), private_networks_allowed())


def resolve(host: str, port: Optional[int] = None):
  return socket.getaddrinfo(host.strip('[]'), port, type=socket.SOCK_STREAM)


def check_url(url: str, checks: Policy) -> Optional[str]:
  """Why a request to this URL is refused, else None. Hosts that don't resolve aren't refused here: the request fails"""
  try:
    host = urlsplit(url).hostname
  except ValueError:
    return "Not a valid URL"
  if not host:
    return "The URL has no host"
  if checks.trusts(host):
    return None
  try:
    infos = resolve(host)
  except (OSError, UnicodeError):
    return None
  return checks.refusal(host, [info[4][0] for info in infos])


# ==========================================
# Connections that check the addresses they connect to
def _checked_connection(base, checks: Policy):
  class CheckedConnection(base):
    def _new_conn(self) -> socket.socket:
      if checks.trusts(self._dns_host):
        return super()._new_conn()
      try:
        infos = resolve(self._dns_host, self.port)
      except socket.gaierror as e:
        raise NameResolutionError(self.host, self, e) from e
      refusal = checks.refusal(self._dns_host, [info[4][0] for info in infos])
      if refusal:
        raise AddressRefused(self, refusal)
      error: Optional[Exception] = None
      for info in infos:
        try:
          sock = create_connection((info[4][0], self.port), self.timeout, source_address=self.source_address, socket_options=self.socket_options)
        except SocketTimeout as e:
          error = ConnectTimeoutError(self, f"Connection to {self.host} timed out. (connect timeout={self.timeout})")
          error.__cause__ = e
        except OSError as e:
          error = NewConnectionError(self, f"Failed to establish a new connection: {e}")
          error.__cause__ = e
        else:
          return sock
      raise error or NewConnectionError(self, f"Failed to establish a new connection to {self.host}")
  return CheckedConnection


def checked_pools(checks: Policy, http_pool=HTTPConnectionPool, https_pool=HTTPSConnectionPool) -> dict:
  """urllib3's connection pools by scheme (or subclasses of them, like botocore's), whose connections check their addresses"""
  return {scheme: type(f'Checked{pool.__name__}', (pool,), {'ConnectionCls': _checked_connection(pool.ConnectionCls, checks)})
          for scheme, pool in (('http', http_pool), ('https', https_pool))}


class CheckedAdapter(HTTPAdapter):
  def __init__(self, checks: Policy, **kwargs):
    self.checks = checks
    self.pool_classes = checked_pools(checks)
    super().__init__(**kwargs)

  def init_poolmanager(self, *args, **kwargs):
    super().init_poolmanager(*args, **kwargs)
    self.poolmanager.pool_classes_by_scheme = self.pool_classes

  def proxy_manager_for(self, proxy, **proxy_kwargs):
    manager = super().proxy_manager_for(proxy, **proxy_kwargs)
    # SOCKS proxies resolve the host themselves: check_url is the check
    if hasattr(manager, 'pool_classes_by_scheme'):
      manager.pool_classes_by_scheme = self.pool_classes
    return manager


def session(checks: Policy) -> requests.Session:
  s = requests.Session()
  adapter = CheckedAdapter(checks)
  s.mount('http://', adapter)
  s.mount('https://', adapter)
  return s


def refusal_of(error: Optional[BaseException]) -> Optional[str]:
  """The refusal in an exception requests raised, else None"""
  seen = set()
  while error is not None and id(error) not in seen:
    seen.add(id(error))
    if isinstance(error, AddressRefused):
      return error.refusal
    reason = getattr(error, 'reason', None)
    if isinstance(reason, BaseException):
      error = reason
      continue
    args = getattr(error, 'args', ())
    error = next((a for a in args if isinstance(a, BaseException)), None) or error.__cause__ or error.__context__
  return None
