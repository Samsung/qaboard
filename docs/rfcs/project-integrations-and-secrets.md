# RFC: integrations set from the web app, with the project's secrets

Status: step 1 (secrets for webhooks and Jenkins tokens) is built, December 2026: `backend/backend/project_secrets.py`,
`backend/backend/api/project_secrets.py`, `webapp/src/projectAdmin/SecretsPage.jsx`. The rest is a proposal. It extends `docs/rfcs/project-admin.md` (the project's Admin
pages: Access, Quality gate, Storage, Audit log). User docs today: `website/docs/triggering-external-ci-tools.mdx`.

Shipped with this RFC, because the design depends on them: templates are no longer JavaScript (`webapp/src/integrations/templates.js`,
see "Templates" below), and the Jenkins status check follows queued builds.

## Why

### Credentials have no place to live
| Integration | Credential | Who sets it | Scope |
|---|---|---|---|
| GitHub Actions workflow | A token of the git host | Server admins (Admin → Settings → Git hosts) | Every repository the token reaches, for every project |
| GitLab CI manual job | A token of the git host, `api` scope | Server admins | Same |
| Jenkins build | A Jenkins user and API token per Jenkins host | Server admins (Admin → Settings → Jenkins) | Every job that user can build |
| Jenkins job's trigger token | `token:` in *qaboard.yaml*, or one server-wide `jenkins.build_token` | The repository, or admins | Everyone who reads the repository, or every job |
| Webhook | `headers` / `auth` in *qaboard.yaml* | The repository | Everyone who reads the repository. The docs say not to. |

So:
1. **A team can't bring its own credentials.** It asks the server's admins, who hold one token per host with access to
   every repository and Jenkins job. QA-Board limits what it does with them (the project's repository, the jobs a
   *qaboard.yaml* lists), but the token is as wide as the widest project needs, and in GitLab and Jenkins every action
   is the QA-Board bot's, not the team's.
2. **Webhooks that need a key can't be written** without committing the key. Slack, Teams, a tuning bench's API, Jira:
   all need one.
3. **Agent dispatch already solved this for one case** (`backend/agent_dispatch.py`: a project's or folder's GitHub or
   GitLab token, encrypted, never sent back, else the server's). Buckets did too (`buckets.py`). Integrations didn't.

### Integrations live only in the commit
The menu of a commit page is the commit's *qaboard.yaml*'s. That is right for what goes with the code (links to the
docs of this version, its artifacts), and wrong for what is about the team's tools:
- When the Jenkins job moves, every past commit keeps the old URL: its button breaks forever.
- Changing a webhook needs a commit, a review and a merge, for something no reviewer of the code cares about.
- Anyone who pushes a branch, or sends results with a batch's configuration, adds items that start jobs and call hosts
  (`docs/todo/security.md`: "The GitLab play job endpoint plays the jobs listed in ...").

### Templates ran code (fixed)
Templates were JavaScript template literals, evaluated with `new Function` in the page: a branch's *qaboard.yaml* (or a
batch's configuration sent with results) ran its code as whoever opened the commit, admins included, with their
session. They are now expressions over the page's values (`webapp/src/integrations/templates.js`): what the docs showed still works,
`${fetch(...)}` or `${x.constructor...}` hides the item. This also matters below: the server can now understand a
template, which it couldn't when it was code.

### The feature is hard to find
The menu is in the sidebar, closed; a project without `integrations` shows one line pointing to the docs, after a
click. Owners have no page that says what integrations the project has, whether their links answer, or that a CI job
can't start because the server has no token. Jobs' statuses are per browser (local storage): a colleague doesn't see
the build you started.

## Proposal

### 1. Project secrets (Admin → Secrets)
A new page among the project's Admin tabs. Owners (`project.access`, like the gate) add secrets; developers see their
names, hosts and last use, never their values; nobody reads a value back, admins included.

| Field | |
|---|---|
| Name | `UPPER_SNAKE`, unique per project or folder |
| Value | Write-only, encrypted with `backend/encryption.py`, registered for key rotation (`StoredSecret`, like `agent_dispatch.py`) |
| Hosts | **Required.** The exact hosts the value may be sent to, e.g. `jenkins.example.com`, `hooks.slack.com` |
| Note | What it is, who to ask |
| Last used | When, by whom, for which integration |

- **Folders**: a secret set on `isp/` is used by every project under it, the closest one winning, like
  `agent_dispatch.for_project`. One Jenkins token for a team's twenty projects.
- **Use**: `${secrets.NAME}` in a webhook's `url`, `params`, `headers`, `auth`, `json`/`data`, and in `jenkins.token`.
  Later: anywhere the server sends something for a project (alerts, CI dispatch).
- Storage: a `project_secrets` table (scope, name, value_encrypted, hosts, note, created/updated by, last_used_at/by),
  not `project_settings.data`, which viewers read.
- Audit: `project_secret.create/update/delete` (names and hosts, never values), and the webhook and Jenkins events
  gain `secrets: [names]`.

#### The rules that keep a secret where it belongs
A secret goes to the server, never to the browser. Five rules, in the order they're checked:

1. **The browser never sees values.** The web app fills templates but leaves `${secrets.X}` as it is (the `secrets`
   variable fills with its own placeholder). The server substitutes when it sends.
2. **Only from trusted integrations.** A secret is used only by an integration of the project's settings (section 2)
   or of the reference branch's *qaboard.yaml*, never by a branch's or a batch's. Otherwise anyone who can push a branch
   sends `${secrets.JENKINS}` as a parameter of their own job on the same Jenkins. The server finds the integration the
   browser sent in those sources (it already does this to start GitHub workflows: `matches_template`), and refuses
   (403, `secret_untrusted_source`) otherwise.
3. **Only in the places the trusted template has them.** The server rebuilds the request from the trusted template:
   the `${...}` the browser filled are matched as values, the `${secrets.X}` are substituted in the template's own
   text. A branch named `x${secrets.TOKEN}` fills `${branch}` with that text, never with the secret.
4. **Only to the secret's hosts.** Checked on the final URL, and a request with secrets follows no redirect.
5. **Never back.** The proxy removes the values from the answer it sends the browser (body and headers: an endpoint
   that echoes the request would show them), from its error messages and logs (`url_for_logs` already drops query
   strings).

What stays possible: an owner who can write a secret can send it to its hosts. A developer who can merge to the
reference branch can use it there, as they could edit the CI that uses it. That's the same trust as GitHub's
`pull_request` vs. `push` secrets, and it's written on the page.

### 2. Integrations in the project's settings (Admin → Integrations)
- The project's own list, in *qaboard.yaml*'s format (one vocabulary, one validation, as the gate's settings), in
  `project_settings.data.integrations`.
- **Shown on every commit**, old ones included, with the commit's *qaboard.yaml* items after them. A setting says
  what to do with *qaboard.yaml*'s: `merge` (default, what projects have today plus the settings) or `ignore` (the menu
  is the settings', for teams who'd rather configure it once).
- **Trusted**: they use secrets, start jobs and decide the webhook proxy's hosts without being on the reference
  branch.
- **The page**: a YAML editor (Monaco is in the bundle), and next to it the menu as it renders for the reference
  branch's latest commit, its templates filled, errors shown in place ("`commit.foo` is missing", "templates can't
  call fetch()"), each item with a **Test** button that shows the request it sends, secrets masked. **Copy from
  qaboard.yaml** moves the reference branch's list here. A gallery of starters: a GitHub workflow, a GitLab job, a
  Jenkins build, a Slack or Teams message, a link to the commit in another tool.
- Later, a form per kind, once we know which kinds people use.

Not everything moves: links that change with the code (this version's docs, its artifacts) stay in *qaboard.yaml*,
and the docs say which goes where.

### 3. A project's own credentials for git hosts and Jenkins
- On the Integrations page, **Credentials**: a GitHub or GitLab token for the project's repository, Jenkins users and
  API tokens per host. Used in this order: the project's, its folder's, the server's.
- The agent dispatch's token (`agent_dispatch.py`) becomes one of these: one token per project for everything
  QA-Board does on its repository. A migration moves `agent_dispatches.secret_encrypted`.
- A server setting, `integrations.server_credentials`: `all` (today), `listed` (the server's credentials only for the
  projects or folders admins list), `none` (projects bring their own). Servers hosted for several teams choose `none`.

### 4. Trust: who starts what
A server setting, `integrations.act_from`: `any_config` (today: the project's, the commit's and its batches'
*qaboard.yaml*) or `trusted` (settings and reference branch only; a branch's items are still shown, links work, its
jobs and webhooks are greyed out with why). Default `trusted` for new servers, like `ingest.auth`. This closes the
Security wart on GitLab jobs and the webhook proxy's hosts.

## Steps
1. **Secrets for webhooks and Jenkins tokens** (built): the table, the Admin → Secrets page, `${secrets.X}` with the five
   rules, rotation, audit, docs. The server-side matching of a request to its trusted integration is the core: it
   needs tests with templates in every field.
2. **Integrations page**: settings storage, merge/ignore, the editor with its preview and Test, `act_from`.
3. **Project credentials** for git hosts and Jenkins, agent dispatch's token moved, `server_credentials`.
4. **Jobs' statuses on the server**: the jobs people start are audited already (`ci.gitlab_job_play`...): keep their
   ids per commit, show "started by Alice, 3 min ago" to everyone, on the commit list too (a column of status icons).

## Other directions
- **Integrations that run on events, not clicks**: `on: [gate.failed, batch.finished]` on an item, "start the Windows
  build when the CI's batch passes the gate", "post to the team's channel when the reference branch regresses". It's
  the Alerts page of `project-admin.md` (step 2) with the same machinery: server-side sends, secrets, audit. With a
  signing secret per project, receivers can check that QA-Board sent it (HMAC header).
- **Agents**: `qa mcp` lists a commit's integrations and starts them with the person's permissions: "start the
  Windows build and tell me when it's green" becomes one tool call.
- **Health on the Integrations page**: links that stopped answering, CI jobs that can't start (no token, job renamed),
  secrets unused for 90 days, secrets whose host no integration calls.
- **Discoverability**: owners see **Set up integrations** at the bottom of the menu; a project's first commit page
  suggests the defaults of its git host as starters; the docs' screenshots show a CI job's status (the docs-media demo
  stack needs a fake Jenkins next to `kitefin_stub.py`).

## Not doing
- **Secrets as environment variables of runs.** Runs are the project's code; giving them secrets is the CI's job
  (`ci-integration.mdx`). Revisit with the Kubernetes runner, which has Secrets.
- **Templates as code again.** Expressions cover the documented uses; a missing function goes in `templates.js`.
- **Secrets readable by admins.** They can delete or replace them, and see where they're used.

## Open questions
1. Do developers (not only owners) get to add secrets, as GitHub lets repository admins only? Proposed: owners only.
2. Should a commit whose sender is trusted (`sender_trust.py`) count as trusted on its branch, so that a team can try
   an integration before merging? Proposed: no in step 1; the Integrations page's Test button covers trying.
3. Keep `token:` in *qaboard.yaml* working? Proposed: yes, with a warning on the Integrations page and in `qa doctor`
   ("this token is in your repository: make it a secret").
4. `merge` puts the settings' items first. Should owners be able to place *qaboard.yaml*'s items (an `include: qaboard.yaml`
   item)?
