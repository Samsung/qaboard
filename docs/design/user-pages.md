# User pages: design

Status: steps 1-2 implemented (2026-12-21): the page, the projects section, `?user=` on project pages, strict
matching. Steps 3-4 are open. Scope: a page per person (`/~alice`), what it shows and to whom, how runs
and commits are matched to people, and the links to it from everywhere a name appears.

## TL;DR
- **URL: `/~alice`**, `alice` being the account's user name. Not `/alice`: users' and organizations' namespaces share
  one path space (models/Namespace.py), so `/alice` already is alice's namespace, her personal projects. The tilde
  says "the person", can't clash with a project or an app page once we refuse new project ids starting with `~`, is
  what Confluence does for personal spaces (`/display/~alice`), and is the Unix home folder, which at SIRC is the
  same name as the user name.
- **What it shows**: who they are (picture, name, title/department from the sign-in provider), what they ran
  lately (batches, tuning first, **CI hidden** unless asked), the projects they contribute to (by their own runs and
  their commits, CI-only ones folded away), what runs now, their milestones. Plus the links the viewer may follow:
  their storage usage, their activity, the admin page of their account. **No activity graph.**
- **Permissions**: the page never shows more than the lists already do. Every list is filtered to the projects the
  *viewer* can read (the same `allowed_projects()` / `can_read` as today), counts included. A project the viewer
  can't read doesn't appear, not even as "1 private project". Emails are not shown to others.
- **Most of the backend exists**: `backend/mine.py` matches batches and commits to a person, `/api/v1/batches?scope=mine&user=alice`
  already lists a colleague's batches across the projects you can read, `origins.py` tells CI runs apart. New: one
  endpoint for the profile and the per-project summary, one page, and links.
- **Matching is the weak spot** (§4): verified runs match by account, unverified runs by the name `qa` claims, commits
  by email. Self-declared git emails are fine for "my commits" but can misattribute on someone else's page: we only
  use an email there when exactly one account claims it, and later verify them.

## 1. Where we are
- `users`: `user_name` (unique), `full_name`, `email`, `profile` (title, department, organization, picture from the
  IdP), `kind` (human or service), `status`. Pictures: `GET /api/v1/users/<id>/picture`.
- Batches: `user_id` (verified: a token or the web app) and `user_name` (claimed: `QA_USER` or `$USER`), `origin`
  (webapp, local, ci), indexed by `(user_id, latest_output_datetime)` and `(user_name, latest_output_datetime)`.
- Commits: `author_email` (lowercase, indexed) and `committer_name`.
- `mine.identity_named(name)`: an account by user name, else by email, else just the claimed name (people who ran
  `qa` without an account). `commit_is_mine` uses the account's email, the `git_emails` they add in Settings →
  Profile, and their full name for commits from before we saved emails.
- Names appear without links: `SubmittedBy` (runs, batches), `CommitRow` (committer, with a per-project
  `/<project>/committer/<name>` list), Activity and Storage (`WhoseRuns`, people breakdowns), Access (members),
  milestones, the audit log, Admin → Users.
- Directory privacy: with `users.directory: shared`, people only browse those they share a project or a group with;
  anyone else is found by their exact user name or email (`backend/directory.py`).

## 2. The URL
| Option | For | Against |
|---|---|---|
| **`/~alice`** (chosen) | Short, typed by hand, no clash with namespaces or app pages; Unix and Confluence convention | `~` must be reserved in project ids; some tools write it `%7E` |
| `/alice` (GitLab) | Shortest | Already alice's namespace: the page would have to be both her projects and her, and a user named like an app page (`/projects`, `/admin`) collides |
| `/users/alice`, `/people/alice` | Plain | A namespace or project named `users` would be shadowed (app pages are matched first, `route_paths.js`) |

Details:
- Route `user: "/~:user_name"` in `app_paths` (`webapp/src/routing/route_paths.js`), matched before projects. `/%7Ealice`
  is decoded by the router to the same.
- Refuse new project and namespace ids whose first segment starts with `~` (`is_valid_project_id(new=True)`,
  namespace creation). A check on existing data: if any project id starts with `~`, its page keeps working under
  its full id (`/~alice/repo` is still a project when `~alice` alone is a person) — but we should look before relying on it.
- User names can change (LDAP renames, an admin's edit). `/~<public id>` also works and redirects to the current
  name; links we write use the name (readable), the API answers both.
- Claimed names without an account (`QA_USER=jdoe` on a machine, never signed in): `/~jdoe` still renders, saying
  "jdoe has no QA-Board account: these are the runs sent as jdoe, unverified". The data is there and it's what
  people want when they click such a name.
- Service accounts: `/~ci-camera` says whose it is (instance, or project X's) and shows its batches, CI included.

## 3. What the page shows
Top to bottom; each section is hidden when empty.

1. **Header**: picture, full name, `@alice`, title / department / organization (from `profile`), "service account
   of X" for bots. Actions the viewer can take, only when they can:
   - their own page: "Edit profile" (Settings → Profile), "Your tokens";
   - **Storage**: their usage (`/storage/users?user=alice`) for admins, and for people who see others' usage in
     some projects (`storage.py`'s rule), filtered the same way;
   - **Activity**: what they have pending or running (`/activity?user=alice`);
   - admins: "Manage account" (`/admin/users/<id>`), their audit events.
   No email for others (admins see it in the admin page). No last sign-in.
2. **Running now**: a line per batch that waits or runs (`status=pending`), if any. Answers "is Alice's tuning done?".
3. **Recent work**: their batches, newest first, from `/api/v1/batches?scope=mine&user=alice&origin=webapp,local`,
   the home page's batch rows (`home/parts.jsx`) with the project shown. Tunings (`origin=webapp`, non-default
   labels) look like they do on the home page. A switch **"Include CI"** adds `ci`; its label says how many it hides
   ("+38 from CI"), so nobody wonders why the list is short. The switch goes to the URL (`?ci=1`).
4. **Projects**: the projects they contribute to, the most recent first: per project, their batches (non-CI) and
   commits authored over the last 12 months, and when they last did something. Each links to the project page with
   their work selected (`?scope=mine&user=alice`). Projects where they only appear through CI runs of their commits
   are folded under "N more projects, only from CI".
5. **Milestones and collections** they created, in projects the viewer reads (both have `created_by`/`user_id`).

Not shown: a contributions calendar or heatmap, rankings, totals across all time.

## 4. Matching people to runs and commits
| Source | How | Trust | On someone else's page |
|---|---|---|---|
| Batch `user_id` | token or web session | verified | yes |
| Batch `user_name`, no `user_id` | what `qa` claims (`QA_USER`, `$USER`) | anyone can claim it | yes, tagged "unverified" (as `SubmittedBy` does). At SIRC it's the Unix login and matches well; with GitHub/Google sign-ins the chosen user name may differ from `$USER`: `qa auth login` fixes it |
| Commit `author_email` = account `email` | the IdP says so (or a confirmed local email) | good | yes |
| Commit `author_email` in `git_emails` | the person typed it in Settings | self-declared | only if **exactly one** account claims that email; later: confirm by email, like local sign-ups |
| Commit `committer_name` = `full_name` (old commits) | names | homonyms | **no**, only on one's own page |

This needs `commit_is_mine` to take a "strict" flag for other people's identities: it drops name matching and the
contested git emails. The cost is a query for contested emails, small and cacheable.

The reverse, linking a commit's author to a page, uses the same rules: when serializing commits we resolve the
page's `author_email`s to user names in one query (account emails, then uncontested git emails) and send
`author_user_name`. Unresolved authors stay plain text and keep the existing per-project committer list.

CI: a batch is CI when `origin = 'ci'` (service-account tokens, CI variables, old clients' `job_type`). Human
pushes trigger CI batches owned by the service account, so they never count as the human's batches; the human
shows up through the commit's author. That's why "projects only from CI" exists in §3.4.

## 5. Permissions
- Sign-in required (decided): signed-out visitors go to the sign-in page and come back. No anonymous pages, also on
  public instances.
- Every list and count is computed over `allowed_projects()` of the viewer. The profile header is what the directory
  would show for an exact lookup: with `users.directory: shared`, typing `/~bob` is an exact lookup, so it's
  allowed, as it is in the member pickers. We don't list groups that the viewer doesn't share.
- Disabled accounts: the page still renders (their runs are still there), marked "disabled".
- Read-only: nothing to audit (`backend/CLAUDE.md`).

## 6. API
- `GET /api/v1/people/<name or public id>`: `{user_name, full_name, kind, status, profile: {title, department,
  organization}, picture, owner (service accounts), has_account, links: {storage, activity, admin}}`, `links` being
  what the viewer may open.
- `GET /api/v1/people/<name>/projects?since_days=365&ci=0`: per readable project `{project, batches, commits,
  ci_batches_on_commits, last_activity}`. Two grouped queries on the existing indexes (batches by user, commits by
  `author_email`), bounded by date.
- The lists reuse `/api/v1/batches` (`scope=mine&user=`) and `/api/v1/activity` (`?user=`).
- Documented in `backend/openapi.yaml`.

## 7. Links to user pages
One `<PersonLink name=... />` component (picture + name, a hover card later), used in: `SubmittedBy`, `CommitRow`
(when `author_user_name` is known), the home and runs lists, Activity and Storage people breakdowns, Access members,
milestones, the audit log, Admin → Users, and "Your page" in the user menu.

## 8. Plan
1. **Page v1**: route and reserved `~`, `GET /api/v1/people/<name>`, the page with header, running now and recent
   work (all on existing endpoints), "Your page" in the user menu, links from `SubmittedBy`. Docs page in
   `website/docs/user-guide/`, release notes.
2. **Projects section**: the `/projects` summary, strict matching in `mine.py`.
3. **Links everywhere**: `author_user_name` on commits, `PersonLink` in the other places.
4. **Confirmed git emails**: a link sent to each added email; unconfirmed ones only match on one's own page.

## Decisions
- Others never see a person's email (no setting for now).
- Signed-in users only.
- With `users.directory: shared` (several organizations on one server), people who share no project, namespace or
  group with the caller answer 404, also by exact name: stricter than the member pickers' exact lookup (the access
  matrix's shared-server walk treats any name of a project's member as a leak).
- A person's work in one project is the project page, `/<project>?user=alice&view=batches&hide_ci=1` (the page's
  dates, views and filters), not a filtered user page. The toggle above the list shows `alice's` next to Yours and
  Everyone; picking one of those drops `?user=`.

## As built
- Backend: `backend/api/people.py` (`GET /api/v1/people/<name>`, `/projects`), `mine.strict_identity_of` (others'
  identities: the account's email, uncontested git emails, no names), `?user=` on `/api/v1/commit-counts`,
  `is_valid_project_id(new=True)` refuses ids starting with `~`. Unconfirmed sign-ups and projects' service accounts in
  unreadable projects answer 404. Tests: `integration_tests/test_people.py`.
- Web app: `src/people/` (the page, its queries and URLs), `?user=` in `selection.js` → `useListScope` → the lists'
  queries, links from `SubmittedBy`, batch rows, "Your page" in the account menu; `/%7Ealice` redirects to `/~alice`.
- Account emails win over git emails: an account's email counts for it even when someone else typed it as a git
  email (account emails are unique). A local account's unconfirmed email is no better than a typed one in theory;
  accepted because it's unique among accounts.
