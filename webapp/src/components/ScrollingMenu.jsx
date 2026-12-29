// For menus that can be taller than the window: they stay inside it, and scroll.
//   <PopoverNext middleware={inside_window} content={<ScrollingMenu>...</ScrollingMenu>}>
// What scrolls clips what opens out of it: their submenus need popoverProps={in_a_portal}
import { Menu } from "@blueprintjs/core";

const height = '--qa-menu-height';
// the room there is on the side where it opens (floating-ui's size)
export const inside_window = { size: {
  padding: 8,
  apply: ({ availableHeight, elements }) => elements.floating.style.setProperty(height, `${Math.floor(availableHeight)}px`),
} };
export const in_a_portal = { usePortal: true };

export const ScrollingMenu = ({ style, ...props }) => <Menu {...props} style={{ maxHeight: `var(${height}, calc(100vh - 16px))`, overflowY: 'auto', ...style }}/>;
