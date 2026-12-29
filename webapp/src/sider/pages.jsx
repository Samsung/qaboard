// The sidebar's links to other pages
import { useContext } from "react";
import { Classes } from "@blueprintjs/core";

import { NavDisclosure, NavPanelList } from "./SiderNav";
import { project_admin_pages } from "../projectAdmin/ProjectAdminTabs";
import { usePrefsStore } from "../stores/prefs";
import { has_result_metrics } from "../routing/defaultViews";
import { VIEWS, is_metrics_view, metrics_views, normalize_view } from "../routing/views";
import { SiderCollapsedContext, SiderHint, NavRouterLink, NavRouterItem, ViewLink } from "./parts";

// An entry with its own page, and pages under it: a link, and a caret that shows them on click (Enter, Space).
// Collapsed, the icon is the button: its pages include the entry's own.
export const SiderPages = ({ link, icon, text, active, toggleLabel, name, hint, placement = "top-start", children, ...props }) => {
  const collapsed = useContext(SiderCollapsedContext);
  // the hint above the entry: on the right, it would cover its pages
  const wrap = (row, open) => <SiderHint name={name ?? text} content={hint} placement={placement} hidden={open}>{row}</SiderHint>;
  const content = <NavPanelList>{children}</NavPanelList>;
  return collapsed
    ? <NavDisclosure icon={icon} text={text} active={active} wrap={wrap} content={content} {...props}/>
    : <NavDisclosure link={link} toggleLabel={toggleLabel ?? `${text}: more pages`} wrap={wrap} content={content} {...props}/>;
}

// How much storage the project's runs use
export const StorageMenuItem = ({ user, project }) => {
  if (!user?.is_logged)
    return null
  const storage = `/storage/batches?project=${encodeURIComponent(project ?? '')}`
  return <SiderPages
    icon="database"
    text="Storage usage"
    toggleLabel="Storage usage: more pages"
    link={<NavRouterLink
      to={storage}
      icon="database"
      text="Storage usage"
      title="How much storage your runs use in this project, and deleting what you don't need"
    />}
  >
    <NavRouterItem to={storage} icon="database" text="Your runs in this project"/>
    <NavRouterItem to="/storage" icon="projects" text="Your runs in every project"/>
    <NavRouterItem to={`/storage/batches?scope=all&project=${encodeURIComponent(project ?? '')}`} icon="people" text="Everyone's runs in this project"/>
    <NavRouterItem to={`/storage/users?project=${encodeURIComponent(project ?? '')}`} icon="crown" text="Who uses the most in this project"/>
  </SiderPages>
}

// What waits and runs now in the project, and what ran recently
export const ActivityMenuItem = ({ user, project }) => {
  if (!user?.is_logged)
    return null
  const mine = `/activity?project=${encodeURIComponent(project ?? '')}`
  return <SiderPages
    icon="pulse"
    text="Runs activity"
    toggleLabel="Runs activity: more pages"
    link={<NavRouterLink
      to={mine}
      icon="pulse"
      text="Runs activity"
      title="What waits and runs now, and what ran recently"
    />}
  >
    <NavRouterItem to={mine} icon="person" text="Your runs in this project"/>
    <NavRouterItem to={`/activity?scope=all&project=${encodeURIComponent(project ?? '')}`} icon="people" text="Everyone's runs in this project"/>
    <NavRouterItem to="/activity?scope=all" icon="globe-network" text="Everyone's runs, in every project"/>
  </SiderPages>
}

// The project's Admin pages (docs/rfcs/project-admin.md): a click opens Access, the caret lists them all
export const AdminMenuItem = ({ project, route }) => {
  const pages = project_admin_pages(project)
  const current = route.is_access ? 'access' : route.is_project_admin ? route.section : null
  return <SiderPages
    icon="cog"
    text="Admin"
    active={current !== null}
    toggleLabel="Admin pages"
    hint="Who can access the project, the rules its quality gate holds every commit to, and who changed what."
    link={<NavRouterLink to={pages[0].to} active={current !== null} icon="cog" text="Admin"/>}
  >
    {pages.map(({ id, text, icon, to }) => <NavRouterItem key={id} to={to} active={id === current} icon={icon} text={text}/>)}
  </SiderPages>
}

// Summary, the values of each run, and their changes vs the reference: one entry that opens the last one used.
// Its caret lists them, and the page switches between them.
export const MetricsMenuItem = ({ batch, default_views, active }) => {
  // saved before views were renamed, it can be an older id
  const last_view = normalize_view(usePrefsStore(state => state.metricsView));
  const setMetricsView = usePrefsStore(state => state.setMetricsView);
  const shown = metrics_views.find(view => active(view));
  const opens = shown ?? (is_metrics_view(last_view) ? last_view : 'summary');
  // runs that finished without metrics about their results: the view says how to add some
  const knows_runs = Object.keys(batch?.outputs ?? {}).length > 0;
  const no_metrics = knows_runs && !has_result_metrics(batch?.used_metrics);
  // no hint besides the name when collapsed: it would cover the panel, whose entries say what they show
  return <SiderPages
    name="Metrics"
    icon="timeline-bar-chart"
    text="Metrics"
    active={!!shown}
    toggleLabel="Metrics views"
    placement="right"
    link={<ViewLink
      view={opens}
      default_views={default_views}
      icon="timeline-bar-chart"
      text="Metrics"
      active={!!shown}
      labelElement={no_metrics ? <span className={Classes.TEXT_MUTED} title="The runs have no metrics yet, besides how long they took: the view says how to add some">none</span> : undefined}
    />}
  >
    {metrics_views.map(view => <li key={view}>
      <ViewLink
        view={view}
        default_views={default_views}
        icon={VIEWS[view].icon}
        text={VIEWS[view].label}
        title={VIEWS[view].hint}
        active={active(view)}
        onClickCapture={() => setMetricsView(view)}
      />
    </li>)}
  </SiderPages>;
};
