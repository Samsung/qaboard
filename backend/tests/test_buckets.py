"""
What backend/buckets.py decides without a database or a bucket. With them: integration_tests/test_buckets.py.
"""
import shutil
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from backend import buckets, outbound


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


# ==========================================
# Endpoints `*` allows are checked where the server connects (address_checks): a host public when the bucket was
# saved can resolve to the server's own network later (DNS rebinding), and with virtual addressing the bucket's name
# is in the host
@pytest.fixture
def storage(monkeypatch):
  """A storage on 127.0.0.1 that counts requests (and answers 404), connected to directly, and a fake DNS"""
  for name in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'):
    monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(name.upper(), raising=False)
  seen = []

  class Handler(BaseHTTPRequestHandler):
    def answer(self):
      seen.append((self.command, self.headers.get('Host'), self.path))
      self.send_response(404)
      self.send_header('Content-Length', '0')
      self.end_headers()
    do_GET = do_HEAD = do_PUT = answer

    def log_message(self, *args):
      pass

  server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
  threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
  answers = {}

  def resolve(host, port=None):
    answer = answers.get(host, [host])  # addresses resolve to themselves
    addresses = answer() if callable(answer) else answer
    return [(socket.AF_INET6 if ':' in a else socket.AF_INET, socket.SOCK_STREAM, 6, '', (a, port or 0)) for a in addresses]
  monkeypatch.setattr(outbound, 'resolve', resolve)
  buckets._clients.clear()
  yield SimpleNamespace(port=server.server_port, requests=seen, dns=answers)
  server.shutdown()
  server.server_close()


def options_of(endpoint, **more):
  return {"provider": "s3", "bucket": "team", "prefix": "", "region": "us-east-1", "endpoint": endpoint,
          "credentials": "keys", "access_key_id": "AKIAEXAMPLE", "addressing": "path", **more}


def test_endpoints_admins_listed_are_reached_wherever_they_are(monkeypatch, storage):
  endpoint = f"http://127.0.0.1:{storage.port}"
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', f"{endpoint} *")
  assert buckets.address_checks(options_of(endpoint)) is None
  assert buckets.address_checks({"provider": "aws", "region": "eu-west-1"}) is None
  with pytest.raises(Exception) as e:
    buckets.client_for(options_of(endpoint), 'secret').head_object(Bucket='team', Key='a.bin')
  assert buckets.error_code(e.value) == '404' and storage.requests


def test_endpoints_anyone_may_use_are_checked_at_each_connection(monkeypatch, storage):
  """What resolved to a public address when the bucket was saved, then resolves to the server's own"""
  endpoint = f"http://storage.example.com:{storage.port}"
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', '*')
  answers = iter([['93.184.215.14']])
  storage.dns['storage.example.com'] = lambda: next(answers, ['127.0.0.1'])
  assert outbound.check_url(endpoint, buckets.address_checks(options_of(endpoint))) is None  # as when saved
  s3 = buckets.client_for(options_of(endpoint), 'secret')
  with pytest.raises(Exception) as e:
    s3.head_object(Bucket='team', Key='a.bin')
  assert "storage.example.com isn't on the internet" in buckets.describe(e.value) and 'QABOARD_BUCKET_ENDPOINTS' in buckets.describe(e.value)
  # with virtual addressing, the bucket's name is in the host: the endpoint's check said nothing about it
  storage.dns['storage.example.com'] = ['93.184.215.14']
  storage.dns['team.storage.example.com'] = ['127.0.0.1']
  with pytest.raises(Exception) as e:
    buckets.client_for(options_of(endpoint, addressing='virtual'), 'secret').list_objects_v2(Bucket='team')
  assert "team.storage.example.com isn't on the internet" in buckets.describe(e.value)
  # the connection test, also its requests with signed URLs
  storage.dns['storage.example.com'] = ['127.0.0.1']
  result = buckets.check(options_of(endpoint), 'secret')
  assert not result['ok'] and "isn't on the internet" in result['steps'][-1]['error']
  # an endpoint admins removed from the list: public addresses only too
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', '')
  assert buckets.address_checks(options_of(endpoint)) is not None
  assert storage.requests == []


def test_the_client_checks_through_botocores_connection_pools(monkeypatch, storage):
  """check_connections sets private attributes of botocore: this fails if they change"""
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', '*')
  s3 = buckets.client_for(options_of('https://storage.example.com'), 'secret')
  http = s3._endpoint.http_session
  assert http._manager.pool_classes_by_scheme is http._pool_classes_by_scheme
  assert all(pool.__name__.startswith('Checked') for pool in http._pool_classes_by_scheme.values())
  # through a proxy, connections go to the proxy, trusted (it resolves the host itself)
  monkeypatch.setenv('HTTPS_PROXY', 'http://proxy.example.com:3128')
  assert 'proxy.example.com' in buckets.address_checks(options_of('https://storage.example.com')).trusted


def test_nginx_proxies_the_address_checked(monkeypatch, storage):
  """nginx would look the host up again: it gets the address we checked, and the Host the URL was signed for"""
  monkeypatch.setenv('QABOARD_BUCKET_ENDPOINTS', 'https://minio.example.com *')
  def bucket(endpoint):
    return buckets.Bucket(id=1, scope='p', url='s3://team/', options=options_of(endpoint))
  url = 'https://storage.example.com/team/a.bin?X-Amz-Signature=abc'
  storage.dns['storage.example.com'] = ['93.184.215.14']
  assert buckets.proxy_target(bucket('https://storage.example.com'), url) == ('https://93.184.215.14/team/a.bin?X-Amz-Signature=abc', 'storage.example.com')
  storage.dns['storage.example.com'] = ['2606:4700::1']
  assert buckets.proxy_target(bucket('https://storage.example.com:8443'), url.replace('.com/', '.com:8443/')) == (
    'https://[2606:4700::1]:8443/team/a.bin?X-Amz-Signature=abc', 'storage.example.com:8443')
  # the default port isn't in the Host botocore signs
  assert buckets.proxy_target(bucket('https://storage.example.com'), url.replace('.com/', '.com:443/'))[1] == 'storage.example.com'
  storage.dns['storage.example.com'] = ['93.184.215.14', '10.0.0.1']
  with pytest.raises(buckets.BucketError) as e:
    buckets.proxy_target(bucket('https://storage.example.com'), url)
  assert e.value.reason == 'endpoint_not_allowed'
  # endpoints admins listed, and AWS: as signed, nginx resolves them
  minio = 'https://minio.example.com/team/a.bin?X-Amz-Signature=abc'
  assert buckets.proxy_target(bucket('https://minio.example.com'), minio) == (minio, 'minio.example.com')
  aws = buckets.Bucket(id=1, scope='p', url='s3://team/', options={"provider": "aws", "region": "eu-west-1"})
  signed = 'https://team.s3.eu-west-1.amazonaws.com/a.bin?s=1'
  assert buckets.proxy_target(aws, signed) == (signed, 'team.s3.eu-west-1.amazonaws.com')


# ==========================================
# The CAs the server verifies buckets with (ca_bundle), nginx's too (services/nginx/bucket-cas.sh): the system's,
# and QABOARD_BUCKET_CA_FILE's, e.g. a MinIO's private CA
CERT = b"-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"


@pytest.fixture
def no_ca_env(monkeypatch):
  for name in ('AWS_CA_BUNDLE', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'QABOARD_BUCKET_CA_FILE'):
    monkeypatch.delenv(name, raising=False)
  buckets._ca_bundles.clear()
  buckets._clients.clear()
  yield monkeypatch
  buckets._ca_bundles.clear()
  buckets._clients.clear()


def test_the_cas_are_the_systems_and_qaboard_bucket_ca_files(tmp_path, no_ca_env):
  system, extra = tmp_path / "system.pem", tmp_path / "extra.pem"
  system.write_bytes(CERT)
  extra.write_bytes(CERT.replace(b"MIIB", b"PRIV"))
  # the libraries' defaults, or the system's bundle the image names
  assert buckets.ca_bundle({}) is None
  assert buckets.ca_bundle({"REQUESTS_CA_BUNDLE": str(system)}) == str(system)
  assert buckets.ca_bundle({"AWS_CA_BUNDLE": str(system), "REQUESTS_CA_BUNDLE": "/other"}) == str(system)
  # both, in a file of their own, made once
  both = buckets.ca_bundle({"REQUESTS_CA_BUNDLE": str(system), "QABOARD_BUCKET_CA_FILE": str(extra)})
  assert open(both, 'rb').read() == CERT + b"\n" + extra.read_bytes()
  assert buckets.ca_bundle({"REQUESTS_CA_BUNDLE": str(system), "QABOARD_BUCKET_CA_FILE": f" {extra} "}) == both
  # certifi's without a system bundle
  import certifi
  alone = open(buckets.ca_bundle({"QABOARD_BUCKET_CA_FILE": str(extra)}), 'rb').read()
  assert alone.startswith(open(certifi.where(), 'rb').read()) and alone.endswith(extra.read_bytes())
  # what isn't a CA: an error that says which setting, never an unverified connection
  (tmp_path / "wrong.pem").write_text("not a certificate")
  for wrong in (str(tmp_path / "wrong.pem"), str(tmp_path / "missing.pem")):
    with pytest.raises(buckets.BucketError) as e:
      buckets.ca_bundle({"QABOARD_BUCKET_CA_FILE": wrong})
    assert e.value.reason == 'bucket_ca_unreadable' and 'QABOARD_BUCKET_CA_FILE' in str(e.value)


@pytest.fixture
def tls_storage(tmp_path, no_ca_env):
  """A storage on https://127.0.0.1 whose certificate a private CA signed, and that CA's file"""
  import ssl
  import subprocess
  if not shutil.which('openssl'):
    pytest.skip("needs openssl")
  def openssl(*args):
    subprocess.run(['openssl', *args], cwd=tmp_path, check=True, capture_output=True)
  key = ['-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes']
  openssl('req', '-x509', *key, '-days', '2', '-keyout', 'ca.key', '-out', 'ca.pem', '-subj', '/CN=QA-Board tests CA',
          '-addext', 'basicConstraints=critical,CA:TRUE', '-addext', 'keyUsage=critical,keyCertSign,cRLSign')
  (tmp_path / 'san.cnf').write_text("subjectAltName=IP:127.0.0.1\n")
  openssl('req', *key, '-keyout', 'storage.key', '-out', 'storage.csr', '-subj', '/CN=127.0.0.1')
  openssl('x509', '-req', '-in', 'storage.csr', '-CA', 'ca.pem', '-CAkey', 'ca.key', '-CAcreateserial', '-days', '2',
          '-extfile', 'san.cnf', '-out', 'storage.pem')
  for name in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'):
    no_ca_env.delenv(name, raising=False)
    no_ca_env.delenv(name.upper(), raising=False)
  seen = []

  class Handler(BaseHTTPRequestHandler):
    def answer(self):
      seen.append((self.command, self.path))
      self.send_response(404)
      self.send_header('Content-Length', '0')
      self.end_headers()
    do_GET = do_HEAD = do_PUT = answer

    def log_message(self, *args):
      pass

  server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
  context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
  context.load_cert_chain(tmp_path / 'storage.pem', tmp_path / 'storage.key')
  server.socket = context.wrap_socket(server.socket, server_side=True)
  threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
  endpoint = f"https://127.0.0.1:{server.server_port}"
  no_ca_env.setenv('QABOARD_BUCKET_ENDPOINTS', endpoint)
  yield SimpleNamespace(endpoint=endpoint, ca=tmp_path / 'ca.pem', requests=seen)
  server.shutdown()
  server.server_close()


def test_buckets_with_a_private_ca_are_reached_with_qaboard_bucket_ca_file(tls_storage, monkeypatch):
  """boto3's clients and the requests of signed URLs (check, exports) verify with the same CAs"""
  import importlib.util
  import sys
  from pathlib import Path
  from unittest.mock import MagicMock
  monkeypatch.setattr(sys.modules['sqlalchemy.orm'], 'joinedload', MagicMock(), raising=False)
  spec = importlib.util.spec_from_file_location("backend.api._export_files_tls_under_test", Path(__file__).parent.parent / "backend" / "api" / "export_files.py")
  export_files = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(export_files)
  options = options_of(tls_storage.endpoint)
  url = f"{tls_storage.endpoint}/team/a.bin?X-Amz-Signature=abc"
  # the CA isn't trusted: nothing is asked, whichever way
  with pytest.raises(Exception) as e:
    buckets.client_for(options, 'secret').head_object(Bucket='team', Key='a.bin')
  assert 'certificate' in buckets.describe(e.value).lower()
  result = buckets.check(options, 'secret')
  assert not result['ok'] and 'certificate' in result['steps'][-1]['error'].lower()
  with pytest.raises(export_files.DownloadError) as e:
    list(export_files.stream_download(url, 0, None))
  assert e.value.code == 'Unreachable'
  assert tls_storage.requests == []
  # it is: the storage answers (404: it has nothing)
  monkeypatch.setenv('QABOARD_BUCKET_CA_FILE', str(tls_storage.ca))
  buckets._clients.clear()
  with pytest.raises(Exception) as e:
    buckets.client_for(options, 'secret').head_object(Bucket='team', Key='a.bin')
  assert buckets.error_code(e.value) == '404'
  with pytest.raises(export_files.DownloadError) as e:
    list(export_files.stream_download(url, 0, None))
  assert e.value.code == 'HTTP404'
  assert [method for method, _ in tls_storage.requests] == ['HEAD', 'GET']


def test_roles_are_assumed_with_a_signature_sts_takes(monkeypatch):
  """
  STS checks the hash of the request's body, that S3's own signature (s3v4) leaves out: real STS servers refuse it with
  SignatureDoesNotMatch (tests/realworld/s3), moto doesn't check
  """
  for name in ('http_proxy', 'https_proxy', 'all_proxy'):
    monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv(name.upper(), raising=False)
  asked = []

  class STS(BaseHTTPRequestHandler):
    def do_POST(self):
      body = self.rfile.read(int(self.headers['Content-Length'])).decode()
      asked.append((dict(self.headers), body))
      answer = (b'<AssumeRoleResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/"><AssumeRoleResult><Credentials><AccessKeyId>ASIAEXAMPLE</AccessKeyId>'
                b'<SecretAccessKey>secret</SecretAccessKey><SessionToken>token</SessionToken><Expiration>2100-01-01T00:00:00Z</Expiration></Credentials>'
                b'</AssumeRoleResult></AssumeRoleResponse>')
      self.send_response(200)
      self.send_header('Content-Length', str(len(answer)))
      self.end_headers()
      self.wfile.write(answer)

    def log_message(self, *args):
      pass

  server = ThreadingHTTPServer(('127.0.0.1', 0), STS)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  monkeypatch.setenv('AWS_ENDPOINT_URL_STS', f'http://127.0.0.1:{server.server_port}')
  monkeypatch.setenv('AWS_ACCESS_KEY_ID', 'AKIASERVER')
  monkeypatch.setenv('AWS_SECRET_ACCESS_KEY', 'server-secret')
  try:
    credentials, expires = buckets._session_credentials({"credentials": 'role', "region": 'eu-west-1', "role_arn": 'arn:aws:iam::123456789012:role/qaboard',
                                                         "external_id": 'qaboard-ours'}, None)
  finally:
    server.shutdown()
    server.server_close()
  assert credentials["aws_access_key_id"] == 'ASIAEXAMPLE' and expires is not None
  (headers, body), = asked
  assert 'ExternalId=qaboard-ours' in body
  assert 'UNSIGNED-PAYLOAD' not in str(headers)


def test_the_connection_test_says_what_is_wrong_not_what_a_403_usually_means():
  """What storages answer to a wrong secret, key or region (seen on each: tests/realworld/s3), all with a 403 or a 400"""
  hint = lambda text, provider='s3': buckets.storage_hint({"provider": provider}, buckets.BucketError(text), "Allow s3:PutObject.")  # noqa: E731
  for text in ("HTTP 403: SignatureDoesNotMatch: The request signature we calculated does not match", "HTTP 403: AccessDenied: Forbidden: Invalid signature"):
    assert 'secret access key' in hint(text) and 'Host $http_host' in hint(text), text
    assert hint(text, 'aws') == "Check the secret access key."
  for text in ("HTTP 403: InvalidAccessKeyId: The Access Key Id you provided does not exist", "HTTP 403: AccessDenied: Forbidden: No such key: GK12"):
    assert hint(text) == "Check the access key: the storage doesn't know it.", text
  for text in ("HTTP 404: NoSuchBucket: ", "HTTP 400: AuthorizationHeaderMalformed: unexpected scope", "HTTP 400: AuthorizationQueryParametersError: Error parsing the X-Amz-Credential parameter"):
    assert hint(text) == "Check the bucket's name and region.", text
  # Ceph's answer to all of those
  assert all(said in hint("HTTP 403: AccessDenied: ") for said in ("Allow s3:PutObject.", "access key and its secret", "Host $http_host"))
  assert hint("HTTP 403: AccessDenied: Access Denied", 'aws') == "Allow s3:PutObject."
