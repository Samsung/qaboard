"""
CI workflows that run a project's batches when no agent of its own is online (backend/agent_dispatch.py,
docs/design/batch-agents.md): one per project or folder, set by its owners.
"""
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey

from backend import clock
from backend.models import Base


class AgentDispatch(Base):
  __tablename__ = 'agent_dispatches'

  id = Column(Integer, primary_key=True)
  # a project, or a folder of projects: like the agents' service accounts
  project = Column(String(), nullable=False, unique=True)
  provider = Column(String(), nullable=False, default='github')
  # the git host's web URL (https://github.com): github.com, or a GitHub host the admins configured
  host = Column(String(), nullable=False)
  repo = Column(String(), nullable=False)
  workflow = Column(String(), nullable=False)
  ref = Column(String(), nullable=False)
  # a token of the project's for the host, that starts the workflow. None: the server's own token for that host.
  secret_encrypted = Column(Text(), nullable=True)
  created_by_id = Column(Integer, ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
  created_at = Column(DateTime, nullable=False, default=clock.utcnow)
  updated_at = Column(DateTime, nullable=False, default=clock.utcnow)
  # the last time we started it, and what the host answered, for people
  dispatched_at = Column(DateTime, nullable=True)
  last_status = Column(Text(), nullable=True)
