#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""
The docs, skills and examples that a change may have to update: the pages that talk about what changed, and those that
were changed with the same files before.

  uv run tests/scripts/docs_for_change.py                 # your branch (commits and uncommitted files), compared with origin/master
  uv run tests/scripts/docs_for_change.py --base HEAD~3 -n 20
  uv run tests/scripts/docs_for_change.py evaluate        # how often it's right, on the past changes of this clone

They are suggestions: open them, and only edit what your change made wrong or incomplete. It says why each is there, and
the section that is the closest to your change.

Two signals, that add up:
- words: those that are frequent in the change (its lines, its files' names) and rare in the docs, in a section or a page's name
- history: the docs that commits of master changed together with the same files, as far as the clone goes

`evaluate` gives it only the code of each past change, with the docs and the history from before, and looks for the docs
that its author changed. In December 2026, over 466 changes: 80% of them were in the first 10, and 96% of the changes had
one there. Run it when you change how pages are ranked. It can't tell when a change needs no docs, nor a new page.
Release notes aren't listed (skill `release-notes`), nor `docs/todo/`.
"""
import argparse
import math
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
DOCS = re.compile(r"(website/(docs|snippets)/|skills/|docs/(?!todo/)).*\.(mdx?|ya?ml|sh|py|jsx?|groovy|toml|json)|examples/.*\.md|README\.md")
CODE = re.compile(r"(qaboard|backend/backend|webapp/src|services|charts|deployments|scripts)/.*")
NOT_CODE = re.compile(r"(^|/)(tests|__tests__|integration_tests|e2e|fixtures)/|(^|/)(uv\.lock|package-lock\.json)$|\.svg$")
# Changes of more pages than that are about the docs' style: they say nothing of the code
MANY_DOCS = 20
WORDS = 120  # of the change, the most telling ones
NAMES = 0.5  # what the pages' names count for, next to their words
# English's, then those of any code: rare in the docs, they'd make `str` and `args` tell more than what the change is about
COMMON = set("""the and for not with this that from are was has have but its they them when than then what which who how why can could will
would should all any one two only also more most some other into onto over under your you our their there here where each both same very use used
uses using none true false null return const let var import export function def self class else elif try except catch new type string number object
array str int bool float dict tuple list args kwargs argument arguments stdout stderr stdin cwd subprocess returncode len isinstance undefined
async await append join split strip replace lower map filter lambda yield raise error exception result print format json html css div span style src
href props children key keys value values name names path paths file files line lines text data item items index query min max sum sorted math
width height color padding margin display flex align icon minimal primary intent""".split())


def is_doc(path: str) -> bool:
  return bool(DOCS.fullmatch(path))


def is_code(path: str) -> bool:
  return bool(CODE.fullmatch(path)) and not NOT_CODE.search(path) and not is_doc(path)


def words_of(text: str) -> list[str]:
  """compareRuns, compare_runs and "compared runs" have the same words"""
  words = re.findall(r"[a-z]{3,}", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower())
  return [re.sub(r"(?<=[a-z]{4})(ing|ies|es|ed|(?<!s)s)$", "", word) for word in words if word not in COMMON]


@lru_cache(maxsize=None)
def sections_of(text: str) -> list[tuple[int, Counter[str]]]:
  """The first line and the words of each section of a page"""
  found, line = [], 1
  for section in re.split(r"^(?=#{1,4} )", text, flags=re.M):
    if words := Counter(words_of(section)):
      found.append((line, words))
    line += section.count("\n")
  return found


class Docs:
  """The pages, {path: text}, and how much each word tells: a word that all pages have tells nothing"""
  def __init__(self, texts: dict[str, str]):
    self.sections = {path: sections_of(text) for path, text in texts.items()}
    self.names = {path: set(words_of(re.sub(r"\.\w+$", "", path.split("/", 1)[-1]))) for path in texts}
    self.pages = Counter(word for sections in self.sections.values() for word in {word for _, words in sections for word in words})
    lengths = [words.total() for sections in self.sections.values() for _, words in sections]
    self.average = sum(lengths) / max(1, len(lengths))

  def tells(self, word: str) -> float:
    return math.log(1 + len(self.sections) / self.pages[word])

  def by_words(self, change: str) -> tuple[dict[str, tuple[int, dict[str, float]]], dict[str, float]]:
    """The section of each page that is the closest to the change (BM25): its line, and what each word adds. Then the pages' names"""
    asked = {word: (1 + math.log(n)) * self.tells(word) for word, n in Counter(words_of(change)).items() if word in self.pages}
    top = dict(sorted(asked.items(), key=lambda item: -item[1])[:WORDS])
    closest = {}
    for path, sections in self.sections.items():
      found = [(line, {word: weight * self.tells(word) * words[word] * 2.2 / (words[word] + 1.2 * (0.25 + 0.75 * words.total() / self.average))
                       for word, weight in top.items() if word in words}) for line, words in sections]
      closest[path] = max(found, key=lambda section: sum(section[1].values()), default=(1, {}))
    names = {path: sum(asked.get(word, 0) * self.tells(word) for word in words if word in self.pages) / max(1, len(words)) for path, words in self.names.items()}
    return closest, names


def by_history(code: list[str], past: list[list[str]]) -> dict[str, dict[str, float]]:
  """What each file of the change adds to the pages that were changed with it. `past`: the files of each commit"""
  changes = [([f for f in files if is_code(f)], [f for f in files if is_doc(f)]) for files in past]
  times = Counter(file for files, _ in changes for file in files)
  # a file that every change touches tells little
  weight = {file: 1 / math.log(2 + times[file]) for file in {*times, *code}}
  total = sum(weight[file] for file in code)
  found: dict[str, dict[str, float]] = {}
  for files, docs in changes:
    if not 0 < len(docs) <= MANY_DOCS or not (both := set(code) & set(files)):
      continue
    scale = math.sqrt(total * sum(weight[file] for file in files)) * (1 + math.log(len(docs)))
    for doc in docs:
      page = found.setdefault(doc, {})
      for file in both:
        page[file] = page.get(file, 0) + weight[file] / scale
  return found


class Page(NamedTuple):
  path: str
  line: int                # of its closest section
  words: dict[str, float]  # what each word added
  files: dict[str, float]  # what each file of the change added


def rank(diff: str, code: list[str], docs: Docs, past: list[list[str]]) -> list[Page]:
  """The likeliest first"""
  lines = [line[1:] for line in diff.splitlines() if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))]
  sections, names = docs.by_words("\n".join([*lines, *code * 3]))
  files = by_history(code, past)
  signals = [({path: sum(words.values()) for path, (_, words) in sections.items()}, 1), (names, NAMES),
             ({path: sum(files[path].values()) for path in files if path in sections}, 1)]
  scores: Counter[str] = Counter()
  for signal, weight in signals:
    most = max(signal.values(), default=0) or 1
    for path, score in signal.items():
      scores[path] += weight * score / most
  return [Page(path, *sections[path], files.get(path, {})) for path in sorted(scores, key=lambda path: (-scores[path], path)) if scores[path]]


def git(*args: str, cwd: Path = ROOT) -> str:
  done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace")
  if done.returncode:
    sys.exit(f"git {args[0]}: {done.stderr.strip()}")
  return done.stdout


def past_changes(ref: str, cwd: Path = ROOT) -> list[tuple[str, list[str]]]:
  """The commits of the branch, a merged pull request counts as one, and their files. The latest first"""
  commits = git("-c", "core.quotePath=off", "log", ref, "--first-parent", "-m", "--name-only", "--no-renames", "--format=%x00%H", cwd=cwd).split("\0")[1:]
  return [(lines[0], [line for line in lines[1:] if line]) for lines in (commit.split("\n") for commit in commits)]


def suggest(base: str, count: int, cwd: Path = ROOT) -> str:
  start = git("merge-base", base, "HEAD", cwd=cwd).strip()
  new = git("ls-files", "--others", "--exclude-standard", cwd=cwd).splitlines()
  changed = [*git("diff", "--name-only", "--no-renames", start, cwd=cwd).splitlines(), *new]
  code = [file for file in changed if is_code(file)]
  if not code:
    return f"No code changed since {base}."
  diff = git("diff", "-U0", "--no-renames", start, "--", *code, cwd=cwd)
  diff += "".join(f"+{line}\n" for file in new if file in code for line in (cwd / file).read_text(errors="replace").splitlines())
  texts = {path: (cwd / path).read_text(errors="replace") for path in [*git("ls-files", cwd=cwd).splitlines(), *new] if is_doc(path) and (cwd / path).is_file()}
  past = [files for _, files in past_changes(start, cwd)]
  done = [path for path in changed if path in texts]
  found = [page for page in rank(diff, code, Docs(texts), past) if page.path not in done][:count]
  lines = [f"Pages that may need an update, for {len(code)} files of code changed since {base}. Open them: some need nothing.", ""]
  for page in found:
    title = texts[page.path].splitlines()[page.line - 1].strip()
    lines.append(f"{page.path}:{page.line}{f'  {title}' if title.startswith('#') else ''}")
    if page.words:
      lines.append(f"  words: {', '.join(sorted(page.words, key=lambda word: -page.words[word])[:8])}")
    if page.files:
      top = sorted(page.files, key=lambda file: -page.files[file])
      lines.append(f"  changed before with: {', '.join(top[:2])}{f' and {len(top) - 2} more' if len(top) > 2 else ''}")
  if done:
    lines += ["", f"Your change already has: {', '.join(done)}"]
  if git("rev-parse", "--is-shallow-repository", cwd=cwd).strip() == "true" and len(past) < 400:
    lines += ["", f"This clone only has {len(past)} past changes, too few to know which pages change together. For better suggestions: "
                  "git fetch --shallow-since='6 months ago' origin master"]
  return "\n".join(lines)


def evaluate(ref: str, count: int) -> str:
  """Finds the docs of past changes from their code"""
  changes = past_changes(ref)
  jobs = [(i, commit) for i, (commit, files) in enumerate(changes[:-1])
          if any(map(is_code, files)) and 0 < sum(map(is_doc, files)) <= MANY_DOCS]
  # git waits more than it computes, ranking computes
  with ThreadPoolExecutor(8) as threads:
    before = list(threads.map(lambda job: docs_before(job[1]), jobs))
  texts = blobs({blob for docs in before for blob in docs.values()})
  with ProcessPoolExecutor(initializer=set_past, initargs=(changes, texts)) as processes:
    ranked = list(processes.map(rank_past, [i for i, _ in jobs], before, chunksize=8))
  results = []
  for (i, _), docs, pages in zip(jobs, before, ranked):
    if expected := {file for file in changes[i][1] if file in docs}:
      results.append((len(expected & set(pages[:count])) / len(expected), bool(expected & set(pages[:count]))))
  if not results:
    return "No past change with code and docs in this clone: git fetch --shallow-since='6 months ago' origin master"
  half = len(results) // 2
  lines = [f"In the first {count} pages, for the past changes of code and docs:"]
  for name, part in (("all", results), ("newest half", results[:half]), ("oldest half", results[half:])):
    if part:
      lines.append(f"- {name}, {len(part)} changes: {sum(r for r, _ in part) / len(part):.0%} of the pages that their authors changed, "
                   f"{sum(any_found for _, any_found in part) / len(part):.0%} of the changes have one")
  return "\n".join(lines)


def docs_before(commit: str) -> dict[str, str]:
  entries = (line.split("\t") for line in git("ls-tree", "-r", f"{commit}^1").splitlines())
  return {path: details.split()[2] for details, path in entries if is_doc(path)}


def blobs(names: set[str]) -> dict[str, str]:
  out = subprocess.run(["git", "cat-file", "--batch"], cwd=ROOT, input="\n".join(names).encode(), check=True, capture_output=True).stdout
  texts, at = {}, 0
  while at < len(out):
    start = out.index(b"\n", at) + 1
    name, _, size = out[at:start].split()
    texts[name.decode()] = out[start:start + int(size)].decode(errors="replace")
    at = start + int(size) + 1
  return texts


PAST: dict = {}  # what every process of `evaluate` needs, sent once


def set_past(changes, texts) -> None:
  PAST.update(changes=changes, texts=texts)


def rank_past(i: int, docs: dict[str, str]) -> list[str]:
  commit, files = PAST["changes"][i]
  code = [file for file in files if is_code(file)]
  texts = {path: PAST["texts"][blob] for path, blob in docs.items()}
  past = [files for _, files in PAST["changes"][i + 1:]]
  diff = git("diff", "-U0", "--no-renames", f"{commit}^1", commit, "--", *code)
  return [page.path for page in rank(diff, code, Docs(texts), past)]


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("command", nargs="?", choices=["suggest", "evaluate"], default="suggest")
  parser.add_argument("--base", default="origin/master", help="what your change is compared with, or the branch to evaluate on")
  parser.add_argument("-n", "--count", type=int, default=10, help="how many pages")
  args = parser.parse_args()
  print((evaluate if args.command == "evaluate" else suggest)(args.base, args.count))


if __name__ == "__main__":
  main()
