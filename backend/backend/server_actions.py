"""
What the server does for projects beyond storing and showing their results, and whether its admins allow it
(Admin → Settings → Server actions, or the environment, which wins):
- batches: starts batches and redoes runs. Decided by QABOARD_TUNING_RUNNER (server_runner.py), listed here so that
  admins and the web app see everything in one place.
- restore_artifacts: brings a commit's artifacts back from the source code (a git checkout and `qa save-artifacts`,
  on the server).
- ci_jobs: starts CI jobs with the server's credentials (GitLab jobs, GitHub workflows, Jenkins builds, and
  `recreate_artifacts`).
- webhooks: sends the HTTP requests of the projects' qaboard.yaml (integrations, `recreate_artifacts.webhook`).
- ssh_sessions: starts tasks on the Celery workers that wait for SSH connections.

They are all on by default, as before there were settings. The code that does the work asks `require()`, whoever
calls it; endpoints ask `refusal()` first, for an answer that says what to do instead. Batches keep their own checks
(server_runner.refusal).

tests/test_server_actions.py reads the code: a function that starts a process, a task or a request chosen by a
project is listed in GATES with its action, or in NOT_GATED with why it needs none.
"""
from typing import NamedTuple, Optional


class ServerAction(NamedTuple):
  id: str
  # None: decided elsewhere (batches)
  setting: Optional[str]
  # "The server <does>...", for the refusals
  does: str
  # what users can do when it's off
  instead: str


ACTIONS = {a.id: a for a in [
  ServerAction('batches', None, "start batches or redo runs",
               "Start them from CI or a terminal with `qa batch`."),
  ServerAction('restore_artifacts', 'actions.restore_artifacts', "restore artifacts from the source code",
               "Send them again from CI or a checkout of the commit with `qa save-artifacts`."),
  ServerAction('ci_jobs', 'actions.ci_jobs', "start CI jobs",
               "Start the job from your CI's own pages."),
  ServerAction('webhooks', 'actions.webhooks', "send projects' webhooks",
               "Call the webhook from your own tools."),
  ServerAction('ssh_sessions', 'actions.ssh_sessions', "start SSH sessions on its workers",
               "Ask the server's administrators."),
]}

REASON = 'server_action_disabled'


class ServerActionDisabled(Exception):
  """The admins turned this action off. Answered as a 403 (backend/__init__.py)"""
  def __init__(self, action: str):
    self.action = action
    super().__init__(message(action))


def enabled(action: str) -> bool:
  definition = ACTIONS[action]
  if definition.setting is None:
    from .server_runner import server_runner, redo_runner
    return server_runner() is not None or redo_runner() is not None
  from .settings import setting
  return bool(setting(definition.setting))


def message(action: str) -> str:
  definition = ACTIONS[action]
  return f"This QA-Board server doesn't {definition.does}: its administrators turned it off. {definition.instead}"


def require(action: str):
  """Called where the work is done: raises ServerActionDisabled when the admins turned the action off"""
  if not enabled(action):
    raise ServerActionDisabled(action)


def refusal(action: str):
  """For endpoints: a 403 response when the admins turned the action off, else None"""
  if enabled(action):
    return None
  return response(action)


def response(action: str):
  from flask import jsonify
  return jsonify({"error": message(action), "reason": REASON, "action": action}), 403


def summary() -> dict:
  """For the web app (/api/v1/config): which actions this server does"""
  return {action: enabled(action) for action in ACTIONS}


# Where the server starts a process, a task or a request that a project chose: 'file.py:function': the action it
# requires, with `require('<action>')` in the function itself.
GATES = {
  'models/CiCommit.py:save_artifacts': 'restore_artifacts',
  'recreate_artifacts.py:_trigger_gitlab': 'ci_jobs',
  'recreate_artifacts.py:_trigger_jenkins': 'ci_jobs',
  'recreate_artifacts.py:_trigger_webhook': 'webhooks',
  'api/integrations.py:gitlab_play_manual_job': 'ci_jobs',
  'api/integrations.py:github_workflow_dispatch': 'ci_jobs',
  'agent_dispatch.py:dispatch': 'ci_jobs',
  'api/integrations.py:trigger_jenkins_build': 'ci_jobs',
  'api/integrations.py:proxy_webook': 'webhooks',
  'api/tasks.py:task_celery': 'ssh_sessions',
}

# The others, and why they need no action: 'file.py:function': "why"
NOT_GATED = {
  'outbound.py:session': "makes a session, sends nothing: its callers (proxy_webook, recreate_artifacts._trigger_webhook) ask for webhooks first",
  'fs_utils.py:_as_user_or_sudo': "deletes files as their owner, with a command the server builds: what deletes decides",
  'accounts.py:_run': "the admins' own commands (QABOARD_ACCOUNTS_COMMAND, QABOARD_GROUPS_COMMAND), from the environment only",
  'local_jobs.py:start_detached': "starts a batch: its callers ask server_runner.refusal() first (QABOARD_TUNING_RUNNER)",
  'redo.py:redo_outputs': "starts a batch: its callers ask server_runner.refusal() first (QABOARD_TUNING_RUNNER)",
  'api/tuning.py:_dispatch_lsf': "starts a batch: its callers ask server_runner.refusal() first (QABOARD_TUNING_RUNNER)",
  'api/tuning.py:run_with_timeout': "lists a batch's tests, or describes its parameters, with the project's code, only when QABOARD_TUNING_RUNNER is local or celery",
  'git_utils.py:clone': "clones the project's repository from a git host the admins added (or gitlab.com when they added none), to read its qaboard.yaml and commits. Admins turn it off with git.clones",
  'api/integrations.py:proxy_gitlab': "reads from the git hosts the admins added (avatars, statuses), changes nothing",
  'api/integrations.py:gitlab_session_cookie': "signs in to a git host the admins added, to read avatars",
  'api/integrations.py:jenkins_job_is_parameterized': "reads a job's description, before a build that is gated",
  'api/integrations.py:jenkins_get': "reads a build's status from a Jenkins server the admins added (jenkins_build)",
  'buckets.py:http_session': "makes a session for URLs the server signed for a project's bucket (exports' downloads, the connection test): "
                             "endpoints `*` allows reach public addresses only (buckets.address_checks)",
  'notifications/events.py:send_telegram': "the notifications admins configure (notifications.rules), to Telegram's API",
  'notifications/events.py:send_webhook': "the notifications admins configure (notifications.rules), to the webhooks they set",
  'sign_in/captcha.py:verify': "checks sign-ups' captcha answers with the provider admins set (auth.captcha)",
  'sign_in/doctor.py:check_github': "checks a sign-in provider the admins added",
  'sign_in/doctor.py:redirect_uri_accepted': "checks a sign-in provider the admins added",
  'sign_in/github.py:get': "reads the profile of who signs in, from the provider the admins added",
  'sign_in/oidc.py:_get_json': "reads the configuration of a sign-in provider the admins added",
  'sign_in/oidc.py:token_request': "signs users in with a provider the admins added",
  'sign_in/oidc.py:userinfo': "reads the profile of who signs in, from the provider the admins added",
  'embeddings.py:_call': "the embeddings service admins set in the environment (QABOARD_EMBEDDINGS_URL), for the inputs' smart search",
  'sign_in/profiles.py:download': "downloads the avatar of who signs in, from the provider the admins added",
}
