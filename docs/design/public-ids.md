# Public ids of runs

Status: first step shipped (December 2026): runs. Next: batches.

## Why
Runs are named by their integer primary key in URLs (`?filter=id:184467$`), API paths (`/api/v1/output/184467`),
answers, emails, CI comments, webhooks and the tools of `qa mcp`. On servers whose users don't trust each other
(several organizations, servers reachable from the internet) sequential ids:
- tell how many runs the server has and how fast it grows, and roughly when a run was created;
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

## Migration: lazy assignment, then a job
`a7c3e5f1b9d2` adds a nullable `varchar(32)` (no table rewrite, no lock beyond a moment) and a unique index built
`CONCURRENTLY` (outside the migration's transaction; an index left invalid by an interrupted run is dropped and built
again). New runs get a public id when they're created.

Old runs are **not** backfilled in the migration: a single `UPDATE` of a table with tens of millions of rows would
hold row locks for a long time, bloat the table and make the upgrade's downtime depend on the table's size. They
keep using their integer id (`public_id` is null in answers) until an admin runs
`qaboard-admin jobs start public_ids` (`backend/jobs/public_ids.py`): pages of 5000 runs by id, each in its own
transaction, resumable (`progress.resume`), retried on a collision. It reports `runs_left` at the end: runs created
meanwhile by an older server (a rolling deploy) are given one by starting it again.

Downgrade drops the index and the column: links with public ids stop working, integer links keep working.

## Requests take both
- Routes use the `<ref:output_id>` converter: digits (to an `int`, at most 18 of them, larger than PostgreSQL's
  integers is a 404) or a public id. Handlers find the run with `ref_filter` (`find_output`/`readable_output` in
  `api/outputs.py`). `POST /api/v1/batch/redo` takes both in `output_ids`.
- Filters: what the web app and `qa` search for a run ends with `id:<public_id> id:<id>{changes}`
  (`filter_batch` in `webapp/src/utils.js`, `searched_text` in `qaboard/filters.py`, kept identical). Old links,
  `id:<id>$`, keep matching; new ones are `id:<public_id>`, without `$` (nothing else can match it).

## Where a run's id travels

| Where | Now |
|---|---|
| API answers (`Output.to_dict`, `/api/v1/compare`) | `public_id` next to `id`; compare's tests also `reference_public_id` |
| Web app links (failed runs' "show only this run", run menus' actions, manifests) | `run_ref(output)`: public id, else integer |
| Emails at the end of batches | the run's filter uses its public id |
| `Run.url`, `qa` run links, `qa runs --json` | `Run.public_id`; links use it when the server sent one |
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

## What still exposes integers
- `id` is still in every answer next to `public_id`, to who can read the run: dropping it would break older `qa`
  and scripts. Next: stop sending it to clients that say they know public ids, then deprecate.
- Batches (`/api/v1/batch/<id>`, `batch_id` in answers), milestones, collections, inputs, users, groups, tokens,
  access requests and jobs keep sequential ids (`docs/warts.md`, Security).

## Next steps
1. Batches: `batches.public_id`, the same converter on their routes, `batch_id` in answers and links.
2. Save the backfill as a scheduled job on new servers, or run it after the upgrade on its own.
3. Stop sending integer ids to clients that send public ids (a `qa` version header), and to anonymous readers.
4. Milestones and collections, which are shared by link.
