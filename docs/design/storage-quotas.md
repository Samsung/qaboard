# Storage quotas
Limits on what projects and people store, set by admins and by projects' owners, with requests for more.
Code: `backend/backend/quotas.py` (what a quota is, admission, usage), `backend/backend/api/quotas.py` (who sees and
sets what), `backend/backend/models/Quota.py`, `webapp/src/quotas/`. User docs: `website/docs/user-guide/storage-quotas.mdx`,
`website/docs/backend-admin/storage-quotas.mdx`. It replaces the plan in `bring-your-own-bucket.md` §6.

## 1. What a quota is
A limit in bytes on what a **subject** stores in a **place** (table `storage_quotas`: `subject`, `scope`, `user_name`,
`place`, `limit_bytes`).

| Subject | Counts | Rows |
|---|---|---|
| `project` | one project | `scope` = its id. A scope `team/` or `*` is the **default of each** project there |
| `group` | the sum of the projects under `team/`, or `*` for the server | `scope` ends with `/`, or is `*` |
| `user` | one person, all projects together | `user_name`, or `*`: the default of each person |
| `member` | one person in one project | `scope` = the project, `user_name` or `*` (the project's default); with a scope `team/` or `*`, the admins' default for each person of each project there |

| Place | Is | Whose limits |
|---|---|---|
| `server` | what the server provides: its disk, and the buckets admins connected for a group or all projects | admins |
| `bucket` | the bucket a project connected itself (a `buckets` row whose scope is a project) | the project's owners |

- **The most specific row wins**: a member's own limit, else their project's default, else the closest group's, else
  `*`. `limit_bytes` NULL is "no limit", and wins over defaults too (to exempt a project). No row at all: no limit.
- **A file must fit everywhere above it** (`quotas.checks`): the member, the user, the project, each group. The first
  that is full is named in the refusal.

## 2. Who decides: the self-service model
Admins hand out shares, owners split theirs, and everyone can ask for more where they are limited.

| | Admins | A project's owners (`project.access`) | Anyone who sends results |
|---|---|---|---|
| Defaults for every project and person, groups' limits | set | | |
| A project's limit in the server's storage | set | **ask** admins | |
| A person's limit for all their projects | set | | **ask** admins |
| The default of the project's people, a person's limit in the project | set | **set**, and decide requests | **ask** owners |
| The project's limit in its own bucket | set | **set** | |

Owners can give a member more than the admins' default: the project's limit is what bounds the project. That is the
point: admins size projects, they don't arbitrate between colleagues.

Requests (`quota_requests`) name the limit wanted, not a difference; one pending request per person and limit; the
decider approves that or another size, with a word. Emails go through `sign_in.access.notify` (owners, or admins and the
access-request webhook), as for project access. Everything is in the audit log (`quota.*`, `quota_request.*`).

## 3. Usage: what is counted
`storage_usage` (per batch and user, kept by the jobs worker) gained `bucket_bytes` and `deleted_bucket_bytes`: what
runs have in their project's own bucket (`data.storage_bucket`, measured by the server once files moved; before, the
size the run said).

- `server` usage = `bytes - bucket_bytes` (clamped at 0) `+ deleted_bytes`: live runs, and what deleted runs left on disk.
- `bucket` usage = `bucket_bytes + deleted_bucket_bytes`.
- Runs in a bucket admins provide count as `server`: the operator pays for it.
- **Running runs**: a run only says its size when it ends. Until then, what it was allowed to send is in
  `storage_admissions` (one row per run, written by the processes that admit, at most every 2 s each).
- **What a run says is a floor, not the count**: `data.storage` is the client's to write (and to lower later, by
  updating the run). For runs whose files the server stores, the server knows better: once a run ended, the usage
  refresh moves its admission row to `storage_received` (`quotas.settle`, one `DELETE ... RETURNING` into an upsert,
  before the aggregate and in its transaction), and `storage_usage` counts the run as
  `greatest(data.storage, storage_received)` (`storage_usage.RUN_SIZE`). Runs that never say their size (killed)
  count what they sent. The full rebuild and the incremental refresh both go through `_refresh`: moving a row doesn't
  change the total, so they agree.
  - `storage_received` is a table, not a key of `outputs.data`: requests save `data` whole, from what they read
    before, and would overwrite a key the jobs worker wrote meanwhile.
  - **It is reset when the server measures**: a run that starts again (its folder is emptied: `clean_run_dir`) starts
    from what is left there, nearly always 0; deleting some or all of a run's files replaces it with what is left (`Output.measure_left` →
    `quotas.measured`). Deleted runs count `data.storage_left` (a server-only key), as before.
  - **It overcounts on purpose**: a file sent twice (overwritten, or sent again after a dropped connection) is
    admitted twice and counted twice, until one of those resets. Uploads that fail on the server (`save_file`, a
    bucket that refuses a relayed file) are released (`quotas.release`).
  - **Runs in their project's own bucket** keep the size they say, or what they sent when they say none: the server
    measures that bucket (`data.storage_bucket`) once their files moved, and counting overwritten files there would
    charge the server's storage for the bucket's bytes. Shared-storage runs send nothing: what they say is all we know.
  - **Runs done again count once** (`quotas.starts_again`): their previous attempt's files are deleted when they start,
    but `storage_usage` has them until the jobs worker counts the batch. Taking the run off that number can't be exact:
    we don't know what it has of a run, only of its batch. So the run gets its rows in `storage_admissions` and `storage_received` as it
    starts (a run that never ended before has only the first), and `quotas.measure` counts the batches with such runs
    from their runs, like the jobs worker will, in place of what `storage_usage` (and so `storage_totals`, the sums
    per project and user that quotas read: `backend/storage_totals.py`) has of these batches. In one SQL statement: a rerun of a rerun, or the jobs worker in the middle, can't make a batch count less than it stores.
    The size the previous attempt said (`data.storage`) is forgotten too, else it counts until the run ends.
    What couldn't be deleted still counts: files left in the folder, or in a bucket where QA-Board may not delete.
    A run that moves from a shared storage to sending its files keeps its size until it ends: nobody deleted them.
  - Servers without any quota row admit without counting: their runs count what they say.
- **Whose a run is**: the account that sent it when the server knows it (`data.submitted_by`), else the name it
  claims (`data.user`): `storage_usage.RUN_USER`. Admission knows the sender's account: counting by the claimed name
  would let people spend a colleague's quota. The Storage usage page and "delete my runs" use the same rule.

## 4. Admission
`quotas.admit(project, user, size, where, bucket, output_id)`, called with exact sizes before any byte is received
(the four call sites: a run's file, a run's upload plan, and the same for commits' artifacts).
- No rows: returns at once, reads nothing.
- Rows: per process, limits are cached 30 s and each subject's usage 60 s; what the process admits is added to its
  view at once. That read is quick and can count a run done again twice: enough to say that a file fits. Before
  refusing, usage is read again, exactly (§3): someone may have deleted runs, or done them again.
- Plans are admitted as a whole (up to 1000 files): a run isn't half sent to a bucket.
- A refusal is `507`, `reason: quota_exceeded`, with `scope` (member, user, project, group), `id`, `place`, `limit`,
  `used`, `needed` and a message that says who is full and the two ways out. `qa` and the SDK already show it and
  stop sending the run's files; the run itself goes on.
- `storage.quota_mode` is `report` by default: everything is admitted (and counted), the pages show who is over.
  Admins turn on `enforce` once their limits look right: setting a limit never starts refusing files by surprise.
- A database error admits: quotas never break ingestion.

**How exact.** A process reads usage again after 60 s, or as soon as it admitted 1/16 of the room it saw
(`SHARE_OF_ROOM`): the closer the limit, the more often. What the other processes admitted in the last 2 s is what can
go over. Measured (`tests/realworld/s3`, 4 uWSGI processes, 80 runs that send 5 MiB each, 16 at a time, a limit of 100 MiB):
110 to 120 MiB stored, 345 to 365 before processes looked again. Groups' limits only follow the 60 s (no index serves
their sum): there, each process can admit all the room it saw. It stops a runaway batch, it isn't a reservation system.

**What it costs** (measured on the dev server, one process, December 2026):
- no limit set on the server: nothing (one cached check, no query; the limits are re-read every 30 s);
- limits set: ~11 µs per file, no query; per process, 2 small queries per subject a minute (indexed, but for groups:
  `docs/todo/storage.md`), or each 1/16 of the room it fills, and one upsert of what it admitted every 2 s while runs send files;
- the first file after the caches expire: ~10 ms (9 queries);
- a file about to be refused while batches are done again: ~30 µs per run of those batches (150 ms for 5 000 runs, their
  `data` out of line), once a minute per process when it fits after all, else for each file refused; without reruns,
  one more small query;
- a run that starts again: ~2 ms (two small rows);
- the usage refresh the jobs worker already ran: one more `EXISTS` per run on the buckets' URLs, one `DELETE` on
  `storage_admissions` (a row per running run), two more columns, and a join on `storage_received` by its primary
  key (a row per ended run that sent its files to the server, written once when it ended).

### What `qa` says once files were sent
`quotas.left` returns the limit with the least room left among those at `storage.quota_warn_at` or more, with a message
built from the same words as refusals (`_in_words`). In `report` mode it says that nothing is refused.
- **Where**: `storage_quota` in the answer to the request that ends a run (`POST /output/`), which comes after its last
  file: no request more, and older `qa` ignore it. The runs of a `qa batch` say nothing (`QA_BATCH`); it asks once at the
  end, `GET /output/<id>?storage_quota=1`, for the batch of that run. `qaboard/storage_quota.py` prints it.
- **Right after the last file**: usage is read again, with this batch counted from its runs, like batches with runs done
  again (§3). It sees what other processes received and didn't write yet. Other batches' files of the last 2 s can be
  missing.
- **What it costs**: nothing without limits; else ~2 indexed queries per limit when a run ends, plus a read of the
  batch's runs for each limit that may be nearly full. Groups' sums are only read again near their limit.

### Emails when a quota fills
`backend/quota_alerts.py`, after each storage usage job: projects' quotas to their owners, people's to themselves,
groups' to their owners, else admins; once at `storage.quota_warn_at`, once when full, again only after the usage
went back under the level (`quota_alerts` keeps what was sent). Members' quotas send nothing.

## 5. Costs
An estimate: `bytes × price`. The price is what people tell us, per TB per month: `storage.price_per_tb_month` for
the server's storage, `price_per_tb_month` on each bucket (the form suggests list prices). We don't ask buckets:
S3's API has no price, and a bill depends on storage classes, discounts, requests and egress we can't see. The UI says
"an estimate, of storage alone".

## 6. What isn't there
- **Shared-storage runs** write without asking the server: quotas show them over, nothing refuses them. The storage's
  own quotas do that.
- **Commits' artifacts** are refused when a limit is full, but their size isn't counted (no size is kept per commit).
- **Inputs, exports, thumbnails** aren't counted.
- **No Prometheus metric** of how full quotas are: one per project would let sites alert.
- **Limits per group of people** (LDAP groups), and limits in time ("until March").
- Storage classes and lifecycle rules of buckets aren't read (cost estimates assume one price).
