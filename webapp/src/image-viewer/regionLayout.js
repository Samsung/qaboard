// Where the parts of the regions' editor go on screen (regionEditor.jsx): handles, labels, and the app's panel next to the region
// selected. In CSS pixels of the pane, without React or the DOM. A box is { left, top, width, height }, the pane { width, height }: unknown
// (0) at first, then everything fits.
import { HANDLES } from './regionEditing';

const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
const roomy = pane => ({ width: pane?.width || Infinity, height: pane?.height || Infinity });
const overlap = (a, b) => Math.max(0, Math.min(a.left + a.width, b.left + b.width) - Math.max(a.left, b.left))
  * Math.max(0, Math.min(a.top + a.height, b.top + b.height) - Math.max(a.top, b.top));

export const inView = (box, pane) => {
  const { width, height } = roomy(pane);
  return box.left < width && box.top < height && box.left + box.width > 0 && box.top + box.height > 0;
};

// --- Handles ---
export const HANDLE = 8;
// How large they are for the pointer, how thick the sides are, how small a box can be before they go around it, and how long a side
// must be to have one in its middle
const FINE = { grab: 20, side: 10, least: 30, middle: 40 };
const COARSE = { grab: 30, side: 24, least: 64, middle: 96 };

// { handles: [{ handle, x, y }] their centers, grab: their size for the pointer, sides: [{ handle, left, top, width, height }], what
// takes the pointer along each side, body: what moves the region, frame: the box the handles are at }
// - Around a tiny box, the handles are at its distance: they never hide it, and there's room between them to move it
// - A side longer than the pane has its handle in the middle of what shows of it
// - At the edges of the pane, they stay inside
// - drawing: only the handles, smaller for the pointer. The sides would take the drags that draw next to it
export const handleLayout = (box, pane, { coarse = false, drawing = false } = {}) => {
  const { grab, side, least, middle } = coarse ? COARSE : FINE;
  const { width, height } = roomy(pane);
  const pad_x = Math.max(0, (least - box.width) / 2), pad_y = Math.max(0, (least - box.height) / 2);
  const frame = { left: box.left - pad_x, top: box.top - pad_y, width: box.width + 2 * pad_x, height: box.height + 2 * pad_y };
  // in a corner of the picture, there's no room around a tiny box: beside it
  if (pad_x && inView(box, pane)) frame.left = clamp(frame.left, 0, width - frame.width);
  if (pad_y && inView(box, pane)) frame.top = clamp(frame.top, 0, height - frame.height);
  const half = HANDLE / 2;
  const across = { w: frame.left, e: frame.left + frame.width }, down = { n: frame.top, s: frame.top + frame.height };
  const shown = { left: Math.max(0, across.w), right: Math.min(width, across.e), top: Math.max(0, down.n), bottom: Math.min(height, down.s) };
  // a bit out of the pane, e.g. of a region at the image's edge: back in. null: it's elsewhere
  const inside = (value, max) => value < -half || value > max + half ? null : clamp(value, half, max - half);
  const handles = HANDLES.flatMap(handle => {
    const [vertical, horizontal] = [handle.replace(/[we]/, ''), handle.replace(/[ns]/, '')];
    if (!vertical && shown.bottom - shown.top < middle) return [];
    if (!horizontal && shown.right - shown.left < middle) return [];
    const x = horizontal ? inside(across[horizontal], width) : (shown.left + shown.right) / 2;
    const y = vertical ? inside(down[vertical], height) : (shown.top + shown.bottom) / 2;
    if (x === null || y === null) return [];
    // no room around a tiny box: the others are enough
    const place = { left: x - half, top: y - half, width: HANDLE, height: HANDLE };
    if ((pad_x > HANDLE || pad_y > HANDLE) && overlap(place, box) > 0) return [];
    return [{ handle, x, y }];
  });
  const near = (value, max) => value < -side || value > max + side ? null : clamp(value, side / 2, max - side / 2) - side / 2;
  const sides = drawing ? [] : ['n', 's', 'w', 'e'].flatMap(handle => {
    const horizontal = handle === 'n' || handle === 's';
    const at = horizontal ? near(down[handle], height) : near(across[handle], width);
    if (at === null) return [];
    return [horizontal ? { handle, left: frame.left, top: at, width: frame.width, height: side } : { handle, left: at, top: frame.top, width: side, height: frame.height }];
  });
  return { handles, grab: drawing ? grab * 0.7 : grab, sides, body: frame, frame };
};

// --- Labels ---
export const LABEL_HEIGHT = 16;
const MAX_LABEL = 180;
// Above so many regions in view, labels would hide the picture: only those of the regions selected, pointed at and ticked show
const MAX_LABELED = 60;
const MIN_LABELED_WIDTH = 28;
// The image's name, in the pane's corner
const NAME = { left: 0, top: 0, width: 190, height: 30 };

export const regionName = region => region.label || 'No label';
const labelWidth = region => Math.min(MAX_LABEL, 14 + 6.4 * regionName(region).length + (region.description ? 10 : 0) + (region.ticked ? 14 : 0));

// Above the box, else under it, else inside. margin: what's around the box, e.g. its handles
export const labelPlace = (region, box, pane, margin = 1) => {
  const { width, height } = roomy(pane);
  const size = { width: labelWidth(region), height: LABEL_HEIGHT };
  const left = clamp(box.left, 0, Math.max(0, width - size.width));
  const bottom = box.top + box.height;
  const places = [box.top - margin - LABEL_HEIGHT, bottom + margin, Math.max(box.top, 0) + 2 + (margin > 1 ? margin : 0)];
  const fits = top => top >= 0 && top + LABEL_HEIGHT <= height && !(width < Infinity && overlap({ left, top, ...size }, NAME));
  return { left, top: places.find(fits) ?? clamp(places[2], 0, height - LABEL_HEIGHT), ...size };
};

// Which regions have their label written, and where: [{ region, left, top }]. boxes: [{ region, box }]. Those of the regions `first` (their
// ids) always; the others when they don't hide one, nor anything in `taken` (boxes)
export const labelsShown = (boxes, pane, { first = [], taken = [], margin = () => 1 } = {}) => {
  const visible = boxes.filter(({ box }) => inView(box, pane));
  const few = visible.length <= MAX_LABELED;
  const written = [];
  const add = ({ region, box }, always) => {
    const place = labelPlace(region, box, pane, margin(region));
    if (always || (!written.some(other => overlap(place, other) > 0) && !taken.some(other => overlap(place, other) > 0))) written.push({ region, ...place });
  };
  for (const id of first) {
    const entry = visible.find(({ region }) => region.id === id);
    if (entry) add(entry, true);
  }
  for (const entry of visible)
    if (!first.includes(entry.region.id) && (entry.region.ticked || (few && entry.box.width >= MIN_LABELED_WIDTH))) add(entry, false);
  return written;
};

// --- The app's panel ---
const EDGE = 6;
// Next to the box: under it, else above, else on a side. It stays on the `side` it was on while there's room: it doesn't jump when it
// grows or when the picture moves. When there's no room, or the box isn't in view: in the corner where it hides least of it.
// margins: what's around the box (handles, label). Returns { left, top, side }, side: 'docked' in a corner
export const placePanel = (box, panel, pane, { side = null, margins = { top: 32, side: 12, bottom: 12 } } = {}) => {
  const { width, height } = roomy(pane);
  const left = clamp(box.left, EDGE, Math.max(EDGE, width - panel.width - EDGE));
  const top = clamp(box.top, EDGE, Math.max(EDGE, height - panel.height - EDGE));
  const places = {
    below: { left, top: box.top + box.height + margins.bottom },
    above: { left, top: box.top - margins.top - panel.height },
    right: { left: box.left + box.width + margins.side, top },
    left: { left: box.left - margins.side - panel.width, top },
  };
  const fits = place => place.left >= EDGE - 1 && place.top >= EDGE - 1 && place.left + panel.width <= width - EDGE + 1 && place.top + panel.height <= height - EDGE + 1;
  if (inView(box, pane)) {
    const found = [side, 'below', 'above', 'right', 'left'].find(name => places[name] && fits(places[name]));
    if (found) return { ...places[found], side: found };
  }
  if (width === Infinity || height === Infinity) return { ...places.below, side: 'below' };
  const right = Math.max(EDGE, width - panel.width - EDGE), bottom = Math.max(EDGE, height - panel.height - EDGE);
  const corners = [{ left: EDGE, top: bottom }, { left: right, top: EDGE }, { left: right, top: bottom }, { left: EDGE, top: EDGE }];
  const hides = corners.map(corner => overlap({ ...corner, width: panel.width, height: panel.height }, box));
  return { ...corners[hides.indexOf(Math.min(...hides))], side: 'docked' };
};

// --- What's said of the region under the pointer ---
// Next to the region and its label, not over them when there's room. tip: its size. `labels`: where labels may be, when it isn't
// labelPlace that puts them: 'anywhere'
export const tipPlace = (region, box, tip, pane, labels) => {
  const label_under = labels === 'anywhere' || labelPlace(region, box, pane).top >= box.top + box.height;
  const { left, top } = placePanel(box, tip, pane, { margins: { top: LABEL_HEIGHT + 6, side: 6, bottom: label_under ? LABEL_HEIGHT + 6 : 6 } });
  return { left, top };
};
