"""
A storage behind a reverse proxy, as people run them (TLS, a nicer name): what nginx must be told, and what `qa` and the
connection test say when it wasn't. The signature covers the Host header, and sizes are the proxy's to refuse.
"""
import os
import shutil
from typing import Callable, List

from checks import MIB, Storage, buckets, connection_test, in_parts, many_parts, sha
from providers import PREFIX, TOOLS_IMAGE, Provider, docker
from stack import STATE

CONTAINER = PREFIX + 'storage-proxy'
GOOD, BARE, NO_PORT, SMALL, NO_ETAG = range(5371, 5376)
# port: the location's directives
LOCATIONS = {
  # what the docs give
  GOOD: 'proxy_set_header Host $http_host; client_max_body_size 0; proxy_request_buffering off; proxy_buffering off;',
  BARE: 'client_max_body_size 0;',
  NO_PORT: 'proxy_set_header Host $host; client_max_body_size 0;',
  SMALL: 'proxy_set_header Host $http_host;',
  NO_ETAG: 'proxy_set_header Host $http_host; client_max_body_size 0; proxy_hide_header ETag;',
}


def start(provider: Provider) -> None:
  folder = STATE / 'storage-proxy'
  shutil.rmtree(folder, ignore_errors=True)
  folder.mkdir(parents=True)
  (folder / 'default.conf').write_text('\n'.join(
    f'server {{ listen 127.0.0.1:{port}; location / {{ proxy_pass {provider.endpoint}; {directives} }} }}' for port, directives in LOCATIONS.items()))
  stop()
  docker('run', '-d', '--name', CONTAINER, '--network', 'host', '-v', f'{folder}:/etc/nginx/conf.d:ro', TOOLS_IMAGE)
  for port in LOCATIONS:
    endpoint = f'http://127.0.0.1:{port}'
    if endpoint not in os.environ['QABOARD_BUCKET_ENDPOINTS'].split():
      os.environ['QABOARD_BUCKET_ENDPOINTS'] += f' {endpoint}'
  import socket
  import time
  for _ in range(50):
    try:
      return socket.create_connection(('127.0.0.1', GOOD), 1).close()
    except OSError:
      time.sleep(0.2)


def stop() -> None:
  docker('rm', '-f', CONTAINER, check=False)


def through(provider: Provider, port: int) -> Storage:
  return Storage.of(provider, endpoint=f'http://127.0.0.1:{port}')


def put(storage: Storage, size: int) -> str:
  """What `qa` says when it sends a file: '' when it is sent"""
  from qaboard.http_client import ResultsError, put_to_storage
  data = os.urandom(size)
  signed = buckets.sign_upload(storage.bucket, storage.folder() + 'out.bin', size, sha(data))
  try:
    put_to_storage(signed['url'], lambda: data, signed['headers'])
    return ''
  except ResultsError as e:
    return str(e)


def well_configured(provider: Provider) -> str:
  """With the docs' configuration: the connection test, 50 MB in one request, parts and their ETags"""
  storage = through(provider, GOOD)
  connection_test(storage)
  assert put(storage, 50 * MIB) == ''
  in_parts(storage)
  many_parts(storage)
  return ''


def host_changed(provider: Provider) -> str:
  """nginx sends its upstream's name, or the name without the port: the signature is another's, and the test says why"""
  for port in (BARE, NO_PORT):
    storage = through(provider, port)
    result = buckets.check(storage.bucket.options, storage.secret, ('runs',))
    failed = next((s for s in result['steps'] if not s['ok']), None)
    assert failed is not None, f"{LOCATIONS[port]}: passes"
    assert 'Host $http_host' in failed['hint'], f"{failed['error']} => {failed['hint']}"
  return 'the Test names the setting'


def too_small(provider: Provider) -> str:
  """nginx's default limit, 1 MB: small files go, and what is said of the others"""
  storage = through(provider, SMALL)
  assert put(storage, 1000) == ''
  said = put(storage, 5 * MIB)
  assert 'HTTP 413' in said and 'client_max_body_size' in said, said
  return '`qa` names the setting'


def hidden_etag(provider: Provider) -> str:
  """Without the ETag, `qa` can't know the storage kept the file, nor complete big ones"""
  said = put(through(provider, NO_ETAG), 1000)
  assert 'without an ETag' in said and 'proxy' in said, said
  return '`qa` says so'


CHECKS: List[tuple] = [
  ('x-good', "Behind nginx, configured as the docs say", well_configured),
  ('x-host', "nginx that changes the Host", host_changed),
  ('x-413', "nginx's default body size", too_small),
  ('x-etag', "A proxy that hides the ETag", hidden_etag),
]


def run(provider: Provider, say: Callable[[str], None] = print) -> dict:
  import checks
  start(provider)
  try:
    return checks.run_all([(id_, label, lambda check=check: check(provider)) for id_, label, check in CHECKS], provider, say)
  finally:
    stop()
