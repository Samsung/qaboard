"""
POST /api/v1/feedback: what people tell the admins from the web app's Feedback button (backend/feedback.py).
"""
from flask import request, jsonify, g

from backend.flask_app import app
from backend.database import db_session
from .auth import login_required
from .. import feedback


@app.route('/api/v1/feedback', methods=['POST'])
@app.route('/api/v1/feedback/', methods=['POST'])
@login_required
def send_feedback():
  user = g.actor.user
  if feedback.sent_recently(user) >= feedback.MAX_PER_HOUR:
    response = jsonify({"error": "That's a lot of feedback in an hour: thank you! Wait a bit before you send more, or write to the admins.",
                        "reason": "rate_limited", "limit": feedback.MAX_PER_HOUR, "per": "hour"})
    response.headers['Retry-After'] = '600'
    return response, 429
  try:
    # audited there: the notifications tell the admins
    event = feedback.send(user, request.get_json(silent=True))
  except feedback.FeedbackError as e:
    return jsonify({"error": str(e)}), 400
  db_session.commit()
  return jsonify({"sent": True, "contact": event.meta.get("contact", False) and bool(user.email)})
