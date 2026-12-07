"""
Limits on new accounts, for servers open to sign-up (Admin → Settings → Sign-in). All off by default:
- auth.signups_per_day: the new accounts per day (UTC) that get in without an admin, whatever the sign-in method:
  local sign-up, and the first sign-in with OpenID Connect, GitHub, SAML or LDAP. Beyond, new accounts wait for an
  admin, as with auth.access_policy "approval" (`hold`): people aren't turned away, the admins are told (the
  notification access_request.to_admins) and approve them in Admin → Users. Accounts that wait for an admin anyway
  (the access policy, the limit already reached) aren't counted, nor those admins create (Admin → Users,
  `qaboard-admin`). Local sign-ups that confirm their email count when they confirm it: before, they can't sign in.
- auth.signups_per_address_per_day: local sign-ups per client address and day (UTC). Beyond, refused with 429
  rate_limited and Retry-After (the seconds to the next day). The address is audit.client_ip's: behind proxies that
  add X-Forwarded-For (a Kubernetes ingress, a load balancer), set QABOARD_TRUSTED_PROXY_HOPS, else every sign-up has
  the proxy's address and shares one count. Sign-in providers aren't limited by address: they vouch for their accounts,
  and the people of an office share an address.
- auth.blocked_email_domains: emails at these domains, or their subdomains, can't sign up, nor get an account from a
  sign-in provider. Accounts that exist keep signing in. Local sign-ups that don't confirm their email
  (auth.signup_verify_email) can leave the email out or type another: the list matters with confirmed emails.

Counted with limits.count: in Redis, shared by the server's processes; without Redis each process counts its own,
and the limits are looser (times the number of processes).
"""
import logging
from typing import Optional

from .. import limits
from ..settings import setting

logger = logging.getLogger(__name__)

# the counters' names in limits.count
DAILY = 'signups'
PER_ADDRESS = 'signups_by_address'
REFUSED = 'signups_refused'

# The same answer whatever the domain: the list isn't revealed
BLOCKED_MESSAGE = "This server doesn't accept new accounts with this email. Use another email, or ask an admin."
# signing in with a directory (LDAP), whose email people don't choose
DIRECTORY_BLOCKED_MESSAGE = "This server doesn't accept new accounts with your email. Ask an admin."


def email_domain(email) -> Optional[str]:
  if not isinstance(email, str) or '@' not in email:
    return None
  domain = email.rsplit('@', 1)[1].strip().lower().rstrip('.')
  return domain or None


def blocked_domains() -> list:
  """auth.blocked_email_domains, normalized: example.com for "@Example.com", ".example.com" or "*.example.com" """
  found = []
  for entry in setting('auth.blocked_email_domains') or []:
    domain = str(entry).strip().lower().lstrip('*').lstrip('@').strip('.')
    if domain and domain not in found:
      found.append(domain)
  return found


def is_blocked(email) -> bool:
  """Whether the email is at a blocked domain, or a subdomain of one"""
  domain = email_domain(email)
  if domain is None:
    return False
  return any(domain == blocked or domain.endswith('.' + blocked) for blocked in blocked_domains())


def _address(address) -> str:
  return address or 'unknown'


def address_refusal(address):
  """
  None, or the 429 response when this address created auth.signups_per_address_per_day local accounts today.
  Doesn't count: `count_address` does once the account exists, so that typos (a name taken...) don't use the limit.
  """
  limit = setting('auth.signups_per_address_per_day')
  if not limit or limits.count(PER_ADDRESS, _address(address), add=0) < limit:
    return None
  from flask import jsonify
  retry_after = limits.seconds_to_tomorrow()
  response = jsonify({
    "error": "Too many accounts were created from your network today. Try again tomorrow, or ask an admin.",
    "reason": limits.REASON, "limit": limit, "per": "day", "retry_after": retry_after,
  })
  response.headers['Retry-After'] = str(retry_after)
  return response, 429


def count_address(address):
  """Counts a local account created from this address"""
  if setting('auth.signups_per_address_per_day'):
    limits.count(PER_ADDRESS, _address(address))


def first_refusal_today(reason: str, address) -> bool:
  """Whether this is the first refusal of this kind for this address today: those are audited, not each retry"""
  return limits.count(REFUSED, f"{reason}:{_address(address)}") == 1


def hold(user, provider: str) -> bool:
  """
  Counts a new account that the access policy lets in, and makes it wait for an admin (status pending) when there
  were auth.signups_per_day today already: audited (auth.signup_held). Whether it waits. Doesn't commit.
  """
  limit = setting('auth.signups_per_day')
  if not limit or user.status != 'active':
    return False
  if limits.count(DAILY, 'server') <= limit:
    return False
  from ..audit import audit
  user.status = 'pending'
  audit('auth.signup_held', 'user', user.id, user.user_name, user=user, meta={"provider": provider, "limit": limit})
  logger.info("%s waits for an admin: there were %s new accounts today (auth.signups_per_day)", user.user_name, limit)
  return True
