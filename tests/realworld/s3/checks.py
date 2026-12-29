"""
What QA-Board asks of a storage, tried on a real one: with the functions of backend/backend/buckets.py that the server
uses (they sign the URLs, complete the uploads, delete), and with requests as `qa` sends them, or as someone hostile
would. Each check is a function of (storage) that fails with an AssertionError or returns what it observed, for the
report. A check whose docstring starts with "Note" describes: servers may differ, QA-Board works either way.
"""
import base64
import contextlib
import hashlib
import json
import os
import socket
import time
import uuid
from dataclasses import dataclass
from typing import Callable, List, Optional
from urllib.parse import quote, urlsplit

import requests

from backend import buckets
from providers import BUCKET, Provider

MIB = 1024 ** 2
# how long we wait for deleted files to leave the disk: RW_SPACE_SECONDS=900 sees Garage's go
SPACE_SECONDS = int(os.environ.get('RW_SPACE_SECONDS') or 45)
FOLDER = 'qaboard'


class NotApplicable(Exception):
  """The server has no such thing, and says so in its docs"""


class Differs(Exception):
  """It does otherwise than AWS, and QA-Board lives with it. Only for what `Provider.differs` says"""


@dataclass
class Storage:
  provider: Provider
  bucket: buckets.Bucket
  secret: str

  @classmethod
  def of(cls, provider: Provider, access_key: Optional[str] = None, secret: Optional[str] = None, **options) -> 'Storage':
    secret = secret or provider.secret_key
    body = {"provider": 's3', "bucket": BUCKET, "prefix": FOLDER, "region": provider.region, "endpoint": provider.endpoint,
            "credentials": 'keys', "access_key_id": access_key or provider.access_key, **options}
    # what the form's settings become
    cleaned = buckets.clean_options(body)
    from backend import encryption
    return cls(provider, buckets.Bucket(id=None, scope='realworld/', url=buckets.url_of(cleaned), options=cleaned, secret_encrypted=encryption.encrypt(secret)), secret)

  def folder(self) -> str:
    """A run's folder nobody used: its files' prefix"""
    return f'{FOLDER}/checks/{self.provider.name}/-/ab/output/{uuid.uuid4().hex[:8]}/'

  @property
  def s3(self):
    return buckets.client(self.bucket)

  def content(self, key: str) -> Optional[bytes]:
    try:
      return self.s3.get_object(Bucket=BUCKET, Key=key)['Body'].read()
    except Exception as e:
      if buckets.error_code(e) in ('NoSuchKey', '404'):
        return None
      raise


def sha(data: bytes) -> str:
  return hashlib.sha256(data).hexdigest()


def put(url: str, data, headers: Optional[dict] = None) -> requests.Response:
  return requests.put(url, data=data, headers=headers or {}, timeout=30, allow_redirects=False)


def said(answer: requests.Response) -> str:
  return f"{answer.status_code} {buckets.s3_error_text(answer.text).split(':')[0]}".strip()


def refused(storage: Storage, key: str, answer: Optional[requests.Response], what: str) -> str:
  """The storage refused, and kept nothing"""
  assert answer is None or answer.status_code >= 400, f"{what}: accepted ({answer.status_code})"
  kept = storage.content(key)
  assert kept is None, f"{what}: answered {said(answer) if answer is not None else 'nothing'}, but kept {len(kept or b'')} bytes"
  return said(answer) if answer is not None else 'connection closed'


# ---- What the form's Test does
def connection_test(storage: Storage) -> str:
  result = buckets.check(storage.bucket.options, storage.secret, ('runs',))
  failed = [s for s in result['steps'] if not s['ok']]
  assert result['ok'], f"{failed[0]['label']}: {failed[0]['error']} ({failed[0]['hint']})"
  return f"{len(result['steps'])} steps"


def wrong_settings(storage: Storage) -> str:
  """What the Test says of a wrong secret, key, region or bucket: what to fix, not what a 403 usually means"""
  provider, seen = storage.provider, []
  for what, said, options, secret in (
    ('secret', 'secret', {}, 'wrong' + provider.secret_key[5:]),
    ('key', 'access key', {"access_key_id": 'GK' + 'f' * 24 if provider.name == 'garage' else 'nobodyskey'}, None),
    ('region', 'region', {"region": 'eu-west-9'}, None),
    ('bucket', "bucket's name", {"bucket": 'no-such-bucket'}, None),
  ):
    wrong = Storage.of(provider, secret=secret, **options)
    result = buckets.check(wrong.bucket.options, wrong.secret, ('runs',))
    failed = next((s for s in result['steps'] if not s['ok']), None)
    if failed is None:
      # the storage doesn't mind: any region will do for some. Never any key
      assert what in ('region', 'bucket'), f"a wrong {what} passes the test"
      seen.append(f"any {what}" if what == 'region' else "makes the bucket it's asked for")
    else:
      assert said in failed['hint'], f"a wrong {what}: {failed['error']} => {failed['hint']}"
  return ', '.join(seen)


# ---- One file, one URL
def upload(storage: Storage) -> str:
  """A file goes with a signed URL, and is what we sent"""
  key, data = storage.folder() + 'out.bin', os.urandom(100_000)
  signed = buckets.sign_upload(storage.bucket, key, len(data), sha(data))
  answer = put(signed['url'], data, signed['headers'])
  assert answer.status_code == 200, said(answer)
  assert storage.content(key) == data
  empty = storage.folder() + 'empty.txt'
  signed = buckets.sign_upload(storage.bucket, empty, 0, sha(b''))
  answer = put(signed['url'], b'', signed['headers'])
  assert answer.status_code == 200, f"an empty file: {said(answer)}"
  assert storage.content(empty) == b''
  return 'also empty files'


def other_size(storage: Storage) -> str:
  """A URL signed for 1000 bytes takes 1000 bytes"""
  seen = []
  for size in (999, 1001, 5 * MIB):
    key = storage.folder() + 'out.bin'
    signed = buckets.sign_upload(storage.bucket, key, 1000)
    try:
      answer: Optional[requests.Response] = put(signed['url'], b'x' * size, signed['headers'])
    except requests.ConnectionError:
      answer = None
    seen.append(refused(storage, key, answer, f"{size} bytes"))
  return ', '.join(sorted(set(seen)))


def wrong_content(storage: Storage) -> str:
  """Other bytes of the same size than the SHA-256 we signed are refused"""
  key, data = storage.folder() + 'out.bin', b'a' * 1000
  signed = buckets.sign_upload(storage.bucket, key, len(data), sha(data))
  return refused(storage, key, put(signed['url'], b'b' * 1000, signed['headers']), "other bytes")


def changed_checksum(storage: Storage) -> str:
  """The checksum header can't be replaced by one of other bytes, nor left out"""
  key, data, other = storage.folder() + 'out.bin', b'a' * 1000, b'b' * 1000
  signed = buckets.sign_upload(storage.bucket, key, len(data), sha(data))
  theirs = {**signed['headers'], 'x-amz-checksum-sha256': base64.b64encode(bytes.fromhex(sha(other))).decode()}
  first = refused(storage, key, put(signed['url'], other, theirs), "another checksum in the header")
  none = {k: v for k, v in signed['headers'].items() if k != 'x-amz-checksum-sha256'}
  second = refused(storage, key, put(signed['url'], other, none), "no checksum header")
  return ', '.join(sorted({first, second}))


def other_key(storage: Storage) -> str:
  """A URL writes the file it was signed for, no other"""
  key, target = storage.folder() + 'out.bin', storage.folder() + 'other.bin'
  signed = buckets.sign_upload(storage.bucket, key, 4)
  url = signed['url'].replace(quote(key), quote(target))
  assert url != signed['url']
  return refused(storage, target, put(url, b'evil', signed['headers']), "another key")


def other_method(storage: Storage) -> str:
  """A URL to read doesn't write or delete, one to write doesn't read"""
  key = storage.folder() + 'out.bin'
  signed = buckets.sign_upload(storage.bucket, key, 4)
  assert put(signed['url'], b'good', signed['headers']).status_code == 200
  read = buckets.sign_download(storage.bucket, key)
  answers = [requests.get(signed['url'], timeout=30), requests.delete(read, timeout=30), put(read, b'evil')]
  assert all(a.status_code >= 400 for a in answers), [a.status_code for a in answers]
  assert storage.content(key) == b'good'
  return ', '.join(sorted({said(a) for a in answers}))


def expired(storage: Storage) -> str:
  """URLs stop working"""
  key = storage.folder() + 'out.bin'
  url = storage.s3.generate_presigned_url('put_object', Params={"Bucket": BUCKET, "Key": key, "ContentLength": 4}, ExpiresIn=1)
  time.sleep(3)
  return refused(storage, key, put(url, b'late'), "an expired URL")


def downloads(storage: Storage) -> str:
  """Reading: the type and name we ask for, parts of the file, what isn't there"""
  key, data = storage.folder() + 'page.html', bytes(range(256)) * 40
  signed = buckets.sign_upload(storage.bucket, key, len(data), sha(data))
  assert put(signed['url'], data, signed['headers']).status_code == 200
  answer = requests.get(buckets.sign_download(storage.bucket, key, disposition='attachment'), timeout=30)
  assert answer.status_code == 200 and answer.content == data
  assert answer.headers['Content-Type'].startswith('text/html'), f"type {answer.headers.get('Content-Type')}"
  assert answer.headers.get('Content-Disposition') == buckets.content_disposition('attachment', 'page.html'), answer.headers.get('Content-Disposition')
  url = buckets.sign_download(storage.bucket, key)
  for asked, expected in (('bytes=0-7', data[:8]), ('bytes=100-', data[100:]), ('bytes=-5', data[-5:]), ('bytes=10000-99999', data[10000:])):
    answer = requests.get(url, headers={'Range': asked}, timeout=30)
    assert answer.status_code == 206 and answer.content == expected, f"{asked}: {answer.status_code}, {len(answer.content)} bytes"
    assert answer.headers.get('Content-Range', '').endswith(f'/{len(data)}'), f"{asked}: Content-Range {answer.headers.get('Content-Range')}"
  assert requests.get(url, headers={'Range': 'bytes=99999-'}, timeout=30).status_code == 416
  missing = requests.get(buckets.sign_download(storage.bucket, storage.folder() + 'nothing'), timeout=30)
  assert missing.status_code == 404, f"a missing file: {said(missing)}"
  return 'types, names, ranges, 404, 416'


def head(storage: Storage) -> str:
  """HEAD, as the proxy and the image server ask: the size and that ranges work"""
  key, data = storage.folder() + 'out.tiff', b'x' * 5000
  signed = buckets.sign_upload(storage.bucket, key, len(data), sha(data))
  assert put(signed['url'], data, signed['headers']).status_code == 200
  url = buckets.sign_download(storage.bucket, key, method='HEAD')
  answer = requests.head(url, timeout=30)
  assert answer.status_code == 200 and answer.headers.get('Content-Length') == '5000', f"{answer.status_code}, Content-Length {answer.headers.get('Content-Length')}"
  assert answer.headers.get('Accept-Ranges') == 'bytes', f"Accept-Ranges {answer.headers.get('Accept-Ranges')}"
  ranged = requests.head(url, headers={'Range': 'bytes=0-9'}, timeout=30)
  assert (ranged.status_code, ranged.headers.get('Content-Length')) in ((206, '10'), (200, '5000')), f"with Range: {ranged.status_code}, {ranged.headers.get('Content-Length')}"
  missing = requests.head(buckets.sign_download(storage.bucket, storage.folder() + 'nothing', method='HEAD'), timeout=30)
  assert missing.status_code == 404
  return f"with Range: {ranged.status_code}"


NAMES = ('été/日本語.png', 'a b+c.txt', '100%.txt', '%41.txt', 'a%2Fb.txt', 'what?.txt', 'sharp#1.txt', 'a&b=c;d.txt', "it's (1) [2] {3}.txt", 'semi:colon@at,comma!$*~.txt', 'e\u0301.txt')


def names(storage: Storage) -> str:
  """Files with accents, %, #, ?... in their names: written, listed, read and deleted under that name"""
  folder, broken = storage.folder(), {}
  for name in NAMES:
    key, data = folder + name, name.encode()
    try:
      signed = buckets.sign_upload(storage.bucket, key, len(data), sha(data))
      answer = put(signed['url'], data, signed['headers'])
      assert answer.status_code == 200, f"writing: {said(answer)}"
      answer = requests.get(buckets.sign_download(storage.bucket, key, disposition='inline'), timeout=30)
      assert answer.status_code == 200 and answer.content == data, f"reading: {said(answer)}"
      assert storage.s3.head_object(Bucket=BUCKET, Key=key)['ContentLength'] == len(data)
      assert key in [o['key'] for o in buckets.list_objects(storage.bucket, key)], "not listed under its prefix"
    except Exception as e:
      broken[name] = buckets.describe(e) if not isinstance(e, AssertionError) else str(e)
  listed = {o['key'][len(folder):] for o in buckets.list_objects(storage.bucket, folder)}
  broken.update({n: 'not listed' for n in NAMES if n not in listed and n not in broken})
  buckets.delete_prefix(storage.bucket, folder)
  left = [o['key'] for o in buckets.list_objects(storage.bucket, folder)]
  assert not left, f"not deleted: {left}"
  assert not broken, broken
  return f'{len(NAMES)} names'


def backslash(storage: Storage) -> str:
  """A name with a backslash, as Linux allows"""
  folder = storage.folder()
  storage.s3.put_object(Bucket=BUCKET, Key=folder + 'back\\slash.txt', Body=b'x')
  assert storage.content(folder + 'back\\slash.txt') == b'x'
  found = [o['key'][len(folder):] for o in buckets.list_objects(storage.bucket, folder)]
  buckets.delete_prefix(storage.bucket, folder)
  assert not list(buckets.list_objects(storage.bucket, folder)), "not deleted"
  if found != ['back\\slash.txt']:
    raise Differs(f"listed as {', '.join(found)}")
  return ''


# ---- Files sent in parts
PART = 5 * MIB


def start(storage: Storage, key: str, size: int = 2 * PART + 1000):
  """What the server's plan gives for a big file, with parts of 5 MiB instead of 64: (upload id, the parts' URLs)"""
  upload_id = buckets.start_parts(storage.bucket, key)
  return upload_id, buckets.sign_parts(storage.bucket, key, upload_id, size, PART)


def send_parts(parts: List[dict], data: bytes) -> List[dict]:
  sent = []
  for part in parts:
    offset = (part['number'] - 1) * PART
    answer = put(part['url'], data[offset:offset + PART], part['headers'])
    assert answer.status_code == 200, f"part {part['number']}: {said(answer)}"
    assert answer.headers.get('ETag'), "no ETag"
    sent.append({"number": part['number'], "etag": answer.headers['ETag']})
  return sent


def in_parts(storage: Storage) -> str:
  """A big file in parts, as `qa` sends it: the file is whole"""
  key, data = storage.folder() + 'big.bin', os.urandom(2 * PART + 1000)
  upload_id, parts = start(storage, key)
  sent = send_parts(parts, data)
  buckets.complete_parts(storage.bucket, key, upload_id, sent, len(data))
  assert sha(storage.content(key) or b'') == sha(data)
  md5 = sent[0]['etag'].strip('"') == hashlib.md5(data[:PART]).hexdigest()
  return f"ETags {'are' if md5 else 'are not'} the parts' MD5"


def part_of_other_size(storage: Storage) -> str:
  """A part's URL takes that part's size, and that part only"""
  key = storage.folder() + 'big.bin'
  upload_id, parts = start(storage, key)
  seen = []
  for what, url, size in (("a bigger part", parts[0]['url'], PART + 1), ("a smaller part", parts[0]['url'], PART - 1),
                          ("another part's number", parts[0]['url'].replace('partNumber=1', 'partNumber=7'), PART),
                          ("another upload's id", parts[0]['url'].replace(quote(upload_id, safe=''), quote(buckets.start_parts(storage.bucket, key), safe='')), PART)):
    try:
      answer = put(url, b'x' * size)
    except requests.ConnectionError:
      seen.append('connection closed')
      continue
    assert answer.status_code >= 400, f"{what}: accepted"
    seen.append(said(answer))
  stored = storage.s3.list_parts(Bucket=BUCKET, Key=key, UploadId=upload_id).get('Parts') or []
  assert not stored, f"kept {len(stored)} parts it refused"
  assert buckets.abort_uploads(storage.bucket, key) == 2
  return ', '.join(sorted(set(seen)))


def bad_completions(storage: Storage) -> str:
  """Completing with a part that is missing, too small or has another ETag is refused, and says so in a way we understand"""
  data = os.urandom(2 * PART + 1000)
  seen = {}
  def attempt(what, change):
    key = storage.folder() + 'big.bin'
    upload_id, parts = start(storage, key)
    sent = change(send_parts(parts, data), key, upload_id)
    try:
      buckets.complete_parts(storage.bucket, key, upload_id, sent, len(data))
    except buckets.BucketError as e:
      assert e.reason == 'parts_refused', f"{what}: {e.reason}: {e}"
      seen[what] = str(e).split(': ')[1] if 'refused the parts' in str(e) else 'by its size'
    else:
      raise AssertionError(f"{what}: accepted")
    assert storage.content(key) is None, f"{what}: the file is there"
    buckets.abort_parts(storage.bucket, key, upload_id)
  attempt("a wrong ETag", lambda sent, *_: [{**sent[0], "etag": '"0123456789abcdef0123456789abcdef"'}, *sent[1:]])
  attempt("a part left out", lambda sent, *_: sent[:-1])
  return ', '.join(f'{k}: {v}' for k, v in seen.items())


def small_parts(storage: Storage) -> str:
  """Note: parts under 5 MiB, but the last (QA-Board's are 64 MiB)"""
  key = storage.folder() + 'big.bin'
  upload_id = buckets.start_parts(storage.bucket, key)
  sent = [{"number": p['number'], "etag": put(p['url'], b'x' * 1000).headers.get('ETag')} for p in buckets.sign_parts(storage.bucket, key, upload_id, 2000, 1000)]
  try:
    buckets.complete_parts(storage.bucket, key, upload_id, sent, 2000)
    return 'accepted'
  except buckets.BucketError as e:
    buckets.abort_parts(storage.bucket, key, upload_id)
    return f"refused: {str(e).split(': ')[1]}"


def completed_twice(storage: Storage) -> str:
  """Completing again after a lost answer: the file stays whole, whatever the storage answers"""
  key, data = storage.folder() + 'big.bin', os.urandom(PART + 10)
  upload_id, parts = start(storage, key, len(data))
  sent = send_parts(parts, data)
  buckets.complete_parts(storage.bucket, key, upload_id, sent, len(data))
  try:
    buckets.complete_parts(storage.bucket, key, upload_id, sent, len(data))
    answer = 'accepted again'
  except buckets.BucketError as e:
    answer = f"refused ({e.status}): {str(e).split(': ')[1]}"
  assert sha(storage.content(key) or b'') == sha(data), "the file changed"
  return answer


def other_uploads_key(storage: Storage) -> str:
  """An upload completes under the key it was started for (ours are also bound to it by the server's token)"""
  key, target, data = storage.folder() + 'big.bin', storage.folder() + 'other.bin', os.urandom(PART + 10)
  upload_id, parts = start(storage, key, len(data))
  sent = send_parts(parts, data)
  try:
    buckets.complete_parts(storage.bucket, target, upload_id, sent, len(data))
  except buckets.BucketError as e:
    answer = str(e).split(': ')[1]
  else:
    raise AssertionError("completed under another key")
  assert storage.content(target) is None
  buckets.abort_parts(storage.bucket, key, upload_id)
  return answer


def unfinished_uploads(storage: Storage) -> str:
  """Uploads nobody finished are found from their run's folder, and dropped with it; dropping twice is fine"""
  folder, other = storage.folder(), storage.folder()
  data = os.urandom(PART)
  for name in ('big.bin', 'sub/été %1.bin'):
    _, parts = start(storage, folder + name)
    send_parts(parts[:1], data)
  kept, _ = start(storage, other + 'big.bin')
  everything = lambda: {u['Key'] for u in storage.s3.list_multipart_uploads(Bucket=BUCKET).get('Uploads') or []}  # noqa: E731
  ours = {folder + 'big.bin', folder + 'sub/été %1.bin'}
  by_prefix = {u['Key'] for u in storage.s3.list_multipart_uploads(Bucket=BUCKET, Prefix=folder).get('Uploads') or []}
  assert by_prefix in (ours, set()) and ours <= everything(), f"listed: {by_prefix}, {everything()}"
  buckets.delete_prefix(storage.bucket, folder)
  assert not ours & everything(), "still there"
  assert other + 'big.bin' in everything(), "another run's upload was dropped"
  buckets.abort_parts(storage.bucket, other + 'big.bin', kept)
  buckets.abort_parts(storage.bucket, other + 'big.bin', kept)
  return 'listed by folder' if by_prefix else "listed for the whole bucket only, not by folder"


def many_parts(storage: Storage) -> str:
  """130 MiB as the server plans it: parts of 64 MiB, sent at once. And the last number of 10,000 parts"""
  from concurrent.futures import ThreadPoolExecutor
  key, size = storage.folder() + 'weights.bin', 130 * MIB
  assert buckets.uses_parts(size)
  part = buckets.part_size_for(size)
  upload_id = buckets.start_parts(storage.bucket, key)
  parts = buckets.sign_parts(storage.bucket, key, upload_id, size, part)
  block = os.urandom(MIB)
  digest = hashlib.sha256()
  for _ in range(size // MIB):
    digest.update(block)
  started = time.time()
  with ThreadPoolExecutor(4) as pool:
    answers = list(pool.map(lambda p: put(p['url'], block * (min(part, size - (p['number'] - 1) * part) // MIB)), parts))
  assert all(a.status_code == 200 for a in answers), [said(a) for a in answers]
  buckets.complete_parts(storage.bucket, key, upload_id, [{"number": p['number'], "etag": a.headers['ETag']} for p, a in zip(parts, answers)], size)
  took = time.time() - started
  got = hashlib.sha256()
  with requests.get(buckets.sign_download(storage.bucket, key), stream=True, timeout=60) as answer:
    for chunk in answer.iter_content(MIB):
      got.update(chunk)
  assert got.hexdigest() == digest.hexdigest()
  buckets.delete_prefix(storage.bucket, key.rsplit('/', 1)[0] + '/')
  key = storage.folder() + 'last.bin'
  upload_id = buckets.start_parts(storage.bucket, key)
  url = buckets.sign_parts(storage.bucket, key, upload_id, buckets.MAX_PARTS * PART, PART, first=buckets.MAX_PARTS)[0]['url']
  answer = put(url, b'x' * PART)
  assert answer.status_code == 200, f"part {buckets.MAX_PARTS}: {said(answer)}"
  buckets.abort_parts(storage.bucket, key, upload_id)
  return f'{took:.1f} s'


# ---- What the server does itself
def server_sends(storage: Storage) -> str:
  """Files the server moves to the bucket when a run ends, with a SHA-256 per request: small and in parts"""
  import tempfile
  folder = storage.folder()
  for name, size in (('log.txt', 1000), ('series.jsonl', 20 * MIB)):
    data = os.urandom(size)
    with tempfile.NamedTemporaryFile() as f:
      f.write(data)
      f.flush()
      buckets.upload_file(storage.bucket, folder + name, f.name, checksum=True)
    assert buckets.head(storage.bucket, folder + name)['ContentLength'] == size
    assert storage.content(folder + name) == data
  try:
    buckets.head(storage.bucket, folder + 'nothing')
    raise AssertionError("found a missing file")
  except buckets.BucketError as e:
    assert e.reason == 'not_found', f"a missing file: {e.reason}: {e}"
  return 'also in parts'


def copies(storage: Storage) -> str:
  """Exports copy files inside the storage"""
  folder, data = storage.folder(), os.urandom(1000)
  source = folder + 'été 100%+#1.bin'
  signed = buckets.sign_upload(storage.bucket, source, len(data), sha(data))
  assert put(signed['url'], data, signed['headers']).status_code == 200
  storage.s3.copy({"Bucket": BUCKET, "Key": source}, BUCKET, folder + 'copy.bin')
  assert storage.content(folder + 'copy.bin') == data
  return ''


def many_files(storage: Storage) -> str:
  """A run of 1010 files: listed over several pages, measured, deleted; its neighbour's files stay"""
  from concurrent.futures import ThreadPoolExecutor
  folder = storage.folder()
  neighbour = folder.rstrip('/') + '-2/kept.txt'
  storage.s3.put_object(Bucket=BUCKET, Key=neighbour, Body=b'kept')
  started = time.time()
  with ThreadPoolExecutor(16) as pool:
    list(pool.map(lambda i: storage.s3.put_object(Bucket=BUCKET, Key=f'{folder}frames/{i:05}.txt', Body=b'12345'), range(1010)))
  sent = time.time() - started
  assert buckets.usage(storage.bucket, folder) == {"files": 1010, "bytes": 5050}
  folders = [o['prefix'] for o in buckets.list_objects(storage.bucket, folder, delimiter='/') if 'prefix' in o]
  assert folders == [folder + 'frames/'], folders
  started = time.time()
  assert buckets.delete_prefix(storage.bucket, folder) == 1010
  assert buckets.usage(storage.bucket, folder) == {"files": 0, "bytes": 0}
  assert storage.content(neighbour) == b'kept'
  return f'sent in {sent:.1f} s, deleted in {time.time() - started:.1f} s'


def space_given_back(storage: Storage) -> str:
  """200 MiB of files that are deleted leave the disk"""
  provider, folder = storage.provider, storage.folder()
  if provider.collect is not None:
    provider.collect(provider)  # what the other checks deleted
  try:
    before = provider.disk()
  except NotImplementedError:
    raise NotApplicable("in memory")
  for i in range(10):
    storage.s3.put_object(Bucket=BUCKET, Key=f'{folder}{i}.bin', Body=os.urandom(20 * MIB))
  full = provider.disk()
  assert full - before > 150 * MIB, f"only {(full - before) // MIB} MiB more on disk: measuring the wrong folder?"
  buckets.delete_prefix(storage.bucket, folder)
  started = time.time()
  while True:
    if provider.collect is not None:
      provider.collect(provider)
    if (left := provider.disk() - before) <= 20 * MIB:
      break
    if time.time() - started > SPACE_SECONDS:
      raise Differs(f"{max(0, left) // MIB} of {(full - before) // MIB} MiB still there after {SPACE_SECONDS} s")
    time.sleep(2)
  return f"{'when asked, ' if provider.collect else ''}in {time.time() - started:.0f} s"


# ---- Credentials
def least_privilege(storage: Storage) -> str:
  """Credentials with the policy the form shows do all of the above, in their folder and nowhere else"""
  provider = storage.provider
  if provider.limited is None:
    raise NotApplicable(provider.no_limited)
  policy = buckets.iam_policy(storage.bucket.options, ('runs',))
  key, secret = provider.limited(provider, policy)
  limited = Storage.of(provider, access_key=key, secret=secret)
  deadline = time.time() + 20
  while True:  # some servers apply policies after a few seconds
    result = buckets.check(limited.bucket.options, secret, ('runs',))
    if result['ok'] or time.time() > deadline:
      break
    time.sleep(1)
  failed = [f"{s['label']}: {s['error']} ({s['hint']})" for s in result['steps'] if not s['ok']]
  assert not failed, failed[0]
  limited.s3.list_multipart_uploads(Bucket=BUCKET, Prefix=limited.folder())
  outside = 'someone-else/secret.txt'
  storage.s3.put_object(Bucket=BUCKET, Key=outside, Body=b'theirs')
  allowed = []
  for what, call in (("read", lambda: limited.s3.get_object(Bucket=BUCKET, Key=outside)), ("write", lambda: limited.s3.put_object(Bucket=BUCKET, Key=outside, Body=b'')),
                     ("delete", lambda: limited.s3.delete_object(Bucket=BUCKET, Key=outside)), ("list", lambda: limited.s3.list_objects_v2(Bucket=BUCKET, Prefix='someone-else/')),
                     ("list all", lambda: limited.s3.list_objects_v2(Bucket=BUCKET))):
    try:
      call()
      allowed.append(what)
    except Exception as e:
      assert buckets.error_code(e) in ('AccessDenied', '403'), f"{what} outside: {buckets.describe(e)}"
  assert not allowed, f"outside of its folder it can {', '.join(allowed)}"
  return ''


def roles(storage: Storage) -> str:
  """The server assumes a role with the policies the form shows; with another project's external id, it can't"""
  provider = storage.provider
  if provider.roles_endpoint is None:
    raise NotApplicable("the form offers roles for Amazon S3 only")
  iam = provider.client(service='iam')
  iam.create_user(UserName='qaboard-server')
  iam.put_user_policy(UserName='qaboard-server', PolicyName='assume', PolicyDocument=json.dumps(
    {"Version": '2012-10-17', "Statement": [{"Effect": 'Allow', "Action": 'sts:AssumeRole', "Resource": '*'}]}))
  key = iam.create_access_key(UserName='qaboard-server')['AccessKey']
  # the server's own identity, and this server in AWS's place
  ours = {'AWS_ACCESS_KEY_ID': key['AccessKeyId'], 'AWS_SECRET_ACCESS_KEY': key['SecretAccessKey'],
          'AWS_ENDPOINT_URL_STS': provider.roles_endpoint, 'AWS_ENDPOINT_URL_S3': provider.endpoint}
  before = {name: os.environ.get(name) for name in ours}
  os.environ.update(ours)
  buckets._identity['expires'] = 0.0
  try:
    identity = buckets.server_identity()
    assert identity and identity.endswith(':user/qaboard-server'), f"the server's identity: {identity}"
    body = {"provider": 'aws', "bucket": BUCKET, "prefix": FOLDER, "region": provider.region, "addressing": 'path', "credentials": 'role',
            "role_arn": 'arn:aws:iam::000000000000:role/qaboard'}
    options = buckets.clean_options(body, scope='realworld/ours')
    iam.create_role(RoleName='qaboard', AssumeRolePolicyDocument=json.dumps(buckets.trust_policy(options, identity)))
    iam.put_role_policy(RoleName='qaboard', PolicyName='qaboard', PolicyDocument=json.dumps(buckets.iam_policy(options, ('runs',))))
    result = buckets.check(options, None, ('runs',))
    failed = [f"{s['label']}: {s['error']}" for s in result['steps'] if not s['ok']]
    assert not failed, failed[0]
    theirs = buckets.check(buckets.clean_options(body, scope='realworld/theirs'), None, ('runs',))
    assert not theirs['ok'] and theirs['steps'][0]['id'] == 'connect', "another project's external id was accepted"
    return "another project's external id: " + theirs['steps'][0]['error'].split(': ')[1]
  finally:
    for name, value in before.items():
      os.environ.pop(name) if value is None else os.environ.update({name: value})
    buckets._identity['expires'] = 0.0


@contextlib.contextmanager
def resolving(domain: str):
  """`domain` and the names under it are this machine, as a wildcard DNS record would say"""
  real = socket.getaddrinfo
  def getaddrinfo(host, *args, **kwargs):
    name = host.decode() if isinstance(host, bytes) else host
    return real('127.0.0.1' if name and (name == domain or name.endswith('.' + domain)) else host, *args, **kwargs)
  socket.getaddrinfo = getaddrinfo
  try:
    yield
  finally:
    socket.getaddrinfo = real


def virtual_hosts(storage: Storage) -> str:
  """Addressing `virtual`: the bucket's name is in the host"""
  provider = storage.provider
  if provider.domain is None:
    raise NotApplicable("not set up here")
  endpoint = f'http://{provider.domain}:{provider.port}'
  os.environ['QABOARD_BUCKET_ENDPOINTS'] = f"{os.environ.get('QABOARD_BUCKET_ENDPOINTS', '')} {endpoint}"
  with resolving(provider.domain):
    virtual = Storage.of(provider, endpoint=endpoint, addressing='virtual')
    url = buckets.sign_download(virtual.bucket, 'x')
    assert urlsplit(url).hostname == f'{BUCKET}.{provider.domain}', url
    connection_test(virtual)
    upload(virtual)
    other_size(virtual)
    in_parts(virtual)
  return ''


CHECKS: List[tuple] = [
  ('connection-test', "Admin → Storage → Test passes", connection_test),
  ('wrong-settings', "Test says what is wrong: secret, key, region, bucket", wrong_settings),
  ('upload', "A file, with a signed URL", upload),
  ('other-size', "Hostile: another size than signed", other_size),
  ('wrong-content', "Hostile: other bytes than the SHA-256", wrong_content),
  ('changed-checksum', "Hostile: the checksum changed or left out", changed_checksum),
  ('other-key', "Hostile: another key", other_key),
  ('other-method', "Hostile: another method", other_method),
  ('expired', "Hostile: an expired URL", expired),
  ('downloads', "Downloads: types, names, Range", downloads),
  ('head', "HEAD, with and without Range", head),
  ('names', "Accents, %, #, ? in names", names),
  ('backslash', "A backslash in a name", backslash),
  ('in-parts', "A file in parts", in_parts),
  ('part-sizes', "Hostile: a part of another size, number, upload", part_of_other_size),
  ('bad-completions', "Hostile: missing or wrong parts", bad_completions),
  ('small-parts', "Parts under 5 MiB", small_parts),
  ('completed-twice', "Completing twice", completed_twice),
  ('uploads-key', "Hostile: an upload under another key", other_uploads_key),
  ('unfinished', "Unfinished uploads: listed, dropped", unfinished_uploads),
  ('many-parts', "130 MiB, and part number 10,000", many_parts),
  ('server-sends', "Files the server sends (checksums)", server_sends),
  ('copies', "Copies inside the storage (exports)", copies),
  ('many-files', "1010 files: listed, deleted", many_files),
  ('space', "Space given back after deleting", space_given_back),
  ('policy', "Credentials with the form's policy only", least_privilege),
  ('roles', "A role, with an external id", roles),
  ('virtual-hosts', "Virtual-host addressing", virtual_hosts),
]


def run_all(checks: List[tuple], provider: Provider, say: Callable[[str], None] = print, needed: tuple = ()) -> dict:
  """
  Runs [(id, label, function)]: {id: {"result": "pass" | "fail" | "differs" | "n/a", "label", "detail", "seconds"}}. When
  one of `needed` fails, the next ones aren't tried. A difference we don't know yet, or that is gone, is a failure
  """
  results = {}
  for id_, label, check in checks:
    started = time.time()
    try:
      detail, result = check() or '', 'pass'
      # (when space comes back depends on when we look)
      if id_ in provider.differs and id_ != 'space':
        detail, result = f"it doesn't differ anymore ({provider.differs[id_]}): update providers.py and the docs", 'fail'
    except NotApplicable as e:
      detail, result = str(e), 'n/a'
    except Differs as e:
      known = provider.differs.get(id_)
      detail, result = f"{known} ({e})" if known else str(e), 'differs' if known else 'fail'
    except AssertionError as e:
      detail, result = str(e), 'fail'
    except Exception as e:
      detail, result = str(e) if isinstance(e, buckets.BucketError) else buckets.describe(e), 'fail'
    results[id_] = {"result": result, "label": label, "detail": detail[:1500], "seconds": round(time.time() - started, 1)}
    say(f"  {provider.name:10} {MARKS[result]} {label}{': ' + detail[:1000] if detail else ''}")
    if result == 'fail' and id_ in needed:
      break
  return results


MARKS = {'pass': '✓', 'n/a': '–', 'fail': '✗', 'differs': '≠'}


def run(provider: Provider, only: Optional[List[str]] = None, say: Callable[[str], None] = print) -> dict:
  storage = Storage.of(provider)
  return run_all([(id_, label, lambda check=check: check(storage)) for id_, label, check in CHECKS if not only or id_ in only], provider, say)

