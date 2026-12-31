// The three windows of a simulation, side by side. Each closes to a strip at its side, and another takes its room: the
// third doesn't move. Without the images, the two others have half each. One at least stays
// open. People find them as they left them (prefs).
import { usePrefsStore } from "../stores/prefs";
import { Arrow } from "./PixelIcons";

const names = ['blocks', 'params', 'images'];
// their widths: at least, and their part of the rest
const widths = { blocks: [368, 1], params: [280, 0.85], images: [320, 1.5] };
// which one takes the room of a closed one, the first that is open. Parameters: the one it goes away from
const takers = { blocks: ['images', 'params'], images: ['params', 'blocks'], left: ['images', 'blocks'], right: ['blocks', 'images'] };

/** `closed`: {blocks, params, images} => the side it's closed to, or nothing. `need`: how wide the blocks would like to be, e.g. with many streams (px): they get it, up to almost half, or more with `is_full` (all the names whole), if the others keep their least */
export const columns_of = (closed, need = 0, is_full = false) => {
  // (with the gaps between the three)
  const others = 6 + names.slice(1).reduce((sum, name) => sum + (closed[name] ? 30 : widths[name][0]), 0);
  const least = name => name === 'blocks' && need > widths.blocks[0] ? `max(${widths.blocks[0]}px, min(${need}px, ${is_full ? '' : '46%, '}100% - ${others}px))` : `${widths[name][0]}px`;
  const parts = Object.fromEntries(names.map(name => [name, widths[name][1]]));
  for (const name of names.filter(name => closed[name])) {
    const taker = takers[name === 'params' ? closed.params : name].find(other => !closed[other]);
    parts[taker] += widths[name][1];
  }
  // without the images, half each
  if (closed.images && !closed.blocks && !closed.params) parts.blocks = parts.params = 1;
  return names.map(name => closed[name] ? '30px' : `minmax(${least(name)}, ${parts[name]}fr)`).join(' ');
};

/** `images_out`: the images are in their own window, a strip stands for them. `need`, `is_full`: of columns_of */
export const usePanels = (images_out, need, is_full) => {
  const saved = usePrefsStore(state => state.simulationClosed);
  const save = usePrefsStore(state => state.setSimulationClosed);
  const wanted = { ...saved, images: images_out ? 'right' : saved.images };
  // (e.g. the two others were closed, then the images went to their window)
  const closed = names.every(name => wanted[name]) ? { ...wanted, params: null } : wanted;
  const change = (name, side) => {
    save({ ...saved, params: closed.params, [name]: side });
    // the focus goes on with what takes the button's place
    setTimeout(() => document.querySelector(side ? `.qa-sim-closed[data-panel="${name}"]` : `.qa-sim-close[data-panel="${name}"]`)?.focus());
  };
  return {
    closed,
    columns: columns_of(closed, need, is_full),
    // (Parameters: only to a side when the window that would grow, on the other one, is open)
    can_close: (name, to) => names.filter(other => !closed[other]).length > 1 && !(name === 'params' && closed[to === 'left' ? 'images' : 'blocks']),
    close: change,
    open: name => change(name, null),
  };
};

/** The arrow in a window's caption, to the side it closes to */
export const CloseArrow = ({ panels, name, label, to }) => panels.can_close(name, to) && <button
  type="button"
  className="qa-sim-take-out qa-sim-close"
  data-panel={name}
  aria-label={`Close ${label} to the ${to}`}
  title={`Close ${label} to the ${to}`}
  onClick={() => panels.close(name, to)}
><Arrow to={to}/></button>;

/** What stays of a window that is closed: a click opens it */
export const ClosedPanel = ({ panels, name, label, children }) => <button
  type="button"
  className="qa-sim-panel qa-sim-closed"
  data-panel={name}
  aria-label={`Open ${label}`}
  title={`Open ${label}`}
  onClick={() => panels.open(name)}
><Arrow to={panels.closed[name] === 'left' ? 'right' : 'left'}/><span>{label}</span>{children}</button>;
