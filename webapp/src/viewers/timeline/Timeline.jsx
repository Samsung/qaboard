// A track of intervals along a time axis: bars with labels, in lanes when they overlap, under a waveform or a video's controls.
// People select, draw, move and trim them (useIntervalDrag.js), what it changes goes through useTimeRegions.js, and the
// geometry is in intervals.js. Standalone: it imports nothing from the app (viewers/__tests__/isolation.test.js). The audio and
// the video viewers have one. On its own: npm start, then /timeline.html (playground.jsx).
import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import './timeline.css';
import { assignLanes, barBox, isTimed } from './intervals';
import { Marks } from './Marks';
import { formatLength, shortRange, shortTime, timeTicks } from './time';

const LANE = 24;
const LANE_TOUCH = 32;
const MAX_LANES = 5;
// narrower bars have their label next to them, when there's room for some letters
const LABEL_INSIDE = 40;
const LABEL_BESIDE = 24;
// what handles take next to a narrow bar
const HANDLES = 8;
// its tick is only in its name when there's no room for it
const TICK = 18;
const DRAWN = Symbol('drawn');

const useTouch = () => {
  const [touch] = useState(() => typeof window.matchMedia === 'function' && window.matchMedia('(pointer: coarse)').matches);
  return touch;
};
const nameOf = region => region.label || 'No label';
const describeRange = range => `${shortRange(range)} · ${formatLength(range.end - range.start)}`;

// memo: the playhead moves at each frame, and there can be hundreds of bars.
// act(name, ...): calls what useTimeRegions gives. dragged: { [id]: { start, end } } instead of the region's
const Bars = memo(({ regions, lanes, lane_height, shown, width, selected, hovered, editable, drawing, dragged, tabbable, describe, act, startDrag }) => {
  const boxes = new Map();
  for (const region of regions) {
    const box = isTimed(region) && barBox(dragged?.[region.id] ?? region, shown, width);
    if (box) boxes.set(region.id, box);
  }
  // how far the next bar of its lane is
  const starts = {};
  for (const [id, { left }] of boxes) (starts[lanes.of[id]] ??= []).push(left);
  const roomAfter = (id, { left, width: size }) => Math.min(width, ...(starts[lanes.of[id]] ?? []).filter(x => x > left)) - left - size;

  return regions.filter(region => boxes.has(region.id)).map(region => {
    const { id } = region;
    const box = boxes.get(id);
    const is_drawn = id === DRAWN;
    const is_selected = id === selected || is_drawn;
    const can_edit = is_selected && !is_drawn && editable;
    const range = dragged?.[id] ?? region;
    const inside = box.width >= LABEL_INSIDE;
    const beside = can_edit ? HANDLES : 0;
    const room = inside ? box.width : roomAfter(id, box);
    const name = nameOf(region);
    const layer = region.layer?.label ? ` · ${region.layer.label}` : '';
    const label = (inside || room >= LABEL_BESIDE + beside) && (region.label || is_selected || inside) && <span
      className={`qa-timeline-label${region.label ? '' : ' qa-timeline-unnamed'}`}
      style={inside ? undefined : { left: box.width + 4 + beside, maxWidth: room - 8 - beside }}
    >{name}</span>;
    const onPointerDown = event => {
      event.stopPropagation();
      // draws over what's there, copies, or moves. Only what's selected moves: the most common accident of such editors
      const kind = event.ctrlKey || event.metaKey || drawing ? act('can_create') && !event.shiftKey ? 'draw' : null
        : event.altKey ? act('can_duplicate') ? 'copy' : null
        : can_edit && !event.shiftKey ? 'move' : null;
      startDrag(event, kind, region);
    };
    return <div
      key={is_drawn ? 'drawn' : id}
      className={['qa-timeline-item', is_selected && 'qa-timeline-selected', id === hovered && 'qa-timeline-hovered', region.readOnly && 'qa-timeline-readonly', !inside && 'qa-timeline-narrow', dragged?.[id] && 'qa-timeline-dragged'].filter(Boolean).join(' ')}
      style={{ left: box.left, width: box.width, top: lanes.of[id] * lane_height, height: lane_height, '--qa-timeline-color': region.color ?? undefined, '--qa-timeline-inner': `${Math.min(8, (box.width - 10) / 2)}px` }}
      onPointerEnter={is_drawn ? undefined : () => act('hover', id)}
      onPointerLeave={is_drawn ? undefined : () => act('hover', null)}
    >
      <button
        type="button"
        className={['qa-timeline-bar', box.start_cut && 'qa-timeline-start-cut', box.end_cut && 'qa-timeline-end-cut', can_edit && 'qa-timeline-movable'].filter(Boolean).join(' ')}
        // one stop for Tab, [ and ] go through them
        tabIndex={id === tabbable ? 0 : -1}
        aria-pressed={is_selected}
        aria-label={`${name}, ${describe(range)}${region.readOnly ? ', read-only' : ''}${region.ticked ? ', ticked' : ''}`}
        title={dragged ? undefined : `${name} · ${describe(range)}${layer}${region.readOnly ? ' (read-only)' : ''}${region.description ? `\n${region.description}` : ''}`}
        onPointerDown={onPointerDown}
        // the keyboard's clicks: the pointer's are useIntervalDrag's
        onClick={event => { if (event.detail === 0) act('go', region); }}
        // the keyboard's Space plays the one selected, its button isn't pressed too
        onKeyUp={event => { if (event.key === ' ' && is_selected) event.preventDefault(); }}
        onDoubleClick={event => { event.stopPropagation(); if (!drawing) act('playSelected', region); }}
      >
        {region.ticked && box.width >= TICK && <svg className="qa-timeline-tick" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2 6.5 5 9.5 10 3" fill="none" stroke="currentColor" strokeWidth="2"/></svg>}
        {inside && label}
      </button>
      {!inside && label}
      {can_edit && ['start', 'end'].filter(end => !box[`${end}_cut`]).map(end => <span
        key={end} className={`qa-timeline-handle qa-timeline-handle-${end}`} aria-hidden="true" data-handle={end}
        title={`Drag to change the ${end}. Shift: also the ${end === 'start' ? 'end' : 'start'} of the one that touches it. Ctrl: without snapping`}
        onPointerDown={event => { event.stopPropagation(); startDrag(event, end, region); }}
      />)}
    </div>;
  });
});

const Ruler = ({ shown, width, disabled, onSeek }) => {
  const scrub = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    onSeek(shown.start + Math.max(0, Math.min(1, (event.clientX - rect.left) / (rect.width || 1))) * (shown.end - shown.start));
  };
  const scrubbing = useRef(false);
  return <div
    className="qa-timeline-ruler" aria-hidden="true"
    onPointerDown={event => {
      if (event.button !== 0 || disabled) return;
      event.currentTarget.setPointerCapture?.(event.pointerId);
      scrubbing.current = true;
      scrub(event);
    }}
    onPointerMove={event => { if (scrubbing.current) scrub(event); }}
    onPointerUp={() => { scrubbing.current = false; }}
    onPointerCancel={() => { scrubbing.current = false; }}
  >
    {timeTicks(shown.start, shown.end, width).map(tick => <span key={tick.time} className="qa-timeline-ruler-tick" style={{ left: `${(tick.time - shown.start) / (shown.end - shown.start) * 100}%` }}>{tick.label}</span>)}
  </div>;
};

// - what: useTimeRegions's result, drag and startDrag: useIntervalDrag's
// - shown: { start, end }, the window, width: its width in pixels, time: the playhead's
// - guide: where the pointer would draw, in seconds, or null, onGuide(time): the pointer moved
// - ruler: with ticks, that seek with onSeek(time)
// - describe({ start, end }): what the badge says of an interval, e.g. with its frames
// - empty: what it says without intervals, loading: the file isn't there yet, it only keeps its place
// - unavailable: why it can't show times, instead of all the rest
export const Timeline = ({ what, drag, startDrag, shown, width, time, guide = null, onGuide, ruler = false, onSeek, describe = describeRange, empty, loading: is_loading = false, unavailable }) => {
  const loading = is_loading || !!unavailable;
  const touch = useTouch();
  const lane_height = touch ? LANE_TOUCH : LANE;
  const { selected_id, hovered, drawing, can_create, pending, drawing_label } = what;
  const latest = useRef(what);
  useLayoutEffect(() => { latest.current = what; });
  const act = useCallback((name, ...args) => {
    const value = latest.current[name];
    return typeof value === 'function' ? value(...args) : value;
  }, []);

  // what's drawn or copied is a bar too
  const is_new = drag?.kind === 'draw' || drag?.kind === 'copy';
  const model = drag?.kind === 'copy' ? what.regions.find(region => region.id === drag.id) : { label: drawing_label?.text, color: drawing_label?.color };
  const timed = what.regions.filter(isTimed);
  const intervals = is_new ? [...timed, { ...model, readOnly: false, ticked: false, id: DRAWN, start: drag.start, end: drag.end }] : timed;
  const dragged = drag && !is_new ? { [drag.id]: { start: drag.start, end: drag.end }, ...(drag.also ? { [drag.also.id]: drag.also } : {}) } : null;

  // the lanes of before a change decide where the others stay. Not during a drag: nothing jumps under the pointer
  const key = JSON.stringify(intervals.map(({ id, start, end, readOnly }) => [String(id), start, end, !!readOnly]));
  const [lanes, setLanes] = useState(() => ({ key, ...assignLanes(intervals) }));
  if (lanes.key !== key) setLanes({ key, ...assignLanes(intervals, lanes) });

  // the one selected is in view, in its lane
  const scroller = useRef(null);
  const selected_lane = lanes.of[selected_id];
  useEffect(() => {
    const element = scroller.current;
    if (!element || selected_lane === undefined) return;
    const top = selected_lane * lane_height;
    if (top < element.scrollTop) element.scrollTop = top;
    else if (top + lane_height > element.scrollTop + element.clientHeight) element.scrollTop = top + lane_height - element.clientHeight;
  }, [selected_lane, selected_id, lane_height]);

  // the keys go on from the bar of the one selected, when they were on another's
  useEffect(() => {
    const focused = document.activeElement;
    if (!focused?.matches('.qa-timeline-bar') || !scroller.current?.contains(focused)) return;
    scroller.current.querySelector('.qa-timeline-selected .qa-timeline-bar')?.focus({ preventScroll: true });
  }, [selected_id]);

  if (timed.length === 0 && !can_create) return null;
  const x = t => (t - shown.start) / (shown.end - shown.start) * width;
  const in_view = t => t !== null && t !== undefined && t >= shown.start && t <= shown.end;
  const timeAt = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    return shown.start + Math.max(0, Math.min(1, (event.clientX - rect.left) / (rect.width || 1))) * (shown.end - shown.start);
  };
  const badge = drag ? { at: Math.max(0, Math.min(width, (x(drag.start) + x(drag.end)) / 2)), text: `${is_new && model?.label ? `${model.label} · ` : ''}${describe(drag)}` }
    : guide !== null && drawing ? { at: x(guide), text: `${drawing_label?.text ? `${drawing_label.text} · ` : ''}${pending !== null ? describe({ start: Math.min(pending, guide), end: Math.max(pending, guide) }) : shortTime(guide)}` }
    : in_view(pending) ? { at: x(pending), text: `${shortTime(pending)} – …` }
    : null;
  const visible = timed.filter(region => barBox(region, shown, width));
  const tabbable = visible.some(region => region.id === selected_id) ? selected_id : visible[0]?.id;

  return <div
    className={['qa-timeline', drawing && 'qa-timeline-drawing', drag && 'qa-timeline-dragging'].filter(Boolean).join(' ')}
    role="group" aria-label="Annotations over time"
    onPointerMove={drawing && onGuide ? event => onGuide(timeAt(event)) : undefined}
    onPointerLeave={onGuide ? () => onGuide(null) : undefined}
  >
    {ruler && !unavailable && <Ruler shown={shown} width={width} disabled={loading} onSeek={onSeek}/>}
    {/* the keys of the viewer do what the pointer does here */}
    {/* oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- see above */}
    <div
      ref={scroller} className="qa-timeline-scroll" style={{ maxHeight: MAX_LANES * lane_height + lane_height / 2 }}
      onPointerDown={event => {
        // its scrollbar
        if (event.target === event.currentTarget && event.nativeEvent.offsetX > event.currentTarget.clientWidth) return;
        if (!loading) startDrag(event, can_create ? 'draw' : null);
      }}
    >
      {/* as wide as the window, whether there's a scrollbar or not */}
      <div className="qa-timeline-lanes" style={{ width, height: Math.max(1, lanes.count) * lane_height }}>
        {!loading && <Bars
          regions={intervals} lanes={lanes} lane_height={lane_height} shown={shown} width={width} selected={selected_id} hovered={hovered}
          editable={what.canEdit(what.selected)} drawing={drawing} dragged={dragged} tabbable={tabbable} describe={describe} act={act} startDrag={startDrag}
        />}
        {unavailable && <span className="qa-timeline-empty">{unavailable}</span>}
        {intervals.length === 0 && pending === null && !loading && empty && <span className="qa-timeline-empty">{empty}</span>}
      </div>
    </div>
    <div className="qa-timeline-overlay">
      <Marks what={what} drag={drag} shown={shown} width={width} guide={guide}/>
      {!unavailable && in_view(time) && <div className="qa-timeline-playhead" style={{ left: x(time) }}/>}
    </div>
    {badge && <Badge {...badge} width={width}/>}
    {/* the cursor stays while it's dragged, wherever it goes */}
    {drag && <div className={`qa-timeline-shield qa-timeline-shield-${drag.kind}`}/>}
  </div>;
};

// Above the track, within it
const Badge = ({ at, text, width }) => {
  const element = useRef(null);
  useLayoutEffect(() => {
    const half = element.current.offsetWidth / 2;
    element.current.style.left = `${Math.max(half, Math.min(width - half, at))}px`;
  });
  return <output ref={element} className="qa-timeline-badge">{text}</output>;
};

// What the app shows for the region selected (renderSelectedRegion), next to its bar: under it, else above, within `root`.
// Its keys and pointer aren't the viewer's. find(): the element it's next to, in root
export const RegionCard = ({ root, find, children }) => {
  const element = useRef(null);
  const place = () => {
    const card = element.current;
    const anchor = find();
    if (!card || !anchor || !root.current) return;
    const around = root.current.getBoundingClientRect();
    const at = anchor.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = card;
    const gap = 6;
    const below = at.bottom + gap + height <= window.innerHeight || at.top - gap - height < 0;
    card.style.left = `${Math.max(0, Math.min(around.width - width, at.left - around.left))}px`;
    card.style.top = `${(below ? at.bottom + gap : at.top - gap - height) - around.top}px`;
  };
  const latest = useRef(place);
  useLayoutEffect(() => {
    latest.current = place;
    place();
  });
  // what it shows can load
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(() => latest.current());
    observer.observe(element.current);
    return () => observer.disconnect();
  }, []);
  const stop = event => event.stopPropagation();
  // oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- it only keeps events for the app's controls in it
  return <div
    ref={element} className="qa-timeline-card"
    onPointerDown={stop} onPointerMove={stop} onPointerUp={stop} onClick={stop} onDoubleClick={stop} onKeyDown={stop}
  >{children}</div>;
};
