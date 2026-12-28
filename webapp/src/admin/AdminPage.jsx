// /admin: for admins only. The server decides who they are (`is_admin` from /api/v1/user/me/), and checks each call.
// The sections are in a side navigation, grouped, drawn with the app's sidebar pieces (components/SiderNav.jsx).
// Each has its URL (route_paths.js `admin`).
import { Fragment, useEffect, useId, useState, useSyncExternalStore } from "react";
import { useLocation } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { Classes, Intent, Tag } from "@blueprintjs/core";
import styled from "styled-components";

import { history, useLinkClickHandler, useRouter } from "../router";
import { jobUrl } from "./jobs";
import { NotAdmin } from "./states";
import { PageShell, RequireLogin } from "../components/PageShell";
import { NavDisclosure, NavLink, NavList } from "../components/SiderNav";
import { Overview, overview_tabs } from "./Overview";
import { Usage, usage_tabs } from "./Usage";
import { Users } from "./Users";
import { UserDetail } from "./UserDetail";
import { Groups, GroupDetail } from "./Groups";
import { AdminTokens } from "./Tokens";
import { ServiceAccounts } from "../access/ServiceAccounts";
import { ConnectedApps } from "./ConnectedApps";
import { Audit } from "./Audit";
import { Settings } from "./Settings";
import { Security, security_tabs } from "./Security";
import { SignIn, sign_in_tabs } from "./SignIn";
import { AccessRequests } from "./AccessRequests";
import { Storage, storage_tabs } from "./Storage";
import { Projects } from "./Projects";
import { Jobs } from "./Jobs";
import { JobDetail } from "./JobDetail";
import { ScanExplorer } from "./ScanExplorer";
import { pendingRequestsQuery } from "./api";
import { AdminSearchInput, AdminSearchResults } from "./AdminSearch";


// the instance's: projects' owners manage theirs from the project's Access page
const InstanceServiceAccounts = () => <ServiceAccounts project={null}/>;

// The navigation's groups, in order: a heading each, but the first
export const section_groups = [
  { id: 'start', title: null },
  { id: 'people', title: 'People & access' },
  { id: 'tokens', title: 'Tokens & apps' },
  { id: 'server', title: 'Server' },
  { id: 'activity', title: 'Activity' },
];

// In the navigation's order. `tabs`: those of the sections in tabs (AdminTabs.jsx), each with its URL
export const sections = [
  { id: 'overview', keywords: 'checklist dashboard roles recommendations', group: 'start', title: 'Overview', icon: 'dashboard', Panel: Overview, tabs: overview_tabs },
  { id: 'users', keywords: 'people accounts admins members deactivate', group: 'people', title: 'Users', icon: 'people', Panel: Users },
  { id: 'groups', keywords: 'teams ldap rules members', group: 'people', title: 'Groups', icon: 'inherited-group', Panel: Groups },
  { id: 'requests', keywords: 'access pending approve', group: 'people', title: 'Access requests', icon: 'endorsed', Panel: AccessRequests },
  { id: 'sign-in', keywords: 'login oauth oidc github gitlab google saml ldap providers sessions accounts', group: 'people', title: 'Sign-in', icon: 'log-in', Panel: SignIn, tabs: sign_in_tabs },
  { id: 'tokens', keywords: 'api keys personal access tokens', group: 'tokens', title: 'Tokens', icon: 'key', Panel: AdminTokens },
  { id: 'service-accounts', keywords: 'bots ci robots', group: 'tokens', title: 'Service accounts', icon: 'build', Panel: InstanceServiceAccounts },
  { id: 'apps', keywords: 'oauth clients applications mcp', group: 'tokens', title: 'Connected apps', icon: 'applications', Panel: ConnectedApps },
  { id: 'settings', keywords: 'configuration options server', group: 'server', title: 'Settings', icon: 'cog', Panel: Settings },
  { id: 'security', keywords: 'hardening checks', group: 'server', title: 'Security', icon: 'shield', Panel: Security, tabs: security_tabs },
  { id: 'storage', keywords: 'disk files quotas cleanup retention delete buckets locations scan database postgresql logs vacuum', group: 'server', title: 'Storage', icon: 'database', Panel: Storage, tabs: storage_tabs },
  { id: 'jobs', keywords: 'background schedules cron worker tasks queue', group: 'server', title: 'Jobs', icon: 'automatic-updates', Panel: Jobs },
  { id: 'projects', keywords: 'runs inputs deleted percent cleanup purge size unused inactive', group: 'activity', title: 'Projects', icon: 'projects', Panel: Projects },
  { id: 'usage', keywords: 'analytics statistics runs batches activity people projects', group: 'activity', title: 'Usage', icon: 'timeline-line-chart', Panel: Usage, tabs: usage_tabs },
  { id: 'audit', keywords: 'log events history who', group: 'activity', title: 'Audit', icon: 'history', Panel: Audit },
];

// Below this width, the navigation is a button above the section, that lists the sections under it
export const narrow_admin_query = '(max-width: 760px)';
const narrowQuery = () => typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(narrow_admin_query) : null;
const subscribeNarrow = callback => {
  const query = narrowQuery();
  query?.addEventListener?.('change', callback);
  return () => query?.removeEventListener?.('change', callback);
};
const isNarrow = () => !!narrowQuery()?.matches;
const useIsNarrow = () => useSyncExternalStore(subscribeNarrow, isNarrow, () => false);

// The navigation and the section side by side; on narrow screens, one above the other
const Layout = styled.div`
  display: grid;
  grid-template-columns: 200px minmax(0, 1fr);
  column-gap: clamp(16px, 3vw, 32px);
  align-items: start;
  margin-top: 12px;
  @media ${narrow_admin_query} {
    grid-template-columns: minmax(0, 1fr);
  }
`;

// Like the app's sidebar (AppSider.jsx's SiderMenu), in the page's colors: the current section is highlighted, with a
// bar on its left
const Nav = styled.nav`
  position: sticky;
  top: 16px;
  max-height: calc(100vh - 32px);
  overflow-y: auto;
  scrollbar-width: thin;
  @media ${narrow_admin_query} {
    position: static;
    max-height: none;
    margin-bottom: 16px;
    padding: 2px 4px;
    border: 1px solid var(--qa-border-subtle);
    border-radius: 4px;
    background: var(--qa-surface);
  }

  && .qa-sider-item {
    display: flex;
    align-items: center;
    min-height: 30px;
    margin: 1px 0;
    padding: 5px 8px;
    border-radius: 4px;
    position: relative;
    color: var(--qa-text-secondary);
    background: transparent;
  }
  && .qa-sider-item:hover {
    background: var(--qa-hover);
    color: var(--qa-text);
  }
  && .qa-sider-item:focus-visible {
    outline: 2px solid var(--qa-intent-primary);
    outline-offset: -2px;
  }
  && .qa-sider-item > .${Classes.ICON} {
    color: inherit;
    opacity: 0.75;
    margin-right: 10px;
  }
  && .qa-sider-item[aria-current="page"] {
    background: var(--qa-hover);
    color: var(--qa-text);
    font-weight: 500;
  }
  && .qa-sider-item[aria-current="page"]::before {
    content: '';
    position: absolute;
    left: 0;
    top: 4px;
    bottom: 4px;
    width: 3px;
    border-radius: 0 2px 2px 0;
    background: var(--qa-intent-primary);
  }
  && .qa-sider-item[aria-current="page"] > .${Classes.ICON} {
    opacity: 1;
    color: var(--qa-intent-primary);
  }
  && .qa-nav-inline > .qa-nav-list {
    padding-left: 0;
  }
  .qa-admin-nav-heading {
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: var(--qa-text-muted);
    margin: 16px 8px 4px;
  }
`;

// Requests waiting for an admin are counted next to their section: {section id: count}
const Pending = ({ count }) => count > 0
  ? <Tag intent={Intent.WARNING} round><span aria-hidden>{count}</span><span className="qa-sr-only">{count} pending</span></Tag>
  : null;

// A link that navigates within the app, without reloading it; ctrl/cmd+click still opens a new tab
const SectionLink = ({ section, active, count }) => {
  const to = `/admin/${section.id}`;
  const onClick = useLinkClickHandler(to);
  return <li>
    <NavLink
      href={to}
      onClick={onClick}
      icon={section.icon}
      text={section.title}
      active={active}
      labelElement={count ? <Pending count={count}/> : undefined}
    />
  </li>;
};

// The sections under their group's heading. It's navigation, not a menu: links, the current one aria-current="page"
const SectionLists = ({ selected, pending }) => {
  const id = useId();
  return section_groups.map(group => {
    const heading = group.title ? `${id}-${group.id}` : undefined;
    return <Fragment key={group.id}>
      {group.title && <div id={heading} className="qa-admin-nav-heading">{group.title}</div>}
      <NavList aria-labelledby={heading}>
        {sections.filter(section => section.group === group.id).map(section => <SectionLink
          key={section.id}
          section={section}
          active={section.id === selected.id}
          count={pending[section.id]}
        />)}
      </NavList>
    </Fragment>;
  });
};

// Wide screens: the sections on the left. Narrow ones: like the app's sidebar on phones, it takes little room: a button
// with the current section shows them all under it, and closes once another section is open (`key`).
const AdminNav = ({ selected, pending }) => {
  const narrow = useIsNarrow();
  const [query, setQuery] = useState('');
  const search = <AdminSearchInput query={query} setQuery={setQuery} sections={sections}/>;
  if (query.trim())
    return <Nav aria-label="Admin">{search}<AdminSearchResults query={query} setQuery={setQuery} sections={sections}/></Nav>;
  const lists = <SectionLists selected={selected} pending={pending}/>;
  const elsewhere = Object.entries(pending).reduce((sum, [id, count]) => id === selected.id ? sum : sum + count, 0);
  if (!narrow)
    return <Nav aria-label="Admin">{search}{lists}</Nav>;
  return <Nav aria-label="Admin">
    {search}
    <NavList>
      <NavDisclosure
        key={selected.id}
        inline
        icon={selected.icon}
        text={selected.title}
        aria-label={`Admin sections: ${selected.title}`}
        // what waits in the other sections stays counted
        labelElement={<Pending count={elsewhere}/>}
        content={lists}
      />
    </NavList>
  </Nav>;
};

const AdminSections = ({ me, selected, user_id, group_id, job_id, scan_id }) => {
  const { data } = useQuery(pendingRequestsQuery);
  const pending = { requests: data?.access ?? 0, storage: data?.storage ?? 0 };
  const { Panel } = selected;
  return <Layout>
    <AdminNav selected={selected} pending={pending}/>
    <div style={{ minWidth: 0 }}>
      {user_id ? <UserDetail id={user_id} me={me}/> : group_id ? <GroupDetail id={group_id}/> : job_id ? <JobDetail id={job_id}/> : scan_id ? <ScanExplorer id={scan_id}/> : <Panel me={me}/>}
    </div>
  </Layout>;
};

export const AdminPage = () => {
  const { match } = useRouter();
  const { pathname } = useLocation();
  // /admin/storage/jobs/<id>, the older URL of jobs' pages
  const legacy_job = pathname.startsWith('/admin/storage/jobs/') && match.params?.job_id;
  useEffect(() => {
    if (legacy_job) history.replace(jobUrl(legacy_job));
  }, [legacy_job]);
  const user_id = match.params?.user_id;
  const group_id = match.params?.group_id;
  const job_id = match.params?.job_id;
  const scan_id = match.params?.scan_id;
  const section_id = user_id ? 'users' : group_id ? 'groups' : job_id ? 'jobs' : scan_id ? 'storage' : match.params?.section;
  const selected = sections.find(section => section.id === section_id) ?? sections[0];
  return <PageShell title="Admin" tab_title={selected.title} wide>
    <RequireLogin what="administer QA-Board">
      {me => !me.is_admin ? <NotAdmin/> : <AdminSections me={me} selected={selected} user_id={user_id} group_id={group_id} job_id={job_id} scan_id={scan_id}/>}
    </RequireLogin>
  </PageShell>;
};

export default AdminPage;
