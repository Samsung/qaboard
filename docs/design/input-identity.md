# Input identity: who shares an input

Status: accepted (2026-12). Release 1 is built (`test_inputs.scope`, `inputs.shared_by`, `backend/inputs/scopes.py`);
release 2 (the split of relative inputs on servers that share theirs) is not. Follows `inputs-and-collections.md` (inputs are
`test_inputs`: `database` + `path`, unique on the server) and `docs/data-plan.md` (QA-Board is a catalog of inputs,
not their store). A first draft proposed more (one row per canonical location, merged rows, path rules applied when
results arrive): a review against the code cut it, see "What was cut".

## The problem
An input is a row `(database, path)`, unique on the server, with one `data.metadata`.

1. **Shared by everyone.** Two teams that name the same path share a row and its metadata. `POST /inputs` with a path
   someone else uses links their row to your project and merges your metadata into it (`docs/todo/inputs.md`). Fine
   when all projects are one company's, wrong when namespaces belong to different people.
2. **Ambiguous for relative databases.** `database: tests/data` is relative to a repository: two repositories'
   `tests/data/a.png` are one input, with one metadata and one list of runs (`docs/todo/inputs.md`).

Not problems this proposal solves (and why, below): the same file named through two databases is two inputs; a
dataset that moves changes identity.

## Proposal
**One column: `scope`, who shares the input.** Decided by the server from who sends, never read from the client.

```
test_inputs
  scope   text not null default ''    '' the whole server, 'ns/<namespace>', 'repo/<project id>'
  unique (scope, database, path)      next to, then instead of, unique (database, path)
```

- A **relative database** (inputs in the repository): `repo/<the repository's root project>`. On every server: fixes
  (2). Subprojects share their root project's inputs: their paths are relative to the repository's root in every
  other feature. The root project: the project of `project_repos` with an empty `subdir` when the project is
  linked, else the project id without its subproject (`data.git`'s path), else the project id. Computed once in
  `input_scopes.scope_of(project, database)`, stored on the row.
- Otherwise the setting **`inputs.shared_by`**: `server` (default: scope `''`, today's behaviour) or `namespace`
  (scope `ns/<first segment of the project id>`, the namespaces of `user-management.md` Appendix G): fixes (1),
  metadata included, with no per-project metadata to design.
- Scopes are strings the server computes: other ways to share (an organization of several namespaces, a group of
  projects) are new values of the setting and new prefixes, not a new schema.
- `database` and `path` never change on a row, and rows are never merged. The folders of runs sent by old clients
  are computed from the row's `path` (`Output.output_folder`), the web app and `compare.py` pair runs across commits
  by these strings, and collection versions are immutable lists of ids: identity that moves would rewrite history.
- `full_path` stays the generated column it is. Search, folders and collections' `only`/`exclude` rules read it and
  must answer like `qa` does on the client (`test_input_filters.py`).

### Conditions
- `inputs.shared_by: namespace` needs `ingest.auth: token`: without a token anyone names any project id, hence any
  namespace, and overwrites its inputs' metadata. The setting is refused otherwise (and the reverse change too).
- Changing `inputs.shared_by` on a server with inputs runs the same job as the split below (by namespace instead
  of by repository). Until that job exists for namespaces, the setting is refused when `test_inputs` isn't empty.

As built (release 1), differences with the plan below:
- With `inputs.shared_by: namespace`, results always need a token (the server doesn't read `ingest.auth` then),
  rather than refusing the setting: it also holds when the setting comes from the environment.
- Relative databases get their `repo/` scope only with `inputs.shared_by: namespace`, until release 2 splits the
  rows of servers that share their inputs.
- The unique constraint on (database, path) is dropped by the server the first time a scope is used
  (`input_scopes.ensure_scoped_uniqueness`), not by a migration: servers that share inputs keep it until release 2.

### Defaults
A server someone starts for their team works without configuring any of this: one storage shared by everyone, one
catalog of inputs (`inputs.shared_by: server`), server-wide path mappings. Servers whose namespaces belong to
different organizations choose `namespace` at setup, with tokens. Existing servers keep sharing everything: with
one storage for the whole site, it is the right behaviour.

### No "root" entity, nothing new in the UI
A table of roots (`input_roots(scope, name, location)`, inputs as `root_id + path`) was considered. Its case: a
dataset that moves is one row to update, and mounts, permissions and quotas get a named thing. Against it: one file
gets several identities as soon as a root is declared inside another, uniqueness can't be a constraint, roots that
appear with the first run make identity depend on arrival order, and the UI has no use for it. The Inputs page
starts its breadcrumb at the deepest folder all visible inputs share: a project whose inputs are in two places sees
two top folders, and one otherwise. Scopes are never shown: a user only sees inputs of scopes their project reads.

## Where the code changes
One function decides the scope; every lookup by `(database, path)` adds it:
- creation: `TestInput.get_or_create` (`api/outputs.py`), `input_catalog.add_inputs` (its `ON CONFLICT (database,
  path)` and the joins after it), the storage scan's import (`jobs/storage_actions.py`);
- lookups by strings: `redo.py`, `milestones.py`, `export_to_folder.py`, `InputFilters.in_database`. Pairing
  across commits (`compare.py`, `webapp/src/matching/match.js`) compares strings of runs the user already reads:
  unchanged.
- Reads by id are already checked per project (`input_seen_from`); collections reference ids: unchanged.
- Personal namespaces: `alice/foo` running a team's collection creates rows in `ns/alice`; "batches that ran it"
  on the collection's ids won't list those runs. Accepted: say so in the docs of the setting.

Who reads an input's *file* is unchanged (the file rules, data folders). Servers that don't mount inputs show
previews that `qa` sends: a separate change (`data-plan.md`), keyed by input id, so it follows the scope.

## Migration
Two releases, each safe to stop at, old and new code running side by side during each deploy.

1. **Add.** `scope` (default `''`: no rewrite) and a unique index `(scope, database, path)` built concurrently
   *next to* the existing one. New code writes and filters by scope; every row has scope `''`, or `ns/...` on new
   servers. Old replicas keep working: both indexes hold while scopes are `''`, and a server with
   `inputs.shared_by: namespace` is a new server, with no old replicas.
2. **Split relative inputs per repository**, then drop the old index. A job, per relative-database row used by
   several repositories (`input_projects` says which): the repository with the most runs keeps the id, each other
   gets a copy (metadata included); their `outputs.test_input_id` are repointed in id-ranged batches (four indexes
   on that column: slow, resumable, with a progress record), `input_projects` recomputed (`runs`, first/last run),
   `live_changed()` called (raw SQL bypasses the ORM events). Collection versions are immutable: their members keep
   the original id, which a version's project may no longer own. Members are repointed only inside *the same
   project's* collections; versions inherited by other repositories keep reading the original (they named that
   project's file). The job reports what it split; rows used by one repository only get their scope with an UPDATE.
   The old index is dropped a release after the job ended everywhere.

## What was cut, and why
- **One row per location, merged rows, redirects.** `Output.get_or_create` deletes all but the newest of the runs
  it finds for one (batch, input, platform, configuration, parameters): merging two spellings of a file makes such
  duplicates, and the next result deletes runs. Merging also changes the folders of old clients' runs and what
  pinned collection versions hand to `qa`. The gain was only the Inputs page listing a file's runs together.
- **`location` replacing `full_path`.** Needs PostgreSQL 13 to keep the column (`DROP EXPRESSION`; the compose file
  ships 12), and old replicas read `full_path`.
- **Path rules applied when results arrive.** Rules edited after data exists split inputs until a rewrite job
  runs; today's mappings are also regular expressions and case-insensitive on Windows. `path_mappings` stay what
  they are: display and mounts on clients. Moving a dataset stays a known limit (`docs/todo/inputs.md`).

## Related gaps (not this proposal)
- **Path mappings per namespace or project.** The Linux/Windows mappings (`QABOARD_PATH_MAPPINGS`) are one list for
  the server: right when one storage is shared, wrong when each organization mounts its own. Keep the server's as
  the default, let a namespace's or a project's admins override them (the web app and `qa` already get them from
  `/api/v1/config`: answer the project's). Listed in `docs/todo/inputs.md`.
- **Inputs QA-Board doesn't fetch.** Runs expect inputs to exist where they run. With relative inputs per
  repository, a flow where datasets are downloaded into the checkout (`./data`) before runs becomes workable, but
  nothing describes where an input comes from or fetches it. How teams store datasets decides the design: a
  thread of its own (`docs/data-plan.md`).

## Open questions
- **How many relative-database inputs are shared by several repositories** on the large servers: decides how long
  step 2 runs. Count before building it:
  `select count(*) from test_inputs t where database not like '/%' and (select count(*) from input_projects p where p.test_input_id = t.id) > 1`
  (to refine: projects of one repository count once).
- **An organization with several namespaces**: one first segment is one scope. Enough until that exists.
- **Thumbnails** are cached by file path, server-wide: harmless (reading goes through the file rules).
