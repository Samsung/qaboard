"""
The Flask app and its configuration: the key that signs sessions, their cookies, the hosts it answers to.

On its own so that routes import it without the other routes: backend/__init__.py registers the hooks and imports them.
"""
import os

from flask import Flask

from .public_ids import RefConverter

# named after the package, like when it was made there: its logger, its folder
app = Flask('backend')
# <ref:output_id>: an integer id or a public id (backend/public_ids.py)
app.url_map.converters['ref'] = RefConverter

# This key will be used to sign session cookies
# To generate a key: python -c 'import os; print(os.urandom(16))'
def _secret_key():
    """
    Anyone knowing the key can forge sessions and log in as anyone, so we never use a hardcoded default.
    If $SECRET_KEY is not set, we generate a key once and save it, so sessions survive restarts.
    """
    if os.environ.get('SECRET_KEY'):
        return os.environ['SECRET_KEY']
    import secrets
    from .config import qaboard_data_dir
    key_path = qaboard_data_dir / 'secret_key'
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    import time
    for _ in range(50): # another worker may be writing it
        key = key_path.read_text().strip()
        if key:
            return key
        time.sleep(0.1)
    raise RuntimeError(f"Empty {key_path}")
app.secret_key = _secret_key()

# Session cookies: not readable by scripts, not sent by other websites' forms, and only over HTTPS when we're served over HTTPS
_secure_cookies = os.environ.get('QABOARD_COOKIE_SECURE', '').strip().lower() in ('1', 'true', 'yes', 'on') or os.environ.get('QABOARD_URL', '').startswith('https://')
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=_secure_cookies,
    REMEMBER_COOKIE_HTTPONLY=True,
    REMEMBER_COOKIE_SAMESITE='Lax',
    REMEMBER_COOKIE_SECURE=_secure_cookies,
    # the session's row says when it really ends (backend/sign_in/sessions.py)
    PERMANENT_SESSION_LIFETIME=365 * 24 * 3600,
)
# The Host names the server answers to (others get a 400), e.g. against DNS rebinding when it listens on loopback
# (tests/scripts/dev.py). Comma-separated, a leading dot matches subdomains; not set: any Host. No bracketed IPv6 ([::1]):
# werkzeug never matches them.
_trusted_hosts = [h.strip() for h in os.environ.get('QABOARD_TRUSTED_HOSTS', '').split(',') if h.strip()]
if _trusted_hosts:
    app.config['TRUSTED_HOSTS'] = _trusted_hosts
