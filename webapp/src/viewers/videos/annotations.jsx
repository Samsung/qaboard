// The regions people mark on a video: boxes over the picture while the playhead is in their time, and all of them on a track
// under the controls (../timeline/). What's selected, the keys... are ../timeline/useTimeRegions.js's.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';

import { RegionEditor } from '../../image-viewer/regionEditor';
import { Button } from '../../image-viewer/ui';
import { RegionCard, Timeline } from '../timeline/Timeline';
import { fitInterval, isDuring, isTimed, SAME_TIME } from '../timeline/intervals';
import { formatLength, shortRange, shortTime } from '../timeline/time';
import { useIntervalDrag } from '../timeline/useIntervalDrag';
import { transformOf } from './viewTransform';

export const isBox = region => [region?.x, region?.y, region?.w, region?.h].every(Number.isFinite);
// Not in the frame shown: its box shows only because it's selected, and isn't edited from there
export const isAway = (region, controller) => isBox(region) && !isDuring(region, controller.time);

// Its size changed with an arrow key, from its top left corner: a pixel, or 10 with Shift. bounds: { width, height }
export const resizeBox = ({ x, y, w, h }, key, shift, bounds) => {
  const [by_w, by_h] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[key];
  const k = shift ? 10 : 1;
  const within = (size, by, room) => Math.max(1, Math.min(room > 0 ? room : Infinity, size + by * k));
  return { x, y, w: within(w, by_w, bounds?.width - x), h: within(h, by_h, bounds?.height - y) };
};
// The end of a moment, moved by a frame, or 10 with Shift
export const moveEnd = ({ start, end }, by, shift, { duration, frames }) => {
  let to = end;
  // before the end of a frame, not at the start of the next one
  for (let i = 0; i < (shift ? 10 : 1); i++) to = by > 0 ? frames.next(to) : frames.at(to - 2 * SAME_TIME);
  return fitInterval({ start, end: Math.max(start, to) }, { duration, frames });
};

// The frames of a video, as the timeline snaps to them (../timeline/intervals.js)
export const framesOf = controller => ({
  at: time => {
    const frame = controller.frameAt(time);
    return frame === null ? time : controller.startOfFrame(frame);
  },
  next: time => {
    const frame = controller.frameAt(time);
    return frame === null ? time + 1 / 30 : controller.startOfFrame(frame + 1);
  },
});
// When the last frame ends, from the frames' times: for files that don't say how long they are. 0: we can't tell
export const endOfFrames = times => times?.length > 1 ? times.at(-1) + (times.at(-1) - times[0]) / (times.length - 1) : 0;
// { start, end } in seconds => the frames it has, the last included: the one shown just before the end. null: we don't know the frames
export const framesIn = ({ start, end }, controller) => {
  const first = controller.frameAt(start);
  if (first === null) return null;
  const last = controller.frameAt(end);
  return { start: first, end: Math.max(first, controller.startOfFrame(last) < end - 2 * SAME_TIME ? last : last - 1) };
};

// Which regions show now, and the box of the one selected when its time is another one: { boxes, whole, away }
export const useRegionsNow = (controller, { regions, selected }) => {
  const key = useSyncExternalStore(controller.subscribe, () => {
    const { time } = controller.getSnapshot();
    return regions.flatMap((region, i) => isDuring(region, time) ? [i] : []).join();
  });
  const shown = key === '' ? [] : key.split(',').map(i => regions[Number(i)]).filter(Boolean);
  const away = isBox(selected) && !shown.includes(selected) ? { ...selected, label: `${selected.label || 'No label'} · at ${shortRange(selected)}` } : null;
  return { boxes: [...shown.filter(isBox), ...(away ? [away] : [])], whole: shown.filter(region => isTimed(region) && !isBox(region)), away };
};

// The boxes of this time, that people change like on images. onPick(id): a click selected or ticked one
export const PictureRegions = ({ controller, what, media, onPick, ...editor }) => {
  const { boxes, away } = useRegionsNow(controller, what);
  return <>
    {/* before the editor, that styles.css dims and dashes with it. The editor's parent has to be the picture's */}
    {away && <span className="video-regions-away" hidden/>}
    <RegionEditor
      {...editor}
      regions={boxes}
      selected={what.selected_id}
      size={media}
      drawing={what.drawing}
      drawingLabel={what.drawing_label}
      hovered={what.hovered}
      onHover={what.hover}
      // out of its time, it can't be changed: picking it goes there first
      canEdit={region => region.id !== away?.id && what.canEdit(region)}
      onSelect={id => {
        onPick(id);
        if (away && id === away.id) what.go(what.selected);
        else what.select(id);
      }}
      onToggle={what.toggle && (id => { onPick(id); what.toggle(id); })}
      onEdit={what.edit}
    />
  </>;
};

// What's about the whole picture is a thin frame around it, with labels
const MAX_NAMES = 4;
export const WholeRegions = ({ controller, what, view, pane, media }) => {
  const { whole } = useRegionsNow(controller, what);
  if (!whole.length || !media?.width) return null;
  const { selected_id, hovered } = what;
  const framed = whole.find(region => region.id === selected_id) ?? whole[0];
  const t = transformOf(view, pane, media);
  const left = Math.max(0, t.x), top = Math.max(0, t.y);
  return <div
    className={`video-whole-regions${framed.id === selected_id ? ' video-whole-selected' : ''}`}
    style={{ left, top, width: Math.min(pane.width, t.x + t.width * t.scale) - left, height: Math.min(pane.height, t.y + t.height * t.scale) - top, borderColor: framed.color ?? undefined }}
  >
    {whole.slice(0, MAX_NAMES).map(region => <span key={region.id} className={region.id === hovered || region.id === selected_id ? 'video-whole-active' : undefined} style={{ borderColor: region.color ?? undefined }}>
      {region.label || 'No label'}
    </span>)}
    {whole.length > MAX_NAMES && <span>+{whole.length - MAX_NAMES}</span>}
  </div>;
};

// The track, with its own time axis: all the video, or the part zoomed on. It renders at each frame: apart from the viewer.
// zoomed, setZoomed: that part, null for everything. renderCard(region): what the app shows next to the region selected
export const VideoTrack = ({ controller, what, duration, no_times, frames, zoomed, setZoomed, renderCard }) => {
  const { time, playing } = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const root = useRef(null);
  const [element, setElement] = useState(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!element || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  const [guide, setGuide] = useState(null);
  const shown = zoomed ?? { start: 0, end: duration || 1 };
  const span = shown.end - shown.start;

  const setWindow = (start, end) => {
    // some frames at least
    const length = Math.min(duration, Math.max(4 * (frames.next(0) - frames.at(0)), end - start));
    const from = Math.max(0, Math.min(duration - length, start));
    setZoomed(length >= duration ? null : { start: from, end: from + length });
  };
  const [drag, startDrag] = useIntervalDrag(what, {
    element, shown, duration, time, frames, onPan: by => setWindow(shown.start + by, shown.end + by),
  }, what.press);

  // while it plays, the window follows the playhead
  useEffect(() => {
    if (!zoomed || !playing || (time >= zoomed.start && time <= zoomed.end)) return;
    const length = zoomed.end - zoomed.start;
    const start = Math.max(0, Math.min(duration - length, time));
    setZoomed({ start, end: start + length });
  }, [zoomed, playing, time, duration, setZoomed]);

  // like the audio viewer: ctrl + wheel and pinch zoom, shift + wheel and horizontal wheels pan
  const onWheel = useRef(null);
  useEffect(() => {
    onWheel.current = event => {
      if (!duration) return;
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const rect = element.getBoundingClientRect();
        const at = shown.start + (event.clientX - rect.left) / (rect.width || 1) * span;
        const factor = Math.exp(Math.max(-1, Math.min(1, event.deltaY * 0.01)));
        setWindow(at - (at - shown.start) * factor, at + (shown.end - at) * factor);
      } else if (zoomed && (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY))) {
        event.preventDefault();
        const by = (event.shiftKey ? event.deltaY || event.deltaX : event.deltaX) / (width || 1) * span;
        setWindow(shown.start + by, shown.end + by);
      }
    };
  });
  useEffect(() => {
    if (!element) return undefined;
    const listener = event => onWheel.current?.(event);
    element.addEventListener('wheel', listener, { passive: false });
    return () => element.removeEventListener('wheel', listener);
  }, [element]);

  const describe = useCallback(range => {
    const inside = framesIn(range, controller);
    const count = inside && inside.end - inside.start + 1;
    if (count === 1) return `${shortTime(range.start)} · 1 frame`;
    return `${shortRange(range)} · ${formatLength(range.end - range.start)}${count ? ` · ${count} frames` : ''}`;
  }, [controller]);

  if (!what.can_create && !what.regions.some(isTimed)) return null;
  const card = what.selected && !drag ? renderCard?.(what.selected) : null;
  return <div className="video-track" ref={root}>
    <div ref={setElement}>
      {/* jsdom lays out nothing */}
      <Timeline
        what={what} drag={drag} startDrag={startDrag} shown={shown} width={width || 600} time={time} guide={guide} onGuide={setGuide}
        ruler onSeek={t => controller.seek(t)} describe={describe} loading={!duration} unavailable={no_times}
        empty="Drag here to annotate a part of the video, or R then drag on the picture. I and O: start and end at the frame shown"
      />
    </div>
    {zoomed && <Button
      icon="minimize" className="video-track-all" text={`${shortTime(shown.start)}–${shortTime(shown.end)}`}
      title="The track is zoomed on this part (Ctrl + wheel to zoom, Shift + wheel to move). Show the whole video" onClick={() => setZoomed(null)}
    />}
    {card && <RegionCard root={root} find={() => root.current?.querySelector('.qa-timeline-selected .qa-timeline-bar') ?? root.current?.querySelector('.qa-timeline-scroll')}>{card}</RegionCard>}
  </div>;
};
