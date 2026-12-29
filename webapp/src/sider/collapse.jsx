// Collapsing the sidebar, by its button, a key or on narrow windows. Its state: siderState.js
import { useEffect } from "react";
import styled from "styled-components";
import { Button, Classes, Tooltip } from "@blueprintjs/core";

import { sidebar } from "../design/tokens";
import { NavLink } from "../components/SiderNav";
import { is_typing } from "../components/HelpSheet";
import { closeNarrowSider, subscribeNarrow, subscribePhone, useSiderSpace } from "../siderState";
import { hint_delay, hint_target } from "./parts";

export const SiderWidthSync = () => {
  const space = useSiderSpace();
  useEffect(() => {
    document.documentElement.style.setProperty('--qa-sider-width', `${space}px`);
  }, [space]);
  return null;
};

// On narrow windows the sidebar expanded covers the page: a click outside it, a link in it or Esc collapses it again.
// So does the window crossing the width, either way.
export const useNarrowSiderClosing = (overlay, nav) => {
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
export const useToggleShortcut = toggle => {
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

const is_mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
export const toggle_sider_keys = is_mac ? '⌘ \\' : 'Ctrl \\';
export const CollapseItem = ({ collapsed, onClick }) => <li>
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
export const MenuButton = styled(Button)`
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
