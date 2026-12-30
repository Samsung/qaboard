import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import styled from "styled-components";
import {
  AnchorButton,
  Classes,
  Intent,
  MenuItem,
  Icon,
  Button,
  Menu,
  PopoverNext,
  Tag,
} from "@blueprintjs/core";
import { http, errorMessage, reason_messages } from "../../api/http";
import { userQuery, logged_out_user, setUser, forgetProjects } from "../../api/queries";
import { useSiteConfig } from "../../hooks/server";
import { loginUrl } from "../../login/api";
import { requestLogin } from "./login";
import { pendingRequestsQuery } from "../../admin/api";
import { history } from "../../routing/router";
import { toaster } from "./../../toaster"
import { Avatar, userAvatarUrl } from '../avatars';
import { colors, spacing, typography, borders, shadows, transitions } from '../../design/tokens';
import { NavDisclosure, NavItem, NavPanelList } from '../../sider/SiderNav';
import { person_url } from "../../people/api";

// Modern styled components for user menu  
const UserMenuTrigger = styled.div`
  position: relative;
  display: flex;
  align-items: center;
  gap: ${spacing.sm};
  width: 100%;
  padding: 0;
  border: none;
  background: transparent;
  color: inherit;
  
  .user-display {
    font-size: ${typography.sm};
    font-weight: ${typography.medium};
    color: ${colors.textSecondary};
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 100px;
  }
  
  /* the number of access requests to review: a round badge, its number centered */
  .user-pending-count {
    flex: 0 0 auto;
    justify-content: center;
    min-width: 18px;
    height: 18px;
    min-height: 18px;
    padding: 0 5px;
    font-size: 11px;
    line-height: 1;
    font-variant-numeric: tabular-nums;
  }

  .chevron-icon {
    opacity: 0.5;
    margin-left: auto;
    transition: all ${transitions.hover};
  }
`;

const UserDropdownMenu = styled.div`
  background: ${colors.surface};
  border: ${borders.width.thin} solid ${colors.border};
  border-radius: ${borders.radius.md};
  box-shadow: ${shadows.lg};
  overflow: hidden;
  
  .bp6-menu {
    background: transparent;
    padding: 0;
  }
  
  .bp6-menu-item {
    background: transparent !important;
    border-radius: 0 !important;
    margin: 0 !important;
    padding: ${spacing.md} ${spacing.lg} !important;
    border-bottom: ${borders.width.thin} solid ${colors.borderLight} !important;
    color: ${colors.textSecondary} !important;
    transition: all ${transitions.hover} !important;
    
    &:last-child {
      border-bottom: none !important;
    }
    
    &:hover {
      background: ${colors.hover} !important;
      color: ${colors.textPrimary} !important;
    }
    
    &.bp6-intent-danger {
      color: ${colors.danger} !important;
      
      &:hover {
        background: rgba(255, 68, 68, 0.1) !important;
        color: ${colors.danger} !important;
      }
    }
    
    &:disabled {
      opacity: 0.5 !important;
      cursor: not-allowed !important;
      
      &:hover {
        background: transparent !important;
        color: ${colors.textMuted} !important;
      }
    }
    
    .bp6-icon {
      color: inherit !important;
      opacity: 0.8;
      margin-right: ${spacing.md} !important;
    }
  }
`;

const UserProfileHeader = styled.div`
  display: flex;
  align-items: center;
  gap: ${spacing.md};
  padding: ${spacing.lg};
  background: linear-gradient(135deg, ${colors.surface} 0%, ${colors.surfaceHover} 100%);
  border-bottom: ${borders.width.thin} solid ${colors.border};
`;

const UserInfo = styled.div`
  flex: 1;
  min-width: 0;
  
  .user-name {
    font-size: ${typography.base};
    font-weight: ${typography.semibold};
    color: ${colors.textPrimary};
    margin-bottom: 2px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  
  .user-email {
    font-size: ${typography.sm};
    color: ${colors.textSecondary};
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
`;

// Signs users out. With single sign-on, the identity provider signs them out too: `onLeave` while the page goes there.
export const useSignOut = ({ onLeave } = {}) => {
  const queryClient = useQueryClient();
  const user = useQuery(userQuery).data ?? logged_out_user;
  const { login_type } = useSiteConfig();
  return () => {
    const display_name = user.full_name ?? user.user_name;
    queryClient.setQueryData(userQuery.queryKey, logged_out_user);
    if (login_type === "SAML") {
      onLeave?.();
      forgetProjects(queryClient);
      toaster.show({ message: `Goodbye, ${display_name}`, intent: Intent.WARNING, timeout: 3000 });
      window.location.href = '/api/auth/saml20/login/?slo';
      return;
    }
    http.post("/api/v1/user/logout/")
      .then(() => {
        toaster.show({ message: `Goodbye, ${display_name}`, intent: Intent.WARNING, timeout: 3000 });
        setUser(queryClient, logged_out_user);
      })
      .catch(error => {
        toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 3000 });
      });
  };
};

const AuthButton = ({ appSider }) => {
  // until we know who users are, we don't flash a "Sign in" button
  // (nor when the server can't say: a 401 resolves to a signed-out user, other errors leave it unknown)
  const { data: known_user, isPending: user_pending, isError: user_unknown } = useQuery(userQuery);
  const user = known_user ?? logged_out_user;
  const { avatar_url_template } = useSiteConfig();
  const [is_loading, setLoading] = useState(false);
  const logout = useSignOut({ onLeave: () => setLoading(true) });

  if (is_loading)
    return appSider ? <li><Button loading={true}/></li> : <Button loading={true}/>;
  if (user_pending || (user_unknown && !known_user))
    return appSider
      ? <NavItem icon="log-in" text="Sign in" className={Classes.SKELETON} disabled/>
      : <Button icon="log-in" text="Sign in" className={Classes.SKELETON} disabled/>;
  return user.is_logged
    ? <UserMenu user={user} logout={logout} avatar_url_template={avatar_url_template} appSider={appSider}/>
    : <LoginButton user={user} appSider={appSider}/>;
};


// Links in menus navigate without reloading the app, and still open in new tabs on middle- or ctrl-click
const navigate = path => event => {
  if (event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  history.push(path);
};

// In the sidebar (an item of its list), a panel on its right, that a click opens. On the dark top bar of the projects list and the settings, a menu
// that opens on click, under its button, so that it doesn't hide it.
const UserMenu = ({ user, logout, avatar_url_template, appSider = false }) => {
  const display_name = user.full_name || user.user_name;
  const avatarUrl = userAvatarUrl(user, avatar_url_template);
  // admins see how many requests wait for them
  const { data } = useQuery({ ...pendingRequestsQuery, enabled: !!user.is_admin });
  const pending = user.is_admin && data ? data : { access: 0, storage: 0 };
  const nb_pending = pending.access + pending.storage;
  const what = [pending.access > 0 && 'access', pending.storage > 0 && 'storage'].filter(Boolean).join(' and ');
  const pending_tag = nb_pending > 0 && <Tag round intent={Intent.WARNING} className="user-pending-count" title={`${nb_pending} ${what} request${nb_pending === 1 ? '' : 's'} to review`}>{nb_pending}</Tag>;
  const admin_href = pending.access > 0 ? "/admin/requests" : pending.storage > 0 ? "/admin/storage/quotas" : "/admin";
  const trigger = <UserMenuTrigger>
    <Avatar src={avatarUrl} name={display_name} size="28px" alt=""/>
    <span className="user-display">{display_name}</span>
    {pending_tag}
    <Icon icon="chevron-down" className="chevron-icon" size={10} />
  </UserMenuTrigger>;
  const entries = [
    { text: "Your page", icon: "person", href: person_url(user.user_name) },
    { text: "Settings", icon: "cog", href: "/settings" },
    { text: "Runs activity", icon: "pulse", href: "/activity" },
    { text: "Storage usage", icon: "database", href: "/storage" },
    user.is_admin && { text: "Admin", icon: "shield", href: admin_href, labelElement: pending_tag || undefined },
  ].filter(Boolean);
  const Item = appSider ? NavItem : MenuItem;
  const items = <>
    {entries.map(({ href, ...entry }) => <Item key={href} {...entry} href={href} onClick={navigate(href)}/>)}
    <Item text="Sign out" icon="log-out" onClick={logout}/>
  </>;
  const header = <UserProfileHeader>
    <Avatar src={avatarUrl} name={display_name} size="36px" alt=""/>
    <UserInfo>
      <div className="user-name">{display_name}</div>
      {user.email && <div className="user-email">{user.email}</div>}
    </UserInfo>
  </UserProfileHeader>;

  if (!appSider)
    return <PopoverNext
      placement="bottom-end"
      interactionKind="click"
      popoverClassName="user-menu-popover"
      content={<UserDropdownMenu>{header}<Menu>{items}</Menu></UserDropdownMenu>}
    >
      <Button variant="minimal" aria-label={`${display_name}: your account`} style={{ padding: `0 ${spacing.sm}` }}>{trigger}</Button>
    </PopoverNext>;

  return <NavDisclosure
    text={trigger}
    title={`${display_name}: your account`}
    aria-label={`${display_name}: your account`}
    panelClassName="user-menu-popover"
    content={<UserDropdownMenu>{header}<NavPanelList>{items}</NavPanelList></UserDropdownMenu>}
    className="user-menu-trigger"
  />;
};


// Accounts that can't use the server, from /me
const account_reasons = ["user_disabled", "user_pending"];

// Signing in happens on /login, which comes back here. Disabled and pending users see why they were signed out:
// the sign-in page explains it, and shows pending users their access request.
const LoginButton = ({ user, appSider }) => {
  // the current page when clicked: also outside of the router (tests)
  const href = loginUrl();
  const onClick = event => {
    if (event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    requestLogin();
  };
  // nofollow: each page has its own /login?next=, the same page to search engines (qaboard-robots.conf in services/nginx/)
  const link_props = { href, onClick, rel: "nofollow" };
  const button_props = account_reasons.includes(user.reason)
    ? { icon: user.reason === "user_pending" ? "time" : "blocked-person", intent: user.reason === "user_pending" ? Intent.WARNING : Intent.DANGER, text: user.reason === "user_pending" ? "Account pending" : "Account disabled", title: user.error || reason_messages[user.reason] }
    : { icon: "log-in", intent: Intent.PRIMARY, text: "Sign in" };
  return appSider
    ? <NavItem {...button_props} {...link_props}/>
    : <AnchorButton {...button_props} {...link_props}/>;
};

export default AuthButton;
