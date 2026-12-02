# Inputs page benchmark

What the Inputs page asks for when a filter changes (a page, the count and folders, the metadata facets), timed on a
realistic project. Measured with it: `docs/design/inputs-and-collections.md` ("Cost").

- `dataset.sql`: project `cam/isp` with 20k inputs and 15 metadata keys of mixed types, a year of CI (3,000 commits,
  6,000 batches, 2.6M runs, those older than 4 months deleted), a subproject, and 4 other projects with 200k inputs.
  Run it once on an empty database with QA-Board's schema (`alembic upgrade head`): it assumes input ids from 1.
- `hidden_inputs.sql`: project `bench/p` with 20k inputs that have runs and `-v hidden=N` inputs whose runs were all
  deleted, for the live filter's refresh (`input_catalog.refresh_hidden`).
- `bench.py`: times `list_inputs` as the API calls it, for a few filters (`SCENARIOS`), median of `--repeat`.
- `answers.py`: the metadata facets' answers for many filters and scopes, as JSON: the same before and after a change.

PostgreSQL 12 and 16, as `docker-compose.yml` runs them (with `services/db/qaboard.conf`):
```bash
docker run -d --name pg12 -p 5412:5432 -e POSTGRES_PASSWORD=password -e POSTGRES_USER=qaboard postgres:12-alpine
(cd backend/backend && QABOARD_DB_HOST=127.0.0.1 QABOARD_DB_PORT=5412 uv run alembic upgrade head)
cd backend
PGPASSWORD=password psql -h 127.0.0.1 -p 5412 -U qaboard -d qaboard -f benchmarks/inputs/dataset.sql   # a few minutes
QABOARD_DB_HOST=127.0.0.1 QABOARD_DB_PORT=5412 uv run python benchmarks/inputs/bench.py --repeat 7
```
