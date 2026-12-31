// @ts-check
// URL patterns of project pages, first match wins. Project ids and branches can contain slashes.
// src/routing/routes.js says which components render them.
import { matchRoutes } from "./router";

export const route_paths = {
  committer: "/:project_id+/committer/:committer+",
  branch: "/:project_id+/commits/:name+",
  commits: "/:project_id+/commits",
  commit: "/:project_id+/commit/:name+",
  latest_commit: "/:project_id+/commit",
  dashboard_branch: "/:project_id+/dashboard/:name+",
  dashboard: "/:project_id+/dashboard",
  // Trends: tests, benchmarks and metrics over a branch's commits. /history is its old name: links keep working
  trends_branch: "/:project_id+/trends/:name+",
  trends: "/:project_id+/trends",
  history_branch: "/:project_id+/history/:name+",
  history: "/:project_id+/history",
  // links to milestones: /<project>/milestone/<number>-<label>
  milestone: "/:project_id+/milestone/:name+",
  // the project's Admin pages, next to Access: /<project>/admin/gate (docs/rfcs/project-admin.md),
  // /<project>/admin/retention (how long its results are kept),
  // /<project>/admin/storage (the bucket its uploaded runs' big files go to),
  // /<project>/admin/audit (who ran, deleted or changed what in the project)
  project_admin: "/:project_id+/admin/:section(gate|retention|storage|secrets|audit)",
  // who can see and change the project
  access: "/:project_id+/access",
  // the inputs runs used, and the collections saved from them (docs/design/inputs-and-collections.md)
  inputs: "/:project_id+/inputs",
  // collections and the pages below: their public id, or integer id (links from before public ids)
  collection: "/:project_id+/collections/:collection_id(\\d+|[a-z2-7]{16})",
  collections: "/:project_id+/collections",
  // the sets of annotations of its inputs (docs/design/annotations.md)
  annotations: "/:project_id+/annotations",
  // a project's runs across commits, by experiment: /<project>/runs/<experiment with slashes> (src/runs/). After the
  // other pages: experiments can't have levels named like them (commit, commits, history, milestone...)
  runs: "/:project_id+/runs/:name*",
  project: "/:project_id+",
};

// Pages with nothing after their name in the URL, matched exactly: /team/access/tools is the project
// "team/access/tools", not the Access page of "team" (the other pages' URLs go on, with branches and commits)
export const exact_route_names = ['project_admin', 'access', 'inputs', 'collection', 'collections', 'annotations'];
// The projects' pages, as matchRoutes reads them, in matching order
export const project_routes = Object.entries(route_paths).map(([name, path]) => ({ name, path, exact: exact_route_names.includes(name) }));

// Pages of the app itself, matched before the projects' pages, exactly: they don't take over projects that would
// have the same name, e.g. /admin/commits stays the commits of a project named "admin".
export const app_paths = {
  settings: "/settings/:tab(profile|preferences|sign-in|sessions|tokens|cli|apps|activity)?",
  admin_user: "/admin/users/:user_id(\\d+|[a-z2-7]{16})",
  // group ids: whatever the server uses
  admin_group: "/admin/groups/:group_id",
  admin_job: "/admin/jobs/:job_id(\\d+|[a-z2-7]{16})",
  // where jobs were before they had their section: in emails, bookmarks...
  admin_storage_job: "/admin/storage/jobs/:job_id(\\d+|[a-z2-7]{16})",
  admin_scan: "/admin/storage/scans/:scan_id(\\d+)",
  // how much storage runs use, and deleting their files
  storage: "/storage/:view(projects|users|batches|commits|branches|folders|exports|untracked|quotas)?",
  // what waits and runs now, and what ran recently
  activity: "/activity",
  // the sections of admin/AdminPage.jsx, its tests check they all have their URL
  admin: "/admin/:section(overview|projects|usage|users|groups|requests|sign-in|tokens|service-accounts|apps|storage|jobs|audit|security|settings)?",
  // a section's tab (admin/AdminTabs.jsx), only after a section and by name: /admin/<project's page> and
  // /admin/users/<a project's page> stay projects' pages. The tests check every section's tabs are listed
  admin_tab: "/admin/:section(overview|usage|storage|security|sign-in)/:tab(security|more|roles|summary|people|groups|projects|clean-up|jobs|quotas|locations|database|high|medium|low|unknown|ok|methods|accounts)",
  // the ways to sign in, ?next=<page> to go back to it (see login/LoginPage.jsx)
  login: "/login",
  // a new server's first admin (see login/SetupPage.jsx)
  setup: "/setup",
  // the link we email local sign-ups to confirm their email (see login/VerifyEmailPage.jsx)
  verify_email: "/verify-email",
  // a first sign-in with GitHub, Google...: people choose their user name (see login/ChooseNamePage.jsx)
  choose_name: "/signup/choose-name",
  // the link we email local accounts that forgot their password (see login/ResetPasswordPage.jsx)
  reset_password: "/reset-password",
  // where `qa auth login` sends users to approve the login
  device: "/device",
  // where apps (MCP clients) send users to allow them to use QA-Board (QA-Board's OAuth authorization endpoint)
  oauth_consent: "/oauth/consent",
  // every project, as a tree (also at / for signed-out visitors, signed-in users get their home page there)
  explore: "/projects",
  // a person's page: who they are, what they ran, their projects (src/people/, docs/design/user-pages.md). New
  // projects can't start with ~ (backend/access/policy.py). Some tools write ~ as %7E: App.jsx redirects them here.
  person: "/~:user_name",
};


// The project whose page we're on, if any (the app's own pages are matched first, like in App.jsx)
const app_routes = Object.values(app_paths).map(path => ({ path, exact: true }));
/** @type {(pathname: string) => string | null} */
export const current_project = pathname => {
  if (pathname === '/' || matchRoutes(app_routes, pathname)) return null;
  const id = matchRoutes(project_routes, pathname)?.match.params.project_id;
  if (!id) return null;
  try { return decodeURIComponent(id) } catch { return id }
};
