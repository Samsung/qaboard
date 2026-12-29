// Whether the app's sidebar (sider/AppSider.jsx) is collapsed to icons, and the room it takes on the left of the page.
// On wide windows, people choose (`siderCollapsed` in the prefs, kept). On narrow windows (narrowWindow.js) it starts
// collapsed, and expanded it covers the page instead of squeezing it, until a click outside it, a link or Esc: that
// doesn't change what people chose for wide windows, and crossing the width in either direction collapses it again.
import { create } from "zustand";
import { usePrefsStore } from "../stores/prefs";
import { sidebar } from "../design/tokens";
import { narrow_window_query, phone_window_query } from "../narrowWindow";
import { matches_media, subscribe_media, useMediaQuery } from "../utils/useMediaQuery";

export const expanded_width = sidebar.width.default;
export const collapsed_width = '48px';

export const subscribeNarrow = callback => subscribe_media(narrow_window_query, callback);
export const isNarrow = () => matches_media(narrow_window_query);
export const useIsNarrow = () => useMediaQuery(narrow_window_query);

// Phones: the sidebar takes no room, and shows only when opened (expanded, over the page)
export const subscribePhone = callback => subscribe_media(phone_window_query, callback);
export const isPhone = () => matches_media(phone_window_query);
export const useIsPhone = () => useMediaQuery(phone_window_query);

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
