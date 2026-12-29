---
name: ship-pr
description: Take a change in this repository to a merge-ready pull request - branch from origin/master, run the checks CI will run, commit with the session's attribution, push, open the PR with `gh api` (REST), read its CI (`ci-ok`), and resolve merge conflicts with master. Use when asked to open, push, update or fix the CI of a pull request here, or to merge master into a branch.
---

# Ship a pull request

## 1. Branch
```bash
git fetch origin master
git checkout -b <branch> origin/master     # never commit on master
```
Use the branch name your session or the user gives (cloud sessions: `claude/...`).

## 2. Run what CI will run
CI runs only the jobs your change needs; `.github/scripts/ci_changes.py` decides (the only mapping of files to jobs).
```bash
uv run .github/scripts/ci_changes.py     # which jobs this branch runs (commits + uncommitted files vs origin/master), and why
```
Then, for each job that runs, the tests your change touches first, the whole suite once before you push
(commands and timings: root `CLAUDE.md` "CI and tests", `docs/ci.md`):

| Job | Quick | Whole (what CI runs) |
|---|---|---|
| python | `uv run green tests.test_config` (your modules) | `uv run green tests`, `uv run ruff check backend qaboard`, `uv run ty check`, `uv run ty check --project backend` (after `uv sync` in `backend/`), `uv run website/release-notes/release_notes.py check --strict` |
| backend | `cd backend && uv run python -m pytest -q -p no:cacheprovider tests/test_<area>.py`, and the files of `integration_tests/` it touches (they need the dev server: `backend/CLAUDE.md`) | `tests` and `integration_tests`, `-n 4`, also on PostgreSQL 12 (C headers: `backend/tests/TESTING.md`) |
| webapp | `cd webapp && npx vitest run src/<folder>` | `npm run lint && npm run typecheck && npm test -- --run`, then `npm run build && npm run e2e` |
| docker | | Builds every image, deploys them, `uploads_e2e.py`, a rolling deploy: `docs/ci.md` |
| docs (the Website workflow, and the image builds) | | `cd website && yarn install && QABOARD_MEDIA=remote yarn build`: fails on broken links and MDX errors |

What fails most often in CI, for changes that passed locally: `integration_tests/test_admin.py::test_settings_list` (a new
setting) and `test_access_matrix.py` (a new route), e2e tests that look for text you reworded (grep `webapp/e2e/`), broken
links in the docs, and release notes over 40 bullets.

CI also runs the Python tests in a random order (`uv run python .github/scripts/shuffled_tests.py --repeat 3`), checks
that merged Alembic migrations are unchanged and new ones run online (`uv run .github/scripts/check_migrations.py origin/master`) and that `backend/uv.lock` is
current (`uv lock --check --directory backend`).

**End-to-end jobs** (`quickstart`, `helm-e2e`, `kubernetes-runner-e2e`) run on branches only for changes to what
they protect. When `ci_changes.py` says they don't run but your change can break them, run them locally (`docs/ci.md`
"Running the jobs locally") or add the `run-e2e` label to the PR:
```bash
gh api repos/arthur-flam/qaboard/issues/<number>/labels -f 'labels[]=run-e2e'
```
A push reads the label when its CI starts: push again (or re-run the workflow) after adding it.

Same PR, when they apply (root `CLAUDE.md` "Rules that apply everywhere"): release notes (skill `release-notes`),
docs (`website/docs/user-guide/`, `skills/`: `uv run tests/scripts/docs_for_change.py` lists the likeliest pages), audit events (skill `new-endpoint`), the "Change together" pairs.

## 3. Commit and push
End every commit message with the attribution lines your session gives (a system reminder: `Co-Authored-By: ...`,
`Claude-Session: ...`). Never put a model name in commit messages, code or docs beyond those lines.
```bash
git push -u origin <branch>
```

## 4. Open the pull request (REST only)
GraphQL is refused in cloud sessions, so `gh pr create`/`gh pr view`/`gh pr checks` fail. Use `gh api`:
```bash
gh api repos/arthur-flam/qaboard/pulls -f title="..." -f head=<branch> -f base=master -F body=@/path/to/body.md \
  --jq '.number, .html_url'
```
(`-F body=@file` reads the body from a file: easier than quoting Markdown.) The body follows
`.github/pull_request_template.md`, and ends with the PR attribution lines your session gives. Don't merge unless asked.

## 5. Read CI
`ci-ok` is the one required check (`docs/ci.md` "Required check"; job `ci-ok` at the end of
`.github/workflows/ci.yaml`): it passes when every job passed or wasn't needed, fails when one failed or was cancelled.
```bash
sha=$(git rev-parse HEAD)   # the PR's head
gh api "repos/arthur-flam/qaboard/commits/$sha/check-runs?per_page=100" \
  --jq '.check_runs[] | "\(.name) | \(.status) \(.conclusion) | \(.id)"'
```
- Branches of this repository get CI from the **push** run: its `ci-ok` is the one that counts. The `pull_request`
  run skips every job and reports `ci-ok (CI runs on push)`: ignore it.
- Only the PR's current head sha matters. A new push cancels the branch's older run: a cancelled or failed `ci-ok`
  on a superseded sha is noise.
- No check runs yet: CI hasn't started; none at all minutes after a push: look for the run with
  `gh api "repos/arthur-flam/qaboard/actions/runs?branch=<branch>" --jq '.workflow_runs[] | "\(.event) \(.head_sha[:8]) \(.status) \(.conclusion)"'`.
- A failing job's log: `gh api repos/arthur-flam/qaboard/actions/jobs/<check run id>/logs | tail -100`. Why a job ran
  or not: the run's summary (written by the `changes` job), or `ci_changes.py` locally.
- Python tests run shuffled: a failure only in CI may depend on order; the log prints `--- seed N` (vitest:
  `vitest seed: N`), to replay locally (`docs/ci.md` "Tests in a random order").

## 6. Merge conflicts with master
Merge master into the branch; never rebase a pushed branch, never force-push.
```bash
git fetch origin master && git merge origin/master
```
The usual conflicts are in lists that many PRs edit: `docs/todo/*.md` and the release-notes file in
`website/release-notes/`. Keep both sides' entries; drop an entry only when one side fixed or removed it. Master deleted
`docs/warts.md`, `docs/TODO.md`, `docs/known-issues.md` and `webapp/TODO.md` in December 2026: make your branch's edits to
them in `docs/todo/`, and delete them. In release notes, if both sides wrote a bullet on the
same feature, merge them into one, then run `uv run website/release-notes/release_notes.py check --strict`.
Commit the merge (`Merge origin/master into <branch>`, with the attribution lines) and push.
