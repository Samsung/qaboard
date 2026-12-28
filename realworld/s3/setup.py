"""
The docs' setups (website/snippets/s3/, shown by website/docs/storage/s3-servers.mdx): run as they are written, but for the names,
the ports and the addresses. Then QA-Board's connection test, with the credentials they made.
"""
import json
import re
import shutil
import subprocess
import time
from typing import Callable, Dict

from checks import BUCKET, FOLDER, buckets, run_all
from providers import PREFIX, Provider, docker
from stack import REPO, STATE

SNIPPETS = REPO / 'website' / 'snippets' / 's3'
NAME, PORT = PREFIX + 'setup', 5380
# the server of each script, and its region
SCRIPTS = {'silo': 'minio', 'garage': 'garage', 'seaweedfs': 'seaweedfs', 'ceph': 'ceph', 'rustfs': 'rustfs', 'versitygw': 'versitygw'}
SHELL = r'''
set -euo pipefail
shopt -s expand_aliases
export NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
aws() { uvx --quiet --from 'awscli==1.45.*' aws "$@"; }
# a person takes longer than that to type the next line
started() { for _ in $(seq 100); do sleep 0.3; docker logs %(name)s 2>&1 | grep -q . && curl -s -o /dev/null http://127.0.0.1:%(port)d/ && break; done; sleep %(settle)s; }
'''


def adapted(script: str, provider: Provider) -> str:
  """The script, on our names and ports"""
  if provider.name == 'ceph':
    # an existing cluster: the one of the checks
    script = script.replace('radosgw-admin', f'docker exec {provider.container} radosgw-admin', 1).replace('http://ceph.kitefin.example:8000', provider.endpoint)
    head, rest = script.split('\n\n', 1)
    script = f'''{head.replace("docker exec", "said=$(docker exec")})
export AWS_ACCESS_KEY_ID=$(jq -r '.keys[0].access_key' <<< "$said") AWS_SECRET_ACCESS_KEY=$(jq -r '.keys[0].secret_key' <<< "$said") AWS_DEFAULT_REGION=us-east-1
jq -c '.keys[0]' <<< "$said"
{rest.split(chr(10), 2)[2].replace("s3://team-results", "s3://team-results-setup")}'''
    return script
  start, rest = re.split(r'\n(?=alias |#|\n)', script, maxsplit=1)
  start = re.sub(r'--name s3\b', f'--name {NAME}', start)
  start = re.sub(r'-v s3([\w-]*):', rf'-v {NAME}\1:', start).replace('/mnt/results', str(STATE / 'setup' / 'results'))
  start = re.sub(r'-p \d+:', f'-p 127.0.0.1:{PORT}:', start)
  rest = re.sub(r'docker exec( -i)? s3 ', rf'docker exec\1 {NAME} ', rest)
  rest = rest.replace('--network container:s3 ', f'--network container:{NAME} ')
  return f'{start}\nstarted\n{rest}'


def clean() -> None:
  docker('rm', '-f', '-v', NAME, check=False)
  docker('volume', 'rm', '-f', NAME, f'{NAME}-iam', check=False)


def credentials(name: str, said: str) -> Dict[str, str]:
  """What the script printed, or chose"""
  if name == 'garage':
    return {"access_key_id": re.search(r'Key ID:\s*(\S+)', said)[1], "secret_access_key": re.search(r'Secret key:\s*(\S+)', said)[1]}  # ty: ignore
  if name == 'ceph':
    key = json.loads(next(line for line in said.splitlines() if '"access_key"' in line and line.startswith('{')))
    return {"access_key_id": key['access_key'], "secret_access_key": key['secret_key']}
  return {"access_key_id": 'qaboard-key', "secret_access_key": 'qaboard-secret'}


def documented(provider: Provider) -> str:
  """The docs' commands give a bucket and credentials that pass the form's Test"""
  name = SCRIPTS[provider.name]
  clean()
  folder = STATE / 'setup'
  shutil.rmtree(folder, ignore_errors=True)
  shutil.copytree(SNIPPETS, folder)
  (folder / 'results').mkdir()
  endpoint = provider.endpoint if name == 'ceph' else f'http://127.0.0.1:{PORT}'
  body = {"provider": 's3', "bucket": f'{BUCKET}-setup' if name == 'ceph' else BUCKET, "prefix": FOLDER, "region": provider.region if name == 'garage' else '', "credentials": 'keys', "access_key_id": 'qaboard-key'}
  import os
  os.environ['QABOARD_BUCKET_ENDPOINTS'] += f' {endpoint}'
  (folder / 'policy.json').write_text(json.dumps(buckets.iam_policy(buckets.clean_options({**body, "endpoint": endpoint}), ('runs',)), indent=2))
  script = SHELL % {"name": NAME, "port": PORT, "settle": 12 if name == 'seaweedfs' else 1} + adapted((SNIPPETS / f'{name}.sh').read_text(), provider)
  try:
    result = subprocess.run(['bash', '-c', script], cwd=folder, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, f"{(result.stdout + result.stderr)[-1500:]}\n{script}"
    options = buckets.clean_options({**body, "endpoint": endpoint, **{k: v for k, v in credentials(name, result.stdout).items() if k == 'access_key_id'}})
    deadline = time.time() + 15
    while True:  # policies take a moment on some
      test = buckets.check(options, credentials(name, result.stdout)['secret_access_key'], ('runs',))
      failed = [f"{s['label']}: {s['error']} ({s['hint']})" for s in test['steps'] if not s['ok']]
      if not failed or time.time() > deadline:
        break
      time.sleep(1)
    assert not failed, failed[0]
    return f'website/snippets/s3/{name}.sh'
  finally:
    if name != 'ceph':
      clean()


def run(provider: Provider, say: Callable[[str], None] = print) -> dict:
  if provider.name not in SCRIPTS:
    return {}
  return run_all([('setup', "The docs' setup passes the Test", lambda: documented(provider))], provider, say)
