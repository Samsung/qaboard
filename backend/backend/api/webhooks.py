"""
Here is the "write" part of the API, to signal more data is ready.
It includes the actual webhooks sent by git hosts (GitLab, GitHub...), as well as
API calls to update batches and outputs.
"""
import logging
import json

from flask import request, jsonify, g

from backend.flask_app import app
from backend.database import db_session
from ..models import CiCommit, Project
from ..models.Project import update_project, protected_ref_commits_cache
from ..git_hosts import git_hosts, committers, HOST_TYPES, UntrustedHost
from .auth import login_required, require_project_access, hidden_refusal
from ..audit import audit
from .. import deleted_batches

logger = logging.getLogger(__name__)


@app.route('/api/v1/commit/<path:project_id>/<commit_id>/batches', methods=['DELETE'])
@app.route('/api/v1/commit/<path:project_id>/<commit_id>/batches/', methods=['DELETE'])
@app.route('/api/v1/commit/<commit_id>/batches', methods=['DELETE'])
@app.route('/api/v1/commit/<commit_id>/batches/', methods=['DELETE'])
@login_required
def delete_commit(commit_id, project_id=None):
  """Deletes the batches of a commit, in one project or in all of them. Errors are 500s: they're not "not found"."""
  ci_commits = CiCommit.query.filter(CiCommit.hexsha == commit_id)
  if project_id:
    ci_commits = ci_commits.filter(CiCommit.project_id == project_id)
  ci_commits = ci_commits.all()
  if not project_id:
    # a commit's id is not a secret (it's in git): without a project, the projects the caller can't see are answered like
    # a commit they don't have, not with a refusal that names them
    visible = []
    for ci_commit in ci_commits:
      refused = hidden_refusal(ci_commit.project_id, False)
      if refused is None:
        visible.append(ci_commit)
      elif refused is not False:
        return refused
    ci_commits = visible
  if not ci_commits:
    return jsonify({"error": f"Cannot find the commit {commit_id}" + (f" in {project_id}" if project_id else "")}), 404
  # Checked for all the projects first: we delete everything or nothing
  # (projects of a monorepo share a clone: we read its references once)
  with protected_ref_commits_cache():
    for ci_commit in ci_commits:
      if forbidden := require_project_access(g.user, ci_commit.project_id):
        return forbidden
      if ci_commit.hexsha in ci_commit.project.protected_ref_commits:
        return jsonify({"error": f"This commit is protected in the qaboard.yaml of {ci_commit.project_id}: it's the reference branch's latest commit, or listed in project.milestones."}), 403
  kept = set()
  try:
    for ci_commit in ci_commits:
      logger.info("Deleting %s", ci_commit)
      # Batches that are milestones are kept
      milestone_batches = {m.batch or 'default' for m in ci_commit.project.milestones_on(ci_commit.hexsha)}
      for batch in ci_commit.batches:
        if batch.label in milestone_batches:
          logger.info("Keeping its milestone %s", batch)
          kept.add(batch.label)
          continue
        logger.debug("Deleting %s", batch)
        stop_status = batch.stop(db_session)
        if "error" in stop_status:
          db_session.rollback()
          return jsonify(stop_status), 500
        audit('batch.delete', 'batch', batch.id, batch.label, project_id=ci_commit.project_id, meta={"commit": ci_commit.hexsha})
        # lists still say people ran there (models/DeletedBatch.py)
        deleted = deleted_batches.snapshot(db_session, batch)
        batch.delete(session=db_session)
        deleted_batches.record(db_session, deleted, deleted_by=g.user.get('user_name'))
    db_session.commit()
  except Exception:
    db_session.rollback()
    raise
  return {"status": "OK", "kept": sorted(kept)}



# ==========================================
# Push webhooks from git hosts
# ==========================================
# When git hosts call us on every push, we update our local copy of the repository,
# the projects and their qaboard.yaml configuration, and learn about committers to show their avatars.
#
# Webhooks must prove they know their host's `webhook_secret` (default: QABOARD_WEBHOOK_SECRET),
# e.g. GitLab's "Secret token" or GitHub's "Secret". See git_hosts/__init__.py
# Anyone can call us: until we checked the secret, we only do cheap work (no parsing besides JSON).

def hosts_without_webhook_secret():
  """The git hosts that accept unauthenticated push webhooks: none once any host has a secret (see receive_push)"""
  if git_hosts.has_webhook_secrets():
    return []
  return [host.url for host in git_hosts]

if hosts_without_webhook_secret():
  logger.warning("Anyone who can reach the server can send push events to /webhook/<host>, as %s: set a webhook secret in Admin → Settings → Git hosts (or QABOARD_WEBHOOK_SECRET), and the same secret in the git hosts' webhooks.", ', '.join(hosts_without_webhook_secret()))


# GitHub caps push payloads at 25MB, and the other hosts send less: we never refuse a real push.
# Parsing is linear in the payload's size (keep it so: no regular expressions that backtrack).
MAX_WEBHOOK_SIZE = 25 * 1024 * 1024


def receive_push(host_type):
  host_class = HOST_TYPES[host_type]
  if git_hosts.errors:
    return jsonify({"error": "The server's git hosts settings are invalid: webhooks are refused until they are fixed. See the server's logs."}), 503
  if (request.content_length or 0) > MAX_WEBHOOK_SIZE:
    return jsonify({"error": "Payload too large"}), 413
  body = request.stream.read(MAX_WEBHOOK_SIZE + 1)
  if len(body) > MAX_WEBHOOK_SIZE:
    return jsonify({"error": "Payload too large"}), 413
  try:
    payload = json.loads(body)
    if not isinstance(payload, dict):
      raise ValueError("expected a JSON object")
    repo_url = host_class.repository_url(payload)
    is_push = host_class.is_push(payload, request.headers)
  except (ValueError, TypeError, AttributeError) as e:
    return jsonify({"error": f"Invalid webhook payload: {e}"}), 400

  # We check the secret of the host the repository is on
  host = git_hosts.find(repo_url, host_class.type) if isinstance(repo_url, str) and repo_url else None
  if not host and host_class.type == 'gitlab':
    # Like before git hosts were configurable: GitLab pushes are from GITLAB_HOST, maybe under another hostname
    host = git_hosts.of_type('gitlab')
  if not host:
    if not is_push: # e.g. GitHub's "ping" for organization webhooks
      return jsonify({"status": "ignored", "reason": "not a push event"})
    return jsonify({"error": f"Unknown git host for {repo_url}. Admins add it in Admin → Settings → Git hosts (or QABOARD_GIT_HOSTS)."}), 403
  if not host.webhook_secret and git_hosts.has_webhook_secrets():
    return jsonify({"error": f"Other git hosts have a webhook secret, but not {host.url}: set its webhook_secret in QABOARD_GIT_HOSTS."}), 401
  if not host_class.is_webhook_authentic(request.headers, body, host.webhook_secret):
    return jsonify({"error": "Invalid webhook secret"}), 401

  try:
    push = host_class.parse_push(payload, request.headers)
  except (KeyError, TypeError, ValueError, AttributeError, IndexError) as e:
    return jsonify({"error": f"Invalid {host_type} push webhook: {e!r}"}), 400
  if push is None:
    return jsonify({"status": "ignored", "reason": "not a push event"})
  repository = push['project'].get('path_with_namespace')
  logger.info("Push to %s on %s: %s %s", repository, host, push['ref'], push['checkout_sha'])
  existing_host = project_host(repository)
  if existing_host and (existing_host.type, existing_host.hostname) != (host.type, host.hostname):
    # Project ids are repository paths, they don't say on which host: a repository on another host would replace it
    return jsonify({"error": f"The project {repository} is a repository on {existing_host.url}, not on {host.url}."}), 409
  committers.remember(push['committers'], host_url=host.url)
  push['project'] = host.describe(push['project'])
  update_project(push, db_session)
  return jsonify({"status": "OK"})


def project_host(project_id):
  """The host of an existing project, if push events told us (the CLI doesn't)."""
  if not isinstance(project_id, str):
    return None
  project = Project.query.filter(Project.id == project_id).one_or_none()
  git = (project.data or {}).get('git') if project else None
  if not isinstance(git, dict) or not (git.get('host') or git.get('web_url')):
    return None
  try:
    return git_hosts.for_repo(git)
  except UntrustedHost:
    return None # its host is not configured anymore


@app.route('/webhook/gitlab', methods=['GET', 'POST'])
def gitlab_webhook():
  # https://docs.gitlab.com/ee/user/project/integrations/webhooks.html
  return receive_push('gitlab')


@app.route('/webhook/github', methods=['GET', 'POST'])
def github_webhook():
  # https://docs.github.com/en/webhooks/webhook-events-and-payloads#push
  return receive_push('github')


@app.route('/webhook/gitea', methods=['GET', 'POST'])
@app.route('/webhook/forgejo', methods=['GET', 'POST'])
def gitea_webhook():
  # https://docs.gitea.com/usage/webhooks, https://forgejo.org/docs/latest/user/webhooks/
  return receive_push('gitea')


@app.route('/webhook/bitbucket', methods=['GET', 'POST'])
def bitbucket_webhook():
  # https://support.atlassian.com/bitbucket-cloud/docs/event-payloads/#Push
  return receive_push('bitbucket')
