"""
The image server (Cantaloupe, services/cantaloupe/) reading the images that runs keep in their project's bucket.

Cantaloupe reads the server's storage itself (/repository/<path>). For a file that isn't there, its delegate script
(services/cantaloupe/delegates.rb) gives Cantaloupe a URL of ours: api/files.py `image_server_object` answers with a
redirect to a URL signed for that one file, which Cantaloupe follows. Those requests have no user: nginx already
checked who asks for the image on /iiif/ (snippets/qaboard-iiif-auth.conf).

So they carry a signature instead: HMAC-SHA256 of the path and an expiry, with a secret only the image server and the
backend know, $QABOARD_IMAGE_SERVER_SECRET. Not the secret itself: Cantaloupe logs what delegate methods return (at
TRACE), so what it logs reads one file for a few minutes, like the bucket's signed URLs. Without the secret, the
backend refuses these requests, and the image server reads the storage only, as before.
"""
import hashlib
import hmac
import logging
import os
import time
from typing import Optional

logger = logging.getLogger(__name__)

# A secret anyone could guess is no secret: shorter ones are ignored, with a warning (delegates.rb: the same)
MIN_SECRET_LENGTH = 16
# The delegate signs for 15 minutes (one image request: its chunks are read within it); we refuse longer ones
MAX_LIFETIME = 3600


def secret() -> Optional[str]:
  """$QABOARD_IMAGE_SERVER_SECRET, if it is set and long enough"""
  value = (os.environ.get('QABOARD_IMAGE_SERVER_SECRET') or '').strip()
  if not value:
    return None
  if len(value) < MIN_SECRET_LENGTH:
    logger.warning("QABOARD_IMAGE_SERVER_SECRET is ignored: it must have at least %d characters", MIN_SECRET_LENGTH)
    return None
  return value


def signature(key: str, path: str, expires: int) -> str:
  """What delegates.rb `signature` computes"""
  message = f"qaboard-image-server\n{expires}\n{path}".encode()
  return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def sign(path: str, lifetime: int = 900, now: Optional[float] = None) -> Optional[dict]:
  """The query of a request for `path`, as the image server makes it (for tests). None without a secret"""
  key = secret()
  if key is None:
    return None
  expires = int(now if now is not None else time.time()) + lifetime
  return {"path": path, "expires": str(expires), "signature": signature(key, path, expires)}


def verify(path: str, expires: Optional[str], given: Optional[str], now: Optional[float] = None) -> bool:
  """Whether the image server signed this request for `path`, and it hasn't expired"""
  key = secret()
  if key is None or not expires or not given:
    return False
  try:
    expires_at = int(expires)
  except ValueError:
    return False
  now = now if now is not None else time.time()
  if not now <= expires_at <= now + MAX_LIFETIME:
    return False
  return hmac.compare_digest(given.encode(), signature(key, path, expires_at).encode())
