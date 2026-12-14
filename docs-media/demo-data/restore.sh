#!/bin/sh
# The demo-data image's entrypoint: restores the docs' demo projects into a QA-Board server, once, then exits. Each time
# it runs after that, it moves the demo's dates to the present.
#   restore.sh          the results and the database
#   restore.sh database   only the database
# - The results go to $QABOARD_DEMO_RESULTS (default /mnt/qaboard), the path the database has. Skipped when
#   .qaboard-demo/restored is already there.
# - The database is restored unless it already has QA-Board's tables: existing data is never touched.
#   Restore it before the backend starts the first time: the backend creates empty tables when it starts.
#   It connects like the backend: QABOARD_DB_HOST, QABOARD_DB_PORT, QABOARD_DB_NAME, QABOARD_DB_USER, QABOARD_DB_PASSWORD.
# - Concurrent restores (e.g. several backend replicas) wait for each other, then skip.
# - Dates move with the restore: the snapshot's T0 (the demo's "now", in metadata.json) becomes the time of the restore,
#   so that the demo commits look recent: the database's dates (shift-dates.sql), and the modification times of the
#   demo's files and folders (mtimes.txt), which the file browser shows. The database keeps the demo's T0
#   (qaboard_demo.state).
# - Dates follow the time: when it runs again and the demo's T0 is more than QABOARD_DEMO_REFRESH_AFTER seconds old
#   (default 3600), the demo projects' dates up to T0 move to the present, and T0 with them: other projects, users and
#   sessions are left as they are. Dates after T0 (what people did since) aren't moved that time: nothing moves past
#   now. QABOARD_DEMO_REFRESH=0 leaves the dates as they are. Docker Compose runs it at each `docker compose up`, the
#   Helm chart when the backend starts and every day (demoData.refresh).
#   Databases restored before T0 was kept: their T0 is when the restore saved the "Things to try", if they have the
#   demo projects.
# - With the database, the demo projects' "Things to try" (showcases.json, the web.showcases setting): views worth
#   opening first. Their links name commits, never dates, so that they work whenever the data is restored.
# Used by deployments/quickstart/compose.yml and the Helm chart's demoData (charts/qaboard/values.yaml).
# The image is built by docs-media/snapshot.py image, see docs-media/README.md.
set -eu

results="${QABOARD_DEMO_RESULTS:-/mnt/qaboard}"
export PGHOST="${QABOARD_DB_HOST:-db}" PGPORT="${QABOARD_DB_PORT:-5432}" PGDATABASE="${QABOARD_DB_NAME:-qaboard}"
export PGUSER="${QABOARD_DB_USER:-qaboard}" PGPASSWORD="${QABOARD_DB_PASSWORD:-password}"
timeout="${QABOARD_DEMO_DB_TIMEOUT:-600}"
mode="${1:-all}"

log() { echo "[demo-data] $*"; }

# Gives the demo's files and folders their modification times in the snapshot, moved by $1 seconds.
# /demo/mtimes.txt has a "<mtime> <path>" line for each folder (busybox's tar gives them the time of the restore) and
# file, sorted by time, except hard links (copies of a file are links to it) and symbolic links. One touch for the
# paths of the same time.
set_mtimes() {
  seconds=$1
  previous=
  set --
  while IFS= read -r line; do
    mtime=$((${line%% *} + seconds))
    if [ "$mtime" != "$previous" ] || [ $# -ge 100 ]; then
      if [ $# -gt 0 ]; then touch -c -d "@$previous" "$@" || true; fi
      set --
      previous=$mtime
    fi
    set -- "$@" "$results/${line#* }"
  done < /demo/mtimes.txt
  if [ $# -gt 0 ]; then touch -c -d "@$previous" "$@" || true; fi
}

# Called by psql below, while it holds the lock, with QABOARD_DEMO_SHIFT: how much to move the snapshot's dates.
# results: restores the results unless they're there. mtimes: moves their modification times, unless they moved by
# about that much already (.qaboard-demo/shift, within QABOARD_DEMO_REFRESH_AFTER).
if [ "$mode" = mtimes ]; then
  moved=$(cat "$results/.qaboard-demo/shift" 2>/dev/null || true)
  case "$moved" in ''|*[!0-9-]*) moved=0 ;; esac
  behind=$((QABOARD_DEMO_SHIFT - moved))
  if [ -f "$results/.qaboard-demo/restored" ] && [ "${behind#-}" -ge "${QABOARD_DEMO_REFRESH_AFTER:-3600}" ]; then
    log "Moving the modification times of the results like the database's dates (${QABOARD_DEMO_SHIFT}s after the snapshot)..."
    set_mtimes "$QABOARD_DEMO_SHIFT"
    echo "$QABOARD_DEMO_SHIFT" > "$results/.qaboard-demo/shift"
  fi
  exit 0
fi
if [ "$mode" = results ]; then
  if [ -f "$results/.qaboard-demo/restored" ]; then
    log "The results are already in $results"
  else
    log "Restoring the results into $results..."
    mkdir -p "$results"
    # Files with the same content are hard links in the archive: they stay hard links
    tar -x -o -f /demo/results.tar -C "$results"
    log "Moving their modification times by ${QABOARD_DEMO_SHIFT:-0}s, like the database's dates..."
    set_mtimes "${QABOARD_DEMO_SHIFT:-0}"
    mkdir -p "$results/.qaboard-demo"
    echo "${QABOARD_DEMO_SHIFT:-0}" > "$results/.qaboard-demo/shift"
    cp /demo/demo-data.txt "$results/.qaboard-demo/restored"
    log "Restored $(du -sh "$results" | cut -f1) of results"
  fi
  exit 0
fi

log "$(cat /demo/demo-data.txt)"
log "Waiting for the database ($PGHOST:$PGPORT)..."
start=$(date +%s)
until pg_isready -q -t 5; do
  if [ $(($(date +%s) - start)) -gt "$timeout" ]; then
    log "ERROR: the database didn't answer in ${timeout}s"
    exit 1
  fi
  sleep 2
done

# In one session, that holds an advisory lock until it ends. Query results go to /dev/null, \echo to the logs.
with_results=1
if [ "$mode" = database ]; then with_results=0; fi
refresh=1
if [ "${QABOARD_DEMO_REFRESH:-1}" = 0 ]; then refresh=0; fi
psql -X -q -v ON_ERROR_STOP=1 -v with_results="$with_results" -v refresh="$refresh" \
  -v refresh_after="${QABOARD_DEMO_REFRESH_AFTER:-3600}" -o /dev/null <<'EOF'
SELECT pg_advisory_lock(5151);
SET client_min_messages TO warning;
-- The dates move by the time since T0: seconds only, so that they don't depend on time zones. Times are seconds since
-- 1970: demo_snapshot is the snapshot's T0, demo_t0 the demo's T0 in the database.
\set metadata `cat /demo/metadata.json`
SELECT floor(extract(epoch FROM coalesce((:'metadata'::jsonb ->> 't0')::timestamptz, now())))::bigint AS snapshot \gset demo_
SELECT floor(extract(epoch FROM now()))::bigint - :demo_snapshot AS shift \gset demo_
\setenv QABOARD_DEMO_SHIFT :demo_shift
\if :with_results
  \! /demo/restore.sh results
  \if :SHELL_ERROR
    DO $$ BEGIN RAISE EXCEPTION 'could not restore the results'; END $$;
  \endif
\endif
SELECT to_regclass('public.projects') IS NULL AS empty \gset
\if :empty
  \echo [demo-data] Restoring the database, its dates moved by :demo_shift s...
  BEGIN;
  \i /demo/db.sql
  \set demo_before infinity
  \set demo_projects ''
  \i /demo/shift-dates.sql
  -- the demo's T0, that later runs move to the present
  CREATE SCHEMA qaboard_demo;
  CREATE TABLE qaboard_demo.state (t0 timestamptz NOT NULL);
  INSERT INTO qaboard_demo.state (t0) VALUES (to_timestamp(:demo_snapshot + :demo_shift));
  -- the views worth opening first in the demo projects, shown as their "Things to try" (web.showcases)
  \set showcases `cat /demo/showcases.json`
  INSERT INTO settings (key, value, updated_at) VALUES ('web.showcases', jsonb_build_object('value', :'showcases'::jsonb), now())
    ON CONFLICT (key) DO NOTHING;
  COMMIT;
  \echo [demo-data] Restored the database
\else
  \echo [demo-data] The database already has QA-Board tables: the demo is not restored again
  \if :refresh
    -- The demo's T0: kept since the restore, else when the restore saved the "Things to try", if the demo projects
    -- are there. Unset when it's not the demo's database.
    SELECT to_regclass('qaboard_demo.state') IS NOT NULL AS has_state, to_regclass('public.settings') IS NOT NULL AS has_settings \gset demo_
    \if :demo_has_state
      SELECT floor(extract(epoch FROM max(t0)))::bigint AS t0 FROM qaboard_demo.state \gset demo_
    \elif :demo_has_settings
      SELECT floor(extract(epoch FROM max(updated_at)))::bigint AS t0 FROM settings
        WHERE key = 'web.showcases'
          AND NOT EXISTS (SELECT FROM jsonb_each(:'metadata'::jsonb -> 'projects') p
                          WHERE NOT EXISTS (SELECT FROM projects WHERE id = p.value ->> 'id')) \gset demo_
    \endif
    \if :{?demo_t0}
      SELECT floor(extract(epoch FROM now()))::bigint - :demo_t0 AS behind \gset demo_
      SELECT :demo_behind >= :refresh_after AS stale, (to_timestamp(:demo_t0) AT TIME ZONE 'UTC')::text AS before \gset demo_
      \if :demo_stale
        \echo [demo-data] Moving the dates of the demo by :demo_behind s, to the present...
        BEGIN;
        \set demo_shift :demo_behind
        -- only the demo projects: a server may have others
        SELECT coalesce(array_agg(p.value ->> 'id'), '{}')::text AS projects FROM jsonb_each(:'metadata'::jsonb -> 'projects') p \gset demo_
        \i /demo/shift-dates.sql
        CREATE SCHEMA IF NOT EXISTS qaboard_demo;
        CREATE TABLE IF NOT EXISTS qaboard_demo.state (t0 timestamptz NOT NULL);
        DELETE FROM qaboard_demo.state;
        INSERT INTO qaboard_demo.state (t0) VALUES (to_timestamp(:demo_t0 + :demo_shift));
        COMMIT;
        SELECT :demo_t0 + :demo_shift AS t0 \gset demo_
        \echo [demo-data] Moved the dates of the demo
      \else
        \echo [demo-data] The dates of the demo are recent: :demo_behind s behind
      \endif
      \if :with_results
        SELECT :demo_t0 - :demo_snapshot AS shift \gset demo_
        \setenv QABOARD_DEMO_SHIFT :demo_shift
        \! /demo/restore.sh mtimes
        \if :SHELL_ERROR
          DO $$ BEGIN RAISE EXCEPTION 'could not move the modification times of the results'; END $$;
        \endif
      \endif
    \else
      \echo [demo-data] Not the database of the demo, or restored without its T0: its dates are left as they are
    \endif
  \endif
\endif
EOF
log "Done"
