// The room the run pane takes on the right of the commit page, next to the View options (components/SidePanel.jsx).
import { rail_width } from "../SidePanel";

export const min_width = 420;
// what the page keeps next to the pane: enough for a table's runs and a few of its metrics
export const min_page_width = 480;

// content_width: the window minus the app's sidebar. options: { shown, expanded, width } of the View options.
// wanted: the width people chose, or null.
// => { width, min, max, right, space, overlay, options_fit, phone }
//    overlay: too narrow for both, the pane covers the page. space: what the page leaves to it, 0 then.
//    options_fit: whether the View options can stay open next to the pane and the page
export const pane_layout = ({ content_width, phone, options, wanted }) => {
  if (phone) return { width: content_width, min: content_width, max: content_width, right: 0, space: 0, overlay: true, options_fit: false, phone: true };
  const options_fit = content_width - options.width >= min_width + min_page_width;
  const right = !options.shown ? 0 : options.expanded && options_fit ? options.width : rail_width;
  const room = content_width - right;
  const overlay = room < min_width + min_page_width;
  // covering the page, some of it stays in view
  const max = overlay ? room - 40 : room - min_page_width;
  const min = Math.min(min_width, max);
  const width = Math.round(Math.min(max, Math.max(min, wanted ?? room / 2)));
  return { width, min, max, right, space: overlay ? 0 : width, overlay, options_fit, phone: false };
};
