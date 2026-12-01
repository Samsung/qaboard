import { createElement, lazy, useState } from "react";
import { project_routes, app_paths } from "./route_paths";
import { matchRoutes } from "./router";
// the landing page: not loaded on demand
import ExplorePage from "./explore/ExplorePage";

// Pages are loaded on demand: each pulls heavy dependencies (plotly, monaco...)

// The pages most clicks lead to are also fetched ahead of time (`preload`, see App.jsx), and then render at once:
// a lazy() component always starts with its placeholder, that React keeps for 300 ms at least even when the code is
// already there.
const preloadable = loader => {
  let Loaded = null;
  const load = () => loader().then(module => {
    Loaded = module.default;
    return module;
  });
  const Lazy = lazy(load);
  // chosen when the page shows: another component later would reset its state
  const current = () => Loaded ?? Lazy;
  const Page = props => {
    // the React Compiler moves functions out of components, away from this factory's variables
    'use no memo';
    const [Component] = useState(current);
    return createElement(Component, props);
  };
  // a failure is not an error here: the click asks again, and says what's wrong
  Page.preload = () => load().catch(() => {});
  return Page;
};
const CiCommitList = preloadable(() => import("./CiCommitList"));
const CiCommitResults = preloadable(() => import("./CiCommitResults"));
export const preloadMainPages = () => Promise.all([CiCommitList.preload(), CiCommitResults.preload()]);
const Dashboard = lazy(() => import("./Dashboard"));
const MilestonePage = lazy(() => import("./milestones/MilestonePage"));
const InputsPage = lazy(() => import("./inputs/InputsPage"));
const CollectionPage = lazy(() => import("./inputs/CollectionPage"));
const CollectionsPage = lazy(() => import("./inputs/CollectionsPage"));
const AccessPage = lazy(() => import("./access/AccessPage"));
const ProjectAdminPage = lazy(() => import("./projectAdmin/ProjectAdminPage"));
const SettingsPage = lazy(() => import("./settings/SettingsPage"));
const AdminPage = lazy(() => import("./admin/AdminPage"));
const StoragePage = lazy(() => import("./storage/StoragePage"));
const ActivityPage = lazy(() => import("./activity/ActivityPage"));
const DevicePage = lazy(() => import("./device/DevicePage"));
const ConsentPage = lazy(() => import("./oauth/ConsentPage"));
const LoginPage = lazy(() => import("./login/LoginPage"));
const SetupPage = lazy(() => import("./login/SetupPage"));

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
  milestone: MilestonePage,
  project_admin: ProjectAdminPage,
  access: AccessPage,
  inputs: InputsPage,
  collection: CollectionPage,
  collections: CollectionsPage,
  project: CiCommitList,
};

// Project pages, in matching order: the first match wins
export const routes = project_routes.map(route => ({ ...route, main: pages[route.name] }));

const app_pages = {
  settings: SettingsPage,
  admin_user: AdminPage,
  admin_group: AdminPage,
  admin_job: AdminPage,
  admin_scan: AdminPage,
  admin: AdminPage,
  storage: StoragePage,
  activity: ActivityPage,
  device: DevicePage,
  oauth_consent: ConsentPage,
  login: LoginPage,
  setup: SetupPage,
  explore: ExplorePage,
};
export const app_routes = Object.entries(app_paths).map(([name, path]) => ({ name, path, exact: true, main: app_pages[name] }));

// The app's own pages (settings, admin...), else null for the projects' pages
export const matchAppRoute = pathname => matchRoutes(app_routes, pathname);
