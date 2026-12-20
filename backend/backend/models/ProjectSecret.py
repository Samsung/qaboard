"""
Secrets a project's owners (or a folder's) keep in QA-Board for its integrations: a webhook's key, a Jenkins job's
trigger token (backend/project_secrets.py, docs/rfcs/project-integrations-and-secrets.md). Integrations name them
`${secrets.NAME}`; the server sends their value, only to the hosts listed, never back to the browser.
"""
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from backend import clock
from backend.models import Base


class ProjectSecret(Base):
  __tablename__ = 'project_secrets'
  __table_args__ = (UniqueConstraint('scope', 'name', name='project_secrets_scope_name'),)

  id = Column(Integer, primary_key=True)
  # a project, or a folder of projects: its projects use it, unless they have one of the same name
  scope = Column(String(), nullable=False, index=True)
  # UPPER_SNAKE, as integrations name it: ${secrets.NAME}
  name = Column(String(), nullable=False)
  # backend/encryption.py: never sent back, not even to admins
  value_encrypted = Column(Text(), nullable=False)
  # the exact hosts the value may be sent to: ["jenkins.example.com"]
  hosts = Column(JSONB(), nullable=False, default=list)
  note = Column(Text(), nullable=True)
  created_by_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at = Column(DateTime, nullable=False, default=clock.utcnow)
  updated_by_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  updated_at = Column(DateTime, nullable=False, default=clock.utcnow)
  last_used_at = Column(DateTime, nullable=True)
  last_used_by_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
