// Whether the app's sidebar (AppSider.jsx) is collapsed to icons, and the room it takes on the left of the page.
// On wide windows, people choose (`siderCollapsed` in the prefs, kept). On narrow windows (narrowWindow.js) it starts
// collapsed, and expanded it covers the page instead of squeezing it, until a click outside it, a link or Esc: that
// doesn't change what people chose for wide windows, and crossing the width in either direction collapses it again.
import { useSyncExternalStore } from "react";
import { create } from "zustand";
import { usePrefsStore } from "./stores/prefs";
import { sidebar } from "./design/tokens";
import { narrow_window_query, phone_window_query } from "./narrowWindow";

export const expanded_width = sidebar.width.default;
export const collapsed_width = '48px';

const narrowQuery = () => typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(narrow_window_query) : null;
export const subscribeNarrow = callback => {
  const query = narrowQuery();
  query?.addEventListener?.('change', callback);
  return () => query?.removeEventListener?.('change', callback);
};
export const isNarrow = () => !!narrowQuery()?.matches;
export const useIsNarrow = () => useSyncExternalStore(subscribeNarrow, isNarrow, () => false);

// Phones: the sidebar takes no room, and shows only when opened (expanded, over the page)
const phoneQuery = () => typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(phone_window_query) : null;
export const subscribePhone = callback => {
  const query = phoneQuery();
  query?.addEventListener?.('change', callback);
  return () => query?.removeEventListener?.('change', callback);
};
export const isPhone = () => !!phoneQuery()?.matches;
export const useIsPhone = () => useSyncExternalStore(subscribePhone, isPhone, () => false);

// expanded on a narrow window, over the page: not kept
export const useNarrowSider = create(() => ({ expanded: false }));
export const closeNarrowSider = () => useNarrowSider.setState({ expanded: false });

export const useSiderCollapsed = () => {
  const collapsed = usePrefsStore(state => !!state.siderCollapsed);
  const narrow = useIsNarrow();
  const expanded_on_narrow = useNarrowSider(state => state.expanded);
  return narrow ? !expanded_on_narrow : collapsed;
};
// expanded over the page
export const useSiderOverlay = () => {
  const narrow = useIsNarrow();
  const expanded_on_narrow = useNarrowSider(state => state.expanded);
  return narrow && expanded_on_narrow;
};

export const toggleSider = () => {
  if (isNarrow()) useNarrowSider.setState(state => ({ expanded: !state.expanded }));
  else usePrefsStore.getState().setSiderCollapsed(!usePrefsStore.getState().siderCollapsed);
};

// The room the sidebar takes on the left of the page, in px: what --qa-sider-width says (App.css). None on phones.
const space = (phone, narrow, collapsed) => phone ? 0 : parseInt(narrow || collapsed ? collapsed_width : expanded_width, 10);
export const siderSpace = () => space(isPhone(), isNarrow(), usePrefsStore.getState().siderCollapsed);
export const useSiderSpace = () => space(useIsPhone(), useIsNarrow(), usePrefsStore(state => !!state.siderCollapsed));
