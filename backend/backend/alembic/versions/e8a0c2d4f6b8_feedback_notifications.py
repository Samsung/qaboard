"""Feedback from the web app (backend/feedback.py) is emailed to the admins: servers whose admins saved notification
rules get the rule servers without saved rules have by default (backend/notifications/events.py FEEDBACK_RULE).

Added once: a rule with its id, or one that already picks feedback events, means the admins chose. They can change or
remove it in Admin → Settings → Notifications. Servers without saved rules have nothing to migrate. Downgrading
removes it: older versions refuse to save rules that pick events they don't know.

Revision ID: e8a0c2d4f6b8
Revises: d5a7c9e1f3b4
Create Date: 2026-12-06 12:00:00.000000
"""
import json

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e8a0c2d4f6b8'
down_revision = 'd5a7c9e1f3b4'
branch_labels = None
depends_on = None

RULES_KEY = 'notifications.rules'

# as backend/notifications/events.py FEEDBACK_RULE: migrations don't import the app
FEEDBACK_RULE = {"id": 'default-feedback', "name": "Feedback", "events": ['feedback.*'],
                 "channel": 'email', "emails": ['admins'], "chat_ids": [], "bot_token": None, "url": None, "bearer_token": None, "enabled": True}


def with_feedback(rules):
  """The rules, with the feedback rule unless they have it or already pick feedback. None: nothing to change."""
  if not isinstance(rules, list):
    return None
  for rule in rules:
    if not isinstance(rule, dict):
      continue
    if rule.get('id') == FEEDBACK_RULE['id'] or any(str(e).startswith('feedback.') for e in rule.get('events') or []):
      return None
  # a name the admin form shows once: rules are listed, and edited, by name
  names = {rule.get('name') for rule in rules if isinstance(rule, dict)}
  name = FEEDBACK_RULE['name'] if FEEDBACK_RULE['name'] not in names else "Feedback from the web app"
  return [*rules, {**FEEDBACK_RULE, "name": name}]


def saved_rules(bind):
  if not sa.inspect(bind).has_table('settings'):
    return None
  return bind.execute(sa.text("SELECT value FROM settings WHERE key = :key"), {"key": RULES_KEY}).first()


def save(bind, row, rules):
  bind.execute(sa.text("UPDATE settings SET value = CAST(:value AS jsonb), updated_at = now() at time zone 'utc' WHERE key = :key"),
               {"key": RULES_KEY, "value": json.dumps({**(row.value or {}), "value": rules})})


def upgrade():
  bind = op.get_bind()
  row = saved_rules(bind)
  if row is None:
    # the default rules apply, feedback's included
    return
  rules = with_feedback((row.value or {}).get('value'))
  if rules is not None:
    save(bind, row, rules)


def downgrade():
  # older versions refuse to save rules with events they don't know (feedback.*): the rule we added goes
  bind = op.get_bind()
  row = saved_rules(bind)
  rules = (row.value or {}).get('value') if row is not None else None
  if isinstance(rules, list) and any(isinstance(r, dict) and r.get('id') == FEEDBACK_RULE['id'] for r in rules):
    save(bind, row, [r for r in rules if not (isinstance(r, dict) and r.get('id') == FEEDBACK_RULE['id'])])
