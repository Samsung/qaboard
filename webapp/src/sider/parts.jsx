// What the sidebar is made of: its sections, items, links and their hints when it's collapsed
import { createContext, useContext } from "react";
import styled from "styled-components";
import classNames from "classnames";
import { Classes, Tooltip } from "@blueprintjs/core";

import { useLinkClickHandler, useRouter } from "../routing/router";
import { url_for_selection } from "../routing/selection";
import { colors, spacing, typography, borders, transitions, sidebar } from "../design/tokens";
import { NavLink } from "./SiderNav";
import { logs_hint_class } from "./LogsMenuItem";
import { expanded_width } from "./siderState";
import { VIEWS } from "../routing/views";

// The sidebar's width, also what the page leaves free for it: a CSS variable (App.css), smaller when collapsed.
// index.html sets it before the first paint, SiderWidthSync after. Whether it's collapsed, on narrow windows too:
// sider/siderState.js
export const sider_width = 'var(--qa-sider-width)';
export const SiderCollapsedContext = createContext(false);

// Like Blueprint's dark navigation panels: flat, quiet, the selected view stands out.
// Blueprint's own menu styles have 2-3 classes of specificity, `&&` gets ours above them.
export const SiderHeader = styled.div`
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

export const SiderSearch = styled.div`
    padding: ${spacing.sm} ${spacing.sm} 0;
    display: flex;
    justify-content: center;
`;

export const SiderSection = styled.div`
    padding: ${spacing.sm} ${spacing.sm};

    & + & {
        border-top: ${borders.width.thin} solid rgba(255, 255, 255, 0.08);
    }
`;

export const SiderFooter = styled(SiderSection)`
    margin-top: auto;
    border-top: ${borders.width.thin} solid rgba(255, 255, 255, 0.08);
`;

export const SiderProjectAvatar = styled.div`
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

export const SiderMenu = styled.div`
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

export const SectionDivider = styled.div`
    height: ${borders.width.thin};
    background: rgba(255, 255, 255, 0.08);
    margin: ${spacing.sm} ${spacing.xs};
`;

export const SectionHeader = styled.div`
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

export const Sider = styled.div`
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
export const hint_target = children => ({ isOpen, tabIndex, 'aria-expanded': expanded, 'aria-haspopup': haspopup, ...target }) =>
  <div {...target} className={classNames(target.className, Classes.FILL)}>{children}</div>;

// Hovering a view says what it's for: QA-Board has many, and their names are short
export const hint_delay = 600;
// Collapsed, the hint also names the view, and opens sooner: it's the only label
// `placement`: items with a submenu open it on their right, their hint goes elsewhere
// `hidden`: while the entry's pages show, its hint would cover them
export const SiderHint = ({ name, content, placement = "right", hidden = false, children }) => {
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

// An entry that navigates like <Link>: within the app, without reloading it, but ctrl/cmd+click still opens a new tab.
export const NavRouterLink = ({ to, ...props }) => {
  const handleClick = useLinkClickHandler(to)
  return <NavLink {...props} href={to} onClick={handleClick}/>
}
export const NavRouterItem = props => <li><NavRouterLink {...props}/></li>

// A results view (Summary, Logs...): a link to the same page with that view, so ctrl/cmd+click opens it in a new tab
export const ViewLink = ({ view, default_views, as: Item = NavLink, ...props }) => {
  const { location } = useRouter()
  const { pathname, search } = url_for_selection({ selected_views: view }, location, { selected_views: default_views })
  const to = search ? `${pathname}?${search}` : pathname
  const handleClick = useLinkClickHandler(to)
  return <Item {...props} href={to} onClick={handleClick}/>
}

// An entry of the sidebar, with its hint
export const SiderItem = ({ name, hint, children }) => <li>
  <SiderHint name={name} content={hint}>{children}</SiderHint>
</li>;

// A view of the commit page (routing/views.js): its name, icon and hint
export const ViewItem = ({ view, default_views, active, hint, ...props }) => <SiderItem name={VIEWS[view].label} hint={hint ?? VIEWS[view].hint}>
  <ViewLink view={view} default_views={default_views} icon={VIEWS[view].icon} text={VIEWS[view].label} active={active(view)} {...props}/>
</SiderItem>;
