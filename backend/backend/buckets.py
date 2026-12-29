"""
Buckets projects bring: the big files of their uploaded runs go to an object storage they own and pay for (AWS S3,
Cloudflare R2, MinIO, Ceph, Garage... what speaks S3's API), not to the server's storage.
Design, threat model and what's next (quotas): docs/design/bring-your-own-bucket.md.

- **The server keeps the index** of every run in its own storage while it runs (backend/uploads.py): log.txt, the
  manifest, metrics, series, and the files under `inline_max`. Only the other files go to the bucket, at the same
  relative path: <prefix>/<project>/-/<commit>/output/.../<file>. The run says where: outputs.storage_url. When the
  run ends, all but what the server reads (the manifests, metrics.json, run.json) move there too: bucket_moves.py.
- **Clients send files to the bucket themselves**, with URLs the server signs for one file, its size and its SHA-256
  (plan_upload): the bytes never cross the server, credentials never leave it.
- **Reads keep their URLs**, /s/<the run's folder>/<file>: when the file isn't in the server's storage, nginx asks
  where it is (api/files.py `object_location`) and proxies the bucket. Same origin, same access checks, Range works,
  no CORS to set up on the bucket.
- **Who**: a project's owners connect a bucket for their project (and its sub-projects), admins for a group or for
  everyone ("*"). The most specific one takes a project's new runs; the others stay to read the runs already there.
- **What for** (`purposes`): runs' files, commits' artifacts (`qa save-artifacts`, api/commit_artifacts.py), the
  exports people ask for (export_destinations/bucket.py), or several. Rows from before purposes are for runs: a project's
  artifacts move to a bucket only when its owners say so. And `inputs`: a bucket (or a folder of one) the project's
  inputs are in, that QA-Board only reads (backend/bucket_inputs.py). A scope has as many of those as it wants.
- **Credentials**: an access key (encrypted, backend/encryption.py, never sent back), or an IAM role the server
  assumes with an external id it chose (AWS), or the server's own identity (admins only: owners could otherwise make
  the server read buckets they can't).
- **Endpoints**: AWS's, and the ones admins list in $QABOARD_BUCKET_ENDPOINTS. Never one a user typed: the server and
  its proxy send requests there. With `*` there, any public host, checked at each connection (`address_checks`).
"""
import base64
import datetime
import logging
import mimetypes
import os
import re
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

from qaboard.public_hosts import is_public_address

from . import clock, encryption

logger = logging.getLogger(__name__)

# Rows are edited rarely and read for every file: each process reads them again after this. Short, because people try
# their bucket right after they connected it, and another process than the one that saved it answers them
TTL = 2.0  # seconds
# How long the URLs we sign work. Uploads: a client asks for them just before it sends the files
UPLOAD_URL_LIFETIME = 3600
DOWNLOAD_URL_LIFETIME = 900
# The largest object S3 (and R2, MinIO...) keeps, sent in parts: the most a bucket's `max_file_size` can be. Owners
# choose their bucket's limit under it, in Admin → Storage (the form offers up to 1 TiB)
MAX_OBJECT_SIZE = 5 * 1024 ** 4
# A bucket's largest file when its owners didn't choose: most files bigger than that are there by mistake (core dumps),
# so taking more is the owners' choice
DEFAULT_MAX_FILE_SIZE = 5 * 1024 ** 3
# Files from that size are sent in parts (S3's multipart uploads): parts go in parallel and are tried again alone,
# and files can be larger than one PUT takes (5 GiB). Parts are PART_SIZE, more for files that would need more than
# MAX_PARTS (S3's limit). All parts but the last have the same size (R2 requires it), at least 5 MiB (S3 requires it)
MULTIPART_MIN = 100 * 1024 ** 2
# What one PUT takes: clients that don't send parts get files up to that size
SINGLE_PUT_MAX = 5 * 1024 ** 3
PART_SIZE = 64 * 1024 ** 2
MAX_PARTS = 10_000
# How many parts' URLs one answer signs: the client asks for the next ones as it goes (POST .../upload-plan/parts).
# Signing takes ~0.3 ms per URL (boto3, measured): 10,000 at once would be 3 s and 6 MB, and expire before a 1 TB
# file is sent. 500 parts are 32 GiB at least
PARTS_PER_PAGE = 500
# Parts signed at most per plan: a plan of many big files gives the first parts of the first ones, the others ask
PLAN_MAX_PARTS = 1000


def human_size(size: int) -> str:
  for unit, scale in (('TB', 1024 ** 4), ('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)):
    if size >= scale:
      return f"{size / scale:.1f}".rstrip('0').rstrip('.') + f" {unit}"
  return f"{size} bytes"


def docs_url() -> str:
  """The docs on buckets, as this server gives them"""
  from .quotas import public_url
  try:
    from .settings import setting
    root = (setting('web.docs_root') or '/').rstrip('/')
  except Exception:
    root = ''
  return f"{root if '://' in root else public_url() + root}/docs/storage/buckets"


def by_mistake(artifact: bool = False) -> str:
  """What to do about a file that is too large: most are there by mistake. `artifact`: one of a commit's artifacts"""
  return ("If it's there by mistake, leave it out of `artifacts` in qaboard.yaml." if artifact else
          "Files this big are often there by mistake (a core dump, a cache): remove it or write it outside the run's folder.")


def too_large_message(path: str, size: int, limit: int, bucket: 'Bucket', artifact: bool = False) -> str:
  """Why a file isn't kept in a bucket, for whoever sent it, and who can change that on this server"""
  from .quotas import is_own_bucket
  own, owners_connect = is_own_bucket(bucket), policy() == 'owners'
  whose = "the project's bucket" if own else "the bucket this server gives the project"
  up_to = f"(up to {human_size(MAX_OBJECT_SIZE)})"
  if limit >= MAX_OBJECT_SIZE:
    ways = []
  elif own and owners_connect:
    ways = [f"a project owner can raise the limit in Admin → Storage {up_to}"]
  else:
    # the buckets of groups and of all projects are the admins', like all of them with QABOARD_PROJECT_BUCKETS=admins
    ways = [f"QA-Board's administrators can raise the bucket's limit {up_to}"]
    if owners_connect:
      ways.append(f"a project owner can connect the project's own bucket ({docs_url()})")
  keep = f" If it belongs with the results, {', or '.join(ways)}." if ways else ""
  return f"{path} is {human_size(size)}: {whose} takes files up to {human_size(limit)}, so it wasn't kept. {by_mistake(artifact)}{keep}"


# How many files one request plans
MAX_PLANNED_FILES = 1000
# Files the server keeps while runs go on, at the root of a run's folder: what it reads to show runs, compare them and
# check bit accuracy, and the files runs append to or rewrite (S3 objects can't grow, and a bucket with versions keeps
# each one). qaboard/upload.py APPENDED_FILES, LIVE_FILES, SYSTEM_SERIES. When runs end, all but
# bucket_moves.KEPT_FILES move to the bucket
INDEX_FILES = frozenset({'log.txt', 'series.jsonl', 'media.jsonl', 'series.json', 'system.series.json', 'run.json',
                         'metrics.json', 'manifest.outputs.json', 'manifest.inputs.json'})
PROVIDERS = ('aws', 'r2', 's3')
# What a bucket takes: runs' files, commits' artifacts, exports (export_destinations/bucket.py). One enabled bucket per scope and purpose.
# And what QA-Board reads from one: the project's inputs (bucket_inputs.py), in as many buckets as the scope connects
PURPOSES = ('runs', 'artifacts', 'exports', 'inputs')
# The purposes QA-Board writes for: a scope has one enabled bucket for each
WRITTEN_PURPOSES = ('runs', 'artifacts', 'exports')


def read_only(purposes) -> bool:
  """Whether QA-Board only reads a bucket of these purposes: it holds inputs, and takes nothing"""
  return bool(purposes) and not any(p in WRITTEN_PURPOSES for p in purposes)
CREDENTIALS = ('keys', 'role', 'server')
BUCKET_NAME = re.compile(r'[a-z0-9][a-z0-9.\-_]{1,61}[a-z0-9]')
REGION = re.compile(r'[a-z0-9][a-z0-9\-]{0,30}')
ROLE_ARN = re.compile(r'arn:(aws|aws-cn|aws-us-gov):iam::\d{12}:role/[\w+=,.@\-/]{1,512}')
OPTION_KEYS = ('provider', 'bucket', 'prefix', 'region', 'endpoint', 'addressing', 'credentials', 'access_key_id',
               'role_arn', 'external_id', 'checksums', 'delete', 'redirect_downloads', 'inline_max', 'max_file_size', 'price_per_tb_month')


class BucketError(ValueError):
  """Something about a bucket we refuse or that failed, with what to do"""
  def __init__(self, message: str, reason: str = 'invalid', status: int = 400):
    super().__init__(message)
    self.reason = reason
    self.status = status


# ==========================================
# What the server's environment decides: the boundary. Routing (the rows) is in the database.
def policy(environ=os.environ) -> str:
  """Who connects buckets: `owners` (a project's owners, and admins), `admins`, or `off`. $QABOARD_PROJECT_BUCKETS"""
  value = (environ.get('QABOARD_PROJECT_BUCKETS') or 'owners').strip().lower()
  if value in ('off', 'false', 'no', '0', 'none'):
    return 'off'
  return value if value in ('owners', 'admins') else 'owners'


def allowed_endpoints(environ=os.environ) -> List[str]:
  """
  The endpoints of S3-compatible storages buckets can use besides AWS's: $QABOARD_BUCKET_ENDPOINTS, URLs separated by
  commas or spaces, e.g. "https://minio.example.com https://<account>.r2.cloudflarestorage.com". "*": any public
  HTTPS endpoint.
  """
  return [normalize_endpoint(e) if e != '*' else e for e in re.split(r'[\s,]+', environ.get('QABOARD_BUCKET_ENDPOINTS') or '') if e]


def inline_max(environ=os.environ) -> int:
  """
  Files smaller than this stay on the server whatever the bucket: $QABOARD_INLINE_MAX, in bytes. 0 by default: the
  bucket takes all of a run's files, the server keeps only its index (INDEX_FILES). One rule, no size to remember.
  Operators who'd rather serve small files from their own disk (fewer requests to buckets) raise it.
  """
  try:
    return max(0, int(float(environ.get('QABOARD_INLINE_MAX') or 0)))
  except ValueError:
    return 0


def normalize_endpoint(endpoint: str) -> str:
  parts = urlsplit(endpoint.strip())
  if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ('', '/'):
    raise BucketError(f"{endpoint!r} isn't an endpoint like https://s3.example.com: a scheme and a host, nothing else.")
  return f"{parts.scheme}://{parts.netloc.lower()}"


def is_public_host(host: str) -> bool:
  """Whether a host only resolves to public addresses: not the server's own network, its metadata service..."""
  try:
    addresses = {str(info[4][0]) for info in socket.getaddrinfo(host, None)}
  except (OSError, KeyError):
    return False
  return bool(addresses) and all(is_public_address(a) for a in addresses)


def check_endpoint(endpoint: str) -> str:
  """An endpoint admins allowed, normalized, or a BucketError that says how to allow it"""
  endpoint = normalize_endpoint(endpoint)
  allowed = allowed_endpoints()
  if endpoint in allowed:
    return endpoint
  if '*' in allowed and endpoint.startswith('https://') and is_public_host(urlsplit(endpoint).hostname or ''):
    return endpoint
  raise BucketError(f"This server doesn't connect to {endpoint}. Its administrators list the S3-compatible storages projects can use in "
                    "QABOARD_BUCKET_ENDPOINTS; Amazon S3 needs no endpoint.", 'endpoint_not_allowed')


ENDPOINT_ADVICE = "Its administrators can list the bucket's endpoint in QABOARD_BUCKET_ENDPOINTS."


def address_checks(options: dict):
  """
  How the server checks where it connects for a bucket (an outbound.Policy), or None for the endpoints admins trust:
  AWS's (from a region we validated), and those they listed in QABOARD_BUCKET_ENDPOINTS, wherever they are.
  The others, allowed by `*`, were public when saved, but a host can resolve elsewhere later (DNS rebinding), and with
  virtual addressing the bucket's name is in the host: they reach public addresses only, checked at each connection
  (`client_for`, `http_session`), and nginx and the image server are given addresses checked here (`proxy_target`,
  api/files.py `image_server_object`). Not actions.webhooks_private_networks: `*` was always public hosts only.
  """
  endpoint = options.get('endpoint')
  if not endpoint:
    return None
  try:
    if normalize_endpoint(endpoint) in allowed_endpoints():
      return None
  except BucketError:
    pass
  from . import outbound
  return outbound.Policy(frozenset(outbound.environment_proxy_hosts()), private_networks=False, advice=ENDPOINT_ADVICE)


def check_connections(s3, checks) -> None:
  """
  Makes a boto3 client check the addresses of the connections it opens (outbound.py), also through a proxy
  (to the proxy, which resolves the host itself: the environment's proxies are trusted, as for webhooks). botocore
  follows no redirect (urllib3's are off), and its region redirects stay on the client's endpoint. Its connection
  pools are private attributes: tests/test_buckets.py fails if botocore changes them.
  """
  from botocore.awsrequest import AWSHTTPConnectionPool, AWSHTTPSConnectionPool
  from . import outbound
  pools = outbound.checked_pools(checks, AWSHTTPConnectionPool, AWSHTTPSConnectionPool)
  http = s3._endpoint.http_session
  http._pool_classes_by_scheme = pools  # for the proxies' managers, made at their first request
  http._manager.pool_classes_by_scheme = pools


_ca_bundles: Dict[tuple, str] = {}


def ca_bundle(environ=os.environ) -> Optional[str]:
  """
  The CAs the server verifies buckets with, the proxy's too (services/nginx/bucket-cas.sh): the system's, and
  $QABOARD_BUCKET_CA_FILE's (a PEM file, e.g. the private CA of a MinIO). The system's: $AWS_CA_BUNDLE, else
  $REQUESTS_CA_BUNDLE, which the backend's image sets to them (boto3 would read certifi's), else certifi's. None: the
  libraries' defaults. Both together are written once per process to a file: boto3 and requests take one path.
  """
  system = environ.get('AWS_CA_BUNDLE') or environ.get('REQUESTS_CA_BUNDLE') or environ.get('CURL_CA_BUNDLE') or None
  extra = (environ.get('QABOARD_BUCKET_CA_FILE') or '').strip()
  if not extra:
    return system
  if system is None:
    import certifi
    system = certifi.where()
  with _clients_lock:
    path = _ca_bundles.get((system, extra))
  if path and os.path.exists(path):
    return path
  try:
    with open(extra, 'rb') as f:
      more = f.read()
    with open(system, 'rb') as f:
      base = f.read()
  except OSError as e:
    raise BucketError(f"The server can't read the CAs it verifies buckets with (QABOARD_BUCKET_CA_FILE): {e}", 'bucket_ca_unreadable', 500)
  if b'-----BEGIN CERTIFICATE-----' not in more:
    raise BucketError(f"QABOARD_BUCKET_CA_FILE ({extra}) isn't a PEM file of certificates.", 'bucket_ca_unreadable', 500)
  import tempfile
  fd, path = tempfile.mkstemp(prefix='qaboard-bucket-cas-', suffix='.pem')
  with os.fdopen(fd, 'wb') as f:
    f.write(base + b'\n' + more)
  # exports' copies read it as the user (fs_utils.as_user): certificates, nothing secret
  os.chmod(path, 0o644)
  with _clients_lock:
    _ca_bundles[(system, extra)] = path
  return path


def http_session(checks):
  """
  A requests.Session for URLs we signed, that checks the addresses it connects to with `checks` (address_checks).
  Its requests pass verify=ca_bundle(): requests prefers $REQUESTS_CA_BUNDLE to a session's `verify`.
  """
  import requests
  from . import outbound
  return outbound.session(checks) if checks is not None else requests.Session()


def proxy_target(bucket: 'Bucket', url: str) -> Tuple[str, str]:
  """
  What nginx proxies for a URL we signed (/__qaboard/object): (the URL it connects to, the Host it sends, the one
  the URL was signed for). For endpoints whose addresses are checked (address_checks), the URL names the address
  checked here and now: nginx would look the host up again itself, and get what the host answers then.
  """
  parts = urlsplit(url)
  hostname = parts.hostname or ''
  default_port = 443 if parts.scheme == 'https' else 80
  port = f":{parts.port}" if parts.port and parts.port != default_port else ''
  host = (f"[{hostname}]" if ':' in hostname else hostname) + port
  checks = address_checks(bucket.options)
  if checks is None:
    return url, host
  from . import outbound
  try:
    addresses = [info[4][0] for info in outbound.resolve(hostname, parts.port or default_port)]
  except (OSError, UnicodeError) as e:
    raise BucketError(f"The bucket's endpoint {hostname} doesn't resolve: {e}", 'bucket_refused', 502)
  refusal = checks.refusal(hostname, addresses)
  if refusal:
    raise BucketError(refusal, 'endpoint_not_allowed', 502)
  address = addresses[0]
  netloc = (f"[{address}]" if ':' in address else address) + (f":{parts.port}" if parts.port else '')
  return parts._replace(netloc=netloc).geturl(), host


# ==========================================
# Rows, as the rest of the server uses them
@dataclass(frozen=True)
class Bucket:
  id: Optional[int]
  scope: str
  url: str
  options: dict
  secret_encrypted: Optional[str] = field(default=None, repr=False)
  enabled: bool = True
  version: str = ''  # changes when the row does: clients are cached per version
  purposes: Tuple[str, ...] = ('runs',)

  @property
  def name(self) -> str:
    return self.options['bucket']

  @property
  def prefix(self) -> str:
    """Where our files are in the bucket: "" or "some/folder/" """
    return self.options.get('prefix') or ''

  @property
  def inline_max(self) -> int:
    own = self.options.get('inline_max')
    return min(inline_max(), int(own)) if isinstance(own, int) and own >= 0 else inline_max()

  @property
  def max_file_size(self) -> int:
    """The largest file the bucket takes, in bytes: the owners' choice (DEFAULT_MAX_FILE_SIZE when they made none), at most MAX_OBJECT_SIZE"""
    return max_file_size_of(self.options)

  @property
  def deletes(self) -> bool:
    return self.options.get('delete', True) is not False

  @property
  def redirects_downloads(self) -> bool:
    """Browsers get large downloads straight from the bucket (bucket_files.browser_redirect): the owners' choice, off by default"""
    return self.options.get('redirect_downloads') is True


def max_file_size_of(options: dict) -> int:
  own = options.get('max_file_size')
  return min(MAX_OBJECT_SIZE, int(own)) if isinstance(own, int) and not isinstance(own, bool) and own > 0 else DEFAULT_MAX_FILE_SIZE


_cache: dict = {"expires": 0.0, "buckets": ()}
_clients: Dict[tuple, tuple] = {}
_clients_lock = threading.Lock()


def invalidate() -> None:
  _cache["expires"] = 0.0


def of_row(row) -> Bucket:
  return Bucket(id=row.id, scope=row.scope, url=row.url, options=dict(row.options or {}), secret_encrypted=row.secret_encrypted,
                enabled=bool(row.enabled), version=str(row.updated_at), purposes=purposes_of(row))


def purposes_of(row) -> Tuple[str, ...]:
  """What a row takes, in PURPOSES' order: rows from before purposes take runs"""
  value = getattr(row, 'purposes', None)
  found = tuple(p for p in PURPOSES if isinstance(value, (list, tuple)) and p in value)
  return found or ('runs',)


def clean_purposes(value, existing=None) -> List[str]:
  """What the form says a bucket is for: a non-empty list of PURPOSES. Not sent: what the row had, else runs"""
  if value is None:
    return list(purposes_of(existing) if existing is not None else ('runs',))
  if isinstance(value, str):
    value = [value]
  if not isinstance(value, (list, tuple)) or not value or any(p not in PURPOSES for p in value):
    raise BucketError("What is the bucket for? `purposes` is a list of \"runs\" (runs' files), \"artifacts\" (commits' artifacts, `qa save-artifacts`), "
                      "\"exports\" (the exports people ask for) and \"inputs\" (the inputs runs read, that QA-Board only reads).")
  if 'inputs' in value and len(set(value)) > 1:
    # a dataset's bucket never becomes where the project's runs go because a box stayed ticked
    raise BucketError("A bucket of inputs is only read: connect it for \"inputs\" alone, and another bucket (or another folder of it) for what QA-Board writes.")
  return [p for p in PURPOSES if p in value]


def buckets(fresh: bool = False) -> Tuple[Bucket, ...]:
  """All buckets, as this process read them less than TTL ago, or with `fresh` as they are now"""
  now = time.monotonic()
  if fresh or now >= _cache["expires"]:
    try:
      from .models import Bucket as Row
      loaded = tuple(of_row(row) for row in Row.query.all())
    except Exception as e:  # e.g. before the migration: the server works without
      logger.warning("Could not read the buckets: %s", e)
      try:
        from .database import db_session
        db_session.rollback()
      except Exception:
        pass
      loaded = ()
    _cache.update(expires=now + TTL, buckets=loaded)
  return _cache["buckets"]


def covers(scope: str, project_id: str) -> int:
  """How specifically a bucket's scope names a project: 0 when it doesn't. Like locations.matches"""
  from .locations import matches
  return matches(scope, project_id.strip('/'))


def for_project(project_id: str, purpose: str = 'runs') -> Optional[Bucket]:
  """
  Where the big files of the project's new runs go (or with `purpose="artifacts"`, its commits' new artifacts; with
  "exports", the exports people ask for): the most specific enabled bucket for that purpose, None for the server's storage
  """
  if policy() == 'off' or not project_id:
    return None
  scored = [(covers(b.scope, project_id), b.id or 0, b) for b in buckets() if b.enabled and purpose in b.purposes]
  scored = [s for s in scored if s[0]]
  return max(scored, key=lambda s: s[:2])[2] if scored else None


def of_url(storage_url: Optional[str], project_id: Optional[str]) -> Optional[Bucket]:
  """
  The bucket that reaches a run's storage_url. Only among those for the run's project: a bucket someone connects for
  another project never serves this one's files, whatever URL it claims.
  """
  if not storage_url or project_id is None:
    return None
  # not found: another process connected it since we read them? Refusing a run's files loses them
  for fresh in (False, True):
    found = [b for b in buckets(fresh) if storage_url.startswith(b.url) and covers(b.scope, project_id)]
    if found:
      break
  return max(found, key=lambda b: (len(b.url), b.enabled, covers(b.scope, project_id), b.id or 0), default=None)


def for_inputs(url: str, project_id: Optional[str] = None) -> Optional[Bucket]:
  """
  The enabled bucket of inputs that reaches `url` (s3://bucket/folder/file, or a folder): the one connected for the
  longest folder. With `project_id`, only among those for that project; without, among all (callers then check who
  asks: bucket_inputs.readable_by).
  """
  if policy() == 'off' or not url:
    return None
  url = url if url.endswith('/') else url + '/'
  for fresh in (False, True):  # as in of_url
    found = [b for b in buckets(fresh) if b.enabled and 'inputs' in b.purposes and url.startswith(b.url)
             and (project_id is None or covers(b.scope, project_id))]
    if found:
      break
  return max(found, key=lambda b: (len(b.url), covers(b.scope, project_id) if project_id else 0, b.id or 0), default=None)


def inputs_of(project_id: str) -> List[Bucket]:
  """The enabled buckets of inputs a project reads, the most specific scope first"""
  if policy() == 'off' or not project_id:
    return []
  found = [(covers(b.scope, project_id), b) for b in buckets() if b.enabled and 'inputs' in b.purposes]
  return [b for score, b in sorted(found, key=lambda s: (-s[0], s[1].id or 0)) if score]


def run_storage_url(bucket: Bucket, relative_dir: str) -> str:
  """What a run stores: its folder in the bucket, as a URL ending with "/". `relative_dir`: its folder in the server's storage, from its root"""
  return f"{bucket.url}{quote(relative_dir.strip('/'))}/"


def key_of(storage_url: str, path: str = '') -> str:
  """The key of a run's file (or with no `path`, the prefix of its files, ending with "/") from the run's storage_url"""
  parts = urlsplit(storage_url)
  return f"{unquote(parts.path).lstrip('/')}{path}"


def is_index_file(path: str) -> bool:
  return path in INDEX_FILES


def goes_to_bucket(bucket: Bucket, path: str, size: int) -> bool:
  """Whether a run's whole file is kept in the bucket rather than by the server"""
  return not is_index_file(path) and size >= bucket.inline_max


# ==========================================
# Talking to the storage
def secret_of(bucket: Bucket) -> Optional[str]:
  if not bucket.secret_encrypted:
    return None
  try:
    return encryption.decrypt(bucket.secret_encrypted)
  except Exception as e:
    raise BucketError(f"The server can't read the bucket's secret key anymore ({e}). Enter it again in the project's Admin → Storage.", 'secret_unreadable', 500)


# A storage that doesn't answer holds a request of ours that long, and one more time
CONNECTIONS = {"connect_timeout": 5, "read_timeout": 20, "retries": {'max_attempts': 2, 'mode': 'standard'}}


def _config(options: dict, **more):
  from botocore.config import Config
  return Config(
    signature_version='s3v4',
    s3={'addressing_style': options.get('addressing') or ('virtual' if options.get('provider') == 'aws' else 'path')},
    # only checksums we ask for: other storages than AWS refuse the ones recent SDKs add
    request_checksum_calculation='when_required', response_checksum_validation='when_required',
    **CONNECTIONS, **more,
  )


def _session_credentials(options: dict, secret: Optional[str]) -> Tuple[dict, Optional[float]]:
  """(what boto3.client takes as credentials, when they expire: a timestamp or None)"""
  kind = options.get('credentials')
  if kind == 'keys':
    return {"aws_access_key_id": options.get('access_key_id'), "aws_secret_access_key": secret}, None
  if kind == 'role':
    import boto3
    from botocore.config import Config
    # not `_config`: s3v4 is S3's signature, that leaves the body unsigned, and STS refuses it (SignatureDoesNotMatch)
    sts = boto3.client('sts', region_name=options.get('region') or 'us-east-1', config=Config(**CONNECTIONS), verify=ca_bundle())
    try:
      assumed = sts.assume_role(RoleArn=options['role_arn'], ExternalId=options['external_id'], RoleSessionName='qaboard', DurationSeconds=3600)['Credentials']
    except Exception as e:
      raise BucketError(f"The server couldn't assume the role {options.get('role_arn')}: {describe(e)}", 'role_not_assumed', 502)
    return ({"aws_access_key_id": assumed['AccessKeyId'], "aws_secret_access_key": assumed['SecretAccessKey'], "aws_session_token": assumed['SessionToken']},
            assumed['Expiration'].timestamp())
  return {}, None  # the server's own identity: boto3's default chain


def client_for(options: dict, secret: Optional[str] = None, cache_key: Optional[tuple] = None):
  """
  An S3 client for a bucket's options. Kept per row version: signing is local, but clients are slow to make, and a
  role's credentials take a request. Role credentials are renewed while the URLs we sign can still live.
  """
  import boto3
  now = time.time()
  if cache_key is not None:
    with _clients_lock:
      cached = _clients.get(cache_key)
    if cached and (cached[1] is None or cached[1] - now > UPLOAD_URL_LIFETIME / 2):
      return cached[0]
  credentials, expires = _session_credentials(options, secret)
  client = boto3.client('s3', region_name=options.get('region') or 'us-east-1', endpoint_url=options.get('endpoint') or None,
                        config=_config(options), verify=ca_bundle(), **credentials)
  checks = address_checks(options)
  if checks is not None:
    check_connections(client, checks)
  if cache_key is not None:
    with _clients_lock:
      for key in [k for k in _clients if k[0] == cache_key[0] and k != cache_key]:
        del _clients[key]
      _clients[cache_key] = (client, expires)
  return client


def client(bucket: Bucket):
  return client_for(bucket.options, secret_of(bucket), cache_key=(bucket.id, bucket.version) if bucket.id is not None else None)


def describe(error: Exception) -> str:
  """An S3 error in one line, without anything secret"""
  response = getattr(error, 'response', None)
  if isinstance(response, dict) and response.get('Error'):
    code, message = response['Error'].get('Code'), response['Error'].get('Message')
    return f"{code}: {message}" if message else str(code)
  from .outbound import refusal_of
  return refusal_of(error) or f"{type(error).__name__}: {error}"


def error_code(error: Exception) -> Optional[str]:
  response = getattr(error, 'response', None)
  return str(response['Error'].get('Code')) if isinstance(response, dict) and response.get('Error') else None


def content_type_of(path: str) -> str:
  """What browsers are told a file is: from its name, like nginx does for the server's files, never from what was uploaded"""
  return mimetypes.guess_type(path)[0] or 'application/octet-stream'


# What can run scripts when a browser opens it: HTML, SVG, XML (XSLT, XHTML's namespace). The types nginx sandboxes
# with QABOARD_SANDBOX_HTML ($qaboard_object_csp in services/nginx/conf.d/qaboard-files.conf): always proxied, never
# sent to the bucket's origin, whatever that setting says
ACTIVE_TYPE = re.compile(r'(text/html|application/xhtml\+xml|image/svg\+xml|text/xml|text/xsl|application/xml|application/[^;]*\+xml)(;.*)?', re.I)


def is_active_type(content_type: str) -> bool:
  return bool(ACTIVE_TYPE.fullmatch(content_type.strip()))


def content_disposition(disposition: str, name: str) -> str:
  """`attachment` or `inline`, with the file's name: ASCII only in filename=, all of it in filename*= (RFC 6266)"""
  ascii_name = ''.join(c if 32 <= ord(c) < 127 and c not in '"\\;' else '_' for c in name) or 'file'
  return f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def upload_request(options: dict, key: str, size: int, sha256: Optional[str] = None) -> Tuple[dict, dict]:
  """
  (put_object's parameters, the headers to send) to write exactly `size` bytes, with `sha256` (hexadecimal) checked by
  the storage, unless the bucket has `checksums: false`
  """
  params = {"Bucket": options['bucket'], "Key": key, "ContentLength": size, "ContentType": 'application/octet-stream'}
  headers = {"Content-Type": 'application/octet-stream'}
  if sha256 and options.get('checksums', True) is not False:
    # with the algorithm's name: Ceph takes the checksum alone without checking it (v20.2: any bytes are accepted; fixed in v21).
    # tests/realworld/s3 tries it on real storages, moto doesn't care
    params.update(ChecksumAlgorithm='SHA256', ChecksumSHA256=base64.b64encode(bytes.fromhex(sha256)).decode())
    headers.update({"x-amz-sdk-checksum-algorithm": 'SHA256', "x-amz-checksum-sha256": params["ChecksumSHA256"]})
  return params, headers


def sign_upload(bucket: Bucket, key: str, size: int, sha256: Optional[str] = None) -> dict:
  """
  {"url", "headers"} to PUT one object: exactly `size` bytes (signed: the storage refuses another size), and with
  `sha256` (hexadecimal) the storage checks what it received. Nothing else can be written with it.
  """
  params, headers = upload_request(bucket.options, key, size, sha256)
  url = client(bucket).generate_presigned_url('put_object', Params=params, ExpiresIn=UPLOAD_URL_LIFETIME)
  return {"url": url, "headers": headers}


def sign_download(bucket: Bucket, key: str, method: str = 'GET', lifetime: int = DOWNLOAD_URL_LIFETIME, disposition: Optional[str] = None) -> str:
  """
  A URL that reads one object (GET, or HEAD: URLs are signed per method). The storage answers with the type the
  file's name says; with `disposition` (`attachment` or `inline`), also with that Content-Disposition and the name.
  """
  if method == 'HEAD':
    return client(bucket).generate_presigned_url('head_object', Params={"Bucket": bucket.name, "Key": key}, ExpiresIn=lifetime)
  params = {"Bucket": bucket.name, "Key": key, "ResponseContentType": content_type_of(key)}
  if disposition:
    params["ResponseContentDisposition"] = content_disposition(disposition, key.rsplit('/', 1)[-1])
  return client(bucket).generate_presigned_url('get_object', Params=params, ExpiresIn=lifetime)


# ==========================================
# Files sent in parts (S3's multipart uploads), for files from MULTIPART_MIN: the server starts the upload, signs a
# URL per part (its number and size), and completes it with the parts' ETags. The storage can't check the whole
# file's SHA-256 then: S3's checksums for parts are per part ("composite") or CRCs of the whole object, never its
# SHA-256. What is checked: each part's size (signed), the ETags the storage gave, the object's size once complete.
def uses_parts(size: int) -> bool:
  return size >= MULTIPART_MIN


def part_size_for(size: int) -> int:
  """PART_SIZE, or what keeps a file under MAX_PARTS parts, in whole MiB"""
  mib = 1024 ** 2
  least = -(-size // MAX_PARTS)
  return PART_SIZE if least <= PART_SIZE else -(-least // mib) * mib


def parts_count(size: int, part_size: int) -> int:
  return max(1, -(-size // part_size))


def start_parts(bucket: Bucket, key: str) -> str:
  """Starts a multipart upload: its id"""
  try:
    return client(bucket).create_multipart_upload(Bucket=bucket.name, Key=key, ContentType='application/octet-stream')['UploadId']
  except BucketError:
    raise
  except Exception as e:
    raise BucketError(f"The project's bucket refused to start an upload in parts: {describe(e)}{permission_hint(e, 's3:PutObject')}", 'bucket_refused', 502)


def sign_parts(bucket: Bucket, key: str, upload_id: str, size: int, part_size: int, first: int = 1, count: int = PARTS_PER_PAGE) -> List[dict]:
  """[{"number", "url", "headers"}] for parts `first`.. of an upload: each URL writes that part only, of its exact size"""
  s3 = client(bucket)
  last = min(parts_count(size, part_size), first + count - 1)
  signed = []
  for number in range(max(1, first), last + 1):
    length = min(part_size, size - (number - 1) * part_size)
    url = s3.generate_presigned_url('upload_part', Params={"Bucket": bucket.name, "Key": key, "UploadId": upload_id, "PartNumber": number, "ContentLength": length},
                                    ExpiresIn=UPLOAD_URL_LIFETIME)
    signed.append({"number": number, "url": url, "headers": {}})
  return signed


def complete_parts(bucket: Bucket, key: str, upload_id: str, parts: List[dict], size: int) -> None:
  """
  Completes an upload with its parts' ETags [{"number", "etag"}], then checks the object has the size planned: one
  that doesn't is removed (when QA-Board may delete) and refused.
  """
  s3 = client(bucket)
  try:
    s3.complete_multipart_upload(Bucket=bucket.name, Key=key, UploadId=upload_id,
                                 MultipartUpload={"Parts": [{"PartNumber": part["number"], "ETag": part["etag"]} for part in parts]})
  except Exception as e:
    code = error_code(e)
    if code in ('InvalidPart', 'InvalidPartOrder', 'EntityTooSmall', 'NoSuchUpload', 'MalformedXML'):
      raise BucketError(f"The project's bucket refused the parts: {describe(e)}", 'parts_refused', 422)
    raise BucketError(f"The project's bucket didn't complete the upload: {describe(e)}{permission_hint(e, 's3:PutObject')}", 'bucket_refused', 502)
  try:
    stored = s3.head_object(Bucket=bucket.name, Key=key)['ContentLength']
  except Exception as e:
    raise BucketError(f"The project's bucket doesn't say the file's size: {describe(e)}", 'bucket_refused', 502)
  if stored != size:
    if bucket.deletes:
      try:
        s3.delete_object(Bucket=bucket.name, Key=key)
      except Exception as e:
        logger.warning("Could not remove %s, of the wrong size: %s", key, describe(e))
    raise BucketError(f"The file in the bucket has {stored} bytes, not the {size} planned: some parts are missing.", 'parts_refused', 422)


def abort_parts(bucket: Bucket, key: str, upload_id: str) -> None:
  """Drops an upload's parts. Gone already: nothing to do"""
  try:
    client(bucket).abort_multipart_upload(Bucket=bucket.name, Key=key, UploadId=upload_id)
  except BucketError:
    raise
  except Exception as e:
    if error_code(e) in ('NoSuchUpload', '404'):
      return
    raise BucketError(f"The project's bucket didn't drop the parts: {describe(e)}{permission_hint(e, 's3:AbortMultipartUpload')}", 'bucket_refused', 502)


def abort_uploads(bucket: Bucket, prefix: str) -> int:
  """Drops the unfinished uploads in parts under a prefix (a run's folder): how many. Their parts are billed but never listed"""
  s3 = client(bucket)

  def abort(uploads_prefix: str) -> int:
    aborted = 0
    for page in s3.get_paginator('list_multipart_uploads').paginate(Bucket=bucket.name, **({"Prefix": uploads_prefix} if uploads_prefix else {})):
      for upload in page.get('Uploads') or []:
        # the prefix again: not every storage filters by it
        if upload['Key'].startswith(prefix):
          abort_parts(bucket, upload['Key'], upload['UploadId'])
          aborted += 1
    return aborted

  aborted = abort(prefix)
  if not aborted and bucket.options.get('provider') == 's3':
    # MinIO and its forks take the prefix for a whole key, and find nothing under a folder: they list all of the
    # bucket's when no prefix is asked for (those started since the server did; the others expire, after 24 h by default)
    aborted = abort('')
  return aborted


def permission_hint(error: Exception, action: str) -> str:
  """For AccessDenied: buckets connected before files were sent in parts don't allow what parts need"""
  return (f" Allow {action} in the bucket's policy: a project owner copies the current one from Admin → Storage, where Test says what is missing."
          if error_code(error) in ('AccessDenied', '403') else '')


def parts_token(run_id: int, key: str, upload_id: str, size: int, part_size: int) -> str:
  """
  What binds an upload in parts to the run, the key and the size it was planned for: clients give it back to ask for
  parts, complete or abort, and can't use it for another key or size (storages differ in what they check themselves)
  """
  import hashlib
  import hmac
  from backend.flask_app import app
  secret = str(app.config.get('SECRET_KEY') or '').encode()
  return hmac.new(secret, f'bucket-parts\0{run_id}\0{key}\0{upload_id}\0{size}\0{part_size}'.encode(), hashlib.sha256).hexdigest()


def upload_file(bucket: Bucket, key: str, path, checksum: bool = False) -> None:
  """
  Sends a file the server has to the bucket: for clients that don't know about buckets, and runs' files that move
  when they end (backend/bucket_moves.py). With `checksum`, the storage checks a SHA-256 of each request (of each
  part, for big files), unless the bucket has `checksums: false`
  """
  extra = {"ContentType": 'application/octet-stream'}
  if checksum and bucket.options.get('checksums', True) is not False:
    extra["ChecksumAlgorithm"] = 'SHA256'
  try:
    client(bucket).upload_file(str(path), bucket.name, key, ExtraArgs=extra)
  except BucketError:
    raise
  except Exception as e:
    raise BucketError(f"The project's bucket refused the file: {describe(e)}", 'bucket_refused', 502)


def head(bucket: Bucket, key: str) -> dict:
  """An object's metadata (ContentLength, ETag...), or a BucketError"""
  try:
    return client(bucket).head_object(Bucket=bucket.name, Key=key)
  except BucketError:
    raise
  except Exception as e:
    missing = error_code(e) in ('404', 'NoSuchKey', 'NotFound')
    raise BucketError(f"The file isn't in the project's bucket: {key}" if missing else f"The project's bucket didn't describe the file: {describe(e)}",
                      'not_found' if missing else 'bucket_refused', 404 if missing else 502)


def delete_run_files(storage_url: str, project_id: str) -> int:
  """Deletes all of a run's files in its bucket, when QA-Board may: how many. Raises BucketError when the bucket refuses"""
  bucket = of_url(storage_url, project_id)
  if bucket is None or not bucket.deletes:
    return 0
  return delete_prefix(bucket, key_of(storage_url))


def download_file(bucket: Bucket, key: str, path) -> None:
  try:
    client(bucket).download_file(bucket.name, key, str(path))
  except BucketError:
    raise
  except Exception as e:
    missing = error_code(e) in ('404', 'NoSuchKey', 'NotFound')
    raise BucketError(f"The file isn't in the project's bucket (anymore): {key}" if missing else f"The project's bucket didn't give the file: {describe(e)}",
                      'not_found' if missing else 'bucket_refused', 404 if missing else 502)


def list_objects(bucket: Bucket, prefix: str, delimiter: Optional[str] = None, limit: int = 100_000) -> Iterator[dict]:
  """The objects under a prefix: {"key", "size", "modified"}; with a delimiter, also {"prefix"} for the "folders" """
  paginator = client(bucket).get_paginator('list_objects_v2')
  params = {"Bucket": bucket.name, "Prefix": prefix, **({"Delimiter": delimiter} if delimiter else {})}
  count = 0
  for page in paginator.paginate(**params):
    for folder in page.get('CommonPrefixes') or []:
      yield {"prefix": folder['Prefix']}
    for item in page.get('Contents') or []:
      yield {"key": item['Key'], "size": item['Size'], "modified": item.get('LastModified')}
      count += 1
      if count >= limit:
        return


def usage(bucket: Bucket, prefix: str) -> dict:
  """{"files", "bytes"} under a prefix"""
  files = size = 0
  for item in list_objects(bucket, prefix):
    files += 1
    size += item['size']
  return {"files": files, "bytes": size}


def delete_prefix(bucket: Bucket, prefix: str, keep: Optional[Callable[[str], bool]] = None) -> int:
  """
  Deletes the objects under a prefix (a run's files), except those `keep(path under the prefix)` says to. Returns how
  many. Never a whole bucket or project: prefixes are runs' or commits' folders, as the server made them.
  """
  if not prefix.endswith('/') or prefix.count('/') < 3:
    raise BucketError(f"Not deleting {prefix!r}: not a run's folder.")
  s3 = client(bucket)
  # uploads in parts a client left unfinished. Buckets connected before parts may not allow listing them: their
  # lifecycle rules (AbortIncompleteMultipartUpload) drop them
  try:
    abort_uploads(bucket, prefix)
  except Exception as e:
    logger.warning("Could not drop the unfinished uploads under %s: %s", prefix, e)
  deleted = 0
  batch: List[dict] = []

  def flush():
    nonlocal deleted, batch
    if batch:
      answer = s3.delete_objects(Bucket=bucket.name, Delete={"Objects": batch, "Quiet": True})
      errors = answer.get('Errors') or []
      if errors:
        raise BucketError(f"The bucket refused to delete {len(errors)} files: {errors[0].get('Code')}: {errors[0].get('Message')}", 'bucket_refused', 502)
      deleted += len(batch)
      batch = []

  for item in list_objects(bucket, prefix):
    if keep is not None and keep(item['key'][len(prefix):]):
      continue
    batch.append({"Key": item['key']})
    if len(batch) == 1000:
      flush()
  flush()
  return deleted


def storage_hint(options: dict, error: Exception, allow: str) -> str:
  """
  What to fix when a step of the connection test failed. `allow`: what to do when the credentials may not do it.
  The error's code decides before its status: a wrong secret is a 403 too
  """
  text = str(error)
  if any(code in text for code in ('NoSuchBucket', 'PermanentRedirect', '301', 'AuthorizationHeaderMalformed', 'AuthorizationQueryParametersError', 'IllegalLocationConstraint')):
    return "Check the bucket's name and region."
  if 'InvalidAccessKeyId' in text or 'No such key' in text:  # Garage says the second
    return "Check the access key: the storage doesn't know it."
  behind_proxy = ("If the storage is behind a proxy, the proxy must pass on the Host clients asked for, with its port "
                  "(nginx: `proxy_set_header Host $http_host;`): the signature covers it.")
  if 'SignatureDoesNotMatch' in text or 'Invalid signature' in text:
    return f"Check the secret access key. {behind_proxy}" if options.get('provider') == 's3' else "Check the secret access key."
  if 'AccessDenied' in text or '403' in text:
    # Ceph says no more when the key, its secret or the signature is wrong
    return f"{allow} And check the access key and its secret. {behind_proxy}" if options.get('provider') == 's3' else allow
  return "Check that the server reaches the storage (its endpoint, the server's network and proxy)."


# ==========================================
# The connection test: what Admin → Storage runs before it saves, step by step, each with what to fix
def check(options: dict, secret: Optional[str], purposes=None) -> dict:
  """
  Tries everything QA-Board does with the bucket, on a temporary object under its prefix: write it through a signed
  URL like `qa` does, read part of it, list it, delete it. Returns {"ok", "at", "steps": [{"id", "label", "ok",
  "error", "hint"}]}: the first step that fails stops the test.
  A bucket QA-Board only reads (`purposes`: inputs alone) is only listed and read: nothing is written to it.
  """
  if read_only(purposes):
    return check_read_only(options, secret)
  steps: List[dict] = []
  probe = Bucket(id=None, scope='', url=url_of(options), options=options, secret_encrypted=None)
  key = f"{probe.prefix}.qaboard-connection-test/{uuid.uuid4().hex}.txt"
  body = b"QA-Board connection test: safe to delete.\n"
  import hashlib
  sha256 = hashlib.sha256(body).hexdigest()
  state: dict = {}

  def step(id_: str, label: str, run: Callable[[], None], hint: Callable[[Exception], str]) -> bool:
    try:
      run()
    except Exception as e:
      message = str(e) if isinstance(e, BucketError) else describe(e)
      steps.append({"id": id_, "label": label, "ok": False, "error": message, "hint": hint(e)})
      return False
    steps.append({"id": id_, "label": label, "ok": True})
    return True

  def connect():
    state['s3'] = client_for(options, secret)

  def write():
    params, headers = upload_request(options, key, len(body), sha256)
    url = state['s3'].generate_presigned_url('put_object', Params=params, ExpiresIn=300)
    with http_session(address_checks(options)) as http:
      answer = http.put(url, data=body, headers=headers, timeout=(5, 20), allow_redirects=False, verify=ca_bundle())
    if answer.status_code >= 300:
      raise BucketError(f"HTTP {answer.status_code}: {s3_error_text(answer.text)}")
    state['written'] = True

  def read():
    url = state['s3'].generate_presigned_url('get_object', Params={"Bucket": probe.name, "Key": key}, ExpiresIn=300)
    with http_session(address_checks(options)) as http:
      answer = http.get(url, headers={"Range": "bytes=0-7"}, timeout=(5, 20), allow_redirects=False, verify=ca_bundle())
    if answer.status_code != 206 or answer.content != body[:8]:
      raise BucketError(f"HTTP {answer.status_code} for a Range request" + (f": {s3_error_text(answer.text)}" if answer.status_code >= 300 else " (expected 206 with the first 8 bytes)"))

  def listing():
    found = [item for item in state['s3'].list_objects_v2(Bucket=probe.name, Prefix=key, MaxKeys=5).get('Contents') or []]
    if not any(item['Key'] == key for item in found):
      raise BucketError("The file we just wrote isn't listed.")

  def parts():
    # what big files need: start an upload in parts, list it, drop it. No part is sent: real storages take parts of
    # 5 MiB at least, sending them is what the write step already checks
    s3 = state['s3']
    for action, call in (
      ('s3:PutObject', lambda: state.update(upload=s3.create_multipart_upload(Bucket=probe.name, Key=key, ContentType='application/octet-stream')['UploadId'])),
      ('s3:ListBucketMultipartUploads', lambda: s3.list_multipart_uploads(Bucket=probe.name, Prefix=key, MaxUploads=5)),
      ('s3:AbortMultipartUpload', lambda: s3.abort_multipart_upload(Bucket=probe.name, Key=key, UploadId=state.pop('upload'))),
    ):
      state['action'] = action
      call()

  def delete():
    state['s3'].delete_object(Bucket=probe.name, Key=key)
    state['written'] = False

  where = f"arn:aws:s3:::{probe.name}/{probe.prefix}*"
  denied = lambda action: lambda e: storage_hint(options, e, f"Allow {action} on {where} for these credentials: copy the policy below.")  # noqa: E731

  def parts_hint(e: Exception) -> str:
    # buckets connected before files were sent in parts lack the last two actions
    action = state.get('action') or 's3:PutObject'
    if action == 's3:ListBucketMultipartUploads' and ('AccessDenied' in str(e) or '403' in str(e)):
      return f"Allow {action} on arn:aws:s3:::{probe.name} for these credentials: copy the policy below."
    if 'NotImplemented' in str(e):
      return f"The storage doesn't take uploads in parts: files from {human_size(MULTIPART_MIN)} can't be sent to it."
    return denied(action)(e)

  try:
    ok = (
      step('connect', "Get credentials", connect, lambda e: "Check the role's trust policy: it must allow the server's identity, with the external id shown here." if options.get('credentials') == 'role' else "Check the credentials.")
      and step('write', "Write a file with a signed URL, like `qa` does", write, lambda e: (
        "The storage refused the SHA-256 checksum: turn off \"Check uploads with SHA-256\" if it doesn't support them." if 'checksum' in str(e).lower() and options.get('checksums', True) is not False
        else denied('s3:PutObject')(e)))
      and step('read', "Read part of it (Range)", read, denied('s3:GetObject'))
      and step('list', "List the files", listing, denied('s3:ListBucket'))
      and step('parts', f"Start and cancel an upload in parts, like `qa` does for files from {human_size(MULTIPART_MIN)} (no part is sent)", parts, parts_hint)
    )
    if ok and options.get('delete', True) is not False:
      ok = step('delete', "Delete it", delete, denied('s3:DeleteObject'))
  finally:
    if state.get('written'):
      try:
        state['s3'].delete_object(Bucket=probe.name, Key=key)
      except Exception:
        pass  # the bucket's owner sees .qaboard-connection-test/, which says what it is
    if state.get('upload'):
      try:
        state['s3'].abort_multipart_upload(Bucket=probe.name, Key=key, UploadId=state['upload'])
      except Exception:
        pass  # (the policy may not allow it: what the step said)
  return {"ok": bool(ok), "at": clock.utcnow().isoformat() + 'Z', "steps": steps}


def check_read_only(options: dict, secret: Optional[str]) -> dict:
  """
  The test of a bucket QA-Board only reads (inputs): list what is under its prefix, and read the start of the first
  file through a signed URL, like `qa` and the viewers do. Nothing is written. Same answer as `check`.
  """
  steps: List[dict] = []
  probe = Bucket(id=None, scope='', url=url_of(options), options=options, secret_encrypted=None)
  state: dict = {}
  where = f"arn:aws:s3:::{probe.name}/{probe.prefix}*"

  def hint(action: str) -> Callable[[Exception], str]:
    resource = where if action == 's3:GetObject' else f'arn:aws:s3:::{probe.name}'
    return lambda e: storage_hint(options, e, f"Allow {action} on {resource} for these credentials: copy the policy below.")

  def step(id_: str, label: str, run: Callable[[], None], hint_: Callable[[Exception], str]) -> bool:
    try:
      run()
    except Exception as e:
      steps.append({"id": id_, "label": label, "ok": False, "error": str(e) if isinstance(e, BucketError) else describe(e), "hint": hint_(e)})
      return False
    steps.append({"id": id_, "label": label, "ok": True})
    return True

  def connect():
    state['s3'] = client_for(options, secret)

  def listing():
    found = state['s3'].list_objects_v2(Bucket=probe.name, Prefix=probe.prefix, MaxKeys=20).get('Contents') or []
    # "folders" made in a console are empty objects whose key ends with "/"
    state['key'] = next((item['Key'] for item in found if item.get('Size') and not item['Key'].endswith('/')), None)

  def read():
    url = state['s3'].generate_presigned_url('get_object', Params={"Bucket": probe.name, "Key": state['key']}, ExpiresIn=300)
    with http_session(address_checks(options)) as http:
      answer = http.get(url, headers={"Range": "bytes=0-0"}, timeout=(5, 20), allow_redirects=False, verify=ca_bundle())
    if answer.status_code != 206:
      raise BucketError(f"HTTP {answer.status_code} for a Range request" + (f": {s3_error_text(answer.text)}" if answer.status_code >= 300 else " (expected 206)"))

  ok = (
    step('connect', "Get credentials", connect, lambda e: "Check the role's trust policy: it must allow the server's identity, with the external id shown here." if options.get('credentials') == 'role' else "Check the credentials.")
    and step('list', "List the files", listing, hint('s3:ListBucket'))
  )
  if ok and state.get('key'):
    ok = step('read', "Read the start of a file with a signed URL, like `qa` and the viewers do (Range)", read, hint('s3:GetObject'))
  elif ok:
    # nothing to read: not connected. Credentials that list a bucket and can't read it must not name its files for
    # a project (bucket_inputs.bucket_for: the image server reads with any bucket that reaches a file)
    ok = False
    steps.append({"id": "read", "label": "Read a file", "ok": False, "error": f"Nothing is under s3://{probe.name}/{probe.prefix} yet.",
                  "hint": "Put an input there first: the test reads the start of a file, to know these credentials can."})
  return {"ok": bool(ok), "at": clock.utcnow().isoformat() + 'Z', "steps": steps}


def s3_error_text(text: str) -> str:
  """<Code> and <Message> of S3's XML errors"""
  code = re.search(r'<Code>([^<]*)</Code>', text or '')
  message = re.search(r'<Message>([^<]*)</Message>', text or '')
  if code:
    return f"{code.group(1)}: {message.group(1)}" if message else code.group(1)
  return (text or '').strip()[:200]


# ==========================================
# What owners copy into their cloud's console
def iam_policy(options: dict, purposes=None) -> dict:
  """
  The least the credentials need: the files under the prefix, listing them, and the uploads in parts: dropping one
  (s3:PutObject starts, sends and completes them), listing the unfinished ones to drop them with their run.
  For a bucket QA-Board only reads (`purposes`: inputs alone): reading and listing, nothing else.
  """
  bucket, prefix = options['bucket'], options.get('prefix') or ''
  if read_only(purposes):
    listing = {"Sid": "QABoardList", "Effect": "Allow", "Action": ["s3:ListBucket"] if prefix else ["s3:ListBucket", "s3:GetBucketLocation"], "Resource": f"arn:aws:s3:::{bucket}",
               **({"Condition": {"StringLike": {"s3:prefix": [f"{prefix}*"]}}} if prefix else {})}
    return {"Version": "2012-10-17", "Statement": [
      {"Sid": "QABoardReadInputs", "Effect": "Allow", "Action": ["s3:GetObject"], "Resource": f"arn:aws:s3:::{bucket}/{prefix}*"},
      listing,
    ]}
  actions = ["s3:PutObject", "s3:GetObject", *(["s3:DeleteObject"] if options.get('delete', True) is not False else []), "s3:AbortMultipartUpload"]
  listing = {"Sid": "QABoardList", "Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketLocation"], "Resource": f"arn:aws:s3:::{bucket}"}
  if prefix:
    listing["Condition"] = {"StringLike": {"s3:prefix": [f"{prefix}*"]}}
    # GetBucketLocation takes no prefix
    listing["Action"] = ["s3:ListBucket"]
  return {"Version": "2012-10-17", "Statement": [
    {"Sid": "QABoardFiles", "Effect": "Allow", "Action": actions, "Resource": f"arn:aws:s3:::{bucket}/{prefix}*"},
    listing,
    # without the prefix's condition: AWS documents s3:prefix for ListBucket, not for ListBucketMultipartUploads, and a
    # condition on a key the request doesn't have denies. It lists the keys of uploads in progress, not files
    {"Sid": "QABoardUploadsInParts", "Effect": "Allow", "Action": ["s3:ListBucketMultipartUploads"], "Resource": f"arn:aws:s3:::{bucket}"},
  ]}


def trust_policy(options: dict, principal: Optional[str]) -> dict:
  """Who can assume the role: this server, and only saying the external id we made for this bucket (no confused deputy)"""
  return {"Version": "2012-10-17", "Statement": [{
    "Effect": "Allow", "Principal": {"AWS": principal or "<the QA-Board server's AWS identity: ask its administrators>"},
    "Action": "sts:AssumeRole", "Condition": {"StringEquals": {"sts:ExternalId": options.get('external_id')}},
  }]}


_identity: dict = {"expires": 0.0, "arn": None}


def server_identity() -> Optional[str]:
  """The server's own AWS identity (an ARN), what roles must trust: None when it has none. Asked at most every 10 minutes"""
  now = time.monotonic()
  if now < _identity["expires"]:
    return _identity["arn"]
  arn = None
  try:
    import boto3
    from botocore.config import Config
    arn = boto3.client('sts', region_name=os.environ.get('AWS_REGION') or os.environ.get('AWS_DEFAULT_REGION') or 'us-east-1',
                       config=Config(connect_timeout=2, read_timeout=3, retries={'max_attempts': 1})).get_caller_identity().get('Arn')
    # "arn:aws:sts::123:assumed-role/name/session" is trusted as the role itself
    assumed = re.fullmatch(r'arn:([\w-]+):sts::(\d+):assumed-role/([^/]+)/.*', arn or '')
    if assumed:
      arn = f"arn:{assumed.group(1)}:iam::{assumed.group(2)}:role/{assumed.group(3)}"
  except Exception as e:
    logger.debug("The server has no AWS identity: %s", e)
  _identity.update(expires=now + 600, arn=arn)
  return arn


# ==========================================
# Changes, from the project's Admin → Storage and the admin API. Callers commit.
def url_of(options: dict) -> str:
  return f"s3://{options['bucket']}/{options.get('prefix') or ''}"


def endpoint_of(options: dict) -> str:
  """Where clients send the bucket's files: the storage's endpoint, AWS's for the bucket's region"""
  if options.get('endpoint'):
    return options['endpoint']
  region = options.get('region') or 'us-east-1'
  return f"https://s3.{region}.amazonaws.com{'.cn' if region.startswith('cn-') else ''}"


def check_scope(scope) -> str:
  if not isinstance(scope, str) or not scope.strip():
    raise BucketError("Which projects is the bucket for? A project's id, a group's (`team-a/`) or \"*\".")
  scope = scope.strip()
  if scope != '*' and (scope.startswith('/') or '//' in scope or any(part in ('.', '..') for part in scope.split('/'))):
    raise BucketError(f"{scope!r} isn't a project's id, a group's (`team-a/`) or \"*\".")
  return scope


def clean_options(body: dict, existing: Optional[dict] = None, admin: bool = False, scope: str = '', preview: bool = False) -> dict:
  """
  A bucket's options from what the form sent, checked. `existing`: the row's, when it is changed: what identifies
  where runs are (bucket, prefix) can't change, and its external id stays.
  """
  if not isinstance(body, dict):
    raise BucketError("The bucket's settings are an object.")
  existing = existing or {}
  provider = str(body.get('provider') or existing.get('provider') or 'aws').lower()
  if provider not in PROVIDERS:
    raise BucketError(f"Unknown provider {provider!r}: one of {', '.join(PROVIDERS)}.")
  bucket = str(body.get('bucket') or existing.get('bucket') or '').strip()
  if not BUCKET_NAME.fullmatch(bucket):
    raise BucketError("The bucket's name is missing or isn't a valid one: 3 to 63 lowercase letters, digits, \"-\" and \".\". Just the name, without s3://.")
  prefix = str(body.get('prefix') if 'prefix' in body else existing.get('prefix') or '').strip().strip('/')
  if prefix and (len(prefix) > 512 or '\\' in prefix or any(part in ('', '.', '..') for part in prefix.split('/')) or not re.fullmatch(r"[\w\-./=@+ ]+", prefix)):
    raise BucketError("The folder in the bucket (prefix) is like `qaboard` or `teams/vision/qaboard`: letters, digits, \"-\", \"_\", \".\" and \"/\".")
  prefix = f"{prefix}/" if prefix else ''
  if existing and (bucket != existing.get('bucket') or prefix != (existing.get('prefix') or '')):
    raise BucketError("Runs say which bucket and folder their files are in: they can't change. Connect another bucket instead: this one stays to read its runs.")
  region = str(body.get('region') if 'region' in body else existing.get('region') or '').strip().lower()
  endpoint = str(body.get('endpoint') if 'endpoint' in body else existing.get('endpoint') or '').strip()
  if provider == 'aws':
    if endpoint:
      raise BucketError("Amazon S3 needs no endpoint: choose \"S3-compatible\" for another storage.")
    if not REGION.fullmatch(region):
      raise BucketError("Which AWS region is the bucket in? e.g. eu-west-1.")
  else:
    if not endpoint:
      raise BucketError("The storage's endpoint is missing, e.g. https://<account id>.r2.cloudflarestorage.com or https://minio.example.com.")
    endpoint = check_endpoint(endpoint)
    region = region or ('auto' if provider == 'r2' else 'us-east-1')
    if not REGION.fullmatch(region):
      raise BucketError(f"{region!r} isn't a region's name.")
  addressing = str(body.get('addressing') if 'addressing' in body else existing.get('addressing') or '').strip().lower()
  if addressing not in ('', 'path', 'virtual'):
    raise BucketError("Addressing is `path` (https://endpoint/bucket/key) or `virtual` (https://bucket.endpoint/key).")
  credentials = str(body.get('credentials') or existing.get('credentials') or 'keys').lower()
  if credentials not in CREDENTIALS:
    raise BucketError(f"Credentials are one of {', '.join(CREDENTIALS)}.")
  options = {"provider": provider, "bucket": bucket, "prefix": prefix, "region": region, "credentials": credentials}
  if endpoint:
    options["endpoint"] = endpoint
  if addressing:
    options["addressing"] = addressing
  if credentials == 'keys':
    access_key_id = str(body.get('access_key_id') or existing.get('access_key_id') or '').strip()
    if not re.fullmatch(r'[\w\-+=/.]{3,128}', access_key_id) and not (preview and not access_key_id):
      raise BucketError("The access key id is missing.")
    options["access_key_id"] = access_key_id
  elif credentials == 'role':
    if provider != 'aws':
      raise BucketError("Roles are for Amazon S3: other storages take an access key.")
    role_arn = str(body.get('role_arn') or existing.get('role_arn') or '').strip()
    # the form shows the trust policy (which needs no ARN) before the role exists
    if not ROLE_ARN.fullmatch(role_arn) and not (preview and not role_arn):
      raise BucketError("The role's ARN is like arn:aws:iam::123456789012:role/qaboard.")
    options["role_arn"] = role_arn
    # ours, never the user's: who knows a role's ARN can't make the server assume it for another project
    options["external_id"] = existing.get('external_id') or external_id_for(scope, url_of(options))
  elif not admin:
    raise BucketError("Only the server's administrators connect buckets with the server's own identity.", 'forbidden', 403)
  for flag in ('checksums', 'delete'):
    value = body.get(flag, existing.get(flag, True))
    if not isinstance(value, bool):
      raise BucketError(f"`{flag}` is true or false.")
    if not value:
      options[flag] = False
  # off unless owners say so: their users' browsers must reach the storage, which the server reaching it doesn't prove
  redirect_downloads = body.get('redirect_downloads', existing.get('redirect_downloads', False))
  if not isinstance(redirect_downloads, bool):
    raise BucketError("`redirect_downloads` is true or false.")
  if redirect_downloads:
    options["redirect_downloads"] = True
  smallest = body.get('inline_max', existing.get('inline_max'))
  if smallest is not None:
    if isinstance(smallest, bool) or not isinstance(smallest, int) or smallest < 0:
      raise BucketError("`inline_max` is a size in bytes: the server keeps the files smaller than it. 0: only the run's log, metrics and manifest.")
    if smallest > inline_max():
      raise BucketError(f"`inline_max` can't be above the server's ({inline_max()} bytes): its administrators decide how much it keeps at most.")
    options["inline_max"] = smallest
  largest = body.get('max_file_size', existing.get('max_file_size'))
  if largest is not None:
    if isinstance(largest, bool) or not isinstance(largest, int) or largest < 1 or largest > MAX_OBJECT_SIZE:
      raise BucketError(f"`max_file_size` is the largest file runs may keep in the bucket, in bytes: at most {MAX_OBJECT_SIZE} ({human_size(MAX_OBJECT_SIZE)}).")
    options["max_file_size"] = largest
  # what a TB costs per month there, for cost estimates (backend/quotas.py): the owners' to tell, we can't know their bill
  price = body.get('price_per_tb_month', existing.get('price_per_tb_month'))
  if price not in (None, ''):
    if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 <= price < 1e9:
      raise BucketError("`price_per_tb_month` is what a terabyte costs per month in the bucket, a number: e.g. 23.")
    options["price_per_tb_month"] = price
  return options


def external_id_for(scope: str, url: str) -> str:
  """
  The external id a role must require of the server, for a bucket of a scope: the same before and after it is
  saved (owners write it in the role's trust policy, then test), different for every scope, and not guessable.
  """
  import hashlib
  import hmac
  from backend.flask_app import app
  key = str(app.config.get('SECRET_KEY') or '').encode()
  # (not one f-string: Python 3.11 takes no backslash inside an f-string's expression)
  message = f"bucket-external-id\0{scope}\0{url}".encode()
  return f"qaboard-{hmac.new(key, message, hashlib.sha256).hexdigest()[:32]}"


def rows(scope: Optional[str] = None):
  from .models import Bucket as Row
  query = Row.query
  if scope is not None:
    query = query.filter(Row.scope == scope)
  return query.order_by(Row.enabled.desc(), Row.id.desc()).all()


def runs_in(row) -> int:
  """How many runs say their files are in a bucket"""
  from .models import Output
  return Output.query.filter(Output.storage_url.startswith(row.url, autoescape=True)).count()


def commits_in(row) -> int:
  """How many commits say their artifacts are in a bucket"""
  from .models import CiCommit
  return CiCommit.query.filter(CiCommit.storage_url.startswith(row.url, autoescape=True)).count()


def exports_in(row) -> int:
  """How many exports people made to a bucket are still there (export_destinations/bucket.py)"""
  from .models import Export
  return Export.query.filter(Export.path.startswith(row.url, autoescape=True), Export.deleted_at.is_(None)).count()


def _take_over(row, purposes, record: Callable) -> None:
  """
  One enabled bucket per scope and purpose: the scope's other enabled buckets stop taking what `row` now takes. They
  keep their other purposes, and are disabled when none is left. They stay, to read what is already there.
  """
  from .models import Bucket as Row
  # inputs are read where they are: a scope's buckets of inputs don't replace each other
  purposes = [p for p in purposes if p in WRITTEN_PURPOSES]
  if not purposes:
    return
  for other in Row.query.filter(Row.scope == row.scope, Row.id != row.id, Row.enabled.is_(True)).all():
    had = list(purposes_of(other))
    left = [p for p in had if p not in purposes]
    if left == had:
      continue
    if left:
      other.purposes = left
      changes = {"purposes": {"from": had, "to": left}}
    else:
      other.enabled = False
      changes = {"enabled": {"from": True, "to": False}}
    record('bucket.update', target_type='bucket', target_id=other.id, target_label=other.url, project_id=_project(row.scope),
           changes=changes, meta={"scope": row.scope, "replaced_by": row.url, "purposes": list(purposes)})


def save(scope: str, body: dict, user: Optional[str] = None, admin: bool = False, row=None, record: Optional[Callable] = None):
  """
  Connects a bucket for `scope` (or changes `row`), after testing it: (row, the test's result). Not saved when the test
  fails. The scope's other buckets stop taking new runs.
  """
  from backend.database import db_session
  from .models import Bucket as Row
  from .audit import audit
  scope = check_scope(scope)
  existing = dict(row.options or {}) if row is not None else None
  options = clean_options(body, existing, admin=admin, scope=scope)
  purposes = clean_purposes(body.get('purposes'), row)
  secret = body.get('secret_access_key')
  if options['credentials'] == 'keys':
    if secret is not None and not isinstance(secret, str):
      raise BucketError("The secret access key is text.")
    if not secret or not secret.strip():
      # kept when the key it goes with didn't change
      if row is None or not row.secret_encrypted or options.get('access_key_id') != (existing or {}).get('access_key_id') or options.get('endpoint') != (existing or {}).get('endpoint'):
        raise BucketError("The secret access key is missing.")
      secret = encryption.decrypt(row.secret_encrypted)
    secret = secret.strip()
  else:
    secret = None
  url = url_of(options)
  if row is None and Row.query.filter(Row.scope == scope, Row.url == url).one_or_none() is not None:
    raise BucketError(f"{url} is already connected for {scope}: change it instead.", 'exists', 409)
  if 'inputs' in purposes:
    # inputs are named by URL (s3://bucket/key), which doesn't say the storage: on a server, a name is one bucket
    for other in Row.query.all():
      if (row is None or other.id != row.id) and 'inputs' in purposes_of(other) and (other.options or {}).get('bucket') == options['bucket'] \
         and endpoint_of(dict(other.options or {})) != endpoint_of(options):
        raise BucketError(f"This server already reads inputs from a bucket named {options['bucket']} in another storage. Inputs are named "
                          f"s3://{options['bucket']}/..., which must mean one bucket here: use a bucket with another name.", 'exists', 409)
  result = check(options, secret, purposes)
  if not result['ok']:
    return None, result
  encrypted = encryption.encrypt(secret) if secret else None
  if row is None:
    row = Row(scope=scope, url=url, options=options, secret_encrypted=encrypted, enabled=True, status=result, created_by=user, purposes=purposes)
    db_session.add(row)
    db_session.flush()
    action, changes = 'bucket.create', None
  else:
    changes = {key: {"from": (existing or {}).get(key), "to": options.get(key)} for key in OPTION_KEYS if (existing or {}).get(key) != options.get(key)}
    if encrypted and secret != (encryption.decrypt(row.secret_encrypted) if row.secret_encrypted else None):
      changes["secret_access_key"] = {"from": "(hidden)", "to": "(changed)"}
    if not row.enabled:
      changes["enabled"] = {"from": False, "to": True}
    if list(purposes_of(row)) != purposes:
      changes["purposes"] = {"from": list(purposes_of(row)), "to": purposes}
    row.options, row.secret_encrypted, row.status, row.enabled, row.purposes = options, encrypted, result, True, purposes
    row.updated_at = clock.utcnow()
    action = 'bucket.update'
  # one bucket per scope and purpose takes the new files
  _take_over(row, purposes, record or audit)
  # runs whose files had no bucket left to move to (bucket_moves.NO_BUCKET): this one may be theirs. Not needed in
  # set_enabled: disabled buckets still take the files of the runs already in them (of_url)
  from .bucket_moves import retry_without_bucket
  retry_without_bucket(db_session, url)
  if action == 'bucket.create' or changes:
    (record or audit)(action, target_type='bucket', target_id=row.id, target_label=url, project_id=_project(scope),
           **({"changes": changes} if changes else {}), meta={"scope": scope, "purposes": purposes, **{k: options.get(k) for k in ('provider', 'region', 'endpoint', 'credentials') if options.get(k)}})
  invalidate()
  return row, result


def set_enabled(row, enabled: bool, record: Optional[Callable] = None) -> None:
  """Whether the scope's new runs (or artifacts: its purposes) go to the bucket. What is there stays readable either way"""
  from .audit import audit
  if bool(row.enabled) == enabled:
    return
  if enabled:
    _take_over(row, purposes_of(row), record or audit)
  row.enabled = enabled
  (record or audit)('bucket.update', target_type='bucket', target_id=row.id, target_label=row.url, project_id=_project(row.scope),
                    changes={"enabled": {"from": not enabled, "to": enabled}}, meta={"scope": row.scope, "purposes": list(purposes_of(row))})
  invalidate()


def remove(row, force: bool = False, record: Optional[Callable] = None) -> int:
  """
  Forgets a bucket, not its files. Refused while runs, commits' artifacts or exports are in it, unless `force`: the web
  app couldn't show their files, batches couldn't fetch the artifacts, exports couldn't be deleted
  """
  from backend.database import db_session
  from .audit import audit
  runs = runs_in(row)
  commits = commits_in(row)
  exports = exports_in(row)
  if runs and not force:
    raise BucketError(f"{runs} runs have files in {row.url}: QA-Board couldn't show them anymore. Stop sending new runs there instead, "
                      "or remove it anyway.", 'has_runs', 409)
  if commits and not force:
    raise BucketError(f"{commits} commits have their artifacts in {row.url}: QA-Board couldn't start batches from them anymore. Stop "
                      "sending new artifacts there instead, or remove it anyway.", 'has_runs', 409)
  if exports and not force:
    raise BucketError(f"{exports} {'export is' if exports == 1 else 'exports are'} in {row.url}: QA-Board couldn't show how to get them, nor delete them anymore. Stop sending "
                      "new exports there instead, or remove it anyway.", 'has_runs', 409)
  (record or audit)('bucket.delete', target_type='bucket', target_id=row.id, target_label=row.url, project_id=_project(row.scope),
                    meta={"scope": row.scope, "runs": runs, "commits": commits, "exports": exports})
  db_session.delete(row)
  invalidate()
  return runs


def test(row) -> dict:
  """Tests a saved bucket again, and remembers the result"""
  from .audit import audit
  result = check(dict(row.options or {}), encryption.decrypt(row.secret_encrypted) if row.secret_encrypted else None, purposes_of(row))
  row.status = result
  failed = next((step["id"] for step in result["steps"] if not step["ok"]), None)
  # which step failed, not its error: S3's messages can name keys
  audit('bucket.test', target_type='bucket', target_id=row.id, target_label=row.url, project_id=_project(row.scope),
        meta={"scope": row.scope, "ok": bool(result["ok"]), **({"failed": failed} if failed else {})})
  invalidate()
  return result


def _project(scope: str) -> Optional[str]:
  """The project whose audit log shows a bucket's events: none for groups' and everyone's"""
  return None if scope == '*' or scope.endswith('/') else scope


def serialize(row, runs: Optional[int] = None, commits: Optional[int] = None, exports: Optional[int] = None) -> dict:
  options = dict(row.options or {})
  return {
    "id": row.id, "public_id": row.public_id,
    "scope": row.scope,
    "url": row.url,
    "enabled": bool(row.enabled),
    "purposes": list(purposes_of(row)),
    **{key: options[key] for key in OPTION_KEYS if key in options},
    "checksums": options.get('checksums', True) is not False,
    "delete": options.get('delete', True) is not False,
    "redirect_downloads": options.get('redirect_downloads') is True,
    "inline_max": options.get('inline_max'),
    "max_file_size": max_file_size_of(options),
    # never the secret: whether there is one
    "has_secret": bool(row.secret_encrypted),
    "status": row.status or None,
    "created_by": row.created_by,
    "created_at": row.created_at.isoformat() + 'Z' if isinstance(row.created_at, datetime.datetime) else None,
    "updated_at": row.updated_at.isoformat() + 'Z' if isinstance(row.updated_at, datetime.datetime) else None,
    **({"runs": runs} if runs is not None else {}),
    **({"commits": commits} if commits is not None else {}),
    **({"exports": exports} if exports is not None else {}),
  }


def stored_secrets() -> Iterable:
  """For `qaboard-admin encryption rotate` and its status (backend/encryption.py)"""
  from .models import Bucket as Row
  for row in Row.query.filter(Row.secret_encrypted.isnot(None)).all():
    def replace(value, row=row):
      row.secret_encrypted = value
    yield encryption.StoredSecret('bucket', f"Bucket {row.url} ({row.scope}): secret access key", row.secret_encrypted, replace)
