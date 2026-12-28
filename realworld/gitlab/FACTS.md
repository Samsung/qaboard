# What we learnt running QA-Board on a real GitLab
December 28, 2026, on GitLab Community Edition 19.7.0 with GitLab Runner 19.7.0 (docker executor), self-hosted. Each fact says how we know it: a story of
`stories.py`, whose table fails if it's no longer true, or "by hand", with the request. We tried no other version, nor gitlab.com.

## Bugs of ours it found (all fixed)
- **`qa gate --post-status gitlab` never worked in pipelines of merge requests**: *404 Pipeline for pipeline_id, sha and ref Not Found*. We sent the branch as
  `ref`; these pipelines are on `refs/merge-requests/<iid>/head`. In a fork, a merge request's pipeline is on the branch, with the same `CI_*` variables: so
  we send the pipeline's id, and no `ref`. (merge-request-pipelines, forks)
- **`qa check-bit-accuracy` never waited for the reference's CI**: we asked for its commit's statuses with `ref=<our branch>`, and GitLab answers `[]`, which
  counted as passed. Now it waits. It doesn't wait for manual jobs, which would be forever. (bit-accuracy)
- **The docs' pipeline with `qa check-bit-accuracy` always failed** without a shared storage, "Missing run": the runs' files were in another job. (bit-accuracy)
- **A CI job's git that can't reach its remote**, e.g. for lack of the CA: `qa check-bit-accuracy` compared with whatever was last on `main`, without a word.
- **A test named `case #12` linked to issue 12** in the gate's comment, and GitLab writes "mentioned in" in the issue. So did `!12`, `$12`, `%12`, `GL-12`, `[issue:12]`
  and `[[page]]`; `:smile:` was an emoji. (gate; the others by hand, with `POST /api/v4/markdown`)
- **A batch started just after another one**, when a GitLab job runs them, waited 15 minutes for the job that had just ended, then expired. (server)
- **The docs' GitLab job that runs batches** cloned from `https://$CI_SERVER_HOST`: wrong for a GitLab on another port or on HTTP. (server)
- **The docs said to protect the `QABOARD_TOKEN` variable**: jobs of branches that aren't protected don't get it, so no merge request had results. (by hand: `echo
  "[$PROTECTED]"` prints `[]` on a branch, the value on `main`)

## Statuses
- **A failed status fails the pipeline, whatever the job may do.** With `allow_failure: true` on the gate's job and `--post-status gitlab`, the pipeline fails and
  GitLab doesn't merge. Without `--post-status`: "passed with warnings". GitLab ignores `allow_failure` sent with a status. (gate; the last by hand)
- Posting `success` after `failed` with the same name replaces it: when the gate's job runs again and passes, the pipeline passes. (gate)
- **Posting on a protected branch takes a role that can push to it or merge into it**: Maintainer for a new project's `main`. A Developer's token gets *403 Forbidden*,
  and 201 once Developers may merge into `main`, even if they can't push. (tokens; the last by hand)
- A status for a commit without a pipeline on that `ref` makes one, of source `external`. (by hand)
- `commits/:sha/statuses` leaves out those that were replaced, and `:sha` must be a commit: with a branch's name it answers `[]`. (by hand)

## Tokens
| | Read comments | Comment | Status, branch | Status, `main` | Run a job again |
|---|---|---|---|---|---|
| `api`, Maintainer | yes | yes | yes | yes | yes |
| `api`, Developer | yes | yes | yes | 403 | yes, on a branch |
| `api`, Reporter | yes | yes | 403 | 403 | 403 |
| `api`, Guest, private project | 404 | 404 | 403 | 403 | |
| `read_api`, Developer | yes | 403 | 403 | 403 | |
| `CI_JOB_TOKEN` | yes | 401 | 401 | 401 | 401 |

- `CI_JOB_TOKEN` goes in the `JOB-TOKEN` header, or as a bearer token; in `PRIVATE-TOKEN` it's refused everywhere. It also reads merge requests, files and a pipeline's
  jobs; not the project itself (404), its members, approvals or a commit's statuses (401 or 404), nor GraphQL (*Invalid token*). (tokens; by hand)
- To someone who can't see a private project, GitLab says *404 Project Not Found*, not 403: a wrong token looks like a wrong project.
- Starting a manual job of a protected branch takes a Maintainer's token too. (server)

## What "Pipelines must succeed" stops
- It refuses a pipeline that failed, was skipped (`[skip ci]`), whose *.gitlab-ci.yml* is invalid, and no pipeline at all. (gate; invalid by hand)
- **Not a commit that removes the gate's job from *.gitlab-ci.yml***: its pipeline passes. This edition has nothing to require a status. With the pipeline's file in another
  project (`ci_config_path: app.yml@group/ci`), the commit's own file isn't read. Who pushes must be able to read that project, else the pipeline fails with no
  job and no message in the API. (gate; the last by hand)
- `when: manual` on the gate, which may then fail by default: GitLab merges without it. (by hand)
- **A fork's merge request runs its pipeline in the fork**, with the fork's file and none of our variables, and GitLab counts it. A member can run it in our project
  (`POST /merge_requests/:iid/pipelines`), where the fork's code gets our variables. (forks)
- A new GitLab turns Auto DevOps on: a project without *.gitlab-ci.yml* has a pipeline that builds and tests it, and pulled 2.9 GB of
  images here before we cancelled it. We turn it off. (by hand)

## Comments, for `/qa accept`
- `/qa accept ...` stays in the comment. GitLab removes the lines with its own quick actions (`/label ~bug`) and does them, for a comment posted with the API too; not in
  code blocks, lists, or after spaces. (comments; by hand)
- **In REST, a reaction changes `updated_at` like an edit does**, and nothing says that a comment was edited, or by whom. A Maintainer can edit anyone's, and it still shows
  as its author's. GitHub's rule, "`updated_at` isn't `created_at`", would refuse a comment that got a 👍. (comments)
- **GraphQL says it all in one request**: `notes { nodes { lastEditedBy { username } author { username bot } maxAccessLevelOfAuthor } }`. `lastEditedBy` is null until the
  text is edited, by its author too. `lastEditedAt` isn't: it's `updatedAt` when nobody edited. `maxAccessLevelOfAuthor` has inherited roles, and is null for who isn't a
  member, the server's admins included. A Reporter's `read_api` token is enough. (comments; by hand)
- **Who can merge into a branch**: `developers_can_merge` of `repository/branches/:branch`, with a Reporter's `read_api` token. It follows patterns of protected branches. A branch
  where nobody may merge answers like one for Maintainers. (accept)
- In REST: `users/:id` has `bot`, notes don't. `members/all/:id` has inherited members, `members/:id` doesn't (404). (by hand)
- Nothing in *.gitlab-ci.yml* starts a pipeline when someone comments. (GitLab's documentation of `CI_PIPELINE_SOURCE`)
- Threads: **All threads must be resolved** exists in this edition. GitLab says who resolved one; the merge request's author can, a Reporter or a stranger can't. A bot can open
  it again. (comments; by hand)
- Approvals: authors can approve their own merge request, approvals stay after a push, and there are no approval rules (404). (comments; by hand)
- `commits/:sha/merge_requests` finds the merged merge request from the merge commit, the squashed commit and the branch's last commit. (by hand)

## The server
- **Webhooks to a private address are refused** (*422 Invalid url given*) until an admin allows them: *Outbound requests*, or
  `allow_local_requests_from_web_hooks_and_services`. (by hand)
- Signing in with GitLab, and jobs' ID tokens, need GitLab on HTTPS: QA-Board takes no `http://` issuer. (identity)
- **With a private CA**, the runner's `tls-ca-file` is for its own clones. Jobs get the file as `CI_SERVER_TLS_CA_FILE`; Python and git don't read it. A job needs
  `REQUESTS_CA_BUNDLE` and `GIT_SSL_CAINFO`. (by hand: *certificate verify failed*, *certificate signer not trusted*)
- A wrong trigger token is a 404, a branch that doesn't exist a 400, *Reference not found*. (server)

## Running GitLab
- It answers 160 s after `docker run`, and uses 3 GB of memory with one Puma process and 5 Sidekiq threads (`lab.py`), 2.4 GB at rest. A token made with `gitlab-rails runner`
  takes 35 s more. Changing `external_url` takes 1 min 45 s (`gitlab-ctl reconfigure`).
- Just after it starts, several commits at once through the API fail with *400: 4:Deadline Exceeded*: we send them one at a time.
- The image is 5.2 GB on disk (1.3 GB to download).
