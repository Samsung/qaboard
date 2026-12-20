"""Notifications (backend/notifications/events.py): the access requests webhook becomes a rule, and first sign-ins are told apart

- settings: a saved `auth.access_request_webhook` (removed) becomes a webhook rule of `notifications.rules`, next to the
  default rule (the admins emailed about the requests they decide). The URL stays as it was stored (encrypted).
- users.last_login_at: set for the accounts that signed in before it was recorded, so that their next sign-in isn't
  notified as their first (auth.first_login): from their identities, sessions and sign-in events, else their creation
  for the accounts older than the audit log (it started with last_login_at). Accounts created since, that never
  signed in, keep none.

Revision ID: c5e7a9b1d3f4
Revises: b4d6f8a0c2e5
Create Date: 2026-12-05 18:00:00.000000
"""
import json
import uuid

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c5e7a9b1d3f4'
down_revision = 'b4d6f8a0c2e5'
branch_labels = None
depends_on = None

OLD_KEY = 'auth.access_request_webhook'
RULES_KEY = 'notifications.rules'

# as backend/notifications/events.py DEFAULT_RULES: migrations don't import the app
DEFAULT_RULE = {"id": 'default-requests', "name": "Requests for the admins", "events": ['access_request.to_admins', 'quota_request.to_admins'],
                "channel": 'email', "emails": ['admins'], "chat_ids": [], "bot_token": None, "url": None, "bearer_token": None, "enabled": True}


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def has_column(table, column):
  inspector = sa.inspect(op.get_bind())
  return inspector.has_table(table) and any(c['name'] == column for c in inspector.get_columns(table))


def move_webhook(bind):
  if not has_table('settings'):
    return
  old = bind.execute(sa.text("SELECT value, updated_by_id FROM settings WHERE key = :key"), {"key": OLD_KEY}).first()
  if old is None:
    return
  url = (old.value or {}).get('value')
  if url:
    current = bind.execute(sa.text("SELECT value FROM settings WHERE key = :key"), {"key": RULES_KEY}).first()
    rules = (current.value or {}).get('value') if current is not None else None
    if not isinstance(rules, list):
      rules = [DEFAULT_RULE]
    rules = [*rules, {"id": uuid.uuid4().hex[:12], "name": "Access requests webhook", "events": ['access_request.to_admins'],
                      "channel": 'webhook', "url": url, "bearer_token": None, "emails": [], "chat_ids": [], "bot_token": None, "enabled": True}]
    bind.execute(sa.text("""
      INSERT INTO settings (key, value, updated_by_id, updated_at) VALUES (:key, CAST(:value AS jsonb), :by, now() at time zone 'utc')
      ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at
    """), {"key": RULES_KEY, "value": json.dumps({"value": rules}), "by": old.updated_by_id})
  bind.execute(sa.text("DELETE FROM settings WHERE key = :key"), {"key": OLD_KEY})


def backfill_last_logins(bind):
  if not has_column('users', 'last_login_at'):
    return
  if has_table('user_identities'):
    bind.execute(sa.text("""
      UPDATE users u SET last_login_at = i.last_login_at
      FROM (SELECT user_id, max(last_login_at) AS last_login_at FROM user_identities GROUP BY 1) i
      WHERE u.id = i.user_id AND u.last_login_at IS NULL AND i.last_login_at IS NOT NULL
    """))
  if has_table('user_sessions'):
    bind.execute(sa.text("""
      UPDATE users u SET last_login_at = s.created_at
      FROM (SELECT user_id, max(created_at) AS created_at FROM user_sessions GROUP BY 1) s
      WHERE u.id = s.user_id AND u.last_login_at IS NULL
    """))
  if has_table('audit_events'):
    bind.execute(sa.text("""
      UPDATE users u SET last_login_at = a.created_at
      FROM (SELECT actor_user_id, max(created_at) AS created_at FROM audit_events WHERE action = 'auth.login' GROUP BY 1) a
      WHERE u.id = a.actor_user_id AND u.last_login_at IS NULL
    """))
    # older than the audit log, that came with last_login_at: they signed in before it was recorded
    bind.execute(sa.text("""
      UPDATE users SET last_login_at = created_date
      WHERE last_login_at IS NULL AND kind = 'human'
      AND created_date < coalesce((SELECT min(created_at) FROM audit_events), now() at time zone 'utc')
    """))


def upgrade():
  bind = op.get_bind()
  move_webhook(bind)
  backfill_last_logins(bind)


def downgrade():
  # the webhook rule stays in notifications.rules: older versions ignore it. The sign-ins can't be told apart again.
  pass
