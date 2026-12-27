# RFC: accept a regression from the pull request, `/qa accept`

Status: being built, December 2026, GitHub first (`qaboard/gate_accept.py`, `gate_forges.py`). Nothing is stored in QA-Board: the
decision is a comment on the pull request. Recording decisions next to the evidence is `docs/quality-ledger-plan.md` (D).

## Why
Some regressions are wanted: 2% slower for a much better image. Today people loosen the rule in the commit and must remember to
put it back, or an admin merges over a red check. Neither says what was accepted, by whom, or why.

## The flow
1. The gate fails. Its comment ends with the line to copy, for each check that failed:
   ```
   /qa accept latency_p99 up to 3.2%: <why>
   ```
2. Someone allowed to replies with it, and a reason. One command per line, several per comment.
3. The gate runs again, reads the comments, and passes: *latency_p99: 3.2% worse, accepted up to 3.2% by alice: needed for the denoiser*.
4. A later commit makes it 5% worse: over what was accepted, the gate fails again and proposes the new line.

**The bound is in the command**, as the gate wrote it: what people agree to is in their own words, in the open. There's no hidden state to
forge or to lose. An acceptance is a limit for this pull request only: it never changes the rules, nor the next pull request's.

## Rules
- **A check has a name** that is readable, unique in the result, and doesn't change between commits: `latency_p99`, and more when a
  metric has several rules. Checks that count (failed runs, missing tests, lost values, bit accuracy) take a count.
- **Limits on each test**: the bound is for the worst test, and how many are over: `up to 12% on 3 tests`.
- **Both a bound and a reason are required.** Without: not accepted, and the comment says what to write.
- **What can't be accepted**: an undecidable gate, a commit that loosens its rules when the project fails those, a configuration error.
- **Shown everywhere**: the check's status is `accepted`, never `pass`; the commit status, the table, the JSON (`accepted: {by, reason, up_to,
  url, at}`) and JUnit say so. The verdict is `pass`, "with 1 regression accepted".

## Who
- **People who can write to the repository**, as GitHub says for that user when the gate runs. Not what the comment claims.
- **Never bots or apps**: `user.type` is Bot, or `performed_via_github_app` is set (an agent that posts through an app on someone's
  behalf). An agent with a person's own token can't be told from them: docs say so.
- **Not edited comments** (`updated_at` isn't `created_at`): someone else could have changed it. Write a new one.
- Commands in quotes or code blocks don't count: people quote the gate's comment. Nor does the gate's own comment.
- **`accept`**, in the gate's settings: `write` (anyone who can write, the default for the commit's own rules, which they can edit
  anyway), `others` (not the pull request's author), `never`. The stricter of the commit's and the project's wins.
- **Project rules** can't be accepted unless the owners set `accept` in the project's settings: they hold "whatever the commit says", and an
  upgrade must not weaken them silently.

## Running again
`qa gate --post-comment github` reads the comments each time. A small workflow on `issue_comment` runs the failed gate job again
(`actions: write`): it checks out nothing and runs none of the pull request's code, as it has a token that can write. The gate is best in its own
job, so that the tests don't run again.

After the merge, the gate of the default branch's commit reads the acceptances of the pull request that brought it, or `main` would go red
for what people accepted.

## Failing safely
When comments or permissions can't be read, nothing is accepted, and the output says why. Rate limits: ask for each person once.

## Later
GitLab (notes, members' access level, retry the job). An **Accept** button in the web app, with the ledger.
