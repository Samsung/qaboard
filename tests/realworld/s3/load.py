"""
A storage quota while many runs send files at once, to a backend of several processes (stack.PROCESSES): how much goes
over the limit. Each process counts what it admitted, and learns what the others did when it reads usage again.
"""
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable
from urllib.parse import quote

import requests

from checks import MIB, run_all
from product import Product
from providers import BUCKET, Provider
from stack import PROCESSES, Stack, get, URL

# backend/quotas.py: each process reads the limits again after that
ROWS_TTL = 30
LIMIT, FILE, RUNS = 100 * MIB, 5 * MIB, 80


def quota(stack: Stack, provider: Provider, sha: str) -> str:
  """80 runs send 5 MiB each, 16 at a time, to a project whose bucket is limited to 100 MiB"""
  project = f'realworld/{provider.name}'
  before = stack.api('GET', f'storage/quotas/project?project={quote(project, safe="")}')['limits']['bucket']['used']
  stack.api('POST', 'admin/settings', {"storage.quota_mode": 'enforce'})
  stack.api('POST', 'storage/quotas', {"subject": 'project', "scope": project, "place": 'bucket', "limit": before + LIMIT})
  time.sleep(ROWS_TTL + 1)
  body = b'x' * FILE

  def one(i: int):
    run = stack.api('POST', 'output/', {"project": project, "user": 'ci', "commit_sha": sha, "git_commit_sha": sha, "storage": 'upload', "input_path": f'load/{i}', "job_type": 'ci', "batch_label": 'default',
                                        "platform": 'linux', "configurations": [], "extra_parameters": {}, "database": '/', "is_pending": True, "is_running": True})
    status, content, _ = get(f"{URL}/api/v1/output/{run['id']}/upload-plan", method='POST', token=stack.token,
                             body={"parts": True, "files": [{"path": 'out.bin', "size": FILE, "sha256": hashlib.sha256(body).hexdigest()}]})
    if status == 507:
      return 0, run['id']
    assert status == 200, content[:300]
    signed = json.loads(content)['files']['out.bin']
    answer = requests.put(signed['url'], data=body, headers=signed['headers'], timeout=60)
    assert answer.status_code == 200, answer.text[:300]
    return FILE, run['id']

  try:
    with ThreadPoolExecutor(16) as pool:
      sent = list(pool.map(one, range(RUNS)))
    pages = provider.client().get_paginator('list_objects_v2').paginate(Bucket=BUCKET, Prefix=f'qaboard/{project}/-/{sha[:2]}/{sha[2:]}/output/')
    stored = sum(o['Size'] for page in pages for o in page.get('Contents') or [] if '/load/' in o['Key'] or o['Key'].endswith('/out.bin'))
    assert stored == sum(size for size, _ in sent)
    refused = sum(1 for size, _ in sent if not size)
    assert refused, "nothing was refused"
    assert stored >= LIMIT, f"refused with {stored // MIB} MiB stored of {LIMIT // MIB}"
    # it isn't exact: processes tell each other every 2 s
    assert stored <= LIMIT * 1.5, f"{stored // MIB} MiB stored with a limit of {LIMIT // MIB}"
    return f'{refused} of {RUNS} runs refused, {stored // MIB} MiB stored with a limit of {LIMIT // MIB} MiB and {PROCESSES} processes'
  finally:
    stack.api('POST', 'storage/quotas', {"subject": 'project', "scope": project, "place": 'bucket', "remove": True})
    for _, id_ in locals().get('sent') or []:
      stack.api('PUT', f'output/{id_}', {"is_pending": False, "is_running": False, "is_failed": True})
      stack.api('DELETE', f'output/{id_}')


def run(stack: Stack, product: Product, say: Callable[[str], None] = print) -> dict:
  return run_all([('q-parallel', "A quota under parallel runs", lambda: quota(stack, product.provider, product.sha))], product.provider, say)
