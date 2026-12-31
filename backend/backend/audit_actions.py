"""
What the audit log records, in one place: every action (its label, category, and whether projects see it in their
history), and the endpoints that change things without an audit event, with why.

Adding an action: add it to ACTIONS, then call `audit('category.verb', ...)` (backend/audit.py). The web app reads
the labels and icons from /api/v1/audit/actions, and shows `meta` as details: nothing to change there.
Tests fail on an action that isn't here (QABOARD_AUDIT_STRICT, set by the tests) and on a new endpoint that changes
things without an audit event nor a reason in NOT_AUDITED (tests/test_audit_actions.py).
"""
from typing import NamedTuple


class Category(NamedTuple):
  label: str
  # a Blueprint icon name
  icon: str


CATEGORIES = {
  'sign_in': Category("Sign-in", 'log-in'),
  'tokens': Category("Tokens", 'key'),
  'users': Category("Users and groups", 'people'),
  'access': Category("Project access", 'lock'),
  'runs': Category("Runs and batches", 'play'),
  'ci': Category("CI", 'build'),
  'milestones': Category("Milestones", 'flag'),
  'collections': Category("Collections", 'folder-close'),
  'annotations': Category("Annotations", 'annotation'),
  'projects': Category("Project settings", 'projects'),
  'storage': Category("Storage", 'database'),
  'jobs': Category("Jobs", 'time'),
  'settings': Category("Server settings", 'cog'),
  'audit': Category("Audit log", 'history'),
  'feedback': Category("Feedback", 'chat'),
}


class Action(NamedTuple):
  # what happened, as a sentence without subject: "Deleted a batch"
  label: str
  category: str
  # shown in the history of the event's project (project_id) to its members, not only to admins
  project: bool = False


ACTIONS = {
  # Sign-in
  'auth.login': Action("Signed in", 'sign_in'),
  'auth.login_failed': Action("Failed to sign in", 'sign_in'),
  'auth.logout': Action("Signed out", 'sign_in'),
  'auth.signup': Action("Signed up", 'sign_in'),
  # auth.signups_per_day: the new account waits for an admin (backend/sign_in/signup_limits.py)
  'auth.signup_held': Action("Signed up over the day's limit of new accounts: waits for an admin", 'sign_in'),
  # auth.signups_per_address_per_day (the first refusal per address and day), the cap of twice auth.signups_per_day
  # (the first refusal of the day), auth.blocked_email_domains
  'auth.signup_refused': Action("Was refused signing up", 'sign_in'),
  'auth.email_verify': Action("Confirmed their email", 'sign_in'),
  'auth.email_verify_resend': Action("Asked for the link to confirm their email again", 'sign_in'),
  # "Forgot your password?" (backend/sign_in/password_reset.py): anyone can ask for an account, its owner gets the email
  'auth.password_reset_request': Action("Asked for an email to reset a password", 'sign_in'),
  'auth.password_reset_complete': Action("Reset their password with the link we emailed", 'sign_in'),
  'session.revoke': Action("Signed out a session", 'sign_in'),
  'session.revoke_all': Action("Signed out all sessions", 'sign_in'),
  'identity.link': Action("Linked a sign-in identity", 'sign_in'),
  'identity.unlink': Action("Unlinked a sign-in identity", 'sign_in'),
  'provider.create': Action("Added a sign-in provider", 'sign_in'),
  'provider.update': Action("Changed a sign-in provider", 'sign_in'),
  'provider.delete': Action("Removed a sign-in provider", 'sign_in'),
  'setup.first_admin': Action("Created the first admin", 'sign_in'),
  'setup.token_rejected': Action("Used a wrong setup token", 'sign_in'),
  # Tokens
  'token.create': Action("Created a token", 'tokens'),
  'token.exchange': Action("Exchanged a CI job's identity for a token", 'tokens'),
  'token.revoke': Action("Revoked a token", 'tokens'),
  # one token.revoke for each precedes it
  'token.revoke_all': Action("Revoked all of a user's tokens", 'tokens'),
  'token.new_ip': Action("Token used from a new address", 'tokens'),
  # it creates a CLI token: its own token.create event follows
  'device.approve': Action("Approved a CLI sign-in", 'tokens'),
  'device.deny': Action("Denied a CLI sign-in", 'tokens'),
  # Apps users allow to get tokens for them (backend/oauth.py)
  'oauth_client.create': Action("Registered an app", 'tokens'),
  'oauth_client.update': Action("Changed an app's registration", 'tokens'),
  'oauth_client.revoke': Action("Revoked an app's registration", 'tokens'),
  'oauth.approve': Action("Allowed an app", 'tokens'),
  'oauth.deny': Action("Denied an app", 'tokens'),
  # the grant's first tokens only: the app's hourly refreshes are routine, like the runs' heartbeats (backend/oauth.py)
  'oauth.token': Action("Gave a token to an app", 'tokens'),
  'oauth_grant.revoke': Action("Revoked an app's access", 'tokens'),
  # Users and groups
  'user.create': Action("Created a user", 'users'),
  'user.update': Action("Updated a user", 'users'),
  'user.password_change': Action("Changed their password", 'users'),
  'user.password_change_failed': Action("Failed to change their password", 'users'),
  'user.password_reset': Action("Reset a password", 'users'),
  # what admins set for one person instead of the server's limits on runs and requests (backend/limits.py)
  'user.limits': Action("Changed a person's limits", 'users'),
  # accounts that never got in (waiting for an admin, or to confirm their email), in bulk: meta.users has their names
  'user.delete_pending': Action("Deleted accounts that waited for an admin", 'users'),
  'group.create': Action("Created a group", 'users'),
  'group.update': Action("Changed a group", 'users'),
  'group.delete': Action("Deleted a group", 'users'),
  'group_member.add': Action("Added a group member", 'users'),
  'group_member.remove': Action("Removed a group member", 'users'),
  'group_rule.create': Action("Added a group rule", 'users'),
  'group_rule.delete': Action("Removed a group rule", 'users'),
  'groups.sync': Action("Synced groups from the directory", 'users'),
  'groups.refresh': Action("Read their groups again from the directory", 'users'),
  'service_account.create': Action("Created a service account", 'users'),
  'service_account.update': Action("Changed a service account's role", 'users'),
  'service_account.delete': Action("Deleted a service account", 'users'),
  'service_account.ci_trust.create': Action("Trusted CI jobs for a service account", 'users'),
  'service_account.ci_trust.delete': Action("Stopped trusting CI jobs for a service account", 'users'),
  # Project access
  'grant.create': Action("Gave a role", 'access', project=True),
  'grant.update': Action("Changed a role", 'access', project=True),
  'grant.delete': Action("Removed a role", 'access', project=True),
  'visibility.update': Action("Changed the visibility", 'access', project=True),
  'access_request.create': Action("Requested access", 'access', project=True),
  'access_request.update': Action("Updated an access request", 'access', project=True),
  'access_request.approved': Action("Approved an access request", 'access', project=True),
  'access_request.denied': Action("Denied an access request", 'access', project=True),
  # Runs and batches
  'batch.start': Action("Started a batch", 'runs', project=True),
  'batch.redo': Action("Re-ran runs", 'runs', project=True),
  'batch.stop': Action("Stopped a batch", 'runs', project=True),
  'batch.claim': Action("An agent took a batch to run", 'runs', project=True),
  'batch.expire': Action("A batch expired: no agent took it", 'runs', project=True),
  'batch.dispatch': Action("Started the CI workflow that runs a batch", 'runs', project=True),
  'agent_dispatch.set': Action("Set the CI workflow that runs batches", 'runs', project=True),
  'agent_dispatch.delete': Action("Removed the CI workflow that runs batches", 'runs', project=True),
  'batch.rename': Action("Renamed a batch", 'runs', project=True),
  'batch.move': Action("Moved runs to another batch", 'runs', project=True),
  'batch.delete': Action("Deleted a batch", 'runs', project=True),
  'run.update': Action("Changed a run", 'runs', project=True),
  'run.delete': Action("Deleted a run", 'runs', project=True),
  'runs.fail': Action("Marked runs as failed", 'runs', project=True),
  # CI
  'jenkins.build': Action("Started a Jenkins build", 'ci', project=True),
  'ci.gitlab_job_play': Action("Started a GitLab job", 'ci', project=True),
  'ci.github_workflow_dispatch': Action("Started a GitHub workflow", 'ci', project=True),
  # a webhook or Jenkins build of the integrations that sent secrets (project_secrets.py)
  'project_secret.use': Action("Sent the project's secrets with an integration", 'ci', project=True),
  # from the source code (git checkout && qa save-artifacts on the server) or by the CI (recreate_artifacts)
  'artifacts.restore': Action("Restored a commit's artifacts", 'ci', project=True),
  # Milestones
  'milestone.create': Action("Saved a milestone", 'milestones', project=True),
  'milestone.update': Action("Changed a milestone", 'milestones', project=True),
  'milestone.delete': Action("Deleted a milestone", 'milestones', project=True),
  'milestone.import': Action("Imported milestones", 'milestones', project=True),
  # Collections of inputs (api/collections.py)
  'input.add': Action("Added inputs", 'collections', project=True),
  'input.check_files': Action("Checked inputs' files", 'collections', project=True),
  'collection.create': Action("Saved a collection", 'collections', project=True),
  'collection.update': Action("Changed a collection", 'collections', project=True),
  'collection.version': Action("Saved a version of a collection", 'collections', project=True),
  # the commit page's Export, saved as a collection: the files registered as inputs, with their lineage (backend/export_collections.py)
  'collection.from_export': Action("Saved exported files of runs as a collection", 'collections', project=True),
  'collection.pin': Action("Pinned a collection", 'collections', project=True),
  'collection.unpin': Action("Unpinned a collection", 'collections', project=True),
  # Projects and namespaces (backend/projects.py)
  'project.create': Action("Created a project", 'projects', project=True),
  'project.archive': Action("Archived a project", 'projects', project=True),
  'project.unarchive': Action("Unarchived a project", 'projects', project=True),
  'namespace.create': Action("Created a namespace", 'projects'),
  # Annotations of inputs, in sets (api/input_annotations.py): boxes for now. Each change also has its history (annotation_changes)
  'annotation_set.create': Action("Created a set of annotations", 'annotations', project=True),
  'annotation_set.update': Action("Changed a set of annotations", 'annotations', project=True),
  'annotation_set.import': Action("Imported annotations into a set", 'annotations', project=True),
  'annotation.create': Action("Added an annotation", 'annotations', project=True),
  'annotation.update': Action("Changed an annotation", 'annotations', project=True),
  'annotation.delete': Action("Deleted an annotation", 'annotations', project=True),
  'annotation.restore': Action("Restored an annotation", 'annotations', project=True),
  # Project settings
  'project_settings.update': Action("Changed the project's settings", 'projects', project=True),
  'project_secret.create': Action("Added a secret for the integrations", 'projects', project=True),
  'project_secret.update': Action("Changed a secret of the integrations", 'projects', project=True),
  'project_secret.delete': Action("Removed a secret of the integrations", 'projects', project=True),
  # Storage
  'storage.delete': Action("Deleted runs' files", 'storage'),
  'storage.delete_exports': Action("Deleted exports", 'storage'),
  # exports made later (backend/export_jobs.py): a zip to download from a link... meta.destination says which
  'storage.start_export': Action("Started an export", 'storage', project=True),
  # an agent took an export to write into a folder of its machine (backend/export_agents.py)
  'storage.claim_export': Action("An agent took an export to write", 'storage', project=True),
  # when it's asked, on the job; then what was deleted of each project (jobs/storage_actions.py)
  'storage.delete_paths': Action("Deleted untracked files", 'storage', project=True),
  'storage.delete_scan': Action("Deleted a storage scan", 'storage'),
  'storage.import_runs': Action("Imported runs from a scan", 'storage'),
  'quota.set': Action("Set a storage quota", 'storage', project=True),
  'quota.remove': Action("Removed a storage quota", 'storage', project=True),
  'quota_request.create': Action("Asked for a bigger storage quota", 'storage', project=True),
  'quota_request.approved': Action("Approved a storage quota request", 'storage', project=True),
  'quota_request.denied': Action("Denied a storage quota request", 'storage', project=True),
  'quota_request.cancelled': Action("Cancelled a storage quota request", 'storage', project=True),
  'storage.garbage_collect': Action("Deleted old results", 'storage', project=True),
  'storage.hard_delete': Action("Deleted runs for good", 'storage', project=True),
  'storage.delete_artifacts': Action("Deleted old artifacts", 'storage', project=True),
  'storage_location.create': Action("Added a storage location", 'storage'),
  'storage_location.update': Action("Changed a storage location", 'storage'),
  'storage_location.delete': Action("Removed a storage location", 'storage'),
  'bucket.create': Action("Connected a bucket", 'storage', project=True),
  'bucket.update': Action("Changed a bucket", 'storage', project=True),
  'bucket.test': Action("Tested a bucket", 'storage', project=True),
  'bucket.delete': Action("Disconnected a bucket", 'storage', project=True),
  'data_folder.add': Action("Added a data folder", 'storage'),
  'data_folder.remove': Action("Removed a data folder", 'storage'),
  # Jobs
  'job.create': Action("Started a job", 'jobs'),
  # a Celery worker waits for an SSH connection (WebCDE remote sessions, api/tasks.py)
  'celery.ssh_session': Action("Reserved a worker for a remote session", 'jobs'),
  'job.cancel': Action("Cancelled a job", 'jobs'),
  'job.delete': Action("Deleted a job, with its log and errors", 'jobs'),
  'job_schedule.create': Action("Scheduled a job", 'jobs'),
  'job_schedule.update': Action("Changed a job schedule", 'jobs'),
  'job_schedule.delete': Action("Removed a job schedule", 'jobs'),
  # Server settings
  'setting.update': Action("Changed a setting", 'settings'),
  'setting.import_env': Action("Saved a setting from the environment", 'settings'),
  'setting.test_email': Action("Sent a test email", 'settings'),
  'setting.test_notification': Action("Sent a test notification", 'settings'),
  'encryption.rotate': Action("Re-encrypted the stored secrets", 'settings'),
  'encryption.show_key': Action("Printed the encryption key", 'settings'),
  'smart_search.retry': Action("Had smart search try again the inputs it skipped", 'settings'),
  # Audit log
  'audit.purge': Action("Deleted old audit events", 'audit'),
  # Feedback: what people tell the admins from the web app (backend/feedback.py). Admins are notified of it.
  'feedback.send': Action("Sent feedback", 'feedback'),
}

assert all(action.category in CATEGORIES for action in ACTIONS.values())

PROJECT_ACTIONS = sorted(name for name, action in ACTIONS.items() if action.project)


# Endpoints whose events are recorded in a method, that tests/test_audit_actions.py can't follow: where
AUDITED_IN_METHODS = {
  'commit.py:commit_save_artifacts': "CiCommit.restore_artifacts records artifacts.restore",
}


# Endpoints that change things and record no audit event, by "file.py:function" in backend/api/.
# A route that records events through a helper (tokens.issue, locations.add...) needs no entry: the test follows calls.
NOT_AUDITED = {
  # Results sent by `qa run`/`qa batch`/start_run(): the run itself says who sent it (Output.data, its token).
  # Auditing each call would flood the log.
  'commit.py:api_ci_commit': "ingest: CI says which commit it builds",
  'commit_artifacts.py:upload_commit_artifact': "ingest: a commit's artifacts",
  'commit_artifacts.py:plan_commit_artifacts': "ingest: where a commit's artifacts go; remembers the bucket, nothing else changes",
  'batch.py:update_batch': "ingest: `qa batch` says which batch it runs",
  'batch.py:append_submission_log': "ingest: a batch's log, only with the batch's own token",
  'outputs.py:new_output_webhook': "ingest: a run's results",
  'outputs.py:add_output_metrics': "ingest: a run's metrics",
  'outputs.py:report_output_progress': "ingest: a run's heartbeat",
  'outputs.py:authorize_upload': "ingest: checks a run may send its files",
  'outputs.py:upload_output_file': "ingest: a run's files",
  'agents.py:agent_report': "an agent's progress on the batch it claimed (batch.claim), like runs' progress",
  'agents.py:agent_params_report': "an agent's answer to what the tuning form asks (tuning_params.py:get_params): cached, nothing changes",
  'export_agents.py:agent_export_report': "an agent's progress on the export it claimed (storage.claim_export), like the export job's",
  'export_agents.py:agent_export_plan': "the agent of an export it claimed plans it (storage.claim_export): saves how many files, nothing else",
  'export_agents.py:agent_export_report_files': "the report's files of an export an agent writes (storage.claim_export): reads only",
  'inputs.py:put_input_preview': "ingest: a preview of a run's input, kept per project with the thumbnails (a cache)",
  'outputs.py:plan_upload': "ingest: where a run sends its big files; nothing changes",
  'outputs.py:plan_upload_parts': "ingest: the URLs of a run's file sent in parts; nothing changes",
  'outputs.py:complete_upload_parts': "ingest: a run's file sent in parts",
  'outputs.py:abort_upload_parts': "ingest: drops what a run sent of a file in parts, when it gives up",
  'project_storage.py:preview_project_bucket': "reads: the policies to copy for a bucket's settings; nothing is saved or requested",
  'outputs.py:refresh_output_manifest': "derived data: lists a run's folder again, changes none of its outputs",
  'webhooks.py:gitlab_webhook': "git hosts' pushes: deleted branches' batches are audited as batch.delete",
  'webhooks.py:github_webhook': "git hosts' pushes: deleted branches' batches are audited as batch.delete",
  'webhooks.py:gitea_webhook': "git hosts' pushes: deleted branches' batches are audited as batch.delete",
  'webhooks.py:bitbucket_webhook': "git hosts' pushes: deleted branches' batches are audited as batch.delete",
  # POST, but they only read or compute
  'auth.py:check_password_reset': "read-only: whether a link to reset a password still works, before people choose one",
  'tuning.py:check_tuning': "read-only: validates a batch before it starts",
  'tuning.py:groups': "read-only: lists the batches a project defines",
  'tuning.py:get_group': "read-only: one batch definition",
  'tuning_params.py:get_params': "read-only: what the project's params() says about a batch's parameters, like get_group lists its tests",
  'tuning.py:list_batches': "read-only: lists the batches people can run on a commit (POST for the list of batch files)",
  'input_annotations.py:find_annotations': "read-only: annotations, a POST for the list of inputs",
  'image.py:get_rois': "read-only: an image diff",
  'video.py:get_video_diff': "read-only: a video diff",
  'storage.py:storage_preview': "read-only: what a deletion would delete",
  'admin_jobs.py:admin_estimate_job': "read-only: what a job would do",
  'admin_sign_in.py:admin_test_provider': "read-only: tries a sign-in provider's configuration",
  'export_files.py:export_runs': "a download of files the caller can already read (saved as a collection: collection.from_export)",
  'export_zip.py:export_zip': "a download of files the caller can already read",
  'export_to_folder.py:export_to_folder': "copies runs the caller can read to a folder it shares",
  'integrations.py:gitlab_job': "read-only: a GitLab job's status",
  'integrations.py:github_workflow_run': "read-only: a GitHub workflow's status",
  'integrations.py:jenkins_build': "read-only: a Jenkins build's status (POST for its URL in the body)",
  'integrations.py:proxy_webook': "forwards a project's own webhook; what it starts is audited by its target. With the project's secrets: project_secret.use",
  'storage.py:storage_measure_export': "read-only: measures an export's size",
  # The user's own conveniences
  'users.py:update_preferences': "the user's own preferences",
  'project_lists.py:post_project_view': "the user's own recently viewed projects",
  'milestones.py:favorite_milestone': "the user's own favorites",
  'milestones.py:favorite_group': "the user's own favorites",
  'collections.py:favorite_collection': "the user's own favorites",
  'usage.py:usage_events': "usage analytics, not actions (backend/usage.py)",
  # Sign-in protocol steps: what they lead to (token.create, auth.login) is audited
  'tokens.py:device_code': "starts a CLI sign-in; device.approve and token.create are audited",
  'tokens.py:device_token': "polls a CLI sign-in; device.approve and token.create are audited",
}
