// Editable regions: the geometry of drawing, moving and resizing rectangles, without React or the DOM.
//
// A region is in the pixels of its own image: imageWidth x imageHeight when it says so (e.g. the input an annotation
// was drawn on), else the image shown. Edits stay in that frame, in whole pixels, inside the image, at least 1x1.
// The screen is in CSS pixels: the viewer's transform ({ origin, scale }: where image pixel (0, 0) is drawn, and how
// many CSS pixels an image pixel takes) maps the image shown to the pane.

// The 8 handles of a selected region: corners and sides, by compass direction
export const HANDLES = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];
// A drag shorter than this (CSS pixels) is a click
export const MIN_DRAG = 4;
// What's drawn smaller than this on screen, in either direction, is an accident
export const MIN_DRAWN = 4;
// Arrows move the selected region by 1 pixel, with Shift by 10
export const NUDGE = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const finite = value => Number.isFinite(value);

// The frame of a region: the size of its image (bounds), and how much larger the image shown is (sx, sy)
export const regionFrame = (region, size) => {
  const width = region?.imageWidth || size?.width || 0;
  const height = region?.imageHeight || size?.height || 0;
  return {
    width,
    height,
    sx: size?.width && width ? size.width / width : 1,
    sy: size?.height && height ? size.height / height : 1,
  };
};

// Whole pixels: the edges are rounded, so that a rectangle keeps its other edges when one moves
export const snapRect = ({ x, y, w, h }) => {
  const x0 = Math.round(Math.min(x, x + w));
  const y0 = Math.round(Math.min(y, y + h));
  const x1 = Math.round(Math.max(x, x + w));
  const y1 = Math.round(Math.max(y, y + h));
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
};

// In whole pixels, at least 1x1, inside the bounds ({ width, height }) when they're known: moved in when it's out,
// made smaller when it's larger than the image
export const clampRect = (rect, bounds) => {
  let { x, y, w, h } = snapRect(rect);
  w = Math.max(1, w);
  h = Math.max(1, h);
  if (bounds?.width > 0) {
    w = Math.min(w, bounds.width);
    x = clamp(x, 0, bounds.width - w);
  }
  if (bounds?.height > 0) {
    h = Math.min(h, bounds.height);
    y = clamp(y, 0, bounds.height - h);
  }
  return { x, y, w, h };
};

const clampPoint = ({ x, y }, bounds) => ({
  x: bounds?.width > 0 ? clamp(x, 0, bounds.width) : x,
  y: bounds?.height > 0 ? clamp(y, 0, bounds.height) : y,
});

// The rectangle dragged from a to b (points in image pixels, any direction), inside the bounds, in whole pixels.
// null when it's less than a pixel wide or high. square: as high as wide, center: a is its center. Both also stay inside the bounds.
export const rectFromDrag = (a, b, bounds, { square = false, center = false } = {}) => {
  let p = clampPoint(a, bounds);
  let q = clampPoint(b, bounds);
  if (square || center) {
    const room = (start, end, max) => {
      if (!(max > 0)) return Infinity;
      return center ? Math.min(start, max - start) : end < start ? start : max - start;
    };
    // from whole pixels, else rounding makes 100x101 squares
    if (square) p = { x: Math.round(p.x), y: Math.round(p.y) };
    const room_x = room(p.x, q.x, bounds?.width), room_y = room(p.y, q.y, bounds?.height);
    const dx = Math.abs(q.x - p.x), dy = Math.abs(q.y - p.y);
    const side = Math.round(Math.min(Math.max(dx, dy), room_x, room_y));
    const w = square ? side : Math.min(dx, room_x), h = square ? side : Math.min(dy, room_y);
    q = { x: p.x + (q.x < p.x ? -w : w), y: p.y + (q.y < p.y ? -h : h) };
    if (center) p = { x: 2 * p.x - q.x, y: 2 * p.y - q.y };
  }
  const rect = snapRect({ x: p.x, y: p.y, w: q.x - p.x, h: q.y - p.y });
  return rect.w >= 1 && rect.h >= 1 ? rect : null;
};

// Moved by (dx, dy) image pixels, keeping its size, inside the bounds
export const moveRect = (rect, dx, dy, bounds) => clampRect({ ...rect, x: rect.x + dx, y: rect.y + dy }, bounds);

// Resized by dragging a handle ('nw', 'n', ... see HANDLES) by (dx, dy) image pixels. The edges dragged stay inside
// the bounds, the others don't move. Dragged past the opposite edge, the rectangle flips; it's never less than 1x1.
// proportional: it keeps its proportions (a side dragged changes the other direction around its middle). center: around its center.
export const resizeRect = (rect, handle, dx, dy, bounds, { proportional = false, center = false } = {}) => {
  if (proportional || center) return resizeAround(rect, handle, dx, dy, bounds, { proportional, center });
  const { x, y, w, h } = snapRect(rect);
  const edges = { left: x, top: y, right: x + w, bottom: y + h };
  const limit = (value, max) => clamp(Math.round(value), 0, max > 0 ? max : Infinity);
  const unbounded = value => Math.round(value);
  const fit = bounds?.width > 0 ? v => limit(v, bounds.width) : unbounded;
  const fit_y = bounds?.height > 0 ? v => limit(v, bounds.height) : unbounded;
  if (handle.includes('w')) edges.left = fit(edges.left + dx);
  if (handle.includes('e')) edges.right = fit(edges.right + dx);
  if (handle.includes('n')) edges.top = fit_y(edges.top + dy);
  if (handle.includes('s')) edges.bottom = fit_y(edges.bottom + dy);
  // at least a pixel: the edge dragged gives way
  const grow = (lo, hi, dragged_lo, max) => {
    if (hi - lo >= 1 || lo - hi >= 1) return [Math.min(lo, hi), Math.max(lo, hi)];
    if (dragged_lo) return lo - 1 >= 0 ? [lo - 1, hi] : [lo, hi + 1];
    return !(max > 0) || hi + 1 <= max ? [lo, hi + 1] : [lo - 1, hi];
  };
  const [left, right] = grow(edges.left, edges.right, handle.includes('w'), bounds?.width);
  const [top, bottom] = grow(edges.top, edges.bottom, handle.includes('n'), bounds?.height);
  return { x: left, y: top, w: right - left, h: bottom - top };
};

// From a point that stays: the opposite corner or side, or the center
const resizeAround = (rect, handle, dx, dy, bounds, { proportional, center }) => {
  const { x, y, w, h } = snapRect(rect);
  // along an axis. lo, size: the rectangle's; handle_at: -1 its low side is dragged, 1 its high side, 0 neither
  const axis = (lo, size, handle_at, delta, max) => {
    const middle = center || !handle_at;
    const anchor = middle ? lo + size / 2 : handle_at < 0 ? lo + size : lo;
    const dragged = handle_at ? (handle_at < 0 ? lo : lo + size) + delta : null;
    const direction = dragged === null || dragged === anchor ? handle_at : Math.sign(dragged - anchor);
    return {
      size, middle, anchor, direction,
      wanted: dragged === null ? null : Math.abs(dragged - anchor) * (middle ? 2 : 1),
      room: !(max > 0) ? Infinity : middle ? 2 * Math.min(anchor, max - anchor) : direction < 0 ? anchor : max - anchor,
    };
  };
  const across = axis(x, w, handle.includes('w') ? -1 : handle.includes('e') ? 1 : 0, dx, bounds?.width);
  const down = axis(y, h, handle.includes('n') ? -1 : handle.includes('s') ? 1 : 0, dy, bounds?.height);
  const scale = proportional ? Math.min(
    Math.max((across.wanted ?? 0) / w, (down.wanted ?? 0) / h),
    across.room / w, down.room / h,
  ) : null;
  const side = ({ size, middle, anchor, direction, wanted, room }) => {
    const length = scale !== null ? size * scale : wanted === null ? size : Math.min(wanted, room);
    return [middle ? anchor - length / 2 : direction < 0 ? anchor - length : anchor, length];
  };
  const [left, width] = side(across);
  const [top, height] = side(down);
  return clampRect({ x: left, y: top, w: width, h: height }, bounds);
};

// Moved with an arrow key (see NUDGE), 10 pixels with Shift; `resizes`: its right and bottom sides only. null for other keys.
export const nudgeRect = (rect, key, { shift = false, resizes = false } = {}, bounds) => {
  const step = NUDGE[key];
  if (!step) return null;
  const k = shift ? 10 : 1;
  if (resizes) return {
    ...rect,
    w: clamp(rect.w + step[0] * k, 1, bounds?.width ? bounds.width - rect.x : Infinity),
    h: clamp(rect.h + step[1] * k, 1, bounds?.height ? bounds.height - rect.y : Infinity),
  };
  return moveRect(rect, step[0] * k, step[1] * k, bounds);
};

// A rectangle in the middle of the image, a quarter of its size: what "Add region" makes, to adjust from there
export const centeredRect = (bounds, fraction = 0.25) => {
  const width = bounds?.width || 0;
  const height = bounds?.height || 0;
  const w = Math.max(1, Math.round(width * fraction));
  const h = Math.max(1, Math.round(height * fraction));
  return { x: Math.max(0, Math.round((width - w) / 2)), y: Math.max(0, Math.round((height - h) / 2)), w, h };
};

export const sameRect = (a, b) => !!a && !!b && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;

// Where a region is drawn in the pane, in CSS pixels. frame: regionFrame(region, size of the image shown)
export const rectToScreen = (rect, frame, transform) => {
  const kx = transform.scale * frame.sx;
  const ky = transform.scale * frame.sy;
  return { left: transform.origin.x + rect.x * kx, top: transform.origin.y + rect.y * ky, width: rect.w * kx, height: rect.h * ky };
};

// The point of a region's frame (fractional pixels) at a point of the pane (CSS pixels)
export const screenToFrame = ({ x, y }, frame, transform) => ({
  x: (x - transform.origin.x) / (transform.scale * frame.sx),
  y: (y - transform.origin.y) / (transform.scale * frame.sy),
});

// A drag of (dx, dy) CSS pixels, in pixels of a region's frame
export const screenDelta = (dx, dy, frame, transform) => ({ dx: dx / (transform.scale * frame.sx), dy: dy / (transform.scale * frame.sy) });

// The regions at a point of the image shown (in its pixels), the smallest first: their indexes. regions: [{ x, y, w, h, imageWidth?, ... }]
// least: those smaller than that (in pixels of the image shown) count as that large, else tiny ones can't be clicked
export const regionsAt = (regions, point, size, least = 0) => {
  const found = [];
  (regions ?? []).forEach((region, index) => {
    if (![region?.x, region?.y, region?.w, region?.h].every(finite)) return;
    const { sx, sy } = regionFrame(region, size);
    const w = Math.abs(region.w * sx), h = Math.abs(region.h * sy);
    const cx = (region.x + region.w / 2) * sx, cy = (region.y + region.h / 2) * sy;
    if (Math.abs(point.x - cx) > Math.max(w, least) / 2 || Math.abs(point.y - cy) > Math.max(h, least) / 2) return;
    found.push({ index, area: w * h });
  });
  return found.sort((a, b) => a.area - b.area).map(({ index }) => index);
};
export const regionAt = (regions, point, size, least) => regionsAt(regions, point, size, least)[0] ?? null;

// Which of the regions stacked at a point (their ids, the smallest first) a click selects: the smallest, then, when people click there
// again (same_place) or when it's the one selected, the next one
export const nextInStack = (stack, selected, same_place = false) => {
  const at = stack.indexOf(selected);
  return at === 0 || (at > 0 && same_place) ? stack[(at + 1) % stack.length] : stack[0] ?? null;
};

// Where the copy of a region goes (Ctrl+D): next to it by `offset` pixels, on the side where there's room
export const copyRect = (rect, offset, bounds) => {
  const step = Math.max(1, Math.round(offset));
  const along = (lo, size, max) => !(max > 0) || lo + size + step <= max ? lo + step : Math.max(0, lo - step);
  return clampRect({ ...rect, x: along(rect.x, rect.w, bounds?.width), y: along(rect.y, rect.h, bounds?.height) }, bounds);
};

// --- What people drag ---
// Kept in the picture's pixels, from what they do on screen: zooming or panning meanwhile doesn't break it.
// { kind: 'draw' | 'move' | 'resize', id?, handle?, frame: its regionFrame, original?: the rectangle moved or resized,
//   from: where it started, in pixels of the frame, from_screen: ...on screen, at: where the pointer is on screen,
//   shift: a point the pointer is off by (see dragTo), moved: it's not a click anymore, straight, alt: Shift and Alt are held }
export const startDrag = (drag, at, transform) => ({
  ...drag, at, from_screen: at, from: screenToFrame(at, drag.frame, transform), shift: { x: 0, y: 0 }, moved: false,
});

const dragPoint = (drag, transform) => {
  const { x, y } = screenToFrame(drag.at, drag.frame, transform);
  return { x: x + drag.shift.x, y: y + drag.shift.y };
};

// The rectangle it makes, or null
export const dragRect = (drag, transform) => {
  const { kind, frame, original, from, straight = false, alt = false } = drag;
  if (kind !== 'draw' && !drag.moved) return original;
  const point = dragPoint(drag, transform);
  if (kind === 'draw') return rectFromDrag(from, point, frame, { square: straight, center: alt });
  const dx = point.x - from.x, dy = point.y - from.y;
  if (kind === 'resize') return resizeRect(original, drag.handle, dx, dy, frame, { proportional: straight, center: alt });
  // straight: along one direction only
  const across = Math.abs(dx * frame.sx) >= Math.abs(dy * frame.sy);
  return moveRect(original, straight && !across ? 0 : dx, straight && across ? 0 : dy, frame);
};

// The pointer went to `at`. carry: Space is held, what's drawn moves with it, inside the image
export const dragTo = (drag, at, transform, { carry = false } = {}) => {
  const moved = drag.moved || Math.hypot(at.x - drag.from_screen.x, at.y - drag.from_screen.y) >= MIN_DRAG;
  if (!carry || drag.kind !== 'draw' || !moved) return { ...drag, at, moved };
  const { frame, from, shift } = drag;
  const before = clampPoint(dragPoint(drag, transform), frame);
  const after = dragPoint({ ...drag, at }, transform);
  const pointer = dragPoint(drag, transform);
  const along = (a, b, delta, max) => clamp(delta, -Math.min(a, b), Math.max(0, max - Math.max(a, b)));
  const dx = along(from.x, before.x, after.x - pointer.x, frame.width), dy = along(from.y, before.y, after.y - pointer.y, frame.height);
  return {
    ...drag, at, moved,
    from: { x: from.x + dx, y: from.y + dy },
    // at the image's edge, the pointer goes on without it
    shift: { x: shift.x + before.x + dx - after.x, y: shift.y + before.y + dy - after.y },
  };
};

// The handle as it shows once dragged past the opposite side: the cursor turns with it
export const flippedHandle = (drag, transform) => {
  if (drag.kind !== 'resize' || !drag.moved) return drag.handle;
  const point = dragPoint(drag, transform);
  const { original, from, handle, alt } = drag;
  const crossed = (lo, size, low, delta) => {
    const anchor = alt ? lo + size / 2 : low ? lo + size : lo;
    return low ? lo + delta > anchor : lo + size + delta < anchor;
  };
  const swap = (name, a, b) => name.replace(/[a-z]/g, c => c === a ? b : c === b ? a : c);
  let shown = handle;
  if (/[we]/.test(handle) && crossed(original.x, original.w, handle.includes('w'), point.x - from.x)) shown = swap(shown, 'w', 'e');
  if (/[ns]/.test(handle) && crossed(original.y, original.h, handle.includes('n'), point.y - from.y)) shown = swap(shown, 'n', 's');
  return shown;
};

// How much to pan at each frame when what's dragged is near the pane's edges, or past them: { dx, dy } for the surface's panBy.
// Faster the further. A drag that starts there must first go closer to the edge: else the picture would leave as people press.
const PAN_ZONE = 28;
const PAN_SPEED = 18;
export const edgePan = (at, from, pane) => {
  const depth = (value, max) => value < PAN_ZONE ? value - PAN_ZONE : value > max - PAN_ZONE ? value - max + PAN_ZONE : 0;
  const speed = (value, start, max) => {
    if (!(max > 4 * PAN_ZONE)) return 0;
    const now = depth(value, max), before = depth(start, max);
    const deeper = Math.sign(now) === Math.sign(before) ? Math.sign(now) * Math.max(0, Math.abs(now) - Math.abs(before) - 2) : now;
    return -clamp(deeper / PAN_ZONE, -1.6, 1.6) * PAN_SPEED;
  };
  return { dx: speed(at.x, from.x, pane.width), dy: speed(at.y, from.y, pane.height) };
};
// ...only as long as there's more of the picture there. size: its size, in its pixels
export const roomToPan = ({ dx, dy }, transform, size, pane) => {
  const along = (delta, origin, length, max) => delta > 0 ? Math.min(delta, Math.max(0, -origin)) : Math.max(delta, Math.min(0, max - origin - length));
  return { dx: along(dx, transform.origin.x, size.width * transform.scale, pane.width), dy: along(dy, transform.origin.y, size.height * transform.scale, pane.height) };
};

// The handle's cursor
export const handleCursor = handle => ({ nw: 'nwse-resize', se: 'nwse-resize', ne: 'nesw-resize', sw: 'nesw-resize', n: 'ns-resize', s: 'ns-resize', e: 'ew-resize', w: 'ew-resize' })[handle];

// "120×80 at (10, 20)"
export const describeRect = rect => rect ? `${rect.w}×${rect.h} at (${rect.x}, ${rect.y})` : '';
// "cyclist, 120×80 at 10, 20": for screen readers
export const sayRegion = region => `${region.label || 'Region without a label'}, ${region.w}×${region.h} at ${region.x}, ${region.y}${region.readOnly ? ', read-only' : ''}${region.ticked ? ', ticked' : ''}`;
