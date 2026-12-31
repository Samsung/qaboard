"""
Which CI jobs a change runs (.github/scripts/ci_changes.py, documented in docs/ci.md), and that
.github/workflows/ci.yaml wires every job of the mapping: its `if:`, and the ci-ok check that waits for it.
"""
import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ci_changes", ROOT / ".github" / "scripts" / "ci_changes.py")
ci_changes = importlib.util.module_from_spec(spec)  # type: ignore
spec.loader.exec_module(ci_changes)  # type: ignore

ALL = set(ci_changes.JOBS)
E2E = {"quickstart", "helm-e2e", "kubernetes-runner-e2e"}


def runs(files, labels=(), full=""):
  mode, why = ci_changes.decide(files, labels, full)
  return mode, {job for job, reason in why.items() if reason}


class TestDecide(unittest.TestCase):
  def test_docs_only_runs_nothing(self):
    self.assertEqual(runs(["docs/ci.md", "README.md", "drafts/x.txt", "webapp/src/image-viewer/README.md"]), ("docs-only", set()))
    # also on master, like ci.yaml's former `paths:`
    self.assertEqual(runs(["docs/todo/backend.md"], full="push to master"), ("docs-only", set()))

  def test_docs_pages_run_the_python_tests(self):
    # the tests check the docs pages qa links to, release_notes.py check their links
    self.assertEqual(runs(["website/docs/user-guide/image-viewer.mdx"]), ("diff", {"python"}))
    self.assertEqual(runs(["website/src/pages/index.js", "website/static/img/a.png"]), ("diff", set()))

  def test_release_notes(self):
    # .md, but the web app bundles them and the Python job checks them
    self.assertEqual(runs(["website/release-notes/2026-11.md"])[1], {"python", "webapp", "docker", "site-directory"})

  def test_webapp_only(self):
    self.assertEqual(runs(["webapp/src/components/tables.jsx"])[1], {"webapp", "docker"})

  def test_shared_fixtures(self):
    self.assertEqual(runs(["tests/fixtures/series/a.json"])[1], {"python", "webapp", "backend"})
    # generated: a Python test checks it is up to date
    self.assertEqual(runs(["webapp/src/api/schema.d.ts"])[1] & {"python", "webapp"}, {"python", "webapp"})
    self.assertEqual(runs(["qaboard/schemas/batches.schema.json"])[1], {"python", "webapp", "backend", "docker", "site-directory"})
    # the app of `qa mcp` is checked with its tools, in the web app's job
    for path in ("qaboard/evidence/answers.py", "qaboard/mcp_server.py", "tests/fake_qaboard.py", "tests/mcp_app/check.js"):
      self.assertIn("webapp", runs([path])[1], path)

  def test_qaboard_package(self):
    self.assertEqual(runs(["qaboard/config.py"])[1], {"python", "backend", "docker", "site-directory"})
    self.assertEqual(runs(["qaboard/runners/kubernetes.py"])[1], {"python", "backend", "docker", "site-directory", "helm-e2e", "kubernetes-runner-e2e"})
    # the kubernetes runner doesn't import the other runners
    self.assertEqual(runs(["qaboard/runners/lsf.py"])[1], {"python", "backend", "docker", "site-directory"})
    self.assertEqual(runs(["qaboard/runners/celery_app.py", "qaboard/runners/dask_runner.py"])[1], {"python", "backend", "docker", "site-directory"})
    self.assertEqual(runs(["qaboard/runners/base.py"])[1], {"python", "backend", "docker", "site-directory", "kubernetes-runner-e2e"})
    # what the pods send results and artifacts with
    for path in ("qaboard/upload.py", "qaboard/http_client.py", "qaboard/reporting.py"):
      self.assertEqual(runs([path])[1], {"python", "backend", "docker", "site-directory", "kubernetes-runner-e2e"}, path)
    self.assertEqual(runs(["qaboard/commit_artifacts.py"])[1], {"python", "backend", "docker", "site-directory", "helm-e2e", "kubernetes-runner-e2e"})

  def test_dependencies(self):
    self.assertEqual(runs(["uv.lock"])[1], {"python", "backend", "docker", "site-directory"})
    self.assertEqual(runs(["webapp/package-lock.json"])[1], {"webapp", "docker"})

  def test_example_site(self):
    # The docker job builds it from outside the repository, the helm job renders the chart with its values
    self.assertEqual(runs(["deployments/example/cli/pyproject.toml"])[1], {"python", "docker", "site-directory"})
    self.assertEqual(runs(["deployments/example/values.yaml"])[1], {"python", "docker", "site-directory", "helm"})

  def test_chart(self):
    self.assertEqual(runs([".github/scripts/validate_chart.py"])[1], {"python", "helm"})
    self.assertEqual(runs(["charts/qaboard/templates/backend.yaml"])[1], {"helm", "helm-e2e"})
    # the Python tests check the chart's nginx config and values
    self.assertEqual(runs(["charts/qaboard/values.yaml"])[1], {"python", "helm", "helm-e2e"})

  def test_dockerfiles_run_the_deploys(self):
    self.assertEqual(runs(["backend/Dockerfile"])[1], {"python", "backend", "docker", "site-directory", "quickstart", "helm-e2e"})
    self.assertEqual(runs(["services/nginx/nginx.conf.template"])[1], {"python", "docker"})
    self.assertEqual(runs(["deployments/quickstart/compose.yml"])[1], {"python", "quickstart"})

  def test_ci_itself_runs_everything(self):
    self.assertEqual(runs([".github/workflows/ci.yaml"]), ("full", ALL))
    self.assertEqual(runs([".github/scripts/ci_changes.py"]), ("full", ALL))
    self.assertEqual(runs([".github/scripts/helm_e2e.py"])[1], {"helm-e2e"})
    self.assertEqual(runs([".github/scripts/install_chromium.sh"])[1], {"webapp", "quickstart", "helm-e2e"})
    self.assertEqual(runs([".github/scripts/shuffled_tests.py"])[1], {"python"})  # the python job runs it
    self.assertEqual(runs([".github/workflows/website.yml"])[1], set())

  def test_tools_of_developers_are_not_in_the_images(self):
    self.assertEqual(runs(["tests/scripts/dev.py", "tests/realworld/s3/run.py"])[1], {"python"})
    self.assertEqual(runs(["tests/test_config.py"])[1], {"python", "backend"})
    # the web app's tests read these
    self.assertEqual(runs(["tests/scripts/point_of_view/cases/tuning.json"])[1], {"python", "webapp"})

  def test_backend(self):
    self.assertEqual(runs(["backend/backend/compare.py"])[1], {"python", "backend", "docker", "site-directory"})
    # the docker job deploys the images, the backend job runs the tests
    self.assertEqual(runs(["backend/integration_tests/test_jobs.py"])[1] & {"backend", "docker"}, {"backend"})
    # the database's settings, for the tests on PostgreSQL
    self.assertEqual(runs(["services/db/qaboard.conf"])[1], {"python", "backend", "docker"})
    self.assertEqual(runs(["services/nginx/nginx.conf.template"])[1] & {"backend", "docker"}, {"docker"})
    # the job mounts them
    self.assertEqual(runs(["examples/image-readers/raws.py"])[1], {"python", "backend"})

  def test_unknown_files_run_the_python_tests(self):
    self.assertEqual(runs(["some-new-folder/thing.toml"])[1], {"python"})

  def test_label_runs_the_end_to_end_jobs(self):
    self.assertEqual(runs(["webapp/src/a.jsx"], ["run-e2e"])[1], {"webapp", "docker", *E2E})
    self.assertEqual(runs(["webapp/src/a.jsx"], ["docs-media"])[1], {"webapp", "docker"})

  def test_image_cache(self):
    saves = ci_changes.saves_image_cache
    # saving the layers makes the docker job longer: only when the slow ones are new
    self.assertFalse(saves(["webapp/src/a.jsx", "backend/backend/compare.py", "qaboard/config.py", ".github/workflows/ci.yaml"]))
    for path in ("webapp/package-lock.json", "backend/uv.lock", "website/yarn.lock", "backend/Dockerfile", "services/embeddings/server.py"):
      self.assertTrue(saves(["webapp/src/a.jsx", path]), path)
    # master's are those branches read
    self.assertTrue(saves(["webapp/src/a.jsx"], full="push to master"))
    self.assertTrue(saves(None))

  def test_events_that_run_everything(self):
    self.assertEqual(runs(None, full="release"), ("full", ALL))
    self.assertEqual(runs(["webapp/src/a.jsx"], full="push to master"), ("full", ALL))

  def test_site_checks(self):
    # the tests that send jobs to LSF (the sites' pipelines ask for this check)
    self.assertTrue(ci_changes.needed(["qaboard/runners/lsf.py"], "lsf"))
    self.assertTrue(ci_changes.needed([".github/scripts/ci_changes.py"], "lsf"))
    self.assertTrue(ci_changes.needed(None, "lsf"))
    self.assertFalse(ci_changes.needed(["qaboard/config.py", "webapp/src/a.jsx"], "lsf"))
    self.assertFalse(ci_changes.needed(["qaboard/runners/README.md"], "lsf"))
    # and the jobs of ci.yaml
    self.assertTrue(ci_changes.needed(["qaboard/config.py"], "python"))
    self.assertFalse(ci_changes.needed(["webapp/src/a.jsx", "docs/ci.md"], "python"))
    self.assertTrue(ci_changes.needed(None, "python"))

  def test_patterns(self):
    self.assertTrue(ci_changes.matches("a/b/c.md", ["**.md"]))
    self.assertTrue(ci_changes.matches("Dockerfile", ["**/Dockerfile*"]))
    self.assertTrue(ci_changes.matches("webapp/Dockerfile.dockerignore", ["**/Dockerfile*"]))
    self.assertFalse(ci_changes.matches("deployments/example/production.env", ["deployments/*"]))
    self.assertFalse(ci_changes.matches("webapp/x", ["**", "!webapp/**"]))
    self.assertTrue(ci_changes.matches("charts/qaboard/values.yaml", ["!charts/**", "charts/qaboard/values.yaml"]))


class TestGitDiff(unittest.TestCase):
  def test_branch_and_uncommitted_files(self):
    with tempfile.TemporaryDirectory() as repo:
      def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True, capture_output=True)
      git("init", "-q", "-b", "master")
      (Path(repo) / "a.txt").write_text("a")
      git("add", ".")
      git("commit", "-q", "-m", "a")
      git("checkout", "-q", "-b", "feature")
      (Path(repo) / "webapp").mkdir()
      (Path(repo) / "webapp" / "b.js").write_text("b")
      git("add", ".")
      git("commit", "-q", "-m", "b")
      (Path(repo) / "c.py").write_text("c")
      cwd = os.getcwd()
      os.chdir(repo)
      try:
        self.assertEqual(ci_changes.changed_files("master", "HEAD"), ["webapp/b.js"])
        self.assertEqual(ci_changes.changed_files("master", None), ["c.py", "webapp/b.js"])
        self.assertIsNone(ci_changes.changed_files("no-such-ref", "HEAD"))
      finally:
        os.chdir(cwd)


class TestWorkflow(unittest.TestCase):
  def test_actions_are_pinned(self):
    # tags can be moved to other code, which would run with our jobs' tokens: docs/ci.md, "Actions"
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
    uses = [(path.name, line.strip()) for path in workflows for line in path.read_text().splitlines() if re.match(r"\s*(- )?uses:", line)]
    self.assertGreater(len(uses), 30)
    pinned = re.compile(r"uses: (\./\S+|[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+)")
    self.assertEqual([use for use in uses if not pinned.search(use[1])], [])

  def test_every_job_is_wired(self):
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yaml").read_text())
    jobs = workflow["jobs"]
    outputs = jobs["changes"]["outputs"]
    for job in ci_changes.JOBS:
      self.assertIn(job, outputs)
      self.assertEqual(jobs[job]["if"], f"needs.changes.outputs.{job} == 'true'")
    self.assertIn("image-cache", outputs)
    self.assertEqual(set(jobs["ci-ok"]["needs"]), {"changes", *ci_changes.JOBS})
    self.assertEqual(jobs["ci-ok"]["if"], "always()")
    # the publish waits for jobs that run on master
    self.assertLessEqual(set(jobs["publish-docker-images"]["needs"]), set(ci_changes.JOBS))
    # a workflow-level paths filter would never report ci-ok
    self.assertNotIn("paths", workflow[True]["push"])  # `on:` is True for YAML 1.1


if __name__ == "__main__":
  unittest.main()

