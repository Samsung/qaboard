// Editable regions, over the first image: draw a rectangle by dragging (in drawing mode), select one (a click on it,
// see ImageViewer's clicks), move it by dragging it, resize it by its 8 handles. Arrows, Delete and Esc are handled
// with the viewer's other keys (ImageViewer.jsx). The geometry is in regionEditing.js.
//
// Over the image, only what's being edited takes the pointer: the selected region and its handles, and the labels.
// Elsewhere, drags pan the image and the wheel zooms, as usual: what's under the editor handles them. While drawing, a drag draws wherever it starts: on the
// selected region and on labels too (objects people mark overlap).
import { useEffect, useEffectEvent, useImperativeHandle, useRef, useState } from 'react';

import { isDark } from './layers';
import {
  HANDLES, MIN_DRAG, describeRect, handleCursor, moveRect, rectFromDrag, rectToScreen, regionAt, regionFrame, resizeRect,
  sameRect, screenDelta, screenToFrame,
} from './regionEditing';

// Labels of every region while they're few and large enough on screen, else of the selected one
const MAX_LABELED = 25;
const MIN_LABELED_WIDTH = 28;
const LABEL_ROOM = 48;

// Where the picture is drawn, as users zoom and pan: { origin, scale }
const useTransform = surface => {
  const [transform, setTransform] = useState(null);
  useEffect(() => {
    const update = () => {
      const next = surface.getTransform();
      setTransform(previous => previous && next && previous.scale === next.scale && previous.origin.x === next.origin.x && previous.origin.y === next.origin.y ? previous : next);
    };
    update();
    return surface.subscribe(update);
  }, [surface]);
  return transform;
};

// The region under the pointer, wherever it is over the picture: the editor lets it through to what's under it
const useHovered = (root, regions, size, surface) => {
  const [hovered, setHovered] = useState(null);
  const find = useEffectEvent(event => {
    const transform = surface.getTransform();
    const rect = root.current?.getBoundingClientRect();
    if (!transform?.scale || !rect) return null;
    const index = regionAt(regions, screenToFrame({ x: event.clientX - rect.left, y: event.clientY - rect.top }, { sx: 1, sy: 1 }, transform), size);
    return index === null ? null : regions[index].id;
  });
  useEffect(() => {
    const element = root.current?.parentElement;
    if (!element) return undefined;
    const onMove = event => setHovered(find(event));
    const onLeave = () => setHovered(null);
    element.addEventListener('pointermove', onMove);
    element.addEventListener('pointerleave', onLeave);
    return () => {
      element.removeEventListener('pointermove', onMove);
      element.removeEventListener('pointerleave', onLeave);
    };
  }, [root]);
  return hovered;
};

// surface: the picture, see surface.js. It's a new one only when the picture is another viewer's.
// The editor covers its parent element, which gets the pointer's events of the picture: so the parent must be what holds the picture.
// ref: { click(event) => bool }: people clicked the picture (not dragged). The viewer calls it from its own handler: true when the
// click selected or unselected a region, so that the viewer does nothing else with it.
// regions: [{ id, x, y, w, h, label?, description?, layer?: { label, owner? }, color?, imageWidth?, imageHeight?, readOnly? }]
// selected: the id of the selected region, or null. draft: { id, rect } shown instead of the region's rectangle (e.g.
// moved with the arrows, not saved yet). size: the image shown ({ width, height }).
// canEdit(region): whether users can move and resize it. onDragStart(): a drag starts (the viewer saves a pending nudge
// first, else it would overwrite the drag's change once its timer fires). onCreate({ x, y, w, h, imageWidth, imageHeight }) in the pixels of
// the image shown; onChange(id, { x, y, w, h }, { reason: 'move' | 'resize' }) in the region's own pixels.
export const RegionEditor = ({ ref, surface, regions, selected, draft, size, drawing, canEdit, onSelect, onCreate, onChange, onDragStart }) => {
  const transform = useTransform(surface);
  const root = useRef(null);
  // what users drag: { kind: 'draw' | 'move' | 'resize', id?, handle?, frame, original?, start?, client: {x, y}, moved, rect }
  const [drag, setDrag] = useState(null);

  const local = event => {
    const rect = root.current.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  };

  // The wheel zooms here too (a native listener: React's are passive, and the page would scroll)
  const placed = transform !== null;
  useEffect(() => {
    const element = root.current;
    if (!element) return;
    const onWheel = event => {
      if (event.ctrlKey && !event.deltaY) return;
      event.preventDefault();
      surface.zoomAt(event.clientX, event.clientY, event.deltaY < 0 ? 1 : -1);
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => element.removeEventListener('wheel', onWheel);
    // oxlint-disable-next-line react/exhaustive-deps -- again once the image is placed: the element may be new
  }, [surface, placed]);

  const hovered = useHovered(root, regions, size, surface);
  useImperativeHandle(ref, () => ({
    click: event => {
      const placed_now = surface.getTransform();
      if (!placed_now?.scale || !size?.width || !regions.length) return false;
      const index = regionAt(regions, screenToFrame(local(event), { sx: 1, sy: 1 }, placed_now), size);
      if (index === null && selected == null) return false;
      onSelect?.(index === null ? null : regions[index].id);
      return true;
    },
  }));

  // Esc while dragging puts it back, before the viewer's Esc (stop drawing, unselect)
  const dragging = !!drag;
  useEffect(() => {
    if (!dragging) return;
    const onKeyDown = event => {
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      setDrag(null);
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [dragging]);

  if (!transform?.scale || !size?.width) return <div ref={root} className="qiv-editor" data-testid="qiv-region-editor" />;

  const shown_frame = { width: size.width, height: size.height, sx: 1, sy: 1 };
  const capture = event => {
    event.preventDefault();
    event.stopPropagation();
    // the moves and the release come here, wherever the pointer goes
    root.current?.setPointerCapture?.(event.pointerId);
  };

  const startDraw = event => {
    if (!drawing || event.button !== 0) return;
    capture(event);
    onDragStart?.();
    const start = screenToFrame(local(event), shown_frame, transform);
    setDrag({ kind: 'draw', frame: shown_frame, start, client: { x: event.clientX, y: event.clientY }, moved: false, rect: null });
  };
  const startEdit = (event, region, handle = null) => {
    if (event.button !== 0) return;
    capture(event);
    const frame = regionFrame(region, size);
    const original = { x: region.x, y: region.y, w: region.w, h: region.h };
    const current = draft?.id === region.id ? draft.rect : original;
    onDragStart?.();
    setDrag({ kind: handle ? 'resize' : 'move', id: region.id, handle, frame, original: current, client: { x: event.clientX, y: event.clientY }, moved: false, rect: current });
  };
  const onPointerMove = event => {
    if (!drag) return;
    const dx = event.clientX - drag.client.x;
    const dy = event.clientY - drag.client.y;
    const moved = drag.moved || Math.hypot(dx, dy) >= MIN_DRAG;
    if (!moved) return;
    let rect;
    if (drag.kind === 'draw') {
      rect = rectFromDrag(drag.start, screenToFrame(local(event), drag.frame, transform), drag.frame);
    } else {
      const delta = screenDelta(dx, dy, drag.frame, transform);
      rect = drag.kind === 'move'
        ? moveRect(drag.original, delta.dx, delta.dy, drag.frame)
        : resizeRect(drag.original, drag.handle, delta.dx, delta.dy, drag.frame);
    }
    setDrag({ ...drag, moved, rect });
  };
  const onPointerUp = event => {
    if (!drag) return;
    root.current?.releasePointerCapture?.(event.pointerId);
    const done = drag;
    setDrag(null);
    if (done.kind === 'draw') {
      if (done.moved && done.rect) return onCreate?.({ ...done.rect, imageWidth: size.width, imageHeight: size.height });
      // a click while drawing: selects the region there, if any
      const point = screenToFrame(local(event), shown_frame, transform);
      const index = regionAt(regions, point, size);
      return onSelect?.(index === null ? null : regions[index].id);
    }
    if (done.moved && done.rect && !sameRect(done.rect, done.original)) onChange?.(done.id, done.rect, { reason: done.kind });
  };
  const onPointerCancel = () => setDrag(null);

  const rectOf = region => drag?.id === region.id && drag.rect ? drag.rect : draft?.id === region.id ? draft.rect : region;
  const boxes = regions.flatMap(region => {
    if (![region.x, region.y, region.w, region.h].every(Number.isFinite)) return [];
    const frame = regionFrame(region, size);
    return [{ region, frame, screen: rectToScreen(rectOf(region), frame, transform) }];
  });
  const all_labels = boxes.length <= MAX_LABELED;
  // the selected one on top
  const ordered = [...boxes].sort((a, b) => (a.region.id === selected) - (b.region.id === selected));
  const active = ordered.find(box => box.region.id === selected) ?? null;
  const editable = active && canEdit(active.region);
  const pointed = !drag && !drawing ? boxes.find(box => box.region.id === hovered) : null;
  const drawn = drag?.kind === 'draw' && drag.rect ? rectToScreen(drag.rect, shown_frame, transform) : null;
  // what's being changed, in pixels
  const shown_rect = drag?.rect ?? (active ? rectOf(active.region) : null);
  const badge_at = drawn ?? (drag && active ? active.screen : null);

  return <div
    ref={root}
    className={`qiv-editor ${drawing ? 'qiv-editor-drawing' : ''} ${selected !== null && selected !== undefined ? 'qiv-editor-focus' : ''}`}
    onPointerDown={startDraw}
    onPointerMove={onPointerMove}
    onPointerUp={onPointerUp}
    onPointerCancel={onPointerCancel}
    data-testid="qiv-region-editor"
  >
    <svg width="100%" height="100%" aria-hidden="true">
      {ordered.map(({ region, screen }) => {
        const color = region.color ?? 'var(--qiv-accent)';
        const state = region.id === selected ? 'qiv-outline-active' : '';
        return <g key={region.id} className={`qiv-outline ${state} ${region.readOnly ? 'qiv-outline-readonly' : ''} ${isDark(color) ? 'qiv-outline-dark' : ''}`}>
          <rect className="qiv-outline-halo" x={screen.left} y={screen.top} width={screen.width} height={screen.height} />
          <rect className="qiv-outline-line" x={screen.left} y={screen.top} width={screen.width} height={screen.height} style={{ stroke: color, fill: color }} />
        </g>;
      })}
      {drawn && <rect className="qiv-edit-drawn" x={drawn.left} y={drawn.top} width={drawn.width} height={drawn.height} />}
    </svg>
    {ordered.filter(({ region, screen }) => region.id === selected || (all_labels && screen.width >= MIN_LABELED_WIDTH)).map(({ region, screen }) => {
      const top = screen.top >= LABEL_ROOM ? screen.top - 18 : Math.max(0, screen.top + screen.height - 18);
      const name = region.label || (region.readOnly ? 'Region' : 'No label');
      return <button
        key={region.id}
        type="button"
        tabIndex={-1}
        className={`qiv-outline-label ${region.id === selected ? 'qiv-active' : ''} ${region.label ? '' : 'qiv-muted-label'} ${region.description ? 'qiv-described' : ''}`}
        style={{ left: Math.max(0, screen.left), top, borderLeftColor: region.color ?? 'var(--qiv-accent)' }}
        title={`${name}${region.readOnly ? ' (read-only)' : ''}`}
        onPointerDown={event => { if (!drawing) event.stopPropagation(); }}
        onClick={() => onSelect?.(region.id)}
      >{name}</button>;
    })}
    {pointed && <>
      <svg width="100%" height="100%" className="qiv-outlines-hovered" aria-hidden="true">
        <rect className="qiv-outline-halo qiv-outline-hovered" x={pointed.screen.left} y={pointed.screen.top} width={pointed.screen.width} height={pointed.screen.height} />
        <rect className="qiv-outline-line qiv-outline-hovered" x={pointed.screen.left} y={pointed.screen.top} width={pointed.screen.width} height={pointed.screen.height} style={{ stroke: pointed.region.color, fill: pointed.region.color }} />
      </svg>
      {pointed.region.id !== selected && (pointed.region.layer || pointed.region.description) && <div className="qiv-outline-tip" style={{ left: `max(0px, min(${pointed.screen.left}px, 100% - 288px))`, top: `min(${pointed.screen.top + 4}px, 100% - 60px)` }}>
        {pointed.region.layer && <div className="qiv-muted">{pointed.region.layer.label}{pointed.region.layer.owner && ` · ${pointed.region.layer.owner}`}</div>}
        {pointed.region.description && <div className="qiv-outline-description">{pointed.region.description}</div>}
      </div>}
    </>}
    {editable && !drawing && <div
      className="qiv-edit-body"
      style={{ left: active.screen.left, top: active.screen.top, width: active.screen.width, height: active.screen.height }}
      title="Drag to move (arrows: 1 pixel, Shift+arrows: 10), drag a handle to resize, Delete to delete, Esc to unselect"
      onPointerDown={event => startEdit(event, active.region)}
    >
      {HANDLES.map(handle => <span
        key={handle}
        className={`qiv-edit-handle qiv-edit-handle-${handle}`}
        style={{ cursor: handleCursor(handle) }}
        data-handle={handle}
        onPointerDown={event => startEdit(event, active.region, handle)}
      />)}
    </div>}
    {badge_at && shown_rect && <output className="qiv-edit-size" style={{ left: Math.max(0, badge_at.left), top: badge_at.top + badge_at.height + 4 }}>
      {describeRect(shown_rect)}
    </output>}
  </div>;
};
