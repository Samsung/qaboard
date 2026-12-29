"""
The S3 servers of this case: how each one starts (one container, one volume), and how an account limited to a policy is
made there. Images are pinned: change a version here, run `run.sh`, and update the versions in README.md and the docs.
"""
import json
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

PREFIX = 'rw-s3-'
BUCKET = 'team-results'
# an account that may do everything, on servers that live for minutes on 127.0.0.1
ACCESS_KEY = 'rwadminkey'
SECRET_KEY = 'rwadminsecret-0123456789'
# Garage only takes keys that look like its own
GARAGE_KEY = 'GK' + '0123456789abcdef' * 2
GARAGE_SECRET = '0123456789abcdef' * 4
# measures volumes, for the servers whose image has no shell
TOOLS_IMAGE = 'nginx:1.29-alpine'


def docker(*args: str, check: bool = True, input: Optional[str] = None) -> str:
  result = subprocess.run(['docker', *args], capture_output=True, text=True, input=input)
  if check and result.returncode != 0:
    raise RuntimeError(f"docker {' '.join(args)[:200]}: {result.stderr.strip()[-1500:]}")
  return result.stdout


@dataclass
class Provider:
  name: str
  label: str
  version: str
  image: str
  port: int  # on 127.0.0.1
  inside: int  # in the container
  command: List[str]
  data: str = '/data'
  env: Dict[str, str] = field(default_factory=dict)
  files: Dict[str, str] = field(default_factory=dict)  # path in the container: content
  options: List[str] = field(default_factory=list)  # docker run's
  access_key: str = ACCESS_KEY
  secret_key: str = SECRET_KEY
  region: str = 'us-east-1'
  # what is after the bucket's name in virtual addressing, None when the server isn't set up for it
  domain: Optional[str] = None
  # makes an account that has this policy and nothing else: (access key, secret)
  limited: Optional[Callable[['Provider', dict], Tuple[str, str]]] = None
  no_limited: str = ''  # why there is no `limited`
  # where its IAM and STS answer, when it has roles that check an external id, like AWS: a port on 127.0.0.1
  roles_port: Optional[int] = None
  # asks the server to give back the space of deleted files now, when it otherwise waits
  collect: Optional[Callable[['Provider'], None]] = None
  # bytes its data takes, when `du` on its volume doesn't say it
  measure: Optional[Callable[['Provider'], int]] = None
  # the checks where it does otherwise than AWS, as we know it: {check id: what, for people who set it up}
  differs: Dict[str, str] = field(default_factory=dict)
  boot_seconds: int = 90

  @property
  def container(self) -> str:
    return PREFIX + self.name

  @property
  def endpoint(self) -> str:
    return f'http://127.0.0.1:{self.port}'

  @property
  def roles_endpoint(self) -> Optional[str]:
    return f'http://127.0.0.1:{self.roles_port}' if self.roles_port else None

  def client(self, access_key: Optional[str] = None, secret_key: Optional[str] = None, service: str = 's3'):
    import boto3
    from botocore.config import Config
    return boto3.client(service, endpoint_url=self.endpoint if service == 's3' else self.roles_endpoint or self.endpoint, region_name=self.region, aws_access_key_id=access_key or self.access_key,
                        aws_secret_access_key=secret_key or self.secret_key,
                        config=Config(signature_version='s3v4' if service == 's3' else None, s3={'addressing_style': 'path'}, connect_timeout=3, read_timeout=30, retries={'max_attempts': 1},
                                      request_checksum_calculation='when_required', response_checksum_validation='when_required'))

  def start(self) -> float:
    """Starts it from scratch, with an empty bucket. Returns how long that took"""
    self.stop()
    started = time.time()
    docker('volume', 'create', self.container)
    env = [x for k, v in self.env.items() for x in ('-e', f'{k}={v}')]
    docker('create', '--name', self.container, '-p', f'127.0.0.1:{self.port}:{self.inside}', *(['-p', f'127.0.0.1:{self.roles_port}:7075'] if self.roles_port else []), '-v', f'{self.container}:{self.data}', *env, *self.options, self.image, *self.command)
    for path, content in self.files.items():
      copy_into(self.container, path, content)
    docker('start', self.container)
    error: object = None
    while time.time() - started < self.boot_seconds:
      try:
        s3 = self.client()
        if BUCKET not in [b['Name'] for b in s3.list_buckets()['Buckets']]:
          s3.create_bucket(Bucket=BUCKET)
        # listening isn't being ready: some servers take their first files later
        s3.put_object(Bucket=BUCKET, Key='ready', Body=b'x')
        s3.delete_object(Bucket=BUCKET, Key='ready')
        return time.time() - started
      except Exception as e:
        error = e
        time.sleep(0.5)
    raise RuntimeError(f"{self.label} didn't start in {self.boot_seconds} s: {error}\n{docker('logs', '--tail', '30', self.container, check=False)}")

  def stop(self) -> None:
    docker('rm', '-f', '-v', self.container, check=False)
    docker('volume', 'rm', '-f', self.container, check=False)

  def disk(self) -> int:
    """Bytes its data takes on disk"""
    if self.measure is not None:
      return self.measure(self)
    out = docker('run', '--rm', '--entrypoint', 'du', '-v', f'{self.container}:/measured:ro', TOOLS_IMAGE, '-sk', '/measured')
    return int(out.split()[0]) * 1024

  def memory(self) -> str:
    return docker('stats', '--no-stream', '--format', '{{.MemUsage}}', self.container).split('/')[0].strip()

  def image_size(self) -> str:
    return docker('image', 'inspect', '--format', '{{.Size}}', self.image).strip()


def copy_into(container: str, path: str, content: str) -> None:
  import io
  import tarfile
  archive = io.BytesIO()
  with tarfile.open(fileobj=archive, mode='w') as tar:
    info = tarfile.TarInfo(path.lstrip('/'))
    data = content.encode()
    info.size, info.mode = len(data), 0o755
    tar.addfile(info, io.BytesIO(data))
  result = subprocess.run(['docker', 'cp', '-', f'{container}:/'], input=archive.getvalue(), capture_output=True)
  if result.returncode != 0:
    raise RuntimeError(result.stderr.decode())


LIMITED_KEY, LIMITED_SECRET = 'qaboardlimited', 'qaboardlimited-0123456789'


def minio_limited(provider: Provider, policy: dict) -> Tuple[str, str]:
  """MinIO's admin API, as `mc admin user add`, `mc admin policy create` and `mc admin policy attach` call it"""
  import tempfile
  from minio import MinioAdmin
  from minio.credentials import StaticProvider
  admin = MinioAdmin(endpoint=f'127.0.0.1:{provider.port}', credentials=StaticProvider(provider.access_key, provider.secret_key), secure=False)
  with tempfile.NamedTemporaryFile('w', suffix='.json') as f:
    json.dump(policy, f)
    f.flush()
    admin.policy_add('qaboard', f.name)
  admin.user_add(LIMITED_KEY, LIMITED_SECRET)
  admin.policy_set('qaboard', user=LIMITED_KEY)
  return LIMITED_KEY, LIMITED_SECRET


def iam_limited(provider: Provider, policy: dict) -> Tuple[str, str]:
  """AWS's IAM API: CreateUser, PutUserPolicy, CreateAccessKey"""
  iam = provider.client(service='iam')
  iam.create_user(UserName='qaboard')
  iam.put_user_policy(UserName='qaboard', PolicyName='qaboard', PolicyDocument=json.dumps(policy))
  key = iam.create_access_key(UserName='qaboard')['AccessKey']
  return key['AccessKeyId'], key['SecretAccessKey']


GARAGE_TOML = '''
metadata_dir = "/data/meta"
data_dir = "/data/data"
db_engine = "sqlite"
replication_factor = 1
rpc_bind_addr = "0.0.0.0:3901"
rpc_public_addr = "127.0.0.1:3901"
rpc_secret = "%s"

[s3_api]
s3_region = "garage"
api_bind_addr = "0.0.0.0:3900"
root_domain = ".s3.garage.test"
''' % ('ab' * 32)

# One monitor, one OSD in a file, one gateway: Ceph as its developers' vstart.sh runs it, without the manager daemons'
# dashboards. For tests only: one copy of the data, no authentication between daemons
CEPH_SH = r'''#!/bin/bash
set -e
mkdir -p /etc/ceph /data/mon /data/osd /data/mgr /var/run/ceph
cat > /etc/ceph/ceph.conf <<CONF
[global]
fsid = 11111111-2222-3333-4444-555555555555
mon host = 127.0.0.1
auth cluster required = none
auth service required = none
auth client required = none
osd pool default size = 1
osd pool default min size = 1
osd crush chooseleaf type = 0
mon allow pool size one = true
mon warn on pool no redundancy = false
osd pool default pg num = 8
osd pool default pg autoscale mode = off
mon max pg per osd = 1000
osd memory target = 939524096
bluestore block size = 8589934592
run dir = /var/run/ceph
log to stderr = true
log file = /dev/null
[mon.a]
mon data = /data/mon
[osd.0]
osd data = /data/osd
[client.rgw]
rgw frontends = beast port=8000
rgw dns name = s3.ceph.test
rgw sts key = abcdefghijklmnop
rgw s3 auth use sts = true
# deleted files are given back by a collector: 2 hours later by default
rgw gc obj min wait = 5
rgw gc processor period = 10
rgw gc processor max time = 10
CONF
if [ ! -e /data/ready ]; then
  monmaptool --create --add a 127.0.0.1 --fsid 11111111-2222-3333-4444-555555555555 /tmp/monmap >/dev/null
  ceph-mon --mkfs -i a --monmap /tmp/monmap --setuser root --setgroup root
fi
ceph-mon -i a --setuser root --setgroup root
if [ ! -e /data/ready ]; then
  ceph osd new 99999999-2222-3333-4444-555555555555 >/dev/null
  ceph-osd -i 0 --mkfs --osd-uuid 99999999-2222-3333-4444-555555555555 --setuser root --setgroup root
fi
ceph-osd -i 0 --setuser root --setgroup root
mkdir -p /data/mgr
ceph-mgr -i x --mgr-data /data/mgr --setuser root --setgroup root || true
if [ ! -e /data/ready ]; then
  # IAM's API (users, roles, policies) is for accounts' root users
  radosgw-admin account create --account-name rw --account-id RGW00000000000000001 >/dev/null
  radosgw-admin user create --uid rwadmin --display-name rwadmin --account-id RGW00000000000000001 --account-root --access-key "$ACCESS_KEY" --secret-key "$SECRET_KEY" >/dev/null
  touch /data/ready
fi
exec radosgw -n client.rgw --setuser root --setgroup root -f
'''


# The gateway and its IAM service, which only answers it on a socket
VERSITY_SH = '''#!/bin/sh
mkdir -p /data/iam /data/files /run/vgw
versitygw --quiet --port :7075 iam --dir /data/iam --private-ports /run/vgw/iam.sock &
while [ ! -S /run/vgw/iam.sock ]; do sleep 0.1; done
exec versitygw --quiet --port :7070 --iam-standalone-endpoint /run/vgw/iam.sock posix /data/files
'''


def ceph_collect(provider: Provider) -> None:
  docker('exec', provider.container, 'radosgw-admin', 'gc', 'process', '--include-all')


def ceph_allocated(provider: Provider) -> int:
  """What the OSD's store allocated in its file, which never shrinks"""
  said = docker('exec', provider.container, 'sh', '-c', 'ceph tell osd.0 perf dump bluestore 2>/dev/null')
  return int(json.loads(said)['bluestore']['allocated'])


def seaweed_collect(provider: Provider) -> None:
  docker('exec', '-i', provider.container, 'weed', 'shell', input='lock\nvolume.vacuum -garbageThreshold=0.0001\nunlock\n')


class Moto(Provider):
  """What the unit tests use, to see what it lets through: a process, not a container"""
  process = None

  def start(self) -> float:
    self.stop()
    started = time.time()
    import sys
    from pathlib import Path
    self.process = subprocess.Popen([str(Path(sys.executable).parent / 'moto_server'), '-H', '127.0.0.1', '-p', str(self.port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while time.time() - started < 30:
      try:
        self.client().create_bucket(Bucket=BUCKET)
        return time.time() - started
      except Exception:
        time.sleep(0.3)
    raise RuntimeError("moto_server didn't start")

  def stop(self) -> None:
    if self.process is not None:
      self.process.terminate()
      self.process.wait()
      self.process = None

  def disk(self) -> int:
    raise NotImplementedError

  def memory(self) -> str:
    return ''


MOTO = Moto('moto', "moto", 'backend/uv.lock', '', 5369, 0, [], access_key='test', secret_key='test', no_limited="checks no policy")

PROVIDERS = {p.name: p for p in [
  Provider('minio', "MinIO", 'RELEASE.2025-10-15T17-29-55Z', 'coollabsio/minio:RELEASE.2025-10-15T17-29-55Z', 5361, 9000,
           ['server', '/data'], env={'MINIO_ROOT_USER': ACCESS_KEY, 'MINIO_ROOT_PASSWORD': SECRET_KEY, 'MINIO_DOMAIN': 's3.minio.test'},
           domain='s3.minio.test', limited=minio_limited, differs={'space': "gives it back within 5 minutes (delete_cleanup_interval)"}),
  Provider('silo', "Silo", 'RELEASE.2026-12-26T00-00-00Z', 'pgsty/silo:RELEASE.2026-12-26T00-00-00Z', 5362, 9000,
           ['server', '/data'], env={'MINIO_ROOT_USER': ACCESS_KEY, 'MINIO_ROOT_PASSWORD': SECRET_KEY, 'MINIO_DOMAIN': 's3.silo.test'},
           domain='s3.silo.test', limited=minio_limited, differs={'space': "gives it back within 5 minutes (delete_cleanup_interval)"}),
  Provider('garage', "Garage", 'v2.6.0', 'dxflrs/garage:v2.6.0', 5363, 3900,
           ['/garage', 'server', '--single-node', '--default-bucket'],
           env={'GARAGE_DEFAULT_ACCESS_KEY': GARAGE_KEY, 'GARAGE_DEFAULT_SECRET_KEY': GARAGE_SECRET, 'GARAGE_DEFAULT_BUCKET': BUCKET},
           files={'/etc/garage.toml': GARAGE_TOML}, access_key=GARAGE_KEY, secret_key=GARAGE_SECRET, region='garage', domain='s3.garage.test',
           no_limited="no policies: a key reads or writes whole buckets",
           differs={'space': "gives it back about 10 minutes later"}),
  Provider('seaweedfs', "SeaweedFS", '4.59', 'chrislusf/seaweedfs:4.59', 5364, 8333,
           ['server', '-s3', '-master.volumeSizeLimitMB=64', '-volume.max=100', '-s3.domainName=s3.seaweedfs.test', '-ip=127.0.0.1', '-s3.iam.readOnly=false', '-ip.bind=0.0.0.0'],
           env={'AWS_ACCESS_KEY_ID': ACCESS_KEY, 'AWS_SECRET_ACCESS_KEY': SECRET_KEY},
           domain='s3.seaweedfs.test', limited=iam_limited, collect=seaweed_collect,
           differs={'backslash': "makes a folder of it: back/slash.txt"}),
  Provider('ceph', "Ceph RGW", 'v20.2.6', 'quay.io/ceph/ceph:v20.2.6', 5365, 8000, ['/start.sh'],
           env={'ACCESS_KEY': ACCESS_KEY, 'SECRET_KEY': SECRET_KEY}, files={'/start.sh': CEPH_SH}, options=['--entrypoint', '/bin/bash'],
           domain='s3.ceph.test', limited=iam_limited, collect=ceph_collect, measure=ceph_allocated, boot_seconds=180),
  Provider('rustfs', "RustFS", '1.1.0', 'rustfs/rustfs:1.1.0', 5366, 9000, ['/data'],
           env={'RUSTFS_ACCESS_KEY': ACCESS_KEY, 'RUSTFS_SECRET_KEY': SECRET_KEY, 'RUSTFS_SERVER_DOMAINS': 's3.rustfs.test'},
           domain='s3.rustfs.test', limited=minio_limited),
  Provider('versitygw', "VersityGW", 'v1.12.0', 'versity/versitygw:v1.12.0', 5367, 7070, ['/start.sh'],
           files={'/start.sh': VERSITY_SH}, options=['--entrypoint', '/bin/sh'], roles_port=5368, limited=iam_limited,
           env={'ROOT_ACCESS_KEY': ACCESS_KEY, 'ROOT_SECRET_KEY': SECRET_KEY, 'VGW_VIRTUAL_DOMAIN': 's3.versitygw.test'},
           domain='s3.versitygw.test'),
]}
