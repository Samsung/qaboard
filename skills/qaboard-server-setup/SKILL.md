---
name: qaboard-server-setup
description: Configure a running QA-Board server and its projects from the shell, with `qa api` - a project's settings (access and roles, quality gate, bucket, quotas, milestones, audit log) as its owner, and the server's as an admin (settings, sign-in with OpenID Connect, users, groups, storage locations, data folders, buckets, quotas, background jobs). Use when asked to set up, configure or administer a QA-Board server or a project's settings, instead of telling the person to click through the admin pages.
---

# Set up a QA-Board server and its projects, with `qa api`

Everything people change in the web app's admin pages and project settings is an HTTP endpoint, described in the
server's OpenAPI document. `qa api` calls them with the person's sign-in (like `gh api`). Docs:
https://samsung.github.io/qaboard/docs/http-api#administration

Starting the server itself (Docker Compose, Helm, its environment variables) is another task:
https://samsung.github.io/qaboard/docs/deploy. This skill configures a server that answers.

## 1. Sign in, with the admin scope when needed
```bash
qa auth status --json                 # which server qa uses (`server`), signed in or not, and any `admin` sign-in
qa auth login --server <url>          # if not signed in: the person approves it in a browser
qa auth login --scope admin           # only for the server's admin endpoints (/admin/*, group or `*` buckets, quotas)
```
- **A project's settings need no admin scope**: its owners change them with their usual sign-in (owners of a
  namespace, and the server's admins, own its projects). `GET project/access?project=<id>` says `can_manage`.
- `--scope admin` prints a code: **ask the person to approve it** at the URL it shows. Only an admin of the server can
  approve it. It expires after a day (`tokens.cli_admin_lifetime_hours`), and is kept next to their sign-in: `qa api`
  uses it, other `qa` commands don't. Never ask for their password or for a token in the chat.
- `$QABOARD_TOKEN`, when set, wins: a token the person created in **Settings → Access tokens** works too.

## 2. Find the endpoint, then read before you change
```bash
qa api admin/overview                 # the server at a glance: what's left to secure or configure. Start here
qa api --list <words>                 # endpoints whose method, path, summary or tag has the words: --list bucket
qa api --describe /project/storage    # parameters, body fields, answers and refusals, as JSON
qa api admin/settings                 # every setting: value, default, `source` (env, database, default)
```
Read the current state before changing it, and say what you will change. Settings whose `source` is `env` are set by
the server's environment variables: the API refuses them; change them where the server is deployed, or ask.

## 3. Change things
`-f key=value` sends text, `-F key=value` JSON (`90`, `true`, `null`, `["a"]`, `{...}`, `@file`), `--input file.json`
a whole body. Fields go in the query string of GET and DELETE, else in a JSON body. The answer is printed on stdout;
`qa api` exits with 1 on an error, whose `error` says why (and often `reason`, a stable code).

| Task | Calls |
|---|---|
| Settings (sign-in policy, emails, git hosts, limits, tokens) | `qa api admin/settings -F auth.require_sign_in=true -F 'auth.allowed_email_domains=["example.com"]'` (several at once: all or nothing; `null` resets one). `qa api -X POST admin/settings/test-email -f to=<email>` |
| Sign-in with OpenID Connect | `qa api --describe /admin/sign-in/providers`, then `POST admin/sign-in/providers`, `POST admin/sign-in/providers/<id>/test`. LDAP and SAML come from the environment |
| Users | `GET admin/users?search=<name>`, `POST admin/users` (local accounts), `POST admin/users/<id>` (`status`, `is_admin`) |
| Groups and roles | `POST admin/groups`, `POST admin/groups/<id>/members`, `POST admin/groups/<id>/rules` (from sign-in attributes), `POST admin/grants` (a role on all projects) |
| **A project** (owners) | `POST projects` (or `qa project create`); then its admin pages' tabs, below |
| Project → Access | `GET project/access?project=<id>`, `POST project/access/visibility` (`public`, `internal`, `private`), `POST project/access/grants` (`{project, subject: {type: user\|group, id}, role: viewer\|developer\|owner}`), `DELETE project/access/grants/<id>`, `POST project/access/requests/<id>` |
| Project → Quality | `GET project/metrics?project=<id>` (its metrics, their latest values), `GET project/settings?project=<id>`, `qa api project/settings/metrics -f project=<id> -F 'metrics={"key": ["psnr", "runtime"], "definitions": {"psnr": {"smaller_is_better": false, "tolerance": "1%"}}}'` (key metrics in order, directions and tolerances that win over the code's), `qa api project/settings/gate -f project=<id> -F 'gate={"rules": [...]}'` (`null` removes it) |
| Project → Retention (how long results and artifacts are kept) | `qa api project/settings/retention -f project=<id> -F 'retention={"results": "6months", "artifacts": "forever"}'` (`null` inherits the parent project's), `POST project/settings/retention/preview` says what it would delete. For the server: the settings `retention.default` and `retention.max` (none: no limit). Nothing is deleted without a `garbage_collect` schedule |
| Project → Storage | `GET project/storage?scope=<id>`, `POST project/storage` with `scope: <id>` (a bucket, below), `GET storage/quotas/project?project=<id>`, `POST storage/quotas/requests` (ask admins for more) |
| Project → Audit log | `GET project/audit?project=<id>` |
| Project → milestones (saved references) | `POST milestones` (`{project, commit, batch, filter, label, shared}`), `POST milestones/<id>`, `DELETE milestones/<id>` |
| Where runs are saved | `POST admin/storage-locations` (s3:// and other URLs runs use), `POST admin/data-folders` (read-only datasets) |
| A bucket for a project, a group (`team/`) or everyone (`*`) | `qa api project/storage --input bucket.json -F dry_run=true` first: 422 says which step failed (write, read, list, delete). Then without `dry_run`. `POST project/storage/preview` gives the IAM policy and the role's trust policy to give the cloud admin |
| Storage quotas | `POST storage/quotas`, `GET admin/storage/quotas` |
| Clean-ups and schedules | `POST admin/jobs` with `dry_run: true` first, then `POST admin/jobs/<id>/retry` with `dry_run: false`; `POST admin/job-schedules`. Which projects to clean: `GET admin/projects` (runs, `deleted_percent`, bytes). What takes space in the database: `GET admin/database`, then the job `clean_history` |

## 4. Rules
- **Secrets** (bucket keys, OIDC client secrets, SMTP passwords): never echo them, never put them on the command line
  (shell history, process list). Write them to a file only the user reads (`umask 077`) and send it with `--input`
  or `-F key=@file`; delete the file after. The API never returns a secret: `has_secret`, masks.
- **Deletions and clean-ups** (DELETE, `admin/jobs`, `admin/scans/<id>/delete`): say what goes and get the person's
  OK first; run the job with `dry_run: true` and show its counts.
- Every change is in the audit log with the person's name: `qa api admin/audit -f limit=20` shows what you did.
- The rest of a project's configuration (reference branch, batches, metrics, runners) is its *qaboard.yaml*, in its
  repository: that's the `qaboard-integration` skill, not the API.
- Credentials are created in the web app only: access tokens, service accounts and the CI jobs they trust
  (`session_required`). Tell the person which page: **Settings → Access tokens**, the project's **Access** page.
- Check the result: read the setting back, `POST admin/sign-in/providers/<id>/test`, the bucket's `test`, and in a
  project `qa doctor` (it checks the bucket from this machine).
- When done: `qa auth logout --admin`.
