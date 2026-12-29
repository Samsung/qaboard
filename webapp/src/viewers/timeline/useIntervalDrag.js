// Drags of intervals, on the track or over a waveform: draw, move, trim, copy. One at a time for a viewer, so that what's
// dragged on one shows on the other.
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { MIN_DRAG, SNAP_DISTANCE, drawInterval, edgeSpeed, moveBoundary, moveInterval, resizeInterval, sameInterval, snapPoints, touching } from './intervals';

// kind: 'draw', 'move', 'copy', 'start' or 'end' (an end of the interval), or null for a press that can only be a click.
// what: useTimeRegions's result. axis: { element (whose width is the window shown), shown: { start, end }, duration, time (the playhead),
// frames, onPan(seconds): the window moves by that much }
// onClick(event, { region, time, kind }): it didn't move.
// Returns [drag, startDrag(event, kind, region)], drag: { kind, id, start, end, point, moved, also } or null.
export const useIntervalDrag = (what, axis, onClick) => {
  const [drag, setDrag] = useState(null);
  const latest = useRef({});
  useLayoutEffect(() => { latest.current = { what, axis, onClick }; });
  const stop = useRef(null);
  // the pointer that drags
  const dragging = useRef(null);
  useEffect(() => () => stop.current?.(), []);

  // stable: the bars don't render again for it
  const startDrag = useCallback((event, kind, region = null) => {
    // while it loads, the axis has no times
    if (event.button !== 0 || !(latest.current.axis.duration > 0)) return;
    // another finger, while the first one drags. A primary pointer is the first one: what the last did was lost
    const pointer_id = event.pointerId;
    if (stop.current && pointer_id !== dragging.current && !event.isPrimary) return;
    stop.current?.();
    dragging.current = pointer_id;
    latest.current.what.flush();
    const timeAt = client_x => {
      const { element, shown } = latest.current.axis;
      const rect = element.getBoundingClientRect();
      return shown.start + Math.max(0, Math.min(1, (client_x - rect.left) / (rect.width || 1))) * (shown.end - shown.start);
    };
    const pressed = { x: event.clientX, y: event.clientY, time: timeAt(event.clientX) };
    const original = region && { start: region.start, end: region.end };
    let pointer = pressed, modifiers = event, moved = false, current = null, frame = null;

    const update = () => {
      const { what, axis } = latest.current;
      const { duration, frames, time, shown, element } = axis;
      const limits = { duration, frames };
      const to = timeAt(pointer.x);
      const free = modifiers.ctrlKey || modifiers.metaKey;
      const distance = free ? 0 : SNAP_DISTANCE * (shown.end - shown.start) / (element.getBoundingClientRect().width || 1);
      const snapping = { distance, points: snapPoints(what.regions.filter(({ readOnly }) => !readOnly), { except: kind === 'copy' ? undefined : region?.id, duration, others: [time, what.pending] }) };
      let next, also = null;
      if (kind === 'draw') next = drawInterval(pressed.time, to, limits, snapping);
      else if (kind === 'move' || kind === 'copy') next = moveInterval(original, to - pressed.time, limits, snapping);
      else {
        // where the end was grabbed isn't exactly where it is
        const target = original[kind] + to - pressed.time;
        const other = modifiers.shiftKey ? touching(what.regions, region, kind) : null;
        if (other && what.canEdit(other)) {
          const boundary = moveBoundary(region, other, kind, target, limits, { ...snapping, points: snapping.points.filter(point => Math.abs(point - original[kind]) > 1e-6) });
          next = { ...boundary.intervals[0], point: boundary.point };
          also = { id: other.id, start: boundary.intervals[1].start, end: boundary.intervals[1].end };
        } else next = resizeInterval(original, kind, target, limits, snapping);
      }
      current = { kind, id: region?.id ?? null, start: next.start, end: next.end, point: next.point, also, moved: true };
      setDrag(current);
    };

    // near an end of the window, it goes on
    let last = null;
    const follow = now => {
      const { axis } = latest.current;
      const rect = axis.element.getBoundingClientRect();
      const speed = edgeSpeed(pointer.x, rect.left, rect.right);
      const span = axis.shown.end - axis.shown.start;
      if (speed && last !== null && span < axis.duration) {
        axis.onPan?.(speed * span * Math.min(0.1, (now - last) / 1000));
        update();
      }
      last = now;
      frame = requestAnimationFrame(follow);
    };

    const onMove = event => {
      if (event.pointerId !== pointer_id) return;
      pointer = { x: event.clientX, y: event.clientY };
      modifiers = event;
      if (!moved) {
        if (Math.hypot(pointer.x - pressed.x, pointer.y - pressed.y) < MIN_DRAG) return;
        moved = true;
        if (kind) frame = requestAnimationFrame(follow);
      }
      if (kind) update();
    };
    const finish = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('keyup', onKey, true);
      cancelAnimationFrame(frame);
      stop.current = null;
      setDrag(null);
    };
    const onCancel = event => { if (event.pointerId === pointer_id) finish(); };
    const onUp = event => {
      if (event.pointerId !== pointer_id) return;
      finish();
      const { what, onClick } = latest.current;
      // dragging what isn't selected doesn't move it: it only selects it, like a click
      if (!moved || !kind) return onClick?.(event, { region, time: pressed.time, kind });
      if (!current) return;
      const { start, end, also } = current;
      if (kind === 'draw') what.create({ start, end }, { drawn: true });
      else if (kind === 'copy') what.duplicate(region, { start, end });
      else if (!sameInterval(current, original)) {
        // a region just made gets another id once it's saved
        const id = (what.regions.find(({ id }) => id === region.id) ?? what.regions.find(other => sameInterval(other, original)) ?? region).id;
        what.change(id, { start, end }, { reason: kind === 'move' ? 'move' : 'resize' });
        if (also) what.change(also.id, { start: also.start, end: also.end }, { reason: 'resize' });
      }
    };
    const onKey = event => {
      // Esc puts it back, before the viewer's Esc
      if (event.type === 'keydown' && event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        finish();
      } else if (['Shift', 'Control', 'Meta'].includes(event.key)) {
        modifiers = event;
        if (moved && kind) update();
      }
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('keyup', onKey, true);
    stop.current = finish;
  }, []);

  return [drag, startDrag];
};
