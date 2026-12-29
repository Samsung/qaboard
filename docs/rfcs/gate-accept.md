# RFC: accept a regression from the pull request, `/qa accept`

Status: experimental, December 2026, on GitHub and GitLab (`qaboard/gate/accept.py`, `gate_forges.py`). Nothing is stored in QA-Board: the
decision is a comment on the pull request. Recording decisions next to the evidence is `docs/quality-ledger-plan.md` (D).

## Why
Some regressions are wanted: 2% slower for a much better image. Today people loosen the rule in the commit and must remember to
put it back, or an admin merges over a red check. Neither says what was accepted, by whom, or why.

## The flow
1. The gate fails. Under each label's table, its comment has the line to copy for each check that failed:
   ```
   /qa accept latency_p99 up to 3.2%: <why>
   ```
2. Someone allowed to replies with it, and a reason. One command per line, several per comment.
3. The gate runs again, reads the comments, and passes: *latency_p99: 3.2% worse, accepted up to 3.2% by alice: needed for the denoiser*.
4. A later commit makes it 5% worse: over what was accepted, the gate fails again and proposes the new line.

**The bound is in the command**, as the gate wrote it: what people agree to is in their own words, in the open. There's no hidden state to
forge or to lose. An acceptance is a limit for this pull request only: it never changes the rules, nor the next pull request's.

## Rules
- **A check has a name** that is readable, unique in the result, and doesn't change between commits: the metric, then all that makes the check
  unusual: `latency_p99`, `psnr [each test]`, `latency [p99, max, platform jetson-*]`, `"mAP@[.5:.95]" [vs last-release, project rule]`,
  `latency_p99 [label nightly, subproject isp]`, `failed runs`. It depends on nothing but its rule: adding another rule, or a commit's results, don't
  change it. Other names are JSON strings, with what's hidden or would do something in a comment escaped.
- **A bound is one number with its unit**, as the gate's table shows it: `3.2%`, `1.5 dB`. What needs more can't be accepted (below).
- **Checks that count** (failed runs, missing tests, bit accuracy) take a count, `up to 2 runs`.
- **Limits on each test**: the bound is for the worst test, and how many are over: `up to 12% on 3 tests`.
- **Limits both ways** (`max_change`) say which: `up to 5% lower`. Who accepts that it's lower doesn't accept that it's higher. A line without it
  isn't read, and the refusal says how to write it.
- **Limits on values** say the value: `down to 28.1 dB` for a `min`.
- **The scale must be the reference's** for bounds in the metric's unit: else a commit could change it, and the 3.2 ms accepted would be 3.2 s.
  A reference (or an older server) that doesn't say counts as one without a scale. Bounds in % don't depend on it.
- **Another reference is another check**: when the commit's qaboard.yaml says to compare with something else than the project's reference branch,
  names have it, `psnr [vs develop]`. 5% worse than main isn't 5% worse than a bad commit. Limits on values have it too, for the scale.
- **Not against the commit's own branch**: 5% would be accepted again for each commit. The gate always says when it compares so.
- **Both a bound and a reason are required.** Without: not accepted, and the comment says what to write.
- **What can't be accepted**: an undecidable gate, a commit that loosens its rules when the project fails those, a configuration error. And
  rare cases, that made commands hard to read and the code hard to check: people fix them, or change the rule. The gate proposes no line for
  them, and says what to do instead to whoever tries (`limit_needed`, `limit_to_accept`):
  - values that are lost: `missing_values: ignore` in the rule;
  - a percentage of a reference of 0: a limit in the metric's unit;
  - a limit on each test, both ways, when some tests are higher and others lower;
  - rules that nothing but their limit tells apart, like 1% and 1 dB on the same median: keep one.
- **Shown everywhere**: the check's status is `accepted`, never `pass`; the commit status, the table, the JSON (`accepted: {by, reason, direction,
  up_to, url, at}`) and JUnit say so. The verdict is `pass`, "with 1 regression accepted".

## Who
- **GitHub: people who can write to the repository**, as GitHub says for that user when the gate runs. Not what the comment claims.
- **GitLab: people who can merge into the target branch** (the owner's decision, December 2026: a Developer pushes branches and usually can't merge into `main`).
  `developers_can_merge` of the branch says which role it takes, with patterns of protected branches: Developer, else Maintainer. With several open merge
  requests for the commit, the role that merges them all: else a developer would open another one to an unprotected branch, and accept there.
- **Never bots or apps**: `user.type` is Bot, or `performed_via_github_app` is set (an agent that posts through an app on someone's
  behalf). An agent with a person's own token can't be told from them: docs say so.
- **Not edited comments** (`updated_at` isn't `created_at`; GitLab: `lastEditedBy`, only in GraphQL): someone else could have changed it. Write a new one.
- Commands in quotes or code blocks don't count: people quote the gate's comment. Nor does the gate's own comment.
- **`accept`**, in the gate's settings: `write` (anyone who can write, the default for the commit's own rules, which they can edit
  anyway), `others` (not the pull request's author), `never`. The stricter of the commit's and the project's wins.
- **Project rules** can't be accepted unless the owners set `accept` in the project's settings: they hold "whatever the commit says", and an
  upgrade must not weaken them silently. That goes for a commit's own stricter limit on failed runs too, when the owners' is also broken: only
  one of them is checked.
- **`others`** leaves out whoever opened any open pull request with the commit. Like GitHub's own approvals, it doesn't stop two accounts.

## Running again
`qa gate --post-comment` reads the comments each time it runs.

**On GitLab**, someone runs the gate's job again: no pipeline starts on a comment. A webhook could later.

**On GitHub**, a small workflow on `issue_comment` runs the failed gate job again
(`actions: write`): it checks out nothing and runs none of the pull request's code, as it has a token that can write. It runs only the gate's job
again, not all the failed ones: when a run failed, the tests' job did too. So the gate needs its own job.

After the merge, the gate of the default branch's commit reads the acceptances of the pull request that brought it, or `main` would go red
for what people accepted.

## Failing safely
When comments or permissions can't be read, nothing is accepted, and the output says why. Rate limits: ask for each person once, and for 20 at most, those that GitHub says are of the repository first. One answer that's missing accepts nothing: it
could be about a later, stricter command.

## What it doesn't stop
- An edit in the same second as the comment: REST's times are in seconds.
- A commit that changes the workflow, or what `qa gate` runs: required reviews of these files do.
- A merge queue's group reads only the comments of the pull request that its branch names.

- On GitLab, a merge request whose target changes after it was accepted: GitLab doesn't run its pipeline again. Who merges it sees the comment, and what it accepted.
- GitLab's Premium lets chosen people or groups merge into a protected branch: `qa` only knows roles, so developers chosen this way can't accept.

## Later
On GitLab, run the gate again when someone comments. An **Accept** button in the web app, with the ledger.
