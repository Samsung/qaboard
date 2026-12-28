import { createContext, useContext, useEffect, useRef, useState } from "react";
import { reference_branch_of } from './defaults';
import { Link, useLinkClickHandler, useRouter } from "./router";
import { path_segment, project_url, url_for_selection } from "./selection";
import styled from "styled-components";
import classNames from "classnames";

import { colors, spacing, typography, borders, transitions, sidebar } from './design/tokens';

import {
  Button,
  Classes,
  Colors,
  Icon,
  Tooltip,
} from "@blueprintjs/core";

import { ProjectAvatar } from "./components/avatars";
import { IntegrationsMenus } from "./components/integrations";
import { NavDisclosure, NavDivider, NavItem, NavLink, NavList, NavPanelList } from "./components/SiderNav";
import { useQueryClient } from "@tanstack/react-query";
import { MilestonesPanel } from "./milestones/MilestonesPanel"
import { useMilestones } from "./milestones/hooks"
import { milestone_name, milestone_path, milestone_location, milestones_of, prefetch_milestone } from "./milestones/api"
import { useCollections } from "./inputs/hooks"
import { Brand } from "./components/Brand"
import { collection_path, collections_index_path, inputs_path, pretty_name, is_pinned, organize_collections } from "./inputs/api"
import { collections_icon, data_icon } from "./inputs/icons"
import AuthButton from "./components/authentication/Auth"
import { WhatsNewButton } from "./releaseNotes/ReleaseNotes"
import { ThemeButton } from "./components/ThemeButton"
import { useHelpSheet, is_typing } from "./components/HelpSheet"
import { PaletteButton } from "./palette/CommandPalette"
import { LogsMenuItem, logs_hint_class } from "./AppSiderLogsItem"
import { project_admin_pages } from "./projectAdmin/ProjectAdminTabs"
import { has_runs_page, runs_path } from "./runs/state"
import { experiment_of } from "./runs/tree"
import { useProjectHome, useRunsHomeUrl } from "./runs/home"

import { useCommitsList, useComparison, useProjects, useSiteConfig, useUser } from "./hooks"
import { path_segments } from "./explore/tree"
import { usePrefsStore } from "./stores/prefs"
import { closeNarrowSider, expanded_width, subscribeNarrow, subscribePhone, toggleSider, useIsPhone, useSiderCollapsed, useSiderOverlay, useSiderSpace } from "./siderState"
import { tuning_kind } from "./components/tuning/analysis"
import { has_result_metrics } from "./defaultViews"
import { VIEWS, is_metrics_view, metrics_views, normalize_view } from "./views"
import { has_local_changes_data, local_changes_view, unpushed_commit } from "./components/LocalChanges/localChanges"
import { useIntegrationStatuses } from "./useIntegrationStatuses"
import { parse_ref, is_named } from "./publicIds"
import { repo_url, has_web_page, tree_url, commit_url, commits_url as git_commits_url, default_integrations } from "./git"

// The sidebar's width, also what the page leaves free for it: a CSS variable (App.css), smaller when collapsed.
// index.html sets it before the first paint, SiderWidthSync after. Whether it's collapsed, on narrow windows too:
// siderState.js
export const sider_width = 'var(--qa-sider-width)';
const SiderCollapsedContext = createContext(false);

const SiderWidthSync = () => {
  const space = useSiderSpace();
  useEffect(() => {
    document.documentElement.style.setProperty('--qa-sider-width', `${space}px`);
  }, [space]);
  return null;
};

// On narrow windows the sidebar expanded covers the page: a click outside it, a link in it or Esc collapses it again.
// So does the window crossing the width, either way.
const useNarrowSiderClosing = (overlay, nav) => {
  useEffect(() => subscribeNarrow(closeNarrowSider), []);
  useEffect(() => subscribePhone(closeNarrowSider), []);
  useEffect(() => {
    if (!overlay) return;
    // portals were opened from the sidebar, e.g. the account menu or the command palette
    const in_portal = target => !!target?.closest?.(`.${Classes.PORTAL}`);
    const onPointerDown = event => {
      if (!nav.current?.contains(event.target) && !in_portal(event.target)) closeNarrowSider();
    };
    const onClick = event => {
      if (nav.current?.contains(event.target) && event.target.closest?.('a[href]')) closeNarrowSider();
    };
    const onKeyDown = event => {
      if (event.key === 'Escape' && !event.defaultPrevented && !in_portal(event.target)) closeNarrowSider();
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('click', onClick);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      document.removeEventListener('click', onClick);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [overlay, nav]);
};

// Ctrl+\ (⌘\ on macOS) collapses or expands the sidebar, like in many apps
export const is_toggle_sider = event => event.key === '\\' && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey;
const useToggleShortcut = toggle => {
  useEffect(() => {
    const onKeyDown = event => {
      if (!is_toggle_sider(event) || event.defaultPrevented || is_typing(event.target)) return;
      event.preventDefault();
      toggle();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [toggle]);
};

// Like Blueprint's dark navigation panels: flat, quiet, the selected view stands out.
// Blueprint's own menu styles have 2-3 classes of specificity, `&&` gets ours above them.
const SiderHeader = styled.div`
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 50px;
    padding: 0 ${spacing.sm} 0 ${spacing.lg};
    border-bottom: ${borders.width.thin} solid rgba(255, 255, 255, 0.08);
    flex: 0 0 auto;

    .qa-brand {
        font-size: ${typography.lg};
        font-weight: ${typography.semibold};
        letter-spacing: 0.2px;
        color: ${colors.textPrimary};
    }
    .qa-brand:hover {
        color: ${colors.textPrimary};
    }
    .qa-header-actions {
        display: flex;
        align-items: center;
    }
    .qa-header-actions .bp6-button {
        color: ${colors.textSecondary};
    }
    .qa-header-actions .bp6-button:hover {
        color: ${colors.textPrimary};
    }
`;

const SiderSearch = styled.div`
    padding: ${spacing.sm} ${spacing.sm} 0;
    display: flex;
    justify-content: center;
`;

const SiderSection = styled.div`
    padding: ${spacing.sm} ${spacing.sm};

    & + & {
        border-top: ${borders.width.thin} solid rgba(255, 255, 255, 0.08);
    }
`;

const SiderFooter = styled(SiderSection)`
    margin-top: auto;
    border-top: ${borders.width.thin} solid rgba(255, 255, 255, 0.08);
`;

const SiderProjectAvatar = styled.div`
    font-weight: ${typography.semibold};
    font-size: ${typography.base};

    a {
        display: flex;
        align-items: center;
        gap: ${spacing.sm};
        padding: ${spacing.xs} ${spacing.sm};
        border-radius: ${borders.radius.sm};
        color: ${colors.textPrimary};
    }
    a:hover {
        background: rgba(255, 255, 255, 0.06);
        color: ${colors.textPrimary};
    }
    .avatar {
        flex-shrink: 0;
    }
    .project-name {
        flex: 1;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
    }
    /* breadcrumbs: the ancestors of subprojects */
    .project-path {
        padding: 0 ${spacing.sm};
        font-weight: normal;
        font-size: ${typography.xs};
        color: ${colors.textSecondary};
        overflow-wrap: anywhere;
    }
    .project-path a {
        display: inline;
        padding: 0;
        color: ${colors.textSecondary};
    }
    .project-path a:hover {
        background: none;
        color: ${colors.textPrimary};
        text-decoration: underline;
    }
`;

const SiderMenu = styled.div`
    && .qa-sider-item {
        display: flex;
        align-items: center;
        min-height: 30px;
        margin: 1px 0;
        padding: 5px ${spacing.sm};
        border-radius: ${borders.radius.sm};
        color: ${colors.textSecondary};
        background: transparent;
        position: relative;
        cursor: pointer;
        transition: background-color ${transitions.hover}, color ${transitions.hover};
    }
    && .qa-sider-item:hover,
    && .qa-sider-item.bp6-popover-open {
        background: rgba(255, 255, 255, 0.07);
        color: ${colors.textPrimary};
    }
    && .qa-sider-item:focus-visible {
        outline: 2px solid ${colors.primary};
        outline-offset: -2px;
    }
    && .qa-sider-item > .bp6-icon {
        color: inherit;
        opacity: 0.75;
        margin-right: 10px;
    }
    && .qa-sider-item:hover > .bp6-icon {
        opacity: 1;
    }
    && .qa-sider-item > .bp6-menu-item-label {
        color: inherit;
        opacity: 0.6;
    }
    /* Hints (e.g. failures on Logs) must stand out */
    && .qa-sider-item > .bp6-menu-item-label.${logs_hint_class} {
        opacity: 1;
    }
    /* Actions stand out a little */
    && .qa-sider-item.bp6-intent-primary {
        color: #8abbff;
    }
    && .qa-sider-item.bp6-intent-danger {
        color: #fa999c;
    }
    /* The selected view: highlighted, with a bar on the left */
    && .qa-sider-item.bp6-active,
    && .qa-sider-item[aria-current="page"] {
        background: rgba(45, 114, 210, 0.28);
        color: ${colors.textPrimary};
        font-weight: ${typography.medium};
    }
    && .qa-sider-item.bp6-active::before,
    && .qa-sider-item[aria-current="page"]::before {
        content: '';
        position: absolute;
        left: 0;
        top: 4px;
        bottom: 4px;
        width: 3px;
        border-radius: 0 2px 2px 0;
        background: #4c90f0;
    }
    /* an entry with its link and caret: the row has the entry's margins (they collapse between entries) */
    && .qa-nav-row {
        margin: 1px 0;
    }
    && .qa-nav-row > .qa-sider-item {
        margin: 0;
    }
    /* the caret of an entry that's a button as a whole (Integrations, Milestones): in a column with the others' */
    && .qa-sider-item > .qa-nav-caret {
        flex: none;
        width: 24px;
        margin: 0 -${spacing.sm} 0 0;
    }
    && .qa-sider-item > .qa-nav-caret > svg {
        display: block;
        margin: 0 auto;
    }
    /* the caret next to an entry that shows its pages */
    && .qa-nav-toggle {
        color: ${colors.textSecondary};
    }
    && .qa-nav-toggle:hover,
    && .qa-nav-toggle[aria-expanded="true"] {
        color: ${colors.textPrimary};
        background: rgba(255, 255, 255, 0.07);
    }
    && .qa-sider-item.bp6-active > .bp6-icon {
        opacity: 1;
        color: #8abbff;
    }
`;

const SectionDivider = styled.div`
    height: ${borders.width.thin};
    background: rgba(255, 255, 255, 0.08);
    margin: ${spacing.sm} ${spacing.xs};
`;

const SectionHeader = styled.div`
    font-size: ${typography.xs};
    font-weight: ${typography.semibold};
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: ${colors.textMuted};
    margin: ${spacing.lg} ${spacing.sm} ${spacing.xs};

    &:first-child {
        margin-top: ${spacing.xs};
    }
`;

const Sider = styled.div`
    width: ${sider_width};
    transition: width 150ms ease;
    @media (prefers-reduced-motion: reduce) {
        transition: none;
    }
    position: fixed;
    height: 100vh;
    top: 0;
    left: 0;
    z-index: ${sidebar.zIndex};
    display: flex;
    flex-direction: column;
    overflow-x: hidden;
    overflow-y: auto;

    background: var(--qa-sider-background);
    border-right: ${borders.width.thin} solid rgba(0, 0, 0, 0.3);
    /* the dark page is almost as dark as the sidebar: a light line tells them apart */
    .bp6-dark & {
        border-right-color: var(--qa-border-subtle);
    }
    color: ${colors.textPrimary};
    font-size: ${typography.base};

    a {
        color: inherit;
        text-decoration: none;
    }


    scrollbar-width: thin;
    scrollbar-color: ${colors.border} transparent;

    /* phones: hidden until the menu button opens it */
    &&.phone-closed {
        display: none;
    }

    /* expanded on a narrow window: over the page, which keeps the room of the icons */
    &&.overlay {
        width: ${expanded_width};
        z-index: ${sidebar.overlayZIndex};
        box-shadow: 4px 0 16px rgba(17, 20, 24, 0.3);
    }

    /* Collapsed: a rail of icons. Names show on hover (SiderHint), a click on an entry with pages shows them */
    &&.collapsed {
        ${SiderHeader} {
            flex-direction: column;
            height: auto;
            padding: ${spacing.sm} 0;
            gap: 2px;
        }
        ${SiderHeader} .qa-brand {
            display: none;
        }
        ${SiderHeader} .qa-header-actions {
            flex-direction: column;
            gap: 2px;
        }
        ${SiderSection} {
            padding: ${spacing.sm} 6px;
        }
        ${SiderProjectAvatar} a {
            justify-content: center;
            padding: ${spacing.xs} 0;
        }
        ${SiderProjectAvatar} .project-name, ${SiderProjectAvatar} .project-path {
            display: none;
        }
        ${SectionHeader} {
            font-size: 0;
            height: ${borders.width.thin};
            margin: ${spacing.sm} ${spacing.xs};
            background: rgba(255, 255, 255, 0.08);
        }
        ${SectionHeader}:first-child {
            display: none;
        }
        .qa-sider-item {
            position: relative;
            justify-content: center;
            /* the user menu sets its padding inline */
            padding-left: 0 !important;
            padding-right: 0 !important;
        }
        .qa-sider-item > .bp6-fill:has(.user-display) {
            flex: 0 0 auto;
            /* Blueprint's ellipsis would cut the badge on the avatar */
            overflow: visible;
        }
        .qa-sider-item > .bp6-icon {
            margin-right: 0;
        }
        /* the user menu's count of access requests: a badge on the avatar's corner, over it */
        .user-pending-count {
            position: absolute;
            top: -4px;
            right: -6px;
            min-width: 16px;
            height: 16px;
            min-height: 16px;
            padding: 0 4px;
            font-size: 10px;
            box-shadow: 0 0 0 2px var(--qa-sider-background);
        }
        .qa-sider-item > .bp6-menu-item-label,
        .qa-sider-item > .bp6-submenu-icon,
        .user-display,
        .chevron-icon {
            display: none;
        }
        /* the names of the items: hidden, but still their names for screen readers */
        ${SiderMenu} .qa-sider-item > .bp6-fill,
        .qa-sider-item > .bp6-fill:not(:has(.user-display)) {
            position: absolute;
            width: 1px;
            height: 1px;
            overflow: hidden;
            clip-path: inset(50%);
            white-space: nowrap;
        }
        /* a failure count on Logs becomes a dot */
        .qa-sider-item > .bp6-menu-item-label.${logs_hint_class} {
            display: block;
            position: absolute;
            top: 3px;
            right: 4px;
            margin: 0;
        }
        .qa-sider-item > .bp6-menu-item-label.${logs_hint_class} .bp6-tag {
            font-size: 0;
            min-width: 8px;
            min-height: 8px;
            height: 8px;
            padding: 0;
        }
    }
`

// The target of the sidebar's tooltips: a wrapper that only listens. The entry keeps its own focus and states
// (Blueprint would give it a tabIndex, and remove its aria-expanded)
// oxlint-disable-next-line no-unused-vars
const hint_target = children => ({ isOpen, tabIndex, 'aria-expanded': expanded, 'aria-haspopup': haspopup, ...target }) =>
  <div {...target} className={classNames(target.className, Classes.FILL)}>{children}</div>;

// Hovering a view says what it's for: QA-Board has many, and their names are short
const hint_delay = 600;
// Collapsed, the hint also names the view, and opens sooner: it's the only label
// `placement`: items with a submenu open it on their right, their hint goes elsewhere
// `hidden`: while the entry's pages show, its hint would cover them
const SiderHint = ({ name, content, placement = "right", hidden = false, children }) => {
  const collapsed = useContext(SiderCollapsedContext);
  return <Tooltip
    content={<span style={{display: 'inline-block', maxWidth: 260}}>
      {collapsed && name && <><strong>{name}</strong>{content ? <br/> : null}</>}
      {content}
    </span>}
    placement={placement}
    hoverOpenDelay={collapsed ? 150 : hint_delay}
    disabled={hidden || (!content && !collapsed)}
    renderTarget={hint_target(children)}
  />;
}


// The integrations of the branch pages: from qaboard.yaml, or the defaults for the project's git host
const branch_integrations = ({ project_data, commit }) =>
  project_data.data?.qatools_config?.integrations ?? commit?.data?.qatools_config?.integrations ?? default_integrations(project_data);

// "group / repo / sub": links to the ancestors that are projects
const ProjectBreadcrumbs = ({ project }) => {
  const { data: projects } = useProjects();
  const ancestors = path_segments(project, projects).slice(0, -1);
  if (ancestors.length === 0) return null;
  return <div className="project-path">
    {ancestors.map(({ name, path, is_project }, i) => <span key={path}>
      {i > 0 && ' / '}
      {is_project ? <Link to={project_url(path)} title={path}>{name}</Link> : <span title={`${path}: not a project`}>{name}</span>}
    </span>)}
    {' /'}
  </div>;
}

const ProjectSideAvatar = ({ project, project_data = {} }) => {
  const collapsed = useContext(SiderCollapsedContext);
  let project_name = project.split('/').slice(-1)[0];
  return (
    <SiderProjectAvatar>
      <ProjectBreadcrumbs project={project}/>
      <Link to={project_url(project)} title={`${project}: its page`}>
        <ProjectAvatar
          className="avatar"
          project={project}
          data={project_data.data}
          size={collapsed ? "32px" : undefined}
        />
        <span className="project-name">{project_name}</span>
      </Link>
    </SiderProjectAvatar>
  )
}

// An entry with its own page, and pages under it: a link, and a caret that shows them on click (Enter, Space).
// Collapsed, the icon is the button: its pages include the entry's own.
const SiderPages = ({ link, icon, text, active, toggleLabel, name, hint, placement = "top-start", children, ...props }) => {
  const collapsed = useContext(SiderCollapsedContext);
  // the hint above the entry: on the right, it would cover its pages
  const wrap = (row, open) => <SiderHint name={name ?? text} content={hint} placement={placement} hidden={open}>{row}</SiderHint>;
  const content = <NavPanelList>{children}</NavPanelList>;
  return collapsed
    ? <NavDisclosure icon={icon} text={text} active={active} wrap={wrap} content={content} {...props}/>
    : <NavDisclosure link={link} toggleLabel={toggleLabel ?? `${text}: more pages`} wrap={wrap} content={content} {...props}/>;
}

// Links to the code on the git host. Clicking opens the most useful page (the commit, or the branch's files),
// its caret lists the others: the commit's changes and files, the subproject's folder, the branch, the repository.
const external = { target: "_blank", rel: "noopener noreferrer" };
const short_sha = sha => sha?.slice(0, 8);
// unpushed: { sha, base } when runs say their commit isn't pushed: the git host doesn't have it, links to it would 404.
// base: the last pushed commit they started from, when known
// artifacts: the entry of the commit's Artifacts view, as a function of whether it's in the menu, or alone when the code
// has no web page
export const CodeMenu = ({ project, project_data, commit, branch, unpushed, artifacts }) => {
  if (!has_web_page(project_data))
    return artifacts?.(false) ?? null;
  const project_repo = project_data.data?.git?.path_with_namespace || '';
  // monorepos: projects can be a folder of their repository
  const subproject = project_repo && project.startsWith(`${project_repo}/`) ? project.slice(project_repo.length + 1) : '';
  const repo = repo_url(project_data);
  const sha = commit?.id;
  const base = unpushed?.base;
  const items = [
    sha && { icon: "git-commit", text: <>Changes in <code>{short_sha(sha)}</code></>, href: commit_url(project_data, sha), disabled: !!unpushed },
    sha && { icon: "folder-close", text: <>Files at <code>{short_sha(sha)}</code></>, href: tree_url(project_data, sha), disabled: !!unpushed },
    sha && subproject && { icon: "folder-open", text: <>{subproject} at <code>{short_sha(sha)}</code></>, href: tree_url(project_data, sha, subproject), disabled: !!unpushed },
    base && { icon: "git-commit", text: <>Last pushed commit, <code>{short_sha(base)}</code></>, href: commit_url(project_data, base) },
    branch && { icon: "folder-close", text: <>Files on {branch}</>, href: tree_url(project_data, branch) },
    branch && subproject && { icon: "folder-open", text: <>{subproject} on {branch}</>, href: tree_url(project_data, branch, subproject) },
    branch && { icon: "git-branch", text: <>Commits on {branch}</>, href: git_commits_url(project_data, branch) },
    { icon: "git-repo", text: "Repository", href: repo },
  ].filter(Boolean);
  // the commit, else the project's folder on the branch
  const pushed_sha = unpushed ? null : sha;
  const pushed_ref = pushed_sha ?? branch;
  const main = pushed_sha
    ? (subproject ? tree_url(project_data, pushed_sha, subproject) : commit_url(project_data, pushed_sha))
    : (pushed_ref && subproject ? tree_url(project_data, pushed_ref, subproject) : repo);
  const icon = sha ? "git-commit" : "git-repo";
  return <SiderPages
    icon={icon}
    text="Code"
    toggleLabel="More links to the code"
    link={<NavLink
      icon={icon}
      text="Code"
      href={main}
      {...external}
      title={pushed_sha ? "The commit on your git host. The caret lists its files, branch and repository" : "The code on your git host. The caret lists more links"}
    />}
  >
    {unpushed && <NavItem disabled icon="warning-sign" text={<>Not pushed: the git host doesn't have <code>{short_sha(unpushed.sha ?? sha) || 'this commit'}</code> yet</>}/>}
    {items.map(({ icon, text, href, disabled }) => disabled
      ? <NavItem key={href} icon={icon} text={text} disabled title="Not on the git host yet"/>
      : <NavItem key={href} icon={icon} text={text} href={href} {...external} labelElement={<Icon icon="share" size={12}/>}/>)}
    {artifacts && <><NavDivider/>{artifacts(true)}</>}
  </SiderPages>
}

// An entry that navigates like <Link>: within the app, without reloading it, but ctrl/cmd+click still opens a new tab.
const NavRouterLink = ({ to, ...props }) => {
  const handleClick = useLinkClickHandler(to)
  return <NavLink {...props} href={to} onClick={handleClick}/>
}
const NavRouterItem = props => <li><NavRouterLink {...props}/></li>

// A results view (Summary, Logs...): a link to the same page with that view, so ctrl/cmd+click opens it in a new tab
const ViewLink = ({ view, default_views, as: Item = NavLink, ...props }) => {
  const { location } = useRouter()
  const { pathname, search } = url_for_selection({ selected_views: view }, location, { selected_views: default_views })
  const to = search ? `${pathname}?${search}` : pathname
  const handleClick = useLinkClickHandler(to)
  return <Item {...props} href={to} onClick={handleClick}/>
}

// How much storage the project's runs use
const StorageMenuItem = ({ user, project }) => {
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
const ActivityMenuItem = ({ user, project }) => {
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
const AdminMenuItem = ({ project, route }) => {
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

// Milestones: a panel to pick any of them, and the user's favorites one click away
const max_sider_favorites = 6;
const SiderMilestones = ({ project, project_data, docs_root }) => {
  const collapsed = useContext(SiderCollapsedContext);
  const { history } = useRouter();
  const { selected } = useComparison();
  const queryClient = useQueryClient();
  const index = useMilestones(project);
  const { list, favorite_groups } = index;
  const [is_open, setOpen] = useState(false);
  // the panel can open on a favorite group: it searches for it
  const [initial_search, setInitialSearch] = useState('');
  const favorites = list.filter(m => m.is_favorite).sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''));
  const groups = favorite_groups.filter(({ group }) => list.some(m => m.group === group || m.group?.startsWith(`${group}/`)));
  const shown = { project: selected.new_project ?? project, commit: selected.route.is_commit ? selected.new_commit_id : null, batch: selected.selected_batch_new, filter: selected.filter_batch_new };
  const current = milestones_of(index, shown);
  const select = milestone => {
    setOpen(false);
    // from qaboard.yaml: a branch, tag or commit
    if (!milestone.commit)
      return history.push(`/${path_segment(project)}/commits/${path_segment(milestone.branch)}`);
    prefetch_milestone(queryClient, milestone);
    history.push(milestone_location(milestone));
  };
  const openPanel = (search = '') => {
    setInitialSearch(search);
    setOpen(true);
  };
  const extra = { paddingLeft: 24, minHeight: 26, fontSize: 13 };
  const hidden = favorites.length + groups.length - max_sider_favorites;
  return <>
    <NavDisclosure
      isOpen={is_open}
      onOpenChange={open => open ? openPanel() : setOpen(false)}
      icon="star"
      text="Milestones"
      label={list.length > 0 ? String(list.length) : undefined}
      title={collapsed ? undefined : "Search all the milestones"}
      wrap={(row, open) => <SiderHint name="Milestones" content="Results saved to compare with later: yours, the project's, your favorites." hidden={open}>{row}</SiderHint>}
      content={<MilestonesPanel key={initial_search} initialSearch={initial_search} project={project} project_data={project_data} docs_root={docs_root} selected={shown} onSelect={select}/>}
    />
    {!collapsed && groups.slice(0, max_sider_favorites).map(({ section, group }) => <NavItem
      key={`${section}/${group}`}
      icon={<Icon icon="folder-close" size={12} color={Colors.RED5}/>}
      text={group.split('/').join(' / ')}
      title={`Your favorite group of ${section === 'mine' ? 'your milestones' : 'shared milestones'}: ${group}`}
      style={extra}
      onClick={() => openPanel(group)}
    />)}
    {!collapsed && favorites.slice(0, Math.max(0, max_sider_favorites - groups.length)).map(m => <NavRouterItem
      key={m.id}
      to={milestone_path(m)}
      icon={<Icon icon="heart" size={12} color={Colors.RED5}/>}
      text={milestone_name(m)}
      title={`${milestone_name(m)}: your favorite milestone. ${m.notes ?? ''}`}
      active={current.some(c => c.id === m.id)}
      style={extra}
    />)}
    {!collapsed && hidden > 0 && <NavItem
      text={`${hidden} more favorite${hidden > 1 ? 's' : ''}…`}
      style={{ ...extra, fontSize: 12 }}
      onClick={() => openPanel()}
    />}
  </>;
};

// Data: the project's inputs and the collections saved from them, one entry with its pages under it
// (docs/data-plan.md: annotations and imports will be pages of it too). The pinned and favorite collections are
// one click away. Collapsed, its icon shows its pages.
const max_sider_collections = 6;
const SiderData = ({ project }) => {
  const collapsed = useContext(SiderCollapsedContext);
  const { match } = useRouter();
  const { selected } = useComparison();
  const { list } = useCollections(project);
  const { pinned, favorites } = organize_collections(list, project);
  const shown = [...pinned, ...favorites];
  const current = selected.route.is_collection && match.params.collection_id ? parse_ref(match.params.collection_id) : null;
  const page = { paddingLeft: 24, minHeight: 26, fontSize: 13 };
  const extra = { ...page, paddingLeft: 40 };
  const hidden = shown.length - max_sider_collections;
  const index = collections_index_path(project);
  const inputs = <NavRouterItem
    to={inputs_path(project)}
    active={selected.route.is_inputs && !selected.route.is_collection}
    icon="media"
    text="Inputs"
    title="Every input the project's runs used, and those added before any run: find some, look at them, save them as a collection"
    style={collapsed ? undefined : page}
  />;
  const collections = <NavRouterItem
    to={index}
    icon={collections_icon}
    text="Collections"
    title="Named, versioned sets of inputs, to run batches on: pinned for your team, your favorites, all of them"
    label={list.length > 0 ? String(list.length) : undefined}
    // on the list and on each collection's page
    active={selected.route.is_collection}
    style={collapsed ? undefined : page}
  />;
  if (collapsed)
    return <NavDisclosure
      icon={data_icon}
      text="Data"
      active={selected.route.is_inputs}
      wrap={(row, open) => <SiderHint name="Data" hidden={open}>{row}</SiderHint>}
      content={<NavPanelList>{inputs}{collections}</NavPanelList>}
    />;
  return <>
    <li>
      <SiderHint name="Data" content="The project's inputs, and the collections saved from them.">
        <NavRouterLink to={inputs_path(project)} icon={data_icon} text="Data"/>
      </SiderHint>
    </li>
    {inputs}
    {collections}
    {shown.slice(0, max_sider_collections).map(c => <NavRouterItem
      key={c.id}
      to={collection_path(project, c)}
      icon={<Icon icon={is_pinned(c) ? 'pin' : 'heart'} size={12} color={is_pinned(c) ? Colors.BLUE5 : Colors.RED5}/>}
      text={pretty_name(c.name)}
      title={`${pretty_name(c.ref ?? c.name)}@${c.latest_version}: ${is_pinned(c) ? 'pinned' : 'your favorite'}. ${c.description ?? ''}`}
      active={is_named(c, current)}
      style={extra}
    />)}
    {hidden > 0 && <NavRouterItem
      to={index}
      text={`${hidden} more…`}
      style={{ ...extra, fontSize: 12 }}
    />}
  </>;
};

// An entry of the sidebar, with its hint
const SiderItem = ({ name, hint, children }) => <li>
  <SiderHint name={name} content={hint}>{children}</SiderHint>
</li>;

// A view of the commit page (views.js): its name, icon and hint
const ViewItem = ({ view, default_views, active, hint, ...props }) => <SiderItem name={VIEWS[view].label} hint={hint ?? VIEWS[view].hint}>
  <ViewLink view={view} default_views={default_views} icon={VIEWS[view].icon} text={VIEWS[view].label} active={active(view)} {...props}/>
</SiderItem>;

const ProjectSideCommitList = ({ project, project_data = {}, commit = {}, ref_commit = {}, user, docs_root, ...integrationProps }) => {
  const { selected } = useComparison();
  let integrations = branch_integrations({ project_data, commit });
  let reference_branch = reference_branch_of(project_data, null) ?? undefined;

  const is_history = selected.route.is_history;
  // the project's Admin pages: Access, Quality
  const is_admin = selected.route.is_access || selected.route.is_project_admin || selected.route.is_inputs;
  const is_branch = !!selected.branch;
  const is_project_home = selected.route.is_commits && !is_branch;
  const tag = selected.branch ?? selected.committer ?? reference_branch;
  const branch = selected.branch ?? reference_branch;
  const commits_url = branch ? `/${path_segment(project)}/commits/${path_segment(branch)}` : `/${path_segment(project)}/commits`;
  const history_url = branch ? `/${path_segment(project)}/trends/${path_segment(branch)}` : `/${path_segment(project)}/trends`;
  // Runs across commits: for projects with runs started from code, first for those that open on them
  const is_runs = selected.route.is_runs;
  const runs_first = useProjectHome(project, project_data).home === 'runs';
  const runs_url = useRunsHomeUrl(project);
  const runs_item = (is_runs || has_runs_page(project_data)) && <SiderItem name="Runs" hint="Every run of the project across commits, by experiment: their curves on the same plots, the best ones, each run opened in place.">
    <NavRouterLink to={runs_url} active={is_runs} icon="lab-test" text="Runs"/>
  </SiderItem>;
  return <>
    <NavList>
      {runs_first && runs_item}
      {/* The branch's commits: highlighted on their page, a link elsewhere */}
      <SiderItem name={branch ? `Commits on ${branch}` : tag && !is_branch && !(is_project_home || is_history) ? `Commits by ${tag}` : 'All commits'}>
        {(is_project_home || is_history || is_admin || is_runs)
          ? <NavRouterLink to={commits_url} text={(is_branch || project_data.is_loaded) ? branch ?? 'All commits' : <span className={Classes.SKELETON}>branch</span>} title={branch ? `Commits on ${branch}` : 'Commits on all branches'} icon='git-branch'/>
          : <NavLink icon={is_branch ? "git-branch" : 'user'} active text={tag ?? 'All commits'} title={is_branch ? `Commits on ${tag}` : tag && `Commits by ${tag}`}/>
        }
      </SiderItem>
      <CodeMenu project={project} project_data={project_data} branch={branch}/>
      <SiderItem name="Trends" hint="Tests, benchmarks and metrics of the branch, commit after commit.">
        <NavRouterLink to={history_url} active={is_history} icon="timeline-line-chart" text="Trends"/>
      </SiderItem>
      {!runs_first && runs_item}
      <SiderData project={project}/>
    </NavList>
    <SectionDivider />
    <NavList>
      <IntegrationsMenus
        single_menu
        integrations={integrations}
        project={project}
        project_data={project_data}
        branch={branch}
        commit={commit}
        ref_commit={ref_commit}
        user={user}
        docs_root={docs_root}
        wrap={(row, open) => <SiderHint name="Integrations" hidden={open}>{row}</SiderHint>}
        {...integrationProps}
      />
      <SiderMilestones project={project} project_data={project_data} docs_root={docs_root}/>
      <ActivityMenuItem user={user} project={project} />
      <StorageMenuItem user={user} project={project} />
      <AdminMenuItem project={project} route={selected.route}/>
    </NavList>
  </>
}


const results_integrations = ({ new_batch, commit, project_data }) =>
  new_batch?.data?.qatools_config?.integrations ?? commit?.data?.qatools_config?.integrations ?? project_data.data?.qatools_config?.integrations ?? [];

// Summary, the values of each run, and their changes vs the reference: one entry that opens the last one used.
// Its caret lists them, and the page switches between them.
const MetricsMenuItem = ({ batch, default_views, active }) => {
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

const ProjectSideResults = ({ project, project_data = {}, commit, ref_commit, new_batch, ref_batch, selected_views, default_views, filter, ref_filter, ref_project, user, docs_root, ...integrationProps }) => {
  const has_optim = new_batch?.data?.optimization === true;
  // a batch that tried several parameters has something to analyze
  const has_tuning = has_optim || tuning_kind(new_batch) !== null;
  const active = view => selected_views.includes(view);
  // runs started from a computer recorded their local changes
  // the runs shown, like the batch's callout
  const batch_outputs = (new_batch?.filtered?.outputs ?? Object.keys(new_batch?.outputs ?? {})).map(id => new_batch.outputs[id]);
  const has_local_changes = has_local_changes_data(batch_outputs);
  const unpushed = has_local_changes ? unpushed_commit(batch_outputs) : null;
  // Back to the list of commits the commit page was opened from: its branch's, else the project's
  const branch = commit?.branch ?? reference_branch_of(project_data, null) ?? null;
  const back_text = branch ? `Commits on ${branch}` : 'All commits';
  // ...or the project's runs across commits: those of the experiment shown, for what people ran outside the CI
  const runs_url = useRunsHomeUrl(project);
  const is_experiment = !!new_batch?.label && experiment_of(new_batch.label) !== new_batch.label;
  return <>
    {/* On a commit, the project's pages (Trends, Data, Runs activity...) give way to the views of its results:
        the way back to its branch's commits comes first */}
    <NavList aria-label="Back to the commits">
      <SiderItem name={back_text} hint={branch ? `Back to the commits on ${branch}, and the project's pages (Trends, Data, Runs activity...)` : "Back to the project's commits, and its pages (Trends, Data, Runs activity...)"}>
        <NavRouterLink
          to={branch ? `/${path_segment(project)}/commits/${path_segment(branch)}` : `/${path_segment(project)}/commits`}
          icon="arrow-left"
          text={back_text}
        />
      </SiderItem>
      {has_runs_page(project_data) && <SiderItem name="Runs" hint={is_experiment ? "The runs of this experiment, on every commit." : "Every run of the project across commits, by experiment."}>
        <NavRouterLink to={is_experiment ? runs_path(project, experiment_of(new_batch.label)) : runs_url} icon="lab-test" text={is_experiment ? `Runs of ${experiment_of(new_batch.label)}` : 'Runs'}/>
      </SiderItem>}
    </NavList>

    {/* What the runs gave */}
    <SectionHeader id="qa-sider-results">Results</SectionHeader>
    <NavList aria-labelledby="qa-sider-results">
      <MetricsMenuItem batch={new_batch} default_views={default_views} active={active}/>
      <ViewItem view="visualizations" default_views={default_views} active={active}/>
      <ViewItem view="output-files" default_views={default_views} active={active}/>
      <SiderItem name={VIEWS.logs.label} hint={VIEWS.logs.hint}>
        <ViewLink as={LogsMenuItem} view='logs' default_views={default_views} batch={new_batch} active={active('logs')}/>
      </SiderItem>
    </NavList>

    {/* Source Section */}
    <SectionHeader id="qa-sider-source">Source</SectionHeader>
    <NavList aria-labelledby="qa-sider-source">
      {/* few people need them: in the Code menu, and here while they're shown */}
      {active('artifacts') && <ViewItem view="artifacts" default_views={default_views} active={active}/>}
      {has_local_changes && <ViewItem view={local_changes_view} default_views={default_views} active={active}/>}
      <CodeMenu project={project} project_data={project_data} commit={commit?.id ? commit : undefined} branch={commit?.branch} unpushed={unpushed}
        artifacts={in_menu => in_menu
          ? <li><ViewLink view="artifacts" default_views={default_views} icon={VIEWS.artifacts.icon} text="The commit's artifacts" title={VIEWS.artifacts.hint}/></li>
          : !active('artifacts') && <ViewItem view="artifacts" default_views={default_views} active={active}/>}
      />
      <IntegrationsMenus
        integrations={results_integrations({ new_batch, commit, project_data })}
        project={project}
        project_data={project_data}
        commit={commit}
        ref_commit={ref_commit}
        docs_root={docs_root}
        batch={new_batch}
        ref_batch={ref_batch?.label}
        filter={filter}
        ref_filter={ref_filter}
        ref_project={ref_project}
        user={user}
        wrap={(row, open) => <SiderHint name="Integrations" hidden={open}>{row}</SiderHint>}
        {...integrationProps}
      />
    </NavList>

    {/* Run Section: what to run, running it, and analyzing tunings */}
    <SectionHeader id="qa-sider-run">Run</SectionHeader>
    <NavList aria-labelledby="qa-sider-run">
      <ViewItem view="test-lists" default_views={default_views} active={active}/>
      <ViewItem view="tuning" default_views={default_views} active={active}/>
      <ViewItem
        view="tuning-analysis"
        default_views={default_views}
        active={active}
        hint={has_optim ? "This batch is an automated tuning: see what it found, and what to do next." : has_tuning ? "This batch tried several parameters: see which are best, which matter, and what to try next." : undefined}
        intent={has_tuning ? "primary" : undefined}
        labelElement={has_tuning && !active('tuning-analysis') ? <Icon icon="dot" intent="primary" title="This batch has results to analyze"/> : undefined}
      />
    </NavList>

    <SectionHeader id="qa-sider-milestones">Milestones</SectionHeader>
    <NavList aria-labelledby="qa-sider-milestones">
      <SiderMilestones project={project} project_data={project_data} docs_root={docs_root}/>
    </NavList>
    {/* no Collections: they're the project's, not a commit's (on the project's pages) */}
  </>
}


const is_mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
export const toggle_sider_keys = is_mac ? '⌘ \\' : 'Ctrl \\';
const CollapseItem = ({ collapsed, onClick }) => <li>
  <Tooltip
    content={<span>{collapsed ? 'Expand the sidebar' : 'Collapse the sidebar to icons'} <kbd className={Classes.KEY}>{toggle_sider_keys}</kbd></span>}
    placement="right"
    hoverOpenDelay={collapsed ? 150 : hint_delay}
    renderTarget={hint_target(<NavLink
      icon={collapsed ? "double-chevron-right" : "double-chevron-left"}
      text="Collapse"
      onClick={onClick}
      aria-label={collapsed ? 'Expand the sidebar' : 'Collapse the sidebar'}
      aria-expanded={!collapsed}
      aria-keyshortcuts="Control+\\ Meta+\\"
    />)}
  />
</li>;

// Phones: the sidebar takes no room, this button at the top left of the page's bar opens it (App.css: --qa-menu-room)
const MenuButton = styled(Button)`
  && {
    position: fixed;
    top: 5px;
    left: 4px;
    width: 40px;
    height: 40px;
    /* above the pages' fixed bars, under the sidebar opened over the page */
    z-index: ${sidebar.zIndex + 1};
  }
`;

const AppSider = () => {
  const { docs_root } = useSiteConfig();
  const { open: openHelp } = useHelpSheet();
  const user = useUser();
  const { project, project_data, selected, selected_views, default_views, new_commit, ref_commit, new_batch, ref_batch } = useComparison();
  const route = selected.route;
  // searching commits doesn't change the latest commit
  const { latest_commit } = useCommitsList({ ignore_search: true });
  // the commit whose integrations we show
  const commit = route.is_commit ? new_commit : latest_commit;

  const integrations = [
    ...branch_integrations({ project_data, commit }),
    ...results_integrations({ new_batch, commit, project_data }),
  ];
  const template_context = {
    project, project_data, commit, ref_commit, integrations, user, docs_root,
    branch: selected.branch ?? reference_branch_of(project_data, null) ?? undefined,
    new_batch, ref_batch: ref_batch?.label,
    filter: selected.filter_batch_new, ref_filter: selected.filter_batch_ref, ref_project: selected.ref_project,
  };
  const integrationProps = useIntegrationStatuses(template_context);
  const collapsed = useSiderCollapsed();
  const overlay = useSiderOverlay();
  const toggle = toggleSider;
  useToggleShortcut(toggle);
  const nav = useRef(null);
  useNarrowSiderClosing(overlay, nav);
  const phone = useIsPhone();
  // opened from the menu button: keyboard users continue in it
  useEffect(() => { if (phone && overlay) nav.current?.focus(); }, [phone, overlay]);

  return (
    <SiderCollapsedContext.Provider value={collapsed}>
    <SiderWidthSync/>
    {phone && !overlay && <MenuButton variant="minimal" icon="menu" aria-label="Navigation" title="The project's pages" aria-expanded={false} aria-controls="qa-sider" onClick={toggle}/>}
    <Sider ref={nav} id="qa-sider" tabIndex={-1} className={classNames(Classes.DARK, { collapsed, overlay, 'phone-closed': phone && !overlay })} aria-label="Navigation" as="nav">
      {/* Header Section */}
      <SiderHeader>
        <Link to="/" className="qa-brand" title="All the projects"><Brand/></Link>
        <span className="qa-header-actions">
          <WhatsNewButton via="sidebar"/>
          <ThemeButton/>
          <Tooltip content={<span>Cheat sheet: shortcuts, words, docs <kbd className={Classes.KEY}>?</kbd></span>}>
            <Button
              variant="minimal"
              size="small"
              icon="help"
              onClick={openHelp}
              aria-label="Cheat sheet"
              aria-keyshortcuts="?"
            />
          </Tooltip>
        </span>
      </SiderHeader>

      {/* Go anywhere: the command palette */}
      <SiderSearch>
        <PaletteButton dark fill compact={collapsed}/>
      </SiderSearch>

      {/* Project Section */}
      <SiderSection>
        <ProjectSideAvatar project={project} project_data={project_data} />
      </SiderSection>

      {/* Navigation Section: views of the results on commit pages, else (commit lists, history, admin) the project's pages */}
      <SiderSection>
        {(route.is_list || route.is_history || route.is_access || route.is_project_admin || route.is_inputs || route.is_runs) && (
          <SiderMenu>
            <ProjectSideCommitList
              commit={latest_commit}
              ref_commit={ref_commit}
              project={project}
              project_data={project_data}
              user={user}
              docs_root={docs_root}
              {...integrationProps}
            />
          </SiderMenu>
        )}
        {route.is_commit && (
          <SiderMenu>
            <ProjectSideResults
              new_batch={new_batch}
              commit={new_commit}
              ref_commit={ref_commit}
              selected_views={selected_views}
              default_views={default_views}
              project={project}
              project_data={project_data}
              user={user}
              docs_root={docs_root}
              ref_batch={ref_batch}
              filter={selected.filter_batch_new}
              ref_filter={selected.filter_batch_ref}
              ref_project={selected.ref_project}
              {...integrationProps}
            />
          </SiderMenu>
        )}
      </SiderSection>

      {/* At the bottom, like in most apps */}
      <SiderFooter>
        <SiderMenu>
          <NavList>
            <AuthButton appSider={true}/>
            <CollapseItem collapsed={collapsed} onClick={toggle}/>
          </NavList>
        </SiderMenu>
      </SiderFooter>
    </Sider>
    </SiderCollapsedContext.Provider>
  )
}

export default AppSider;
