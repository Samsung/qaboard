# Inputs in buckets

**Status**: implemented (experimental). User docs: `website/docs/inputs-in-buckets.mdx`.
Code: `backend/backend/bucket_inputs.py`, `backend/backend/api/input_buckets.py`, `qaboard/bucket_inputs.py`,
`webapp/src/utils/paths.js` (`input_file_path`), `webapp/src/viewers/images/compareWith.js`.

## The problem
Where the server doesn't mount the disks runs read (a hosted QA-Board, CI, laptops), an input is only a name to it:
- thumbnails are the previews runs send (`backend/input_previews.py`), small and lossy;
- the image and video viewers can't compare an output with its input, and used to say nothing about it;
- the server can't list a batch's inputs for the "Run tests" form, index inputs for smart search, or check files.

Uploading every input with its runs was rejected: it duplicates datasets into the server's storage, puts a cost on
the first run that is hard to predict, and gives inputs no name others can use. A "display proxy" sent by runs was
rejected too: it is a bigger thumbnail, with the same limits.

## The decision
Inputs that every party must read live in **object storage**, named by URL, and the project connects that bucket to
QA-Board **for inputs**:

    inputs:
      database: s3://team-datasets/camera     # input paths are keys under it: night/0001.png

- The **name is fully qualified** and the same for everyone: no path mappings, no "which machine's /data".
- **The server holds the credentials** (`backend/buckets.py`, like the buckets of runs and artifacts) and only
  reads. Machines that run get URLs signed for one file each. This is how MLflow's proxied artifact access and
  presigned-URL artifact repositories work; W&B's reference artifacts are the other model (the client has the
  cloud credentials, the server only keeps URLs and checksums), which we don't want: it puts cloud keys on every
  runner and the server still can't show the file.
- A scope connects **as many buckets of inputs as it wants** (purpose `inputs`; unlike `runs`, `artifacts` and
  `exports`, where one bucket takes the new files). A bucket of inputs is never written, so its policy and its
  connection test are read-only (`buckets.check_read_only`, `buckets.iam_policy`).

## How each side reads them
**The server** names an input in a bucket by a path nothing is at: `/qaboard-bucket-inputs/<bucket>/<key>`
(`bucket_inputs.virtual_path`). Everything that reads files by path then works unchanged: `bucket_files.find`
resolves it to a bucket and a key, so nginx proxies `/s/qaboard-bucket-inputs/...` (same origin, Range requests:
video works like images), the image server gets a signed URL, and thumbnails, value tiles and indexing read a copy
(`bucket_files.local_copy`, capped). The web app builds the same path (`input_file_path`) for the viewers' "vs input".

**`qa`** maps the URL to a local folder (`bucket_inputs.local_root`), so the rest of `qa` and the users' code keep
handling paths:
- a **mount**, when the machine says it has the files (`inputs.mounts`, `$QABOARD_INPUTS_MOUNTS`): nothing is
  asked of the server;
- else the **cache**, `<cache>/<bucket>/<key>` (`inputs.cache`, `$QABOARD_INPUTS_CACHE`, default
  `~/.cache/qaboard/inputs`): `qa batch` matches globs on a listing the server makes
  (`GET /api/v1/input-buckets/files`), `qa run` downloads its input with signed URLs
  (`GET /api/v1/input-buckets/input`: the file and its sidecars, or all of a folder input). A cache on a shared disk
  makes it one download per cluster.

What is sent to the server is always the URL (`bucket_inputs.name_of`), whichever folder stood for it.

## Who reads what
- `GET /api/v1/input-buckets*`: `project.read` on the project, with the project's buckets (also batch tokens:
  `BATCH_TOKEN_READS`).
- Virtual paths (`/s/`, the image server, thumbnails): the reader must read a project that the scope of a bucket
  reaching the file covers (`api/files.py` `reads_scope`: a project and its subprojects, a group's projects, `*`
  for who is signed in), and the file is **signed with that bucket's credentials** (`bucket_inputs.bucket_for`),
  never with another project's that reaches the same file.
- The image server asks without a user (nginx checked who asks): there any bucket that reaches the file signs
  (`for_any_reader`). So connecting requires reading a file (`check_read_only` fails on an empty folder):
  credentials that can list but not read can't be used to name another team's files.
- `s3://name` doesn't say the storage: on one server a bucket name is one storage for inputs (`buckets.save`
  refuses the same name at another endpoint).

Residual risks, accepted for now:
- Credentials that read part of the folder they are connected for, on a server where another scope's credentials
  read all of it: the image server's tiles are signed with either.
- On a multi-tenant server, the first to connect a bucket name for inputs keeps it (a tenant can't connect the
  same name at another storage). Admins disconnect it.
- Readers of public projects, signed in or not, get listings and signed URLs of the connected folder.

## When the server can't read an input
It says so instead of showing a preview as if it were the file:
- `GET /api/v1/inputs/<id>` answers `not_read: {reason, message}`: `bucket_not_connected`, `bucket_refused`,
  `repository`, `on_runners`. The input viewer tags the preview with it.
- The viewers' "vs" menu lists the input greyed out with the reason (`inputNotRead` in `compareWith.js`), on
  servers that don't read runners' folders (`/api/v1/config` `storage.data_folders`) and for unconnected buckets.

## Did agents already solve this?
No. A team's `qa agent run` sees the inputs, but the server still doesn't: with agents the "Run tests" form says
`unlisted` and lets people start without the list, and viewers have no file. Buckets fix both for the server.
Listing through an agent remains possible later for inputs that can't be in a bucket.

## What's left
See `docs/warts.md` ("Inputs in buckets"). Main ones: the cache is never evicted; filters that read files at batch
time (`metadata()`, custom `iter_inputs`) on inputs not downloaded yet; S3 API only; annotation sources.
Done since: the cache checks sizes and modification times (the listing's `modified`), downloads are locked per file
(runs that start together download once), `start_run(database="s3://...")` fetches its input, thumbnails answer
from their cache (or 304) after a HEAD and copy the file only to make one, and the Inputs page names a bucket's
folders by their URL.
