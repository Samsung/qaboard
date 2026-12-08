-- A realistic Inputs page dataset: project cam/isp with 20k inputs (15 metadata keys), a year of CI (3000 commits,
-- 6000+ batches, ~2M outputs, old ones deleted), and other projects with 200k inputs and ~2M outputs.
\set ON_ERROR_STOP on
SELECT setseed(0.42);

-- drop the outputs' indexes during the load, recreate them after
CREATE TEMP TABLE saved_indexes AS
  SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'outputs' AND indexname <> 'outputs_pkey';
DO $$ DECLARE r record; BEGIN
  FOR r IN SELECT indexname FROM saved_indexes LOOP EXECUTE 'DROP INDEX ' || quote_ident(r.indexname); END LOOP;
END $$;

INSERT INTO projects (id, data) VALUES ('cam/isp', '{}'), ('cam/isp/sub', '{}'),
  ('other/a', '{}'), ('other/b', '{}'), ('other/c', '{}'), ('other/d', '{}');

-- inputs of cam/isp: ids 1..20000
INSERT INTO test_inputs (database, path, data)
SELECT '/data/isp', format('set%s/%s/scene_%s/img_%s.raw', i % 7, (ARRAY['day','night','indoor','outdoor'])[1 + i % 4], (i / 37) % 120, i),
  json_build_object('metadata', jsonb_strip_nulls(jsonb_build_object(
    'iso', (ARRAY[50,100,200,400,800,1600,3200,6400,12800])[1 + (random()*8)::int],
    'exposure_ms', round((random()*random()*500)::numeric, 3),
    'lux', round(exp(random()*10)::numeric, 1),
    'scene', 'scene_' || ((i / 37) % 120),
    'camera', (ARRAY['A','B','C','D','E'])[1 + i % 5],
    'night', (i % 4 = 1),
    'flagged', (CASE WHEN random() < 0.1 THEN 1 ELSE 0 END),
    'location', 'loc_' || (random()*200)::int,
    'rating', 1 + (random()*4)::int,
    'temperature', round((random()*60 - 10)::numeric, 1),
    'gain', CASE WHEN random() < 0.05 THEN to_jsonb('n/a'::text) ELSE to_jsonb(round((random()*16)::numeric, 2)) END,
    'sensor_mode', CASE WHEN random() < 0.5 THEN to_jsonb('800'::text) ELSE to_jsonb(1200) END,
    'author', 'user' || (random()*30)::int,
    'motion', (ARRAY['static','slow','fast'])[1 + (random()*2)::int],
    'notes', CASE WHEN random() < 0.3 THEN 'note ' || md5(i::text) END
  )))
FROM generate_series(1, 20000) i;

-- other projects' inputs: 200k, a few keys
INSERT INTO test_inputs (database, path, data)
SELECT '/data/other' || (i % 4), format('d%s/e%s/f_%s.png', i % 50, i % 13, i),
  json_build_object('metadata', jsonb_build_object('k', i % 10, 'label', 'l' || (i % 100)))
FROM generate_series(1, 200000) i;

-- commits: 3000 in cam/isp over a year, 1000 in cam/isp/sub, 1000 per other project
INSERT INTO ci_commits (hexsha, project_id, authored_datetime, branch, data)
SELECT md5('isp' || i), 'cam/isp', now() - interval '365 days' + i * interval '175 minutes', CASE WHEN i % 3 = 0 THEN 'main' ELSE 'feat/' || (i % 50) END, '{}'
FROM generate_series(1, 3000) i;
INSERT INTO ci_commits (hexsha, project_id, authored_datetime, branch, data)
SELECT md5('sub' || i), 'cam/isp/sub', now() - interval '365 days' + i * interval '500 minutes', 'main', '{}'
FROM generate_series(1, 1000) i;
INSERT INTO ci_commits (hexsha, project_id, authored_datetime, branch, data)
SELECT md5(p || i), p, now() - interval '365 days' + i * interval '500 minutes', 'main', '{}'
FROM unnest(ARRAY['other/a','other/b','other/c','other/d']) p, generate_series(1, 1000) i;

-- batches: per cam/isp commit a `ci` and a `tuning`; every 100th commit a `nightly` on every input; one per other commit
INSERT INTO batches (ci_commit_id, label, created_date, data)
SELECT c.id, l, c.authored_datetime, '{}' FROM ci_commits c, unnest(ARRAY['ci','tuning']) l WHERE c.project_id = 'cam/isp';
INSERT INTO batches (ci_commit_id, label, created_date, data)
SELECT c.id, 'nightly', c.authored_datetime, '{}' FROM ci_commits c
WHERE c.project_id = 'cam/isp' AND c.hexsha IN (SELECT md5('isp' || i) FROM generate_series(100, 3000, 100) i);
INSERT INTO batches (ci_commit_id, label, created_date, data)
SELECT c.id, 'ci', c.authored_datetime, '{}' FROM ci_commits c WHERE c.project_id <> 'cam/isp';

-- cam/isp's ci: a regression set of 500 inputs that drifts over the year (commit n: inputs from n*6), x1 config
INSERT INTO outputs (batch_id, test_input_id, created_date, deleted, platform)
SELECT b.id, 1 + ((c.rank * 6 + j) % 20000), b.created_date, NULL, 'linux'
FROM (SELECT id, row_number() OVER (ORDER BY authored_datetime) AS rank, authored_datetime FROM ci_commits WHERE project_id = 'cam/isp') c
JOIN batches b ON b.ci_commit_id = c.id AND b.label = 'ci', generate_series(0, 499) j;
-- tuning: 9 configs on 20 inputs
INSERT INTO outputs (batch_id, test_input_id, created_date, deleted, platform, configurations)
SELECT b.id, 1 + ((c.rank * 13 + j) % 20000), b.created_date, NULL, 'linux', jsonb_build_array('c' || k)
FROM (SELECT id, row_number() OVER (ORDER BY authored_datetime) AS rank FROM ci_commits WHERE project_id = 'cam/isp') c
JOIN batches b ON b.ci_commit_id = c.id AND b.label = 'tuning', generate_series(0, 19) j, generate_series(1, 9) k;
-- nightlies: every input but the last 1000 (added before any run)
INSERT INTO outputs (batch_id, test_input_id, created_date, deleted, platform)
SELECT b.id, j, b.created_date, NULL, 'linux' FROM batches b,
  generate_series(1, CASE WHEN b.created_date < now() - interval '120 days' THEN 19000 ELSE 15000 END) j WHERE b.label = 'nightly';
-- the subproject: 2000 inputs, 200 per batch
INSERT INTO outputs (batch_id, test_input_id, created_date, deleted, platform)
SELECT b.id, 1 + ((c.rank * 3 + j) % 2000), b.created_date, NULL, 'linux'
FROM (SELECT id, row_number() OVER (ORDER BY authored_datetime) AS rank FROM ci_commits WHERE project_id = 'cam/isp/sub') c
JOIN batches b ON b.ci_commit_id = c.id, generate_series(0, 199) j;
-- other projects: 500 per batch from their 50k inputs each
INSERT INTO outputs (batch_id, test_input_id, created_date, deleted, platform)
SELECT b.id, 20000 + 1 + (p.n * 50000) + ((c.rank * 17 + j) % 50000), b.created_date, NULL, 'linux'
FROM (SELECT id, project_id, row_number() OVER (PARTITION BY project_id ORDER BY authored_datetime) AS rank FROM ci_commits WHERE project_id LIKE 'other/%') c
JOIN (VALUES ('other/a', 0), ('other/b', 1), ('other/c', 2), ('other/d', 3)) p(id, n) ON p.id = c.project_id
JOIN batches b ON b.ci_commit_id = c.id, generate_series(0, 499) j;

-- retention: runs older than 4 months deleted (as storage rules do), the newest nightly kept
UPDATE outputs o SET deleted = true FROM batches b
WHERE b.id = o.batch_id AND b.created_date < now() - interval '120 days';

-- input_projects, as record_run and the migration's backfill fill it
INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs)
SELECT o.test_input_id, c.project_id, min(o.created_date), max(o.created_date), count(*)
FROM outputs o JOIN batches b ON b.id = o.batch_id JOIN ci_commits c ON c.id = b.ci_commit_id
GROUP BY 1, 2;
-- inputs added before any run
INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs)
SELECT i, 'cam/isp', now() - interval '10 days', now() - interval '10 days', 0 FROM generate_series(19001, 20000) i
ON CONFLICT DO NOTHING;

DO $$ DECLARE r record; BEGIN
  FOR r IN SELECT indexdef FROM saved_indexes LOOP EXECUTE r.indexdef; END LOOP;
END $$;
VACUUM ANALYZE;
