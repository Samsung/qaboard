# QA-Board on real S3 servers
Which S3 servers work with QA-Board? This runs it on seven, and prints a table: [RESULTS.md](RESULTS.md). What we learnt
on the way: [FACTS.md](FACTS.md). The page for users, whose commands are run too:
[S3 servers that work](../../../website/docs/storage/s3-servers.mdx).

```bash
tests/realworld/s3/run.sh                  # all of them, ~10 min
tests/realworld/s3/run.sh garage           # one, ~3 min
tests/realworld/s3/run.sh --only policy    # some checks (their ids: checks.py), without a QA-Board server
tests/realworld/s3/run.sh --moto           # also moto, which the unit tests use: what it lets through
tests/realworld/s3/run.sh garage --keep    # leaves the runs and servers up; then --down
```

It exits with 1 when a check fails, and cleans up. It proves that, on each server:
- **what the backend signs does one thing**: another size, bytes, key, method or part, or an expired URL is refused, and
  nothing is kept (`checks.py`, with the functions of `backend/backend/buckets.py`);
- **the product works on it** (`product.py`): `qa batch` with inputs from a bucket, `start_run()`, 130 MB in parts, files
  through our nginx, tiles from the image server, thumbnails, artifacts, exports, and deletes that leave nothing;
- **the docs' setup passes the connection test** (`setup.py`), and so does nginx in front of the server, or the errors say
  what it changes (`proxies.py`).

On the first of them only, **a storage quota holds** with 80 runs sending at once to 4 backend processes (`load.py`).

`≠` marks where a server does otherwise than AWS, as `providers.py` says: a new difference fails, and so does one that is gone.

**Needs** Linux (containers use the host's network), Docker, `uv`, `git`, `jq` and `curl`. PostgreSQL and Redis: installed, or
in Docker (`tests/scripts/dev.py`). Ports 5350-5380. Its state is in `.state/`, apart from your development server's.

**Costs** (December 2026, 4 CPUs): 5.8 GB of images on disk (1.6 GB to download; Ceph is 2.1 GB of them, `run.sh garage` needs 0.9), 2.3 GB of
data while it runs, and 6 GB of free RAM for all of them. `run.sh` leaves the images: `docker image rm` those you don't keep.

**Versions**: in `providers.py`, by tag. To upgrade one: change its tag there and in `website/snippets/s3/`, run
`run.sh <name>`, then `run.sh --moto --write`, and update the docs page.

Behind a proxy with its own CA: Docker pulls through its daemon's settings. Building the image server's image needs yours:
build it your way, and name it with `RW_CANTALOUPE_IMAGE`.
