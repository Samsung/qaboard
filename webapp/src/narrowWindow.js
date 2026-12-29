// Narrower than this, the app's sidebar collapses to icons by itself (sider/siderState.js), whatever people chose on wider
// windows: the commit page's run cards and toolbars need ~950 px, and the sidebar expanded takes 200 px, the View
// options rail 56 px. Laptops with a split screen, small browser windows, tablets and phones.
// No other import: vite.config.js imports it too.
export const narrow_window_query = '(max-width: 1199px)';
// Narrower still (phones), the sidebar takes no room at all: a menu button at the top left opens it over the page.
// App.css's --qa-menu-room, the room of that button, uses the same width.
export const phone_window_query = '(max-width: 640px)';

// index.html reads it before the first paint, so that pages don't jump when the app starts: vite.config.js writes it
// in place of this placeholder
export const narrow_window_placeholder = '__QA_NARROW_WINDOW_QUERY__';
export const phone_window_placeholder = '__QA_PHONE_WINDOW_QUERY__';
export const with_narrow_window_query = html => html
  .replaceAll(narrow_window_placeholder, narrow_window_query)
  .replaceAll(phone_window_placeholder, phone_window_query);
