// Editable regions, over a picture: drawn, selected, moved, resized, duplicated. The keys (r, arrows, Delete...) are the viewer's
// (ImageViewer.jsx), but those held during a drag. The geometry of what's dragged is in regionEditing.js, where handles, labels and the
// app's panel go in regionLayout.js, what a picture is in surface.js.
//
// - Only what's edited takes the pointer: the selected region, its handles, the labels. Elsewhere it goes to the picture, under the
//   editor, that pans and zooms as usual. While drawing, a drag draws wherever it starts, but on the handles of the selected region.
// - A drag never moves a region that isn't selected.
// - What's dragged is kept in the picture's pixels: zooming and panning meanwhile (the wheel, the edges) don't break it.
// - There can be hundreds of regions: those that don't change don't render during a drag, nor when the picture moves (Outlines).
import { memo, useEffect, useEffectEvent, useImperativeHandle, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';

import { isDark } from './layers';
import {
  MIN_DRAWN, describeRect, dragRect, dragTo, edgePan, flippedHandle, handleCursor, nextInStack, rectToScreen, regionFrame, regionsAt, roomToPan,
  sameRect, sayRegion, screenToFrame, startDrag,
} from './regionEditing';
import { handleLayout, inView, labelsShown, placePanel, regionName, tipPlace } from './regionLayout';

const ACCENT = 'var(--qiv-accent)';
const DOUBLE_CLICK_MS = 400;
const SAME_PLACE = 4;
// Tiny regions can be clicked as if they were that large
const LEAST_TARGET = 12;
const SHOWN_FRAME = { sx: 1, sy: 1 };
const PINCH_NOTCH = 1.2;
// How to draw shows until people drew one
const hint = { needed: true };
const learnt = () => { hint.needed = false; };

const placeable = region => [region.x, region.y, region.w, region.h].every(Number.isFinite);
const sameTransform = (a, b) => a === b || (!!a && !!b && a.scale === b.scale && a.origin.x === b.origin.x && a.origin.y === b.origin.y);
const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
const inField = target => target instanceof Element && !!target.closest('input:not([type="range"]):not([type="checkbox"]), textarea, select, [contenteditable="true"]');
// The app's panel and what it opens elsewhere in the page: their events aren't the editor's
const isPanel = (event, root) => !(event.target instanceof Element) || !!event.target.closest('.qiv-edit-panel') || !root?.parentElement?.contains(event.target);

// Where the picture is, as it moves: { origin, scale }. An external store: React then renders before the browser paints
const transforms = new WeakMap();
const currentTransform = surface => {
  const next = surface.getTransform();
  const known = transforms.get(surface) ?? null;
  if (sameTransform(known, next)) return known;
  transforms.set(surface, next);
  return next;
};
const useTransform = surface => useSyncExternalStore(surface.subscribe, () => currentTransform(surface));

const useSize = ref => {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return undefined;
    const measure = () => setSize(previous => {
      const width = element.offsetWidth, height = element.offsetHeight;
      return previous.width === width && previous.height === height ? previous : { width, height };
    });
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return size;
};

// A region moved shows where it was put until the app says so in its regions: else it would blink back. Not for long: the app may refuse.
// [{ id, rect } | null, hold(region, rect)]
const HOLD_MS = 1000;
export const useHeld = regions => {
  const [held, setHeld] = useState(null);
  useEffect(() => {
    if (!held) return undefined;
    const timer = setTimeout(() => setHeld(null), HOLD_MS);
    return () => clearTimeout(timer);
  }, [held]);
  const region = held ? regions.find(r => r.id === held.id) : null;
  return [region && sameRect(region, held.was) ? held : null, (r, rect) => setHeld({ id: r.id, rect, was: { x: r.x, y: r.y, w: r.w, h: r.h } })];
};

// --- What's drawn ---

const lineClass = ({ readOnly, ticked, state = '' }) => `qiv-outline-line ${state} ${readOnly ? 'qiv-outline-readonly' : ''} ${ticked ? 'qiv-outline-ticked' : ''}`;

// One region, in the pixels of the picture. Props without objects: it renders again only when it changes
const Outline = memo(({ x, y, w, h, color, dark, readOnly, ticked }) => <>
  <rect className={`qiv-outline-halo ${dark ? 'qiv-outline-dark' : ''}`} x={x} y={y} width={w} height={h} vectorEffect="non-scaling-stroke" />
  <rect className={lineClass({ readOnly, ticked })} x={x} y={y} width={w} height={h} vectorEffect="non-scaling-stroke" style={{ stroke: color, fill: color }} />
</>);
Outline.displayName = 'Outline';

// The regions nothing happens to. When the picture moves, only the group's transform changes
const Placed = ({ surface, children }) => {
  const transform = useTransform(surface);
  if (!transform?.scale) return null;
  return <g transform={`translate(${transform.origin.x} ${transform.origin.y}) scale(${transform.scale})`}>{children}</g>;
};
const Outlines = memo(({ surface, regions, width, height, except, dimmed }) => <svg className={`qiv-edit-outlines ${dimmed ? 'qiv-dimmed' : ''}`} width="100%" height="100%" aria-hidden="true">
  <Placed surface={surface}>
    {regions.map(region => {
      if (region.id === except || !placeable(region)) return null;
      const { sx, sy } = regionFrame(region, { width, height });
      return <Outline
        key={region.id} x={region.x * sx} y={region.y * sy} w={region.w * sx} h={region.h * sy}
        color={region.color ?? ACCENT} dark={isDark(region.color)} readOnly={!!region.readOnly} ticked={!!region.ticked}
      />;
    })}
  </Placed>
</svg>);
Outlines.displayName = 'Outlines';

// One that stands out: selected, pointed at, being drawn
const Standing = ({ box, region, color = region?.color ?? ACCENT, state, className = '' }) => <svg className={`qiv-edit-standing ${className}`} width="100%" height="100%" aria-hidden="true">
  <rect className={`qiv-outline-halo ${state} ${isDark(color) ? 'qiv-outline-dark' : ''}`} x={box.left} y={box.top} width={box.width} height={box.height} />
  <rect className={lineClass({ ...region, state })} x={box.left} y={box.top} width={box.width} height={box.height} style={{ stroke: color, fill: color }} />
</svg>;

const Label = memo(({ id, name, color, left, top, active, muted, described, ticked, readOnly, onPick }) => <button
  type="button"
  tabIndex={-1}
  data-region={id}
  className={`qiv-outline-label ${active ? 'qiv-active' : ''} ${muted ? 'qiv-muted-label' : ''} ${described ? 'qiv-described' : ''}`}
  style={{ left, top, borderLeftColor: color }}
  aria-label={`${name}${ticked ? ', ticked' : ''}${readOnly ? ' (read-only)' : ''}`}
  aria-pressed={active}
  title={`${name}${readOnly ? ' (read-only)' : ''}`}
  // the focus stays where it is: Space and Enter aren't for the label
  onMouseDown={event => event.preventDefault()}
  // with the pointer, clicks come with the drags (it may be one)
  onClick={event => { if (event.detail === 0) onPick(id); }}
>{ticked && <span className="qiv-outline-tick" aria-hidden="true">✓</span>}{name}</button>);
Label.displayName = 'Label';

// The lines that cross at the pointer, over the whole picture, and what the next region will be. They follow it without React
const Guides = ({ surface, size, start, chip }) => {
  const root = useRef(null);
  const place = useEffectEvent(at => {
    const element = root.current;
    if (!element) return;
    const transform = surface.getTransform();
    const left = Math.max(0, transform?.origin.x ?? 0), top = Math.max(0, transform?.origin.y ?? 0);
    const right = Math.min(element.offsetWidth, (transform?.origin.x ?? 0) + size.width * (transform?.scale ?? 0));
    const bottom = Math.min(element.offsetHeight, (transform?.origin.y ?? 0) + size.height * (transform?.scale ?? 0));
    const shown = !!at && at.x >= left && at.x <= right && at.y >= top && at.y <= bottom;
    element.style.visibility = shown ? 'visible' : 'hidden';
    if (!shown) return;
    const [across, down, label] = element.children;
    across.style.transform = `translate(${left}px, ${at.y}px)`;
    across.style.width = `${right - left}px`;
    down.style.transform = `translate(${at.x}px, ${top}px)`;
    down.style.height = `${bottom - top}px`;
    if (!label) return;
    const flip_x = at.x + 14 + label.offsetWidth > element.offsetWidth, flip_y = at.y + 14 + label.offsetHeight > element.offsetHeight;
    label.style.transform = `translate(${flip_x ? at.x - 12 - label.offsetWidth : at.x + 12}px, ${flip_y ? at.y - 12 - label.offsetHeight : at.y + 12}px)`;
  });
  const last = useRef(null);
  useLayoutEffect(() => {
    const over = root.current?.parentElement?.parentElement;
    if (!over) return undefined;
    last.current = start();
    place(last.current);
    const onMove = event => {
      const rect = root.current.getBoundingClientRect();
      last.current = event.pointerType === 'touch' || event.target.closest?.('.qiv-edit-panel') ? null : { x: event.clientX - rect.left, y: event.clientY - rect.top };
      place(last.current);
    };
    const onLeave = () => place(last.current = null);
    over.addEventListener('pointermove', onMove);
    over.addEventListener('pointerleave', onLeave);
    const unsubscribe = surface.subscribe(() => place(last.current));
    return () => {
      over.removeEventListener('pointermove', onMove);
      over.removeEventListener('pointerleave', onLeave);
      unsubscribe();
    };
    // oxlint-disable-next-line react/exhaustive-deps -- `start` is read once
  }, [surface]);
  // another label: another width
  useLayoutEffect(() => place(last.current), [chip?.text]);
  return <div ref={root} className="qiv-edit-guides" aria-hidden="true">
    <div className="qiv-edit-guide-x" />
    <div className="qiv-edit-guide-y" />
    {chip?.text && <div className="qiv-edit-next" style={{ borderLeftColor: chip.color ?? ACCENT }}>{chip.text}</div>}
  </div>;
};

// Where the map of the picture is: it makes room (image-viewer.css)
const inCorner = (right, bottom, pane) => pane.width > 0 && right > pane.width - 140 && bottom > pane.height - 110;

// What the app shows for the region selected, next to it. It isn't rendered again when the picture moves, nor mounted again for another
// region: the app gives a `key` if it needs one (a region gets its real id while people type its label)
const PanelContent = memo(({ region, render }) => render(region));
PanelContent.displayName = 'PanelContent';
const Panel = ({ region, render, box, pane, pad, hidden }) => {
  const root = useRef(null);
  const size = useSize(root);
  const [side, setSide] = useState(null);
  const place = placePanel(box, size, pane, { side, margins: { top: pad + 34, side: pad + 12, bottom: pad + 12 } });
  if (size.width > 0 && place.side !== 'docked' && place.side !== side) setSide(place.side);
  return <div
    ref={root}
    className="qiv-edit-panel"
    data-side={place.side}
    data-corner={inCorner(place.left + size.width, place.top + size.height, pane) || undefined}
    // transparent, not "visibility: hidden", until it's measured and during drags: browsers don't focus the fields of hidden elements, and the
    // app's takes the focus as it mounts
    style={{ left: place.left, top: place.top, ...(hidden || !size.width ? { opacity: 0, pointerEvents: 'none' } : {}) }}
  ><PanelContent region={region} render={render} /></div>;
};

// --- The editor ---

// surface: the picture, see surface.js. It's a new one only when the picture is another viewer's.
// The editor covers its parent element, that must hold the picture and get the pointer's events of the picture.
// ref: { click(event) => bool }: people clicked the picture (not dragged). The viewer calls it from its own handler: true when the click
// selected, unselected or ticked a region, so that the viewer does nothing else with it.
// regions: [{ id, x, y, w, h, label?, description?, layer?: { label, owner? }, color?, imageWidth?, imageHeight?, readOnly?, ticked? }]
// selected: the id of the selected region, or null. hovered: the one the app points at, e.g. in a list. draft: { id, rect } shown instead of
// the region's rectangle (e.g. moved with the arrows, not saved yet). size: the image shown ({ width, height }).
// drawing: drags draw, until the app says otherwise. drawingLabel: { text, color? }, what the next region will be.
// hidden: the outlines don't show. panWithSpace: Space held pans (not in a player). canEdit(region): people can move and resize it.
// onDragStart(): a drag starts (the viewer saves a pending nudge first, else it would overwrite the drag's change once its timer fires).
// onCreate({ x, y, w, h, imageWidth, imageHeight }) in the pixels of the image shown, its id if there's one; onChange(id, { x, y, w, h },
// { reason: 'move' | 'resize' }) in the region's own pixels; onDuplicate(id, rect), where the copy goes. Then onSelect(id | null), onHover(id | null),
// onToggle(id) (Shift+click), onEdit(id) (double-click). renderSelected(region): shown next to it.
export const RegionEditor = ({
  ref, surface, regions, selected = null, hovered: pointed_by_app = null, draft, size, drawing = false, drawingLabel = null, hidden = false, panWithSpace = false,
  canEdit, onSelect, onHover, onToggle, onEdit, onCreate, onChange, onDuplicate, onDragStart, renderSelected,
}) => {
  const transform = useTransform(surface);
  const root = useRef(null);
  const pane = useSize(root);
  // What people drag (startDrag in regionEditing.js), with { pointer, label?, once?, clicks? }, or { kind: 'pan', last, label? }.
  // Events can come faster than renders: they read and write the ref
  const drag_ref = useRef(null);
  const [drag, setDragState] = useState(null);
  const setDrag = next => {
    drag_ref.current = next;
    setDragState(next);
  };
  const [held, hold] = useHeld(regions);
  // keys held that change what a drag does: Space pans, Ctrl (Cmd) draws one
  const [holding, setHolding] = useState({ space: false, draw: false });
  const [hovered, setHoveredState] = useState(null);
  const hovered_ref = useRef(null);
  const setHovered = id => {
    if (hovered_ref.current === id) return;
    hovered_ref.current = id;
    setHoveredState(id);
    onHover?.(id);
  };
  const [coarse, setCoarse] = useState(() => typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: coarse)').matches);
  // where the mouse is over the picture, on the page
  const pointer = useRef(null);
  // the fingers on the picture: { id: { x, y } }, and the last pinch: { distance, x, y, notch }
  const fingers = useRef(new Map());
  const pinch = useRef(null);
  const last_click = useRef(null);
  // where the app's panel was pressed
  const on_panel = useRef(null);
  const [drawn, setDrawn] = useState(null);

  const local = ({ clientX, clientY }) => {
    const rect = root.current.getBoundingClientRect();
    return { x: clientX - rect.left, y: clientY - rect.top };
  };
  const ready = !!transform?.scale && size?.width > 0;
  const shown_frame = { width: size?.width, height: size?.height, sx: 1, sy: 1 };
  const stackAt = event => {
    const now = surface.getTransform();
    if (!now?.scale || !size?.width || hidden) return [];
    return regionsAt(regions, screenToFrame(local(event), SHOWN_FRAME, now), size, LEAST_TARGET / now.scale).map(index => regions[index].id);
  };

  // A click, at a place or on a label (its region). body: on the selected region, maybe next to it when it's tiny
  const click = (event, { label, body = false } = {}) => {
    if (!ready) return false;
    const stack = label !== undefined ? [label] : stackAt(event);
    const last = last_click.current;
    const same_place = !!last && Math.hypot(event.clientX - last.x, event.clientY - last.y) <= SAME_PLACE;
    const twice = same_place && event.timeStamp - last.time < DOUBLE_CLICK_MS;
    last_click.current = { x: event.clientX, y: event.clientY, time: event.timeStamp, before: selected };
    if (event.shiftKey && onToggle && stack.length) {
      onToggle(stack[0]);
      return true;
    }
    if (twice && onEdit && stack.length) {
      // of the one that was selected, if the first of the two clicks went to the next one of the stack
      const id = [last.before, selected].find(value => stack.includes(value)) ?? stack[0];
      last_click.current = null;
      if (id !== selected) onSelect?.(id);
      onEdit(id);
      return true;
    }
    if (!stack.length) {
      if (selected === null || body) return body;
      onSelect?.(null);
      return true;
    }
    const next = nextInStack(stack, selected, same_place);
    if (next !== selected) onSelect?.(next);
    return true;
  };
  useImperativeHandle(ref, () => ({ click: event => click(event) }));

  const begin = (event, next) => {
    // the app's field saves what was typed, as when people click elsewhere. And the keys are the viewer's, not a button's
    const focused = document.activeElement;
    const typing = inField(focused);
    if (focused && !focused.contains(root.current)) focused.blur?.();
    if (event.pointerType !== 'mouse' || event.button !== 1) event.preventDefault();
    event.stopPropagation();
    // the moves and the release come here, wherever the pointer goes
    try {
      root.current?.setPointerCapture?.(event.pointerId);
    } catch {
      // it's already up
    }
    setHovered(null);
    setCoarse(event.pointerType === 'touch');
    setDrag({ ...next, typing, pointer: event.pointerId, touch: event.pointerType === 'touch' });
  };
  // `at`: where it was pressed, if that's before
  const beginEdit = (event, { at = event, ...edit }) => {
    onDragStart?.();
    begin(event, { ...startDrag(edit, local(at), surface.getTransform()), straight: event.shiftKey, alt: event.altKey });
  };
  const beginPan = (event, details) => begin(event, { kind: 'pan', last: { x: event.clientX, y: event.clientY }, start: { x: event.clientX, y: event.clientY }, moved: false, ...details });

  const labelOf = event => {
    const id = event.target instanceof Element ? event.target.closest('.qiv-outline-label')?.dataset.region : undefined;
    return id === undefined ? undefined : regions.find(region => String(region.id) === id)?.id;
  };
  const beginDraw = (event, details) => beginEdit(event, { kind: 'draw', frame: shown_frame, label: labelOf(event), ...details });
  const beginChange = (event, region, handle, details) => {
    const { x, y, w, h } = rectOf(region);
    beginEdit(event, { kind: handle ? 'resize' : 'move', id: region.id, handle, frame: regionFrame(region, size), original: { x, y, w, h }, ...details });
  };

  // Presses the picture must not get: Space or the middle button pan over anything, Ctrl draws one region wherever it starts, two fingers
  // pinch what one was drawing or moving. Before anything else gets them
  const onPress = event => {
    // the app's panel is often where the next region is: a click is for it, a drag draws (onMove)
    on_panel.current = drawing && ready && event.button === 0 && event.pointerType !== 'touch' && event.target instanceof Element && !!event.target.closest('.qiv-edit-panel')
      && !inField(event.target) ? { clientX: event.clientX, clientY: event.clientY, pointerId: event.pointerId } : null;
    if (isPanel(event, root.current) || !ready || (event.target.closest('button') && labelOf(event) === undefined)) return;
    if (event.pointerType === 'touch') {
      fingers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
      if (fingers.current.size >= 2 && (drawing || drag_ref.current)) {
        setDrag(null);
        pinch.current = null;
        begin(event, { kind: 'pinch' });
        return;
      }
    }
    // the second click of two, on anything
    if (drag_ref.current?.clicks && event.button === 0) return begin(event, { ...drag_ref.current, pressed: { clientX: event.clientX, clientY: event.clientY } });
    if (event.button === 1 || (event.button === 0 && holding.space)) return beginPan(event, { returns: drag_ref.current });
    if (event.button === 0 && !drawing && onCreate && (event.metaKey || (event.ctrlKey && !isMac))) beginDraw(event, { once: true });
  };

  const onDown = event => {
    // React's events also come from what the app's panel opens elsewhere
    if (event.button !== 0 || !ready || isPanel(event, root.current)) return;
    const label = labelOf(event);
    if (drawing) return beginDraw(event);
    if (label === undefined) return;
    const region = regions.find(r => r.id === label);
    // by the label of the selected region: it moves. By another one: like the picture under it. A finger scrolls the page
    if (label === selected && canEdit?.(region)) return beginChange(event, region, null, { label });
    // ...nor does it get in the way of the selected region, under it
    const at = local(event);
    if (editable && inView({ left: at.x - active_box.left, top: at.y - active_box.top, width: 0.1, height: 0.1 }, active_box)) return beginChange(event, active, null, { label });
    beginPan(event, { label });
  };

  const onMove = event => {
    if (fingers.current.has(event.pointerId)) fingers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const pressed = on_panel.current ?? (drag_ref.current?.clicks ? drag_ref.current.pressed : null);
    // a drag, from the panel or after a click: it draws from where it was pressed. What the click started was a click like another
    if (pressed && Math.hypot(event.clientX - pressed.clientX, event.clientY - pressed.clientY) >= SAME_PLACE) {
      if (event.buttons & 1) beginEdit(event, { kind: 'draw', frame: shown_frame, at: pressed });
      on_panel.current = null;
    }
    const current = drag_ref.current;
    if (!current) return point(event);
    pointer.current = { x: event.clientX, y: event.clientY };
    if (current.kind === 'pinch') return movePinch();
    if (event.pointerId !== current.pointer) return;
    if (current.kind === 'pan') {
      const moved = current.moved || Math.hypot(event.clientX - current.start.x, event.clientY - current.start.y) >= SAME_PLACE;
      if (moved && !current.touch) surface.panBy(event.clientX - current.last.x, event.clientY - current.last.y);
      drag_ref.current = { ...current, moved, last: moved ? { x: event.clientX, y: event.clientY } : current.last };
      if (moved !== current.moved) setDragState(drag_ref.current);
      return;
    }
    setDrag({ ...dragTo(current, local(event), surface.getTransform(), { carry: holding.space }), straight: event.shiftKey, alt: event.altKey });
  };
  const movePinch = () => {
    const [a, b] = [...fingers.current.values()];
    if (!b) return;
    const now = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), notch: pinch.current?.notch ?? 1 };
    const before = pinch.current;
    pinch.current = now;
    if (!before) return;
    surface.panBy(now.x - before.x, now.y - before.y);
    const factor = now.distance / before.distance;
    if (surface.pinch) return surface.pinch(now.x, now.y, factor);
    now.notch *= factor;
    while (now.notch >= PINCH_NOTCH || now.notch <= 1 / PINCH_NOTCH) {
      const closer = now.notch > 1;
      surface.zoomAt(now.x, now.y, closer ? 1 : -1);
      now.notch *= closer ? 1 / PINCH_NOTCH : PINCH_NOTCH;
    }
  };
  // Nothing dragged: which region the pointer is on
  const point = event => {
    const over = root.current?.parentElement?.contains(event.target) && !isPanel(event, root.current);
    pointer.current = over && event.pointerType !== 'touch' ? { x: event.clientX, y: event.clientY } : null;
    if (event.pointerType === 'touch' || (event.buttons && !drawing)) return;
    setHovered(over ? labelOf(event) ?? stackAt(event)[0] ?? null : null);
  };

  const onUp = event => {
    fingers.current.delete(event.pointerId);
    on_panel.current = null;
    const current = drag_ref.current;
    if (!current) return;
    if (current.kind === 'pinch') {
      if (fingers.current.size === 0) setDrag(null);
      return;
    }
    if (event.pointerId !== current.pointer) return;
    try {
      root.current?.releasePointerCapture?.(event.pointerId);
    } catch {
      // it's gone
    }
    if (current.kind === 'pan') {
      // what was drawn with two clicks goes on
      setDrag(current.returns?.clicks ? current.returns : null);
      if (!current.moved && event.button === 0 && !holding.space) click(event, { label: current.label });
      return;
    }
    const now = surface.getTransform();
    const rect = dragRect(current, now);
    const on_screen = rect && now ? rectToScreen(rect, current.frame, now) : null;
    if (current.kind === 'draw') {
      const large = !!on_screen && on_screen.width >= MIN_DRAWN && on_screen.height >= MIN_DRAWN;
      if (current.moved && large) return create(rect);
      // two clicks: the second one is too near, it doesn't end it
      if (current.clicks) return setDrag({ ...current, pressed: null });
      setDrag(null);
      if (current.moved) return;
      const stack = current.label !== undefined ? [current.label] : stackAt(event);
      click(event, { label: current.label });
      // a click where there's nothing: the first of two, unless it was to leave a field
      if (!stack.length && drawing && !current.touch && !current.typing) setDrag({ ...current, clicks: true });
      return;
    }
    setDrag(null);
    if (!current.moved) return click(event, { label: current.label, body: current.kind === 'move' });
    const region = regions.find(r => r.id === current.id);
    if (!region || !rect || sameRect(rect, current.original)) return;
    if (current.kind === 'move' && current.alt && onDuplicate) return void onDuplicate(region.id, rect);
    hold(region, rect);
    onChange?.(region.id, rect, { reason: current.kind });
  };
  const create = rect => {
    setDrag(null);
    learnt();
    const id = onCreate?.({ ...rect, imageWidth: size.width, imageHeight: size.height });
    setDrawn({ id: id ?? null, rect });
  };
  const onCancel = event => {
    fingers.current.delete(event.pointerId);
    if (drag_ref.current?.pointer === event.pointerId || fingers.current.size === 0) setDrag(null);
  };

  // Keys held: they change a drag at once, without waiting for the pointer to move
  const onKey = event => {
    const down = event.type === 'keydown';
    const current = drag_ref.current;
    const edits = !!current && current.kind !== 'pan' && current.kind !== 'pinch';
    if (down && event.key === 'Escape' && edits) {
      event.preventDefault();
      event.stopPropagation();
      setDrag(null);
      return;
    }
    if (event.key === 'Shift' || event.key === 'Alt') {
      if (!edits) return;
      // Alt opens the menus of some browsers
      event.preventDefault();
      setDrag({ ...current, straight: event.shiftKey, alt: event.altKey });
      return;
    }
    const over = !!pointer.current;
    if (event.key === 'Control' || event.key === 'Meta') {
      const draw = down && over && !drawing && !!onCreate && (event.key === 'Meta' || !isMac);
      if (draw !== holding.draw) setHolding({ ...holding, draw });
      return;
    }
    if (event.key !== ' ' && event.code !== 'Space') return;
    if (!down) {
      if (holding.space) {
        event.preventDefault();
        setHolding({ ...holding, space: false });
      }
      return;
    }
    if (current ? !edits && current.kind !== 'pan' : !panWithSpace || !over) return;
    if (!current && (inField(event.target) || (event.target instanceof Element && event.target.closest('button, a, summary, [role="button"]')))) return;
    // the page doesn't scroll, the player doesn't play
    event.preventDefault();
    event.stopPropagation();
    if (!holding.space) setHolding({ ...holding, space: true });
  };
  const onBlur = () => setHolding({ space: false, draw: false });

  const events = useRef({});
  useLayoutEffect(() => {
    events.current = { onPress, onMove, onUp, onCancel, onKey, onBlur };
  });
  useEffect(() => {
    const over = root.current?.parentElement;
    if (!over) return undefined;
    const call = name => event => events.current[name](event);
    const listeners = [
      [over, 'pointerdown', call('onPress'), true],
      [window, 'pointermove', call('onMove'), true], [window, 'pointerup', call('onUp'), true], [window, 'pointercancel', call('onCancel'), true],
      [window, 'keydown', call('onKey'), true], [window, 'keyup', call('onKey'), true], [window, 'blur', call('onBlur'), false],
      [over, 'pointerleave', () => { pointer.current = null; if (!drag_ref.current) setHovered(null); }, false],
      // the middle button doesn't start the browser's scrolling
      [over, 'mousedown', event => { if (event.button === 1) event.preventDefault(); }, false],
    ];
    for (const [target, type, listener, capture] of listeners) target.addEventListener(type, listener, { capture });
    return () => { for (const [target, type, listener, capture] of listeners) target.removeEventListener(type, listener, { capture }); };
    // oxlint-disable-next-line react/exhaustive-deps -- once
  }, []);

  // The wheel zooms here too (a native listener: React's are passive, and the page would scroll), as often as on the picture
  const last_wheel = useRef(0);
  useEffect(() => {
    const element = root.current;
    const onWheel = event => {
      if (event.target.closest?.('.qiv-edit-panel')) return;
      // with Shift, browsers scroll sideways
      const delta = event.deltaY || event.deltaX;
      event.preventDefault();
      if (!delta || event.timeStamp - last_wheel.current < 40) return;
      last_wheel.current = event.timeStamp;
      surface.zoomAt(event.clientX, event.clientY, delta < 0 ? 1 : -1);
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => element.removeEventListener('wheel', onWheel);
  }, [surface]);

  // Near the edges, the picture pans under what's dragged
  const edits = !!drag && drag.kind !== 'pan' && drag.kind !== 'pinch';
  const pans = edits && drag.moved;
  const panAtEdges = useEffectEvent(() => {
    const now = surface.getTransform();
    const current = drag_ref.current;
    if (!now || !current?.at || !pane.width || holding.space) return;
    // between two clicks, people may go to the toolbar
    if (current.clicks && !inView({ left: current.at.x, top: current.at.y, width: 0.1, height: 0.1 }, pane)) return;
    const { dx, dy } = roomToPan(edgePan(current.at, current.from_screen, pane), now, size, pane);
    if (Math.abs(dx) > 0.5 || Math.abs(dy) > 0.5) surface.panBy(dx, dy);
  });
  useEffect(() => {
    if (!pans) return undefined;
    let frame = requestAnimationFrame(function step() {
      panAtEdges();
      frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [pans]);

  // Drawing stopped while two clicks were drawing one
  if (drag?.clicks && !drawing) setDragState(null);
  useEffect(() => {
    if (drag_ref.current?.clicks && !drawing) drag_ref.current = null;
  }, [drawing]);

  // The picture says it can be clicked where there's a region
  const pointed_id = drag || hidden ? null : hovered ?? pointed_by_app;
  const cursor = !drag && !drawing && !hidden && hovered !== null;
  useEffect(() => {
    const over = root.current?.parentElement;
    if (!over || !cursor) return undefined;
    over.setAttribute('data-over-region', '');
    return () => over.removeAttribute('data-over-region');
  }, [cursor]);

  const rectOf = region => {
    if (drag?.id === region.id && ready) return dragRect(drag, transform) ?? region;
    if (draft?.id === region.id) return draft.rect;
    return held?.id === region.id ? held.rect : region;
  };
  // the one just drawn, until the app has it
  const new_region = drawn && drawn.id !== null ? regions.find(region => region.id === drawn.id) : undefined;
  const waits = useDrawnWaits(drawn, !!new_region);
  if (new_region && new_region.id === selected) setDrawn(null);
  if (!ready) return <div ref={root} className="qiv-editor" data-testid="qiv-region-editor" />;

  const boxOf = (region, rect = rectOf(region)) => rectToScreen(rect, regionFrame(region, size), transform);
  const active = regions.find(region => region.id === selected && placeable(region)) ?? null;
  const pointed = pointed_id !== null && pointed_id !== selected ? regions.find(region => region.id === pointed_id && placeable(region)) ?? null : null;
  const copying = drag?.kind === 'move' && drag.alt && !!onDuplicate;
  const active_box = active ? boxOf(active) : null;
  // the original stays while its copy is dragged
  const stays = copying && active ? boxOf(active, drag.original) : null;
  const editable = !!active && !hidden && !!canEdit?.(active);
  const layout = active && (editable || renderSelected) ? handleLayout(active_box, pane, { coarse, drawing }) : null;
  const pad = layout ? active_box.top - layout.frame.top : 0;

  const drawn_rect = drag?.kind === 'draw' && drag.moved ? dragRect(drag, transform) : null;
  const new_rect = drawn_rect ?? (waits && !drag ? drawn.rect : null);
  const new_box = new_rect ? rectToScreen(new_rect, shown_frame, transform) : null;

  const changing = edits && drag.moved && drag.kind !== 'draw' && active;
  const badge_box = drawn_rect ? new_box : changing ? active_box : null;
  const badge_rect = drawn_rect ?? (changing ? rectOf(active) : null);
  const mode = drag?.kind === 'pan' || holding.space ? 'pan' : drawing || holding.draw || drag?.kind === 'draw' ? 'draw' : null;
  const drag_cursor = drag?.kind === 'resize' ? handleCursor(flippedHandle(drag, transform)) : drag?.kind === 'move' ? (copying ? 'copy' : 'move')
    : mode === 'pan' && !(drag?.kind === 'draw') ? (drag?.kind === 'pan' ? 'grabbing' : 'grab') : undefined;
  const said = active ? sayRegion(active) : new_region ? `Drawn: ${sayRegion(new_region)}` : '';
  const pick = id => onSelect?.(id);

  return <div
    ref={root}
    className={`qiv-editor ${drawing ? 'qiv-editor-drawing' : ''} ${mode || drag ? 'qiv-editor-on' : ''} ${coarse ? 'qiv-coarse' : ''}`}
    style={{ cursor: drag_cursor }}
    data-dragging={drag?.kind}
    data-corner={(editable && layout.handles.some(({ x, y }) => inCorner(x, y, pane))) || undefined}
    onPointerDown={onDown}
    data-testid="qiv-region-editor"
  >
    {!hidden && <Outlines surface={surface} regions={regions} width={size.width} height={size.height} except={active ? selected : undefined} dimmed={!!active} />}
    {pointed && <Standing box={boxOf(pointed)} region={pointed} state="qiv-outline-hovered" className={drawing ? 'qiv-while-drawing' : ''} />}
    {!hidden && <Labels
      regions={regions} size={size} transform={transform} pane={pane} except={drag?.id} selected={selected} pointed={pointed?.id ?? null}
      active_box={drag?.id === undefined ? active_box : null} layout={editable ? layout : null} pad={pad} onPick={pick}
    />}
    {pointed && !drawing && hovered === pointed.id && (pointed.layer || pointed.description) && <Tip region={pointed} box={boxOf(pointed)} />}
    {stays && <Standing box={stays} region={active} state="" />}
    {active && (!hidden || changing) && <Standing box={active_box} region={active} state="qiv-outline-active" />}
    {new_box && <Standing box={new_box} color={drawingLabel?.color} state="qiv-outline-active" className="qiv-edit-drawn" />}
    {editable && <div className="qiv-edit-parts">
      {!drawing && <div
        className="qiv-edit-body"
        style={layout.body}
        title={`${regionName(active)}: drag to move (arrows: 1 pixel, Shift+arrows: 10), Alt+drag to copy, a side or a corner to resize`}
        onPointerDown={event => { if (event.button === 0) beginChange(event, active); }}
      />}
      {layout.sides.map(({ handle, ...box }) => <span
        key={`side-${handle}`} className="qiv-edit-side" data-side={handle} style={{ ...box, cursor: handleCursor(handle) }}
        onPointerDown={event => { if (event.button === 0) beginChange(event, active, handle); }}
      />)}
      {layout.handles.map(({ handle, x, y }) => <span
        key={handle} className="qiv-edit-handle" data-handle={handle}
        style={{ left: x - layout.grab / 2, top: y - layout.grab / 2, width: layout.grab, height: layout.grab, cursor: handleCursor(handle), color: active.color ?? ACCENT }}
        onPointerDown={event => { if (event.button === 0) beginChange(event, active, handle); }}
      />)}
    </div>}
    {drawing && (!drag || drag.kind === 'draw') && !holding.space && <Guides
      surface={surface} size={size} chip={drag?.moved ? null : drawingLabel}
      start={() => pointer.current ? local({ clientX: pointer.current.x, clientY: pointer.current.y }) : null}
    />}
    {drawn_rect && drawingLabel?.text && <span className="qiv-outline-label qiv-active qiv-edit-next-label" style={{ left: Math.max(0, new_box.left), top: Math.max(0, new_box.top - 18), borderLeftColor: drawingLabel.color ?? ACCENT }}>{drawingLabel.text}</span>}
    {badge_box && badge_rect && <output className="qiv-edit-size" style={badgePlace(badge_box, pane)}>
      {describeRect(badge_rect)}
    </output>}
    {active && renderSelected && <Panel region={active} render={renderSelected} box={active_box} pane={pane} pad={pad} hidden={edits && (drag.moved || !!drag.clicks)} />}
    {drawing && hint.needed && !coarse && !drag?.moved && <div className="qiv-edit-hint" aria-hidden="true">
      {drag?.clicks ? 'Click again to end it · Esc drops it' : <>Drag to draw, or click twice · <kbd>Shift</kbd> square · <kbd>Space</kbd> moves · <kbd>Esc</kbd> stops</>}
    </div>}
    <div className="qiv-edit-said" aria-live="polite">{said}</div>
  </div>;
};

// Whether what was drawn still waits for the app's region: not for long, it may have refused it
const useDrawnWaits = (drawn, arrived) => {
  const [late, setLate] = useState(null);
  useEffect(() => {
    if (!drawn) return undefined;
    const timer = setTimeout(() => setLate(drawn), drawn.id === null ? 0 : 400);
    return () => clearTimeout(timer);
  }, [drawn]);
  return !!drawn && !arrived && late !== drawn && drawn.id !== null;
};

// Its size, under what's drawn or changed, inside the pane
const badgePlace = (box, pane) => {
  const below = box.top + box.height + 8;
  return {
    left: Math.max(2, Math.min(box.left, (pane.width || Infinity) - 150)),
    top: Math.max(2, below + 20 <= (pane.height || Infinity) ? below : Math.min(box.top + box.height, pane.height) - 24),
  };
};

const labelProps = region => ({
  id: region.id, name: regionName(region), color: region.color ?? ACCENT, muted: !region.label, described: !!region.description, ticked: !!region.ticked, readOnly: !!region.readOnly,
});
const Labels = memo(({ regions, size, transform, pane, except, selected, pointed, active_box, layout, pad, onPick }) => {
  const boxes = regions.filter(region => region.id !== except && placeable(region))
    .map(region => ({ region, box: region.id === selected && active_box ? active_box : rectToScreen(region, regionFrame(region, size), transform) }));
  const taken = layout ? layout.handles.map(({ x, y }) => ({ left: x - 5, top: y - 5, width: 10, height: 10 })) : [];
  const shown = labelsShown(boxes, pane, { first: [selected, pointed].filter(id => id !== null), taken, margin: region => region.id === selected ? pad + 6 : 1 });
  return shown.map(({ region, left, top }) => <Label key={region.id} {...labelProps(region)} left={left} top={top} active={region.id === selected} onPick={onPick} />);
});
Labels.displayName = 'Labels';

// Whose region it is and what's said of it, at the pointer's region
const Tip = ({ region, box }) => {
  const tip = useRef(null);
  const [sizes, setSizes] = useState(null);
  // before it's painted: what it says changes with the region
  useLayoutEffect(() => {
    const { offsetWidth: width, offsetHeight: height, parentElement: { clientWidth, clientHeight } } = tip.current;
    if (![width, height, clientWidth, clientHeight].every((value, i) => value === sizes?.[i])) setSizes([width, height, clientWidth, clientHeight]);
  }, [region, sizes]);
  const [width, height, pane_width, pane_height] = sizes ?? [0, 0, 0, 0];
  return <div ref={tip} className="qiv-outline-tip" style={tipPlace(region, box, { width, height }, { width: pane_width, height: pane_height })}>
    {region.layer && <div className="qiv-muted">{region.layer.label}{region.layer.owner && ` · ${region.layer.owner}`}</div>}
    {region.description && <div className="qiv-outline-description">{region.description}</div>}
  </div>;
};
