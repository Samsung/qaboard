"""
Tests for the feedback people send from the web app (backend/feedback.py, api/feedback.py), how the admins are told
(backend/notifications/events.py), and the migration that adds the rule to servers with saved rules.
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import g

from backend import feedback, settings
from backend.notifications import events


def test_clean_keeps_what_it_knows():
  meta = feedback.clean({
    "kind": 'problem', "message": "  The diff is empty\nwhen I pick a milestone  ", "page": '/isp/denoiser/commit/abc?filter=night',
    "project": 'isp/denoiser',
    "context": {"title": "abc · isp/denoiser", "version": "v1.2", "viewport": "1440×900 @2x", "theme": 'dark', "cookies": "nope",
                "errors": [{"message": "TypeError: x is undefined", "at": "2026-12-06T10:00:00Z"}, {"message": ""}, "junk"]},
  })
  assert meta == {
    "kind": 'problem', "message": "The diff is empty\nwhen I pick a milestone", "contact": True,
    "page": '/isp/denoiser/commit/abc?filter=night', "project": 'isp/denoiser',
    "context": {"title": "abc · isp/denoiser", "version": "v1.2", "viewport": "1440×900 @2x", "theme": 'dark',
                "errors": [{"message": "TypeError: x is undefined", "at": "2026-12-06T10:00:00Z"}]},
  }
  assert feedback.clean({"message": "hi", "contact": False}) == {"kind": 'other', "message": "hi", "contact": False}


@pytest.mark.parametrize("page", ['https://evil.example.com/x', '//evil.example.com/x', '/\\evil.example.com', 'relative', 42, None])
def test_pages_stay_on_this_server(page):
  assert 'page' not in feedback.clean({"message": "hi", "page": page})


@pytest.mark.parametrize("body, error", [
  (None, "Send JSON"),
  ({"message": "  "}, "Write a few words"),
  ({"message": "hi", "kind": 'rant'}, "kind is one of problem, idea, other"),
  ({"message": "x" * (feedback.MAX_MESSAGE + 1)}, "Keep it under"),
])
def test_clean_refuses(body, error):
  with pytest.raises(feedback.FeedbackError, match=error):
    feedback.clean(body)


@pytest.fixture
def recorded(monkeypatch):
  import backend.audit
  calls = []
  def audit(action, target_type=None, target_id=None, target_label=None, project_id=None, meta=None, **kwargs):
    calls.append(dict(action=action, target_type=target_type, target_id=target_id, target_label=target_label, project_id=project_id, meta=meta))
    return SimpleNamespace(meta=meta)
  monkeypatch.setattr(backend.audit, 'audit', audit)
  return calls


def user(**kwargs):
  return SimpleNamespace(**{"id": 7, "user_name": 'jdoe', "full_name": 'Jane Doe', "email": 'jane@example.com', **kwargs})


def test_the_endpoint(dummy_app, monkeypatch, recorded):
  from backend.api import feedback as api
  monkeypatch.setattr(api.feedback, 'sent_recently', lambda u: 0)
  with dummy_app.test_request_context('/api/v1/feedback', method='POST', json={"kind": 'idea', "message": "Dark mode for the PDF export", "project": 'isp/denoiser'}):
    g.actor = SimpleNamespace(user=user())
    response = api.send_feedback()
    assert response.get_json() == {"sent": True, "contact": True}
  [event] = recorded
  assert event['action'] == 'feedback.send' and event['target_label'] == 'Jane Doe (jdoe)' and event['project_id'] == 'isp/denoiser'
  # the admins can answer by email
  assert event['meta']['email'] == 'jane@example.com'

  # who'd rather not be contacted: their email isn't in the event
  recorded.clear()
  with dummy_app.test_request_context('/api/v1/feedback', method='POST', json={"message": "Nice", "contact": False}):
    g.actor = SimpleNamespace(user=user())
    assert api.send_feedback().get_json() == {"sent": True, "contact": False}
  assert 'email' not in recorded[0]['meta']

  with dummy_app.test_request_context('/api/v1/feedback', method='POST', json={"message": ""}):
    g.actor = SimpleNamespace(user=user())
    response, status = api.send_feedback()
    assert status == 400 and "Write a few words" in response.get_json()['error']


def test_too_much_feedback(dummy_app, monkeypatch, recorded):
  from backend.api import feedback as api
  monkeypatch.setattr(api.feedback, 'sent_recently', lambda u: feedback.MAX_PER_HOUR)
  with dummy_app.test_request_context('/api/v1/feedback', method='POST', json={"message": "again"}):
    g.actor = SimpleNamespace(user=user())
    response, status = api.send_feedback()
  assert status == 429 and response.get_json()['reason'] == 'rate_limited' and response.headers['Retry-After']
  assert recorded == []


def feedback_event(**meta):
  return {
    "id": 1, "created_at": "2026-12-06T10:00:00Z", "actor_kind": 'user', "actor_user_id": 7, "actor_token_id": None,
    "actor_label": 'jdoe', "ip": None, "user_agent": "Mozilla/5.0 Firefox/140", "action": 'feedback.send', "target_type": 'user',
    "target_id": '7', "target_label": 'Jane Doe (jdoe)', "project_id": 'isp/denoiser', "changes": {},
    "meta": {"kind": 'problem', "message": "The diff is empty when I pick a milestone\nSteps: open a commit…", "contact": True,
             "email": 'jane@example.com', "page": '/isp/denoiser/commit/abc?filter=night',
             "context": {"version": "v1.2", "errors": [{"message": "TypeError: x is undefined", "at": "10:00:01"}]}, **meta},
  }


def test_feedback_events_by_kind():
  assert events.names_of(feedback_event()) == ['feedback.send', 'feedback.problem']
  assert events.names_of(feedback_event(kind='idea')) == ['feedback.send', 'feedback.idea']
  assert events.names_of(feedback_event(kind='other')) == ['feedback.send']
  events.check_rules([{"name": 'f', "events": ['feedback.*', 'feedback.problem']}])
  # by default, the admins are emailed, once per feedback, as what it is
  sent = [(r['name'], n) for r, n, _ in events.deliveries([feedback_event()], events.DEFAULT_RULES)]
  assert sent == [("Feedback", 'feedback.problem')]


def test_feedback_text(monkeypatch):
  monkeypatch.setattr(settings, 'app_name', lambda: 'QA-Board')
  text = events.text_of('feedback.problem', feedback_event())
  lines = text.splitlines()
  assert lines[0] == "[QA-Board] Reported a problem: The diff is empty when I pick a milestone"
  assert lines[1] == "From Jane Doe (jdoe) <jane@example.com>"
  assert "Project: isp/denoiser" in lines
  # the page they were on, on this server
  assert any(line.startswith("Page: http") and line.endswith('/isp/denoiser/commit/abc?filter=night') for line in lines)
  assert "Steps: open a commit…" in lines and "Version: v1.2" in lines and "Browser: Mozilla/5.0 Firefox/140" in lines
  assert "- TypeError: x is undefined (10:00:01)" in lines
  quiet = events.text_of('feedback.send', feedback_event(contact=False, email=None, kind='other', message="x" * 100))
  assert quiet.splitlines()[0] == f"[QA-Board] Sent feedback: {'x' * 70}…"
  assert quiet.splitlines()[1] == "From Jane Doe (jdoe), who would rather not be contacted"


def test_feedback_emails_answer_who_wrote(monkeypatch):
  from backend.notifications import mail
  sent = MagicMock()
  monkeypatch.setattr(mail, 'send_email', sent)
  configured = mail.email_settings({"QABOARD_SMTP_HOST": 'smtp', "QABOARD_EMAIL_DOMAIN": 'example.com'})
  monkeypatch.setattr(mail, 'email_settings', lambda: configured)
  monkeypatch.setattr(events, 'admin_emails', lambda: ['root@example.com'])
  monkeypatch.setattr(settings, 'app_name', lambda: 'QA-Board')
  events.send(events.FEEDBACK_RULE, 'feedback.problem', feedback_event())
  (to, subject, _, text), kwargs = sent.call_args
  assert to == 'root@example.com' and subject.startswith("[QA-Board] Reported a problem")
  assert kwargs['headers']['Reply-To'] == 'jane@example.com' and text.endswith("Reply to this email to answer them.")
  events.send(events.FEEDBACK_RULE, 'feedback.problem', feedback_event(contact=False, email=None))
  (_, _, _, text), kwargs = sent.call_args
  assert not kwargs['headers']['Reply-To'] and "Reply to" not in text


def test_a_reply_to_of_their_own():
  from backend.notifications import mail
  configured = mail.email_settings({"QABOARD_SMTP_HOST": 'smtp', "QABOARD_EMAIL_DOMAIN": 'example.com', "QABOARD_EMAIL_REPLY_TO": 'help@example.com'})
  message = mail.build_message('root@example.com', 'Hi', '<p>Hi</p>', 'Hi', configured, headers={'Reply-To': 'jane@example.com'})
  assert message.get_all('Reply-To') == ['jane@example.com']


def test_long_feedback_fits_in_telegram(monkeypatch):
  import requests
  post = MagicMock()
  post.return_value.ok = True
  monkeypatch.setattr(requests, 'post', post)
  monkeypatch.setattr(settings, 'app_name', lambda: 'QA-Board')
  rule = {**events.FEEDBACK_RULE, "channel": 'telegram', "chat_ids": ['42'], "bot_token": '1:a'}
  events.send(rule, 'feedback.problem', feedback_event(message="x" * feedback.MAX_MESSAGE))
  assert len(post.call_args.kwargs['json']['text']) == events.TELEGRAM_MAX


def load_migration(monkeypatch):
  import sys
  # conftest.py shields sqlalchemy: the rules' logic needs neither it nor alembic
  monkeypatch.setitem(sys.modules, 'alembic', SimpleNamespace(op=MagicMock()))
  path = Path(__file__).parents[1] / 'backend' / 'alembic' / 'versions' / 'e8a0c2d4f6b8_feedback_notifications.py'
  spec = importlib.util.spec_from_file_location('feedback_migration', path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


def test_the_migration_adds_the_rule_once(monkeypatch):
  migration = load_migration(monkeypatch)
  assert migration.FEEDBACK_RULE == events.FEEDBACK_RULE
  requests_rule = dict(events.DEFAULT_RULES[0])
  [_, added] = migration.with_feedback([requests_rule])
  assert added == events.FEEDBACK_RULE
  # already there, or the admins already pick feedback events
  assert migration.with_feedback([requests_rule, added]) is None
  assert migration.with_feedback([{"name": 'Bugs', "events": ['feedback.problem'], "channel": 'webhook'}]) is None
  # rules have unique names
  [_, renamed] = migration.with_feedback([{"name": 'Feedback', "events": ['project.create']}])
  assert renamed['name'] == "Feedback from the web app"
  assert migration.with_feedback(None) is None
