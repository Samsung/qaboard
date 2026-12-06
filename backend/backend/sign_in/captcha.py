"""
A captcha on the sign-up form (`auth.captcha`): Cloudflare Turnstile, hCaptcha or Google's reCAPTCHA v2. The three
work the same way: the page renders the provider's widget with the site key, sends its answer (`captcha`), and we ask
the provider's siteverify endpoint with the secret key whether it's valid. Answers are good once.

Off unless a provider and both keys are set (Admin → Overview says when one is missing). When the provider can't be
reached, sign-ups are refused: bots would wait for that.
"""
import logging
from typing import Optional

import requests

from ..settings import setting

logger = logging.getLogger(__name__)


PROVIDERS = {
  "turnstile": {
    "name": "Cloudflare Turnstile",
    "script": 'https://challenges.cloudflare.com/turnstile/v0/api.js',
    "verify": 'https://challenges.cloudflare.com/turnstile/v0/siteverify',
  },
  "hcaptcha": {
    "name": "hCaptcha",
    "script": 'https://js.hcaptcha.com/1/api.js',
    "verify": 'https://api.hcaptcha.com/siteverify',
  },
  "recaptcha": {
    "name": "reCAPTCHA",
    "script": 'https://www.google.com/recaptcha/api.js',
    "verify": 'https://www.google.com/recaptcha/api/siteverify',
  },
}
TIMEOUT = 10


class CaptchaError(Exception):
  def __init__(self, reason: str, message: str):
    super().__init__(message)
    self.reason = reason
    self.message = message


def provider() -> Optional[str]:
  """The captcha in use, or None"""
  name = setting('auth.captcha')
  if name not in PROVIDERS or not setting('auth.captcha_site_key') or not setting('auth.captcha_secret_key'):
    return None
  return name


def misconfigured() -> bool:
  """A provider without its keys: sign-ups aren't checked"""
  return setting('auth.captcha') in PROVIDERS and provider() is None


def public() -> Optional[dict]:
  """What the sign-up page needs to show the widget"""
  name = provider()
  if name is None:
    return None
  return {"provider": name, "site_key": setting('auth.captcha_site_key'), "script": PROVIDERS[name]['script']}


def verify(answer: Optional[str], ip: Optional[str] = None):
  """Raises CaptchaError unless the provider says the answer is valid. Does nothing when the captcha is off."""
  name = provider()
  if name is None:
    return
  if not answer or not isinstance(answer, str) or len(answer) > 4096:
    raise CaptchaError('captcha_required', "Answer the captcha first.")
  data = {"secret": setting('auth.captcha_secret_key'), "response": answer}
  if ip:
    data["remoteip"] = ip
  try:
    response = requests.post(PROVIDERS[name]['verify'], data=data, timeout=TIMEOUT)
    result = response.json()
  except Exception as e:
    logger.warning("Could not check a captcha with %s: %s", PROVIDERS[name]['name'], type(e).__name__)
    raise CaptchaError('captcha_unavailable', "Could not check the captcha: try again in a moment.")
  if not isinstance(result, dict) or result.get('success') is not True:
    codes = result.get('error-codes') if isinstance(result, dict) else None
    # the server's keys are wrong: the admins need to know, users can't do anything about it
    if isinstance(codes, list) and any(c in ('invalid-input-secret', 'missing-input-secret', 'sitekey-secret-mismatch') for c in codes):
      logger.error("%s refused the captcha's secret key: %s", PROVIDERS[name]['name'], codes)
    raise CaptchaError('captcha_failed', "The captcha wasn't solved, or it expired: try it again.")
