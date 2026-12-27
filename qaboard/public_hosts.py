"""
Files at URLs that people or models name, read by a server that must not become their way into its own network:
`compare_files` of `qa mcp` (qaboard/evidence_files.py). With `public_only`, connections to addresses that aren't on the
internet are refused (loopback, private networks, cloud metadata services), where the connection is made: a host can't
answer a public address to a first lookup and a private one to the connection (DNS rebinding), and redirects are checked
like the URL. Link-local addresses are refused always.

No credentials are ever sent: not qa's tokens, nor the machine's ~/.netrc.

The backend has its own policies for the hosts projects choose (backend/backend/outbound.py: trusted hosts, webhooks);
what a public address is, is decided here for both.
"""
import ipaddress
import socket
import time
from collections.abc import Collection, Iterable
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import NewConnectionError
from urllib3.util.connection import create_connection

CHUNK = 256 * 1024
MAX_REDIRECTS = 5
# to connect, then between two reads
TIMEOUT = (10.0, 20.0)
# for the whole file: a host can send a byte every few seconds
TOTAL_SECONDS = 60.0

# NAT64 prefixes: they reach IPv4 addresses, those of the server's own network too
NAT64 = (ipaddress.ip_network('64:ff9b::/96'), ipaddress.ip_network('64:ff9b:1::/48'))


class Refused(Exception):
  """A URL we don't read: where it leads isn't a place we go"""


class TooMuch(Exception):
  """The file is larger than asked"""


def embedded_ipv4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
  """The IPv4 addresses an IPv6 address carries (mapped, 6to4, Teredo)"""
  return [v4 for v4 in (ip.ipv4_mapped, ip.sixtofour, *(ip.teredo or ())) if v4 is not None]


def is_public_address(address: str) -> bool:
  """A global address, also when it is IPv6 that carries an IPv4 one (mapped, 6to4, Teredo): then that one must be too"""
  try:
    ip = ipaddress.ip_address(address.split('%')[0])
  except ValueError:
    return False
  if not ip.is_global or ip.is_multicast:
    return False
  if isinstance(ip, ipaddress.IPv6Address):
    if any(ip in network for network in NAT64):
      return False
    if any(not v4.is_global for v4 in embedded_ipv4(ip)):
      return False
  return True


def is_link_local(address: str) -> bool:
  """Where cloud metadata services answer (169.254.169.254, fe80::/10), or an address we can't read"""
  try:
    ip = ipaddress.ip_address(address.split('%')[0])
  except ValueError:
    return True
  return ip.is_link_local or (isinstance(ip, ipaddress.IPv6Address) and any(v4.is_link_local for v4 in embedded_ipv4(ip)))


def resolve(host: str, port: int | None = None) -> list:
  return socket.getaddrinfo(host.strip('[]'), port, type=socket.SOCK_STREAM)


def refusal(host: str, addresses: Iterable[str], public_only: bool, trusted: Collection[str] = ()) -> str | None:
  """Why we don't connect to a host at these addresses, else None. `trusted`: hosts admins allow wherever they are"""
  if host.strip('[]').lower().rstrip('.') in trusted:
    return None
  addresses = list(addresses)
  if any(is_link_local(address) for address in addresses):
    return f"{host} is a link-local address, e.g. a cloud metadata service"
  if public_only and not all(is_public_address(address) for address in addresses):
    return f"{host} isn't on the internet"
  return None


class ConnectionRefused(NewConnectionError):
  def __init__(self, conn, why: str):
    self.why = why
    super().__init__(conn, why)


def _checked(base, public_only: bool, trusted: Collection[str]):
  class Checked(base):
    def _new_conn(self) -> socket.socket:
      try:
        addresses = [info[4][0] for info in resolve(self._dns_host, self.port)]
      except OSError as e:
        raise NewConnectionError(self, f"{self._dns_host} doesn't resolve: {e}") from e
      why = refusal(self._dns_host, addresses, public_only, trusted)
      if why:
        raise ConnectionRefused(self, why)
      error: Exception | None = None
      for address in addresses:  # those we checked: the host isn't resolved again
        try:
          return create_connection((address, self.port), self.timeout, source_address=self.source_address, socket_options=self.socket_options)
        except OSError as e:
          error = e
      raise NewConnectionError(self, f"Can't connect to {self._dns_host}: {error}")
  return Checked


class CheckedAdapter(HTTPAdapter):
  """
  Connections check the addresses they connect to. Through a proxy (HTTPS_PROXY), the proxy resolves the host and
  connects: `read_url` checks the host before, and which networks the proxy reaches is up to who runs it.
  """
  def __init__(self, public_only: bool, trusted: Collection[str]):
    self.checks = (public_only, trusted)
    super().__init__()

  def init_poolmanager(self, *args, **kwargs):
    super().init_poolmanager(*args, **kwargs)
    self.poolmanager.pool_classes_by_scheme = {
      scheme: type(f"Checked{pool.__name__}", (pool,), {'ConnectionCls': _checked(pool.ConnectionCls, *self.checks)})
      for scheme, pool in (('http', HTTPConnectionPool), ('https', HTTPSConnectionPool))}


def _no_credentials(request):
  # an auth of our own: without one, requests looks in ~/.netrc
  request.headers.pop('Authorization', None)
  return request


def _refusal_of(error: BaseException | None) -> str | None:
  seen: set[int] = set()
  while error is not None and id(error) not in seen:
    seen.add(id(error))
    if isinstance(error, ConnectionRefused):
      return error.why
    reason = getattr(error, 'reason', None)
    error = reason if isinstance(reason, BaseException) else (next((a for a in error.args if isinstance(a, BaseException)), None) or error.__cause__ or error.__context__)
  return None


def read_url(url: str, max_bytes: int, public_only: bool, trusted: Collection[str] = ()) -> tuple[bytes, str]:
  """
  (the file at a URL, its Content-Type). Raises Refused (where it leads isn't a place we read), TooMuch (larger than
  max_bytes), or requests.RequestException, whose text can have the URL: say `host_of(url)` instead, URLs can be signed.
  """
  deadline = time.monotonic() + TOTAL_SECONDS
  trusted = {host.strip('[]').lower().rstrip('.') for host in trusted}
  with requests.Session() as session:
    session.auth = _no_credentials
    for scheme in ('http://', 'https://'):
      session.mount(scheme, CheckedAdapter(public_only, trusted))
    for _ in range(MAX_REDIRECTS + 1):
      parts = urlsplit(url)
      if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise Refused("only http:// and https:// URLs are read")
      if parts.username or parts.password:
        raise Refused("URLs with a password aren't read: it would stay in the conversation")
      try:
        why = refusal(parts.hostname, [info[4][0] for info in resolve(parts.hostname)], public_only, trusted)
      except (OSError, UnicodeError):
        # the request says it. But a proxy would resolve it, maybe to an address we refuse
        why = f"{parts.hostname} doesn't resolve" if public_only and parts.hostname.lower() not in trusted else None
      if why:
        raise Refused(why)
      try:
        # the bytes as they are: a Content-Encoding is decoded below, no further than max_bytes
        with session.get(url, stream=True, timeout=TIMEOUT, allow_redirects=False) as r:
          if r.is_redirect:
            url = urljoin(url, r.headers['Location'])
            continue
          r.raise_for_status()
          content = bytearray()
          for chunk in r.iter_content(CHUNK):
            content += chunk
            if len(content) > max_bytes:
              raise TooMuch()
            if time.monotonic() > deadline:
              raise requests.Timeout(f"took more than {TOTAL_SECONDS:.0f} s")
          return bytes(content), r.headers.get('Content-Type', '')
      except requests.ConnectionError as e:
        why = _refusal_of(e)
        if why:
          raise Refused(why) from e
        raise
  raise Refused(f"more than {MAX_REDIRECTS} redirects")


def host_of(url: str) -> str:
  return urlsplit(url).hostname or 'the URL'
