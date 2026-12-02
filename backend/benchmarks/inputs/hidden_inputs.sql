-- bench/p: 20k inputs with live runs, :hidden inputs whose runs were all deleted, 2,000 batches
\set ON_ERROR_STOP on
SELECT setseed(0.1);
DELETE FROM input_projects WHERE project_id = 'bench/p';
INSERT INTO projects (id, data) VALUES ('bench/p', '{}') ON CONFLICT DO NOTHING;
INSERT INTO ci_commits (hexsha, project_id, branch, data) SELECT md5('bench' || i), 'bench/p', 'main', '{}' FROM generate_series(1, 200) i ON CONFLICT DO NOTHING;
INSERT INTO batches (ci_commit_id, label, data, created_date) SELECT c.id, 'b' || j, '{}', now() FROM ci_commits c, generate_series(1, 10) j WHERE c.project_id = 'bench/p' ON CONFLICT DO NOTHING;
CREATE TEMP TABLE bb AS SELECT array_agg(b.id) AS ids FROM batches b JOIN ci_commits c ON c.id = b.ci_commit_id WHERE c.project_id = 'bench/p';
CREATE TEMP TABLE ti AS WITH ins AS (
  INSERT INTO test_inputs (database, path, data) SELECT '/bench', 'f' || i || '-' || :'hidden', '{}' FROM generate_series(1, 20000 + :hidden) i RETURNING id
) SELECT id, row_number() OVER (ORDER BY id) AS n FROM ins;
INSERT INTO outputs (batch_id, test_input_id, output_type, deleted, data)
SELECT (SELECT ids[1 + ((ti.id * 7 + k) % 2000)] FROM bb), ti.id, 'bench', ti.n > 20000, '{}' FROM ti, generate_series(1, 3) k;
INSERT INTO input_projects (test_input_id, project_id, first_run_at, last_run_at, runs) SELECT id, 'bench/p', now(), now(), 3 FROM ti;
ANALYZE outputs; ANALYZE input_projects;
