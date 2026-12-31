// @ts-check
import { createElement } from "react";
import { project_routes, app_paths } from "./route_paths";
import { matchRoutes } from "./router";
// the landing page: not loaded on demand
import ExplorePage from "../explore/ExplorePage";
import EmptyLoading from "../components/EmptyLoading";
import { loadable } from "../utils/loadable";

// Pages are loaded on demand: each pulls heavy dependencies (plotly, monaco...)
/** @param {() => Promise<{ default: import("react").ComponentType<any> }>} loader */
const page = loader => loadable(loader, { fallback: () => createElement(EmptyLoading) });
const CiCommitList = page(() => import("../commitLists/CiCommitList"));
const CiCommitResults = page(() => import("../commitPage/CiCommitResults"));
const Dashboard = page(() => import("../commitLists/Dashboard"));
const MilestonePage = page(() => import("../milestones/MilestonePage"));
const RunsPage = page(() => import("../runs/RunsPage"));
const ProjectHome = page(() => import("../runs/ProjectHome"));
const InputsPage = page(() => import("../inputs/InputsPage"));
const CollectionPage = page(() => import("../inputs/CollectionPage"));
const AnnotationSetsPage = page(() => import("../inputs/AnnotationSetsPage"));
const CollectionsPage = page(() => import("../inputs/CollectionsPage"));
const AccessPage = page(() => import("../access/AccessPage"));
const ProjectAdminPage = page(() => import("../projectAdmin/ProjectAdminPage"));
const SettingsPage = page(() => import("../settings/SettingsPage"));
const AdminPage = page(() => import("../admin/AdminPage"));
const StoragePage = page(() => import("../storage/StoragePage"));
const ActivityPage = page(() => import("../activity/ActivityPage"));
const DevicePage = page(() => import("../device/DevicePage"));
const ConsentPage = page(() => import("../oauth/ConsentPage"));
const LoginPage = page(() => import("../login/LoginPage"));
const SetupPage = page(() => import("../login/SetupPage"));
const VerifyEmailPage = page(() => import("../login/VerifyEmailPage"));
const ResetPasswordPage = page(() => import("../login/ResetPasswordPage"));
const ChooseNamePage = page(() => import("../login/ChooseNamePage"));
const PersonPage = page(() => import("../people/PersonPage"));

// The pages most clicks lead to are fetched ahead of time (App.jsx): the first click shows them at once
export const preloadMainPages = () => Promise.all([ProjectHome.preload(), CiCommitList.preload(), CiCommitResults.preload()]);

/** @type {Record<string, any>} */
const pages = {
  committer: CiCommitList,
  branch: CiCommitList,
  commits: CiCommitList,
  commit: CiCommitResults,
  latest_commit: CiCommitResults,
  dashboard_branch: Dashboard,
  dashboard: Dashboard,
  trends_branch: Dashboard,
  trends: Dashboard,
  history_branch: Dashboard,
  history: Dashboard,
  runs: RunsPage,
  milestone: MilestonePage,
  project_admin: ProjectAdminPage,
  access: AccessPage,
  inputs: InputsPage,
  collection: CollectionPage,
  collections: CollectionsPage,
  annotations: AnnotationSetsPage,
  // the commits, or the runs for projects that only have those (src/runs/home.js)
  project: ProjectHome,
};

// Project pages, in matching order: the first match wins
export const routes = project_routes.map(route => ({ ...route, main: pages[route.name] }));

/** @type {Record<string, any>} */
const app_pages = {
  settings: SettingsPage,
  admin_user: AdminPage,
  admin_group: AdminPage,
  admin_job: AdminPage,
  admin_storage_job: AdminPage,
  admin_scan: AdminPage,
  admin: AdminPage,
  admin_tab: AdminPage,
  storage: StoragePage,
  activity: ActivityPage,
  device: DevicePage,
  oauth_consent: ConsentPage,
  login: LoginPage,
  setup: SetupPage,
  verify_email: VerifyEmailPage,
  reset_password: ResetPasswordPage,
  choose_name: ChooseNamePage,
  person: PersonPage,
  explore: ExplorePage,
};
export const app_routes = Object.entries(app_paths).map(([name, path]) => ({ name, path, exact: true, main: app_pages[name] }));

// The app's own pages (settings, admin...), else null for the projects' pages
/** @param {string} pathname */
export const matchAppRoute = pathname => matchRoutes(app_routes, pathname);
