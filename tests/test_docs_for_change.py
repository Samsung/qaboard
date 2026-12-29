"""tests/scripts/docs_for_change.py: the pages a change may have to update, on small repositories"""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("docs_for_change", ROOT / "tests" / "scripts" / "docs_for_change.py")
assert spec and spec.loader
docs_for_change = importlib.util.module_from_spec(spec)
spec.loader.exec_module(docs_for_change)

PAGES = {
  "website/docs/quotas.mdx": "# Quotas\nLimits of the storage.\n\n## When it's full\nThe server refuses uploads over the quota.\n",
  "website/docs/viewers.mdx": "# Viewers\nImages, videos and plots.\n",
  "skills/qaboard-results/SKILL.md": "# Results\nCompare the metrics of two commits.\n",
}


class TestDocsForChange(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.repo = Path(folder.name)
    self.git("init", "-q", "-b", "master")
    self.commit({**PAGES, "qaboard/upload.py": "", "webapp/src/colors.js": "", "docs/todo/backend.md": "# quota quota quota\n"})

  def git(self, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-c", "commit.gpgsign=false", *args], cwd=self.repo, check=True, capture_output=True)

  def write(self, files):
    for path, text in files.items():
      (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
      (self.repo / path).write_text(text)

  def commit(self, files):
    self.write(files)
    self.git("add", "-A")
    self.git("commit", "-q", "-m", "change")

  def suggest(self, count=10):
    return docs_for_change.suggest("master", count, self.repo)

  def test_what_is_listed(self):
    for path in ("website/docs/a/b.mdx", "website/snippets/ci/x.yml", "skills/x/SKILL.md", "docs/design/x.md", "examples/x/README.md", "README.md"):
      self.assertTrue(docs_for_change.is_doc(path), path)
    # skill release-notes says when they need a bullet
    for path in ("website/release-notes/2027-08.md", "docs/todo/backend.md", "webapp/README.md", "examples/x/run.py"):
      self.assertFalse(docs_for_change.is_doc(path), path)
    self.assertTrue(docs_for_change.is_code("webapp/src/routing/selection.js"))
    for path in ("webapp/src/__tests__/hooks.test.js", "backend/uv.lock", "website/docs/a.mdx"):
      self.assertFalse(docs_for_change.is_code(path), path)

  def test_words(self):
    self.assertEqual(docs_for_change.words_of("storageQuotas"), docs_for_change.words_of("the storage_quota"))
    self.assertEqual(docs_for_change.words_of("access"), ["access"])

  def test_pages_with_the_words_of_the_change(self):
    """Committed on the branch, not committed, or in a new file: the section that talks about it"""
    line = "refused = storage_quota.is_full()\n"
    self.git("checkout", "-q", "-b", "mine")
    for path in ("qaboard/upload.py", "qaboard/new_file.py"):
      self.write({path: line})
      with self.subTest(path):
        self.assertIn("\nwebsite/docs/quotas.mdx:4  ## When it's full\n  words: ", self.suggest(1))
        self.assertNotIn("docs/todo", self.suggest())
      self.git("clean", "-fdq")
      self.git("checkout", "-q", ".")
    self.commit({"qaboard/upload.py": line})
    self.assertIn("website/docs/quotas.mdx:4", self.suggest(1))

  def test_pages_changed_with_the_same_files(self):
    self.commit({"webapp/src/colors.js": "a", "website/docs/viewers.mdx": PAGES["website/docs/viewers.mdx"] + "More.\n"})
    self.git("checkout", "-q", "-b", "mine")
    self.commit({"webapp/src/colors.js": "zzzz"})
    found = self.suggest(1)
    self.assertIn("website/docs/viewers.mdx:1", found)
    self.assertIn("changed before with: webapp/src/colors.js", found)

  def test_pages_the_change_has(self):
    self.git("checkout", "-q", "-b", "mine")
    self.commit({"qaboard/upload.py": "storage_quota", "website/docs/quotas.mdx": "# Quotas\nNew.\n"})
    found = self.suggest()
    self.assertIn("Your change already has: website/docs/quotas.mdx", found)
    self.assertEqual(found.count("quotas.mdx"), 1)

  def test_without_code(self):
    self.assertEqual(self.suggest(), "No code changed since master.")


if __name__ == "__main__":
  unittest.main()
