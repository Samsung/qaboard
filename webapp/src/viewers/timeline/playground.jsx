// A page with the track of intervals alone: npm start, then open /timeline.html
// ?count=60 for that many intervals, ?duration=60, ?readonly, ?frames=30 to snap to frames, ?dark for the dark theme, ?width=360
import { StrictMode, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import 'normalize.css';
import '@blueprintjs/core/lib/css/blueprint.css';
import '../../App.css';

import { RegionCard, Timeline } from './Timeline';
import { manyRegions, useDemoApp } from './demo';
import { moveInterval, windowAround, windowWith } from './intervals';
import { useIntervalDrag } from './useIntervalDrag';
import { useKeysAround, useTimeRegions } from './useTimeRegions';

const params = new URLSearchParams(window.location.search);
if (params.has('dark')) document.documentElement.classList.add('bp6-dark');
const number = (name, value) => parseFloat(params.get(name) ?? value);
const duration = number('duration', 60);
const fps = number('frames', 0);
const frames = fps ? { at: t => Math.floor(t * fps + 1e-3) / fps, next: t => (Math.floor(t * fps + 1e-3) + 1) / fps } : null;

const Playground = () => {
  const [props, around] = useDemoApp(manyRegions(number('count', 12), duration), { readOnly: params.has('readonly') });
  const [time, setTime] = useState(duration / 4);
  const [window_, setWindow] = useState(null);
  const [guide, setGuide] = useState(null);
  const [element, setElement] = useState(null);
  const [width, setWidth] = useState(0);
  const root = useRef(null);
  useEffect(() => {
    if (!element) return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  const shown = window_ ?? { start: 0, end: duration };
  const what = useTimeRegions(props, {
    duration, frames, time: () => time, isPlaying: () => false, seek: setTime, play: () => {}, playOnce: ({ start }) => setTime(start), setLoop: () => {},
    show: region => setWindow(window_ ? null : windowAround(region, duration)),
    reveal: region => setWindow(windowWith(region, shown, duration)),
    focus: region => setTime(region.start),
    nudge: (region, key, shift) => {
      const by = { ArrowLeft: -1, ArrowRight: 1 }[key] * (shift ? 0.1 : 0.01);
      return by ? moveInterval(region, by, { duration, frames }) : null;
    },
  });
  const [drag, startDrag] = useIntervalDrag(what, {
    element, shown, duration, time, frames,
    onPan: by => setWindow(({ start, end }) => {
      const from = Math.max(0, Math.min(duration - (end - start), start + by));
      return { start: from, end: from + end - start };
    }),
  }, what.press);
  useKeysAround(root, true, true, what.onKey);
  const card = what.selected && !drag && props.renderSelectedRegion?.(what.selected);
  // the page's keys come here too
  // oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- see above
  return <div ref={root} style={{ position: 'relative', padding: 16, width: params.has('width') ? number('width') : undefined, background: 'var(--qa-surface)' }} onKeyDown={event => { if (what.onKey(event)) event.preventDefault(); }}>
    <div style={{ height: 40 }}>{what.message}</div>
    <div ref={setElement}>
      <Timeline what={what} drag={drag} startDrag={startDrag} shown={shown} width={width} time={time} guide={guide} onGuide={setGuide} ruler onSeek={setTime} empty="Drag here"/>
    </div>
    {card && <RegionCard root={root} find={() => root.current?.querySelector('.qa-timeline-selected .qa-timeline-bar')}>{card}</RegionCard>}
    <div style={{ height: 60 }}/>
    {around}
  </div>;
};
createRoot(document.getElementById('root')).render(<StrictMode><Playground/></StrictMode>);
