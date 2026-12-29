# Public ids

Status: shipped (December 2026): runs first, then batches, users and every other object whose id is in an answer, a
route or a link (below). Servers can stop sending integer ids (`api.hide_integer_ids`, "Hiding integer ids").

## Why
Runs (and batches, users, milestones...) are named by their integer primary key in URLs (`?filter=id:184467$`), API paths (`/api/v1/output/184467`),
answers, emails, CI comments, webhooks and the tools of `qa mcp`. On servers whose users don't trust each other
(several organizations, servers reachable from the internet) sequential ids:
- tell how many runs, batches, users, projects' collections... the server has and how fast they grow, and roughly
  when one was created (a new user's id says how many signed up before them);
- invite probing the ids around one's own. Until December 2026 a run that someone can't see answered 401/403 with
  its project's name (`Sign in to see group/secret`), and a missing one 404: an oracle of private project names.

Access checks are the protection: a public id only makes ids hard to guess and says nothing about counts. The
oracle itself is fixed apart (the same 404 for runs, batches, milestones and collections that exist and can't be seen
as for missing ones, `hidden_refusal` in `backend/api/auth.py`), on every server.

## Format
`outputs.public_id`: 16 characters of lowercase RFC 4648 base32 (`a-z`, `2-7`), 80 bits from `secrets`
(`backend/public_ids.py`). Never only digits (redrawn, 2e-12 of draws), so a path segment or a filter token is
either an integer id or a public id, never both. Lowercase because the web app lowercases what filters search.
80 bits: collisions are negligible at billions of runs (the unique index catches them anyway), short enough for
URLs and filters. Generated in Python (the model's `default`), not by PostgreSQL: the server runs PostgreSQL 12,
without `gen_random_uuid()` outside `pgcrypto`.

## Chosen by the client
`qa` and the SDK choose the public id of the runs they create, before the server knows them, with the same generator
(`qaboard/public_ids.py`, which `backend/public_ids.py` imports: one definition, stdlib only), and send it as
`public_id` with each request of the run (`POST /api/v1/output/`, built in `qaboard/payloads.py`, which sends only
well-formed ids). Why: a request sent again after a timeout, or racing the first, finds the run instead of making a
second one (the server finds runs by what they ran on, without a unique constraint: before, two concurrent
requests could make two rows, `Output.get_or_create`'s `MultipleResultsFound`); and `qa` knows the id to use in the
run's requests and logs without depending on which answer it got first.

The server (`save_output` in `api/outputs.py`):
- Checks the format (`is_public_id`: 16 characters of `a-z2-7`, not only digits). Malformed, only digits, or another
  run's: `400 {"reason": "invalid_public_id"}`, one message for all three, that says nothing about the other run
  (an id can't be guessed anyway). `qa` and the SDK then send the run again without it: the server chooses.
- A new run takes it. The unique index is the final check: when another request inserted a row with that id after our
  lookup, the `IntegrityError` is caught, the transaction rolled back and the request handled again once: the same
  run (a retry) is found by what it ran on and updated; another run's id is refused like above.
- **A run that exists keeps its id** (created by `qa batch` when it queued it, by an older `qa`, or done again on the
  same commit, batch and input): links to it keep working. The id sent is ignored, unless the run has none (from
  before public ids, until the job): it takes it.
- No id (older clients): the server chooses, as before.

The server's answer is authoritative: `qa` and the SDK use its `public_id` from then on, and drop theirs when it has
none (servers from before public ids: links use the integer id). The run's link is printed once the server
answered, which happens before any of the run's code runs (`qa run` prints `Run: <url>` in its log; `start_run()`
says `results: <url>`): printing it earlier could show a wrong link for a run done again, which keeps its id, or
on a server that ignores the field. `Run.url` is None until then, as before.

| Creates runs | Who chooses the id |
|---|---|
| `qa run` (alone, or each job of `qa batch` on any runner: local, LSF, Celery, Dask, Kubernetes, Jenkins) | `qa run`, when it starts; jobs of a batch find the run `qa batch` queued, which keeps its id |
| `qa batch` (also when the server or `qa agent run` starts it: Run Tests, tuning, `qa batch --commit`) | `qa batch`, when it queues each run: a new id, or the id of the run QA-Board already has |
| `qaboard.start_run()`, `qa upload` | the SDK |
| `qa optimize`'s iterations | `qa optimize` |
| Redo (web app, agents) | nobody: it runs again runs that exist, which keep their id |
| Storage import (`storage_actions` job: folders without a run) | the server: a folder's *run.json* is whatever was written in the storage |
| `qa sync`, runs settled by `qa batch` | nobody: they update runs that exist |

No migration: the unique index `ix_outputs_public_id` of `a7c3e5f1b9d2` is all it needs.

| `qa` / SDK | Server | Result |
|---|---|---|
| new | new | new runs take the client's id; links from the answer |
| new | public ids, but not client ids | the field is ignored (unknown body fields always were); the server's id is answered and used |
| new | from before public ids | ignored; no `public_id` in answers: links use `id:<id>$` |
| old | new | no id sent: the server chooses |

## Migration: lazy assignment, then a job
`a7c3e5f1b9d2` adds a nullable `varchar(32)` (no table rewrite, no lock beyond a moment) and a unique index built
`CONCURRENTLY` (outside the migration's transaction; an index left invalid by an interrupted run is dropped and built
again). New runs get a public id when they're created.

Old runs are **not** backfilled in the migration: a single `UPDATE` of a table with tens of millions of rows would
hold row locks for a long time, bloat the table and make the upgrade's downtime depend on the table's size. They
keep using their integer id (`public_id` is null in answers) until an admin runs
`qaboard-admin jobs start public_ids` (`backend/jobs/public_ids.py`): table after table (`TABLES`, or the
`tables` param for some), pages of 5000 rows by id, each in its own transaction, resumable (`progress.resume`:
`{table, id}`; jobs started by a server that only knew runs resume from `{output_id}`), retried on a collision. It
reports `left` (rows without one, per table) and `runs_left` at the end: rows created meanwhile by an older server
(a rolling deploy) are given one by starting it again.

Downgrade drops the index and the column: links with public ids stop working, integer links keep working.

## Requests take both
- Routes use the `<ref:output_id>` converter: digits (to an `int`, at most 18 of them, larger than PostgreSQL's
  integers is a 404) or a public id. Handlers find the run with `ref_filter` (`find_output`/`readable_output` in
  `api/outputs.py`). `POST /api/v1/batch/redo` takes both in `output_ids`.
- Filters: what the web app and `qa` search for a run ends with `id:<public_id> id:<id>{changes}`
  (`filter_batch` in `webapp/src/utils/runFilters.js`, `searched_text` in `qaboard/filters.py`, kept identical). Old links,
  `id:<id>$`, keep matching; new ones are `id:<public_id>`, without `$` (nothing else can match it).

## Where a run's id travels

| Where | Now |
|---|---|
| API answers (`Output.to_dict`, `/api/v1/compare`) | `public_id` next to `id`; compare's tests also `reference_public_id` |
| Web app links (failed runs' "show only this run", run menus' actions, manifests) | `run_ref(output)`: public id, else integer |
| Emails at the end of batches | the run's filter uses its public id |
| `Run.url`, `qa` run links, `qa runs --json` | `Run.public_id`; links use it when the server sent one. `qa` chooses it for the runs it creates (above) |
| `qa mcp` (compare, failures, groups, read/look at outputs, CSV exports) | `run_id`s are public ids when there's one; tools take both |
| The app of `qa mcp` | run ids are strings or integers (`runId` in `format.js` keeps letters and digits only) |
| File browser (`describe_run`) | `public_id` added; its actions still call with the integer id |
| Storage folders | no ids in run folders: nothing to change |
| Webhooks, CI comments, Slack | send commit/batch links, not run ids |

## Compatibility

| `qa` / SDK | Server | Result |
|---|---|---|
| new | new | links and tools use public ids |
| new | old (no `public_id` in answers) | `public_id` is None: links use `id:<id>$` as before (`tests/test_active_run.py`) |
| old | new | `qa` sends and reads integer ids; the server takes them; its links (`id:<id>$`) match |
| new | new, run from before public ids | integer id until the job gives it one |

The web app is served by the server: always the same version. `qa mcp` gets the app from the server: an older app
shows string run ids as text, without the buttons that need a number.

## Every other object
The same design, for every table whose id is in an API answer, a route, a link, an email, a CSV export or `qa`
output: a nullable `public_id` (`public_id_column()` in `backend/public_ids.py`, the same format), filled on insert
(raw SQL inserts give one themselves: `input_catalog.py`), a unique index built `CONCURRENTLY` by `c8e2a4f6b1d3`,
the `public_ids` job for older rows, routes that take both ids, answers with `public_id` next to `id`.

Helpers (`backend/public_ids.py`), rather than one per table:
- `<ref:x_id>` routes, then `@resolves(Model, 'x_id')` under the route decorators: the handler gets the integer id
  (`MISSING`, 0, for a public id no row has: the handler's own 404). Handlers that load the row use
  `find(Model, ref, query=None)`; `id_of(Model, ref)` for a body's field.
- `ref_of(row)`: the public id, else the integer id, for links, messages and audit labels.
- Web app: `ref(row)` (`webapp/src/publicIds.js`) builds links and API calls; pages' routes take
  `\d+|[a-z2-7]{16}`; `is_named(row, value)` finds a row by either id.

| Table | Where its id travels | Now |
|---|---|---|
| `outputs` (runs) | see above | public ids |
| `batches` | `/api/v1/batch/<ref>`, `{id}` of stop/rename/move/redo, `batch_public_id` of runs | public ids; the web app's actions send them |
| `test_inputs` | `/api/v1/inputs/<ref>` (thumbnail, file, preview), collection members | public ids; collections take members by either id |
| `milestones` | `/<project>/milestone/<number>-<slug>`, `/api/v1/milestones/<ref>?project=`, `#<number>` references in compare | numbers in the project (below); public ids and old links keep working |
| `collections` | `/<project>/collections/<ref>`, `/api/v1/collections/<ref>/...`, the SDK's `Collection.public_id` | public ids |
| `users` (and service accounts) | `/admin/users/<ref>`, pictures, `/me`'s `user_public_id`, emails to admins | public ids |
| `groups`, `role_grants`, `access_requests` | admin and project access pages and their API | public ids; grants take a subject by either id |
| `tokens`, `user_sessions`, `user_identities`, `oauth_grants` | Settings' tabs, `qa auth logout` (`token_public_id` in hosts.yaml) | public ids |
| `jobs`, `exports` | Storage, Admin → Jobs, alert emails, the errors CSV's filename | public ids |
| `buckets`, `storage_quotas`, `quota_requests` | project storage settings, quota requests | public ids |
| `audit_events` | `next_before_id` pages, `?target=` filters, CSV exports (`*_public_id` columns) | public ids |

Left with integer ids, and why:
- Server admins' own tables (`storage_scans`, `storage_locations`, `oauth_clients`, `job_schedules`, `group_rules`,
  `job_workers`, encryption keys, `usage_events`): only admins see them, and admins see every count anyway.
- `job_errors`: ids of a job's errors, in Admin → Jobs only.
- Never in an answer, a route or a link: `group_members`, `collection_versions`/`members`/`pins`/`favorites`,
  milestone favorites, `project_views`, metadata tables, device authorizations, OAuth codes and refresh tokens,
  agent dispatches, batch notifications, storage admissions and quota alerts, unreachable folders, project repos.
- Named, not numbered: projects and namespaces (their names), commits (their sha), `batch_requests` and
  `auth_providers` (string ids).
- `ci_commits`: commits are named by sha. The activity and storage pages key commits by `<project id>@<sha>`
  (`commit_key`), and take the integer id too.

### Compatibility, every object
- Old `qa`, new server: `qa` sends integer ids, the server takes them. New `qa`, old server: `qa` uses
  `public_id` only when an answer has one (`Collection.public_id`, `token_public_id`); `qa auth logout` falls back
  to the integer id when a server rolled back without public ids answers 404.
- Every existing URL keeps working: routes take integer ids; pages' routes take both; `#12` milestone references too.
- Bodies keep integers where a client sends them (a collection's `inputs`, `exports` `ids`): the server takes both.
- The web app comes with its server, so it can send public ids. Rows from before the migration have none until the
  job: links use their integer id.

## Hiding integer ids
`api.hide_integer_ids` (`QABOARD_HIDE_INTEGER_IDS`, off by default): nothing the server sends names a row that has a
public id by its integer id. One place, `backend/integer_ids.py`:
- `scrub()`, an `after_request` on every JSON answer (streamed answers scrub their rows themselves: the audit
  log's export, CSV exports). It *replaces* integer ids rather than removing them: `id` takes the value of the
  `public_id` next to it, `<x>_id` of `<x>_public_id`; foreign keys without a neighbour (`FOREIGN_KEYS`: audit
  events' `meta`, a job's `data`...) are looked up, one query per table and answer; dicts keyed by ids are re-keyed.
  Clients that send back the `id` they read keep working, since requests take both kinds of ids. What clients sent
  (metrics, parameters, configurations, metadata: `OPAQUE_KEYS`) is never changed. `ci_commit_id` is dropped.
- Texts (messages, emails, file names, X- headers) name rows with `ref_of()` (or `name_of()` where the integer id is
  kept when the setting is off, e.g. exports' files).
- Rows without a public id would keep their integer id: the setting's `check` refuses to turn it on until the
  `public_ids` job filled every table, and Admin → Overview warns when such rows appear later (an older server
  during a rolling upgrade): run the job again.
- `qa`, the SDK and `qa mcp` read ids as integers or strings, and say so with `X-QABoard-Ids: public`. Older
  versions crash or lose a run's files on a string id (`isinstance(id, int)`, `int(collection['id'])`): with the
  setting on, requests from a `qaboard/*` User-Agent without the header answer 409 `client_outdated`
  (`Reason.CLIENT_OUTDATED`) with an `X-QABoard-Warning` to upgrade, which they print. Browsers and scripts get the
  scrubbed answers.
- New servers don't save it (`first_admin`): it refuses every older `qa`, a choice for admins who know their users.
  Released `qa` (1.2.0 and older) send no `qaboard/` User-Agent: they aren't refused, and fail on the answers.
- Checked by `integration_tests/test_integer_ids.py`: each table's ids come from their own range, every GET route
  (and the seed's POSTs) is called as an admin and a member, and no body or header may hold one of them.

What it costs: one parse and dump of every JSON answer, and a query per table with foreign keys in it.

## Milestone numbers
Milestones are named by people, in links and references (`qa gate --reference '#12'`): a 16-character random id is
hard to say or type. Like issues, they get a number in their project, `milestones.number`, unique per project
(`ix_milestones_project_number`), in `backend/milestone_numbers.py`:
- Migration d5a7c9e1f3b4 numbers existing milestones with their integer id, in small transactions, and builds the
  index CONCURRENTLY. Links and `#12` references from before (global ids) keep pointing to the same milestone,
  since `/<project>/milestone/12` now looks for number 12 of the project first.
- **Numbers are never given twice** in a project, even once their milestone is deleted: its links and `#12`
  references then find nothing, rather than another milestone. Each project counts the numbers it gave,
  `projects.last_milestone_number` (nullable, no default: added without a table rewrite), which only grows; the
  migration fills it with the project's highest number, after numbering the milestones, and never lowers it.
- New milestones take the counter + 1 (`next_number`): one `UPDATE projects ... RETURNING`, whose row lock lasts
  until the transaction commits, so milestones saved at once wait for each other; the unique index refuses any
  duplicate. The counter starts from `greatest(counter, max(number))`: projects whose milestones were numbered
  before the counter was filled. Milestones an older server saved without a number (rolling deploys, rollbacks;
  it doesn't know the counter) are numbered under the same lock when the next one is saved: their id when it's above
  the counter (an id the project never gave, and what the older server's links used), else the next number.
  Imported personal milestones are numbered one by one the same way.
- Shared and personal milestones share the numbering: a number names one milestone, whoever saved it.
- `GET /api/v1/milestones/<ref>?project=`: a number of the project, else an integer id of the project's milestones;
  a public id anywhere; without `project`, an integer id anywhere (older clients). `#<ref>` references in compare
  are looked up in the commit's project the same way.
- `public_id` stays: API clients and older links use it, and links to a milestone of another project (`?vs=`) use it.
  The web app's links, `qa mcp` and messages use the number.
- `api.hide_integer_ids` keeps numbers: they're not ids. They tell how many milestones a project had, to whoever can
  see the project (personal ones included); older milestones' numbers are their former ids, already in their links.

Collections are project-scoped too, but named by their name in links and `qa` (`ref`), so they keep public ids.

## What still exposes integers
- Without `api.hide_integer_ids`, `id` is in every answer next to `public_id`, for older `qa` and scripts.
- With it: the ids of a job's errors (`job_errors`, Admin → Jobs) and admins' own tables, which have no public id.
- Ids in bodies sent by older clients (`docs/todo/security.md`): the server takes them, it doesn't send them.

## Next steps
1. Save the backfill as a scheduled job on new servers, or run it after the upgrade on its own.
2. Turn `api.hide_integer_ids` on by default once older `qa` versions are rare.
