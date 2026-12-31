// The audio viewer: a file and, optionally, the same file of the reference, as waveforms or spectrograms on a shared
// time axis, played in sync. A/B switches what's heard at the same position, at matched loudness by default, so that
// the louder track doesn't win. With `compact`, a row for grids of sounds (CompactAudio.jsx) that expands into it.
// Standalone: it imports nothing from the app (viewers/__tests__/isolation.test.js), QA-Board uses it through
// ../audio-viewer.jsx. On its own, with generated audio: npm start, then /audio-viewer.html (playground.jsx).
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Button, Callout, Classes, Intent, SegmentedControl, Slider, Switch, Tag, Tooltip } from '@blueprintjs/core';

import './audio.css';
import { Bands } from '../timeline/Bands';
import { RegionCard, Timeline } from '../timeline/Timeline';
import { fitInterval, isTimed, moveInterval, pickAt, pixelStep, windowAround, windowFollowing, windowWith } from '../timeline/intervals';
import { regionShortcuts } from '../timeline/shortcuts';
import { useIntervalDrag } from '../timeline/useIntervalDrag';
import { isTyping, useKeysAround, usesArrows, useTimeRegions } from '../timeline/useTimeRegions';
import { BrowserAudio } from './BrowserAudio';
import { useDark, useNear, usePlayback, useTrack, useWidth } from './hooks';
import { CompactAudioViewer } from './CompactAudio';
import { regionIn, sameRegion, stepRegion } from './regions';
import { toTrack } from './tracks';
import { align, dbfs, delayOf, difference } from './dsp';
import { drawSpectrogram, drawSplitWaveform, drawWaveform, DIFFERENCE_RANGE, SPECTROGRAM_RANGE, spectrogramTop } from './draw';
import { diverging, gradient, magma } from './colormap';
import { formatDb, formatDelay, formatGain, formatLufs, formatRate, formatTime, timeTicks } from './format';
import { colorOf, describe, nameOf } from './sides';

export { CompactAudioViewer };

const SHORTCUTS = [
  ['Space', 'Play or pause'],
  ['A / B', 'Hear the new or the reference track, at the same position'],
  ['X', 'Switch to the next track (A, B, difference)'],
  ['← / →', 'Move 1 second (5 with Shift)'],
  ['0 or Home', 'Back to the start (of the loop)'],
  ['Drag', 'Select a region: it loops'],
  ['L', 'Loop the selection, or stop looping'],
  ['[ / ]', 'Previous or next preset region'],
  ['M', 'Match loudness'],
  ['S', 'Waveform or spectrogram'],
  ['+ / −', 'Zoom in or out'],
  ['Ctrl + wheel, pinch', 'Zoom where the pointer is'],
  ['Shift + wheel, Alt + drag', 'Pan when zoomed in'],
  ['Z, double-click', 'Zoom on the selection, or show everything'],
  ['Escape', 'Clear the selection'],
  ['?', 'These shortcuts'],
];
const NAVIGATION_KEYS = [' ', 'Enter', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'];
// zoomed in to 2 ms at most: a few samples per pixel at 48 kHz
const MIN_SPAN = 0.002;
const no_regions = [];

// near: whether it's near the screen. Many sounds on a page switch to spectrograms together: each is drawn when people get to it
const Lane = ({ draw, height, deps, near = true }) => {
  const canvas = useRef(null);
  const drawn = useRef(null);
  useEffect(() => {
    if (!near || !canvas.current || drawn.current?.every((value, i) => Object.is(value, deps[i]))) return;
    draw(canvas.current);
    drawn.current = deps;
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- draw is a new function at each render: deps says what it draws
  }, [...deps, near]);
  return <canvas ref={canvas} className="qa-audio-canvas" style={{ height }} aria-hidden="true"/>;
};

const Legend = ({ colors, low, high, title }) => <span className="qa-audio-legend" title={title}>
  <span className="qa-audio-legend-label">{low}</span>
  <span className="qa-audio-legend-bar" style={{ background: gradient(colors) }}/>
  <span className="qa-audio-legend-label">{high}</span>
</span>;

// Above the button that opens it, or under it when there's more room, as high as what shows there: a dialog around the viewer can cut it
const HELP_HEIGHT = 520, HELP_BUTTON = 30;
const useRoom = () => {
  const element = useRef(null);
  useLayoutEffect(() => {
    const { style, parentElement: viewer } = element.current;
    const place = () => {
      let top = 0, bottom = window.innerHeight;
      for (let around = viewer; around; around = around.parentElement) {
        if (around === document.body || getComputedStyle(around).overflowY === 'visible') continue;
        const rect = around.getBoundingClientRect();
        top = Math.max(top, rect.top);
        bottom = Math.min(bottom, rect.bottom);
      }
      const end = viewer.getBoundingClientRect().bottom;
      const above = end - HELP_BUTTON - top - 8, below = bottom - end - 8;
      const under = above < HELP_HEIGHT && below > above;
      style.top = under ? '100%' : 'auto';
      style.bottom = under ? 'auto' : `${HELP_BUTTON}px`;
      style.maxHeight = `${Math.max(120, Math.min(HELP_HEIGHT, under ? below : above))}px`;
    };
    place();
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, []);
  return element;
};

// keys: those of the regions people mark, when they can
const Shortcuts = ({ onClose, keys }) => <div ref={useRoom()} className="qa-audio-help" role="dialog" aria-label="Keyboard shortcuts">
  <div className="qa-audio-help-title">
    Keyboard shortcuts
    <Button size="small" variant="minimal" icon="cross" aria-label="Close" onClick={onClose}/>
  </div>
  {keys.length > 0 && <dl aria-label="Annotations">{keys.map(([keys, what]) => <div key={keys}><dt><kbd>{keys}</kbd></dt><dd>{what}</dd></div>)}</dl>}
  {keys.length > 0 && <div className="qa-audio-help-title">Player</div>}
  <dl>{SHORTCUTS.map(([keys, what]) => <div key={keys}><dt><kbd>{keys}</kbd></dt><dd>{what}</dd></div>)}</dl>
</div>;

// - src: the file's URL, src_ref: the reference's (optional)
// - labels: { new, reference, colors: { new, reference } }: names, and CSS colors or the app's side colors ({hex, hex_dark})
// - caption, caption_ref: shown next to each track's name
// - height: of each track, in pixels
// - onError(error): when the file can't be loaded or decoded
// - onCollapse: shows a button that calls it (the compact row's full view)
// - version, version_ref: what identifies the files' contents (e.g. their hash), live: they can still change. Decoded
//   tracks are cached: a new version is decoded again, a live file without version every time (tracks.js)
// - view ('waveform' or 'spectrogram') and onViewChange, difference (whether it shows) and onDifferenceChange: the page's.
//   Without them, the viewer's own
// - region: { start, end, loop }, in seconds, selected when the viewer opens. loop: false when it doesn't loop.
//   onSelectionChange(region, or null): when people select one, or change whether it loops. Not while they drag or play
// - regions: [{ label, start, end }], presets to select in a click
// - waveform_db, onWaveformDb(on): whether waveforms are in dB, for apps that remember it
// - paused: it pauses when it becomes true, e.g. when the page hides it
// - editableRegions, selectedRegion, onRegionSelect, onRegionCreate, onRegionChange...: regions of the sound people mark, on the
//   tracks and under them (timeline/). The same props for all the viewers: docs/design/annotations-editor.md
// - onMedia({ duration, snap(time), frameAt(time) }): the file is there. snap: a time that is in it, for those people type
// - onMarkingChange(bool): the start of a region is marked, and waits for its end: Esc is for the viewer
// - pageKeys: the page is about this file. Its keys work wherever the focus is, but in fields, menus and lists
// - tools: the app's own, in the toolbar
export const FullAudioViewer = ({
  src, src_ref, labels, caption, caption_ref, height = 96, onError, onCollapse, version, version_ref, live,
  view: page_view, onViewChange, difference: page_difference, onDifferenceChange, region: first_region, onSelectionChange, regions: presets = no_regions,
  waveform_db, onWaveformDb, paused, tools, pageKeys = false, ...annotations
}) => {
  const root = useRef(null);
  const position = useRef(null);
  const dark = useDark(root);
  const [lanes, width, lanes_element] = useWidth();
  const near = useNear(lanes_element);

  const loaded_new = useTrack(src, { onError, version, live });
  const loaded_ref = useTrack(src_ref, { version: version_ref, live });
  const track_new = loaded_new.track;
  const track_ref = loaded_ref.track;

  const [own_view, setOwnView] = useState('waveform');
  const view = page_view ?? own_view;
  const setView = value => {
    setOwnView(value);
    onViewChange?.(value);
  };
  const [own_difference, setOwnDifference] = useState(false);
  const show_difference = page_difference ?? own_difference;
  const setShowDifference = value => {
    setOwnDifference(value);
    onDifferenceChange?.(value);
  };
  const [own_db, setOwnDb] = useState(false);
  const in_db = waveform_db ?? own_db;
  const setInDb = on => { setOwnDb(on); onWaveformDb?.(on); };
  const [aligns, setAligns] = useState(false);
  const [match_loudness, setMatchLoudness] = useState(true);
  const [zoom, setZoom] = useState(null);
  const [selected, setRegion] = useState(first_region ? { start: first_region.start, end: first_region.end } : null);
  const [selecting, setSelecting] = useState(null);
  const [help, setHelp] = useState(false);

  // new - reference: sample-aligned, so at the same rate and about the same duration
  const no_difference = !track_new || !track_ref ? 'it needs both tracks'
    : track_new.sample_rate !== track_ref.sample_rate ? `the sample rates differ (${formatRate(track_new.sample_rate)} and ${formatRate(track_ref.sample_rate)})`
    : Math.abs(track_new.duration - track_ref.duration) > 0.01 * Math.max(track_new.duration, track_ref.duration) ? `the durations differ (${formatTime(track_new.duration)} and ${formatTime(track_ref.duration)})`
    : null;
  const differing = show_difference && !no_difference;
  // computed when users turn it on, off the render: minutes of audio take a while
  const [computed, setComputed] = useState(null);
  const is_computed = computed?.track_new === track_new && computed?.track_ref === track_ref && computed?.aligns === aligns;
  useEffect(() => {
    if (!differing || !near || is_computed) return undefined;
    let cancelled = false;
    const compute = () => {
      if (cancelled) return;
      const { sample_rate } = track_new;
      // null: they have too little in common to be aligned
      const delay = aligns ? delayOf(track_new.channels, track_ref.channels, sample_rate) : undefined;
      const [channels, channels_ref] = delay ? align(track_new.channels, track_ref.channels, delay) : [track_new.channels, track_ref.channels];
      const track = toTrack({ sample_rate, channels: difference(channels, channels_ref) });
      // what the spectrograms compare
      const compared = delay ? [{ sample_rate, channels }, { sample_rate, channels: channels_ref }] : [track_new, track_ref];
      setComputed({ track_new, track_ref, aligns, track, delay, compared });
    };
    if (globalThis.requestIdleCallback) {
      const id = globalThis.requestIdleCallback(compute, { timeout: 100 });
      return () => { cancelled = true; globalThis.cancelIdleCallback?.(id); };
    }
    const id = setTimeout(compute, 0);
    return () => { cancelled = true; clearTimeout(id); };
  }, [differing, aligns, near, is_computed, track_new, track_ref]);
  const track_diff = differing && is_computed ? computed.track : null;
  const computing_difference = differing && !track_diff;
  const playback = usePlayback({ new: track_new, reference: track_ref, difference: track_diff }, { match_loudness, loop: first_region?.loop === false ? null : selected, paused });
  const { duration, time, heard, playing } = playback;
  // a link's can be from a longer file
  const region = regionIn(selected, duration);
  const looping = !!playback.loop && !!region;

  // what's shown: everything, or the zoomed-in window
  const shown = zoom ?? { start: 0, end: duration || 1 };
  const span = shown.end - shown.start;
  const setWindow = (start, end) => {
    const length = Math.max(MIN_SPAN, Math.min(duration, end - start));
    const from = Math.max(0, Math.min(duration - length, start));
    setZoom(length >= duration ? null : { start: from, end: from + length });
  };
  // around `center`, by default the playhead when it's in view
  const default_center = time >= shown.start && time <= shown.end ? time : shown.start + span / 2;
  const zoomBy = (factor, center = default_center) =>
    setWindow(center - (center - shown.start) * factor, center + (shown.end - center) * factor);
  const timeAt = client_x => {
    const rect = lanes_element?.getBoundingClientRect();
    return shown.start + Math.max(0, Math.min(1, (client_x - (rect?.left ?? 0)) / (rect?.width || 1))) * span;
  };

  // while it plays, the window follows the playhead
  useEffect(() => {
    if (!zoom || !playing || (time >= zoom.start && time <= zoom.end)) return;
    const length = zoom.end - zoom.start;
    const start = Math.max(0, Math.min(duration - length, time));
    // oxlint-disable-next-line react/set-state-in-effect -- it follows the player, an external clock
    setZoom({ start, end: start + length });
  }, [zoom, playing, time, duration]);

  // ctrl + wheel and pinch zoom, shift + wheel and horizontal wheels pan. Plain wheels scroll the page.
  const onWheel = useRef(null);
  useEffect(() => {
    onWheel.current = event => {
      if (!duration) return;
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        zoomBy(Math.exp(Math.max(-1, Math.min(1, event.deltaY * 0.01))), timeAt(event.clientX));
      } else if (zoom && (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY))) {
        event.preventDefault();
        const delta = event.shiftKey ? event.deltaY || event.deltaX : event.deltaX;
        setWindow(shown.start + delta / width * span, shown.end + delta / width * span);
      }
    };
  });
  useEffect(() => {
    if (!lanes_element) return undefined;
    // React's wheel listeners are passive: they can't keep the page from scrolling
    const listener = event => onWheel.current?.(event);
    lanes_element.addEventListener('wheel', listener, { passive: false });
    return () => lanes_element.removeEventListener('wheel', listener);
  }, [lanes_element]);

  const select = selection => {
    setRegion(selection);
    playback.setLoop(selection);
    if (selection) what.select(null);
    if (selection || region) onSelectionChange?.(selection ? { ...selection, loop: true } : null);
  };
  const toggleLoop = () => {
    if (!region) return;
    playback.setLoop(looping ? null : region);
    onSelectionChange?.({ ...region, loop: !looping });
  };
  const regions = presets.map(preset => ({ ...preset, ...regionIn(preset, duration) })).filter(preset => regionIn(preset, duration));
  // too short to see, or out of the window: zoom on it, with some room around
  const showRegion = ({ start, end }) => {
    const length = end - start;
    if (start < shown.start || end > shown.end || length < span * 0.03) setWindow(start - length, end + length);
  };
  const selectPreset = ({ start, end }) => {
    select({ start, end });
    playback.seek(start);
    showRegion({ start, end });
  };
  const step = by => {
    const next = stepRegion(regions, region, by);
    if (next) selectPreset(next);
  };
  // the region of a link shows when its file is there
  const to_show = useRef(!!first_region);
  useEffect(() => {
    if (!duration || !to_show.current) return;
    to_show.current = false;
    // oxlint-disable-next-line react/set-state-in-effect -- once, when the file's duration is known
    if (region) showRegion(region);
  });

  // The regions people mark (timeline/): one is selected at a time, theirs or the part that plays in a loop
  const what = useTimeRegions(annotations, {
    duration, time: () => time, isPlaying: () => playing, seek: playback.seek, play: playback.play, playOnce: playback.playOnce,
    setLoop: range => playback.setLoop(range ?? region),
    onSelect: () => { if (region) select(null); },
    show: marked => {
      const around = windowAround(marked, duration, 0.1);
      // again: everything
      if (zoom && Math.abs(zoom.start - around.start) < 1e-6 && Math.abs(zoom.end - around.end) < 1e-6) setZoom(null);
      else setWindow(around.start, around.end);
    },
    reveal: marked => {
      const next = windowWith(marked, shown, duration);
      if (next !== shown) setWindow(next.start, next.end);
    },
    focus: marked => {
      if (!isTimed(marked)) return;
      playback.seek(marked.start);
      showRegion(marked);
    },
    // by about a pixel, and the window follows
    nudge: (marked, key, { shift, alt }) => {
      const by = { ArrowLeft: -1, ArrowRight: 1 }[key] * pixelStep(span / width) * (shift ? 10 : 1);
      if (!by || !isTimed(marked)) return null;
      const { start, end } = alt ? fitInterval({ start: marked.start, end: Math.max(marked.start, marked.end + by) }, { duration }) : moveInterval(marked, by, { duration });
      const next = windowFollowing({ start, end }, shown, duration, alt || by > 0 ? 'end' : 'start', { whole: !alt });
      if (next !== shown) setWindow(next.start, next.end);
      return { start, end };
    },
  });
  const [guide, setGuide] = useState(null);
  const [marking, startMarking] = useIntervalDrag(what, {
    element: lanes_element, shown, duration, time, onPan: by => setWindow(shown.start + by, shown.end + by),
  }, (event, press) => what.press(event, {
    ...press,
    // on a track, what's there while drawing: elsewhere on it people draw
    region: press.region ?? (event.target?.closest?.('.qa-audio-lane') && what.pending === null ? pickAt(what.regions, press.time, what.selected_id) : null),
  }));
  // the part that plays in a loop becomes a region
  const annotateSelection = () => {
    const { start, end } = region;
    select(null);
    what.create({ start, end }, { drawn: true });
  };

  // click: seek, drag: select a region (and loop it), alt or middle drag: pan
  const drag = useRef(null);
  const onPointerDown = event => {
    if (event.button !== 0 && event.button !== 1) return;
    if (event.button === 0 && !event.altKey && what.can_create && (what.drawing || event.ctrlKey || event.metaKey)) return startMarking(event, 'draw');
    event.currentTarget.setPointerCapture?.(event.pointerId);
    const pan = event.button === 1 || event.altKey;
    if (pan) event.preventDefault();
    drag.current = { x: event.clientX, time: timeAt(event.clientX), pan, window: shown, moved: false };
  };
  const onPointerMove = event => {
    if (what.drawing) setGuide(timeAt(event.clientX));
    const d = drag.current;
    if (!d) return;
    if (Math.abs(event.clientX - d.x) > 4) d.moved = true;
    if (!d.moved) return;
    if (d.pan) {
      const shift = (event.clientX - d.x) / width * (d.window.end - d.window.start);
      setWindow(d.window.start - shift, d.window.end - shift);
    } else {
      const t = timeAt(event.clientX);
      setSelecting({ start: Math.min(d.time, t), end: Math.max(d.time, t) });
    }
  };
  const onPointerUp = event => {
    const d = drag.current;
    drag.current = null;
    if (!d || d.pan) return;
    setSelecting(null);
    if (!d.moved) return playback.seek(d.time);
    const t = timeAt(event.clientX);
    select({ start: Math.min(d.time, t), end: Math.max(d.time, t) });
    playback.seek(Math.min(d.time, t));
  };

  const sides = ['new', track_ref && 'reference', track_diff && 'difference'].filter(Boolean);
  // Returns whether it used it
  const applyKey = event => {
    if (!track_new) return false;
    // the slider's arrows change its value, the position
    const seeks = event.target === position.current && ['ArrowLeft', 'ArrowRight'].includes(event.key);
    const plain = !event.ctrlKey && !event.metaKey && !event.altKey;
    if (plain && !event.shiftKey && event.key?.toLowerCase() === 'r' && region && what.can_create) {
      annotateSelection();
      return true;
    }
    // the buttons above the tracks keep [ and ] until people select a region they marked
    const steps_presets = ['[', ']'].includes(event.key) && regions.length > 0 && !what.selected;
    if (plain && seeks) what.flush();
    else if (!steps_presets && what.onKey(event)) return true;
    if (!plain) return false;
    const seconds = event.shiftKey ? 5 : 1;
    const actions = {
      ' ': playback.toggle,
      a: () => playback.hear('new'),
      b: () => playback.hear('reference'),
      x: () => playback.hear(sides[(sides.indexOf(heard) + 1) % sides.length]),
      ArrowLeft: () => playback.seek(time - seconds),
      ArrowRight: () => playback.seek(time + seconds),
      0: () => playback.seek(looping ? region.start : 0),
      Home: () => playback.seek(looping ? region.start : 0),
      l: toggleLoop,
      '[': () => step(-1),
      ']': () => step(1),
      m: () => setMatchLoudness(!match_loudness),
      s: () => setView(view === 'waveform' ? 'spectrogram' : 'waveform'),
      '+': () => zoomBy(0.5),
      '=': () => zoomBy(0.5),
      '-': () => zoomBy(2),
      z: () => region && !zoom ? setWindow(region.start, region.end) : setZoom(null),
      '?': () => setHelp(!help),
      Escape: () => help ? setHelp(false) : select(null),
    };
    // nothing to clear: the page's Escape
    if (event.key === 'Escape' && what.editing && !help && !region) return false;
    const action = actions[event.key?.length === 1 ? event.key.toLowerCase() : event.key];
    if (!action) return false;
    action();
    return true;
  };
  // Clicks on the tracks give the focus to the position, whose arrows seek. But those that select, draw or change a region: its
  // bar has it, and the arrows move it
  const focusTracks = ({ target, ctrlKey, metaKey }) => {
    const on_region = !target.closest('.qa-audio-track') || what.drawing || ctrlKey || metaKey;
    const bar = target.closest('.qa-timeline-bar') ?? (on_region ? root.current?.querySelector('.qa-timeline-selected .qa-timeline-bar') : null);
    (bar ?? position.current)?.focus({ preventScroll: true });
  };
  const onKeyDown = event => {
    // what the app shows over the page from here, and fields
    if (!event.currentTarget.contains(event.target) || isTyping(event.target)) return;
    const on_bar = event.target.closest?.('.qa-timeline-bar');
    // its button selects it, then the keys are the viewer's
    if (on_bar && on_bar.getAttribute('aria-pressed') !== 'true' && (event.key === ' ' || event.key === 'Enter')) return;
    const on_control = !on_bar && event.target !== event.currentTarget && event.target.closest?.(`button, input, select, textarea, a, .${Classes.SLIDER}`);
    if (on_control && NAVIGATION_KEYS.includes(event.key) && !(pageKeys && ['ArrowLeft', 'ArrowRight'].includes(event.key) && !usesArrows(event.target))) return;
    if (!applyKey(event)) return;
    event.preventDefault();
    // nothing is selected anymore: Space is not for the bar
    if (on_bar && event.key === 'Escape') position.current?.focus({ preventScroll: true });
  };
  // elsewhere on the page, the arrows are the page's when there's no region to move, unless it's about this file
  useKeysAround(root, pageKeys || what.can_create || what.can_edit, pageKeys,
    event => !pageKeys && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) && !what.canEdit(what.selected) ? false : applyKey(event));

  if (loaded_new.status === 'error') return <div className="qa-audio" ref={root}>
    <Callout compact intent={Intent.WARNING} icon="warning-sign" className="qa-audio-callout">
      This browser can't decode the file ({loaded_new.error?.message ?? String(loaded_new.error)}): here is its own player.
    </Callout>
    {[[src, 'new'], [src_ref, 'reference']].filter(([url]) => url).map(([url, side]) => <div key={side} className="qa-audio-fallback">
      {src_ref && <span className="qa-audio-name"><span className="qa-audio-dot" style={{ background: colorOf(labels, side, dark) }}/>{nameOf(labels, side)}</span>}
      <BrowserAudio paused={paused} preload="metadata" src={url} aria-label={`Play ${nameOf(labels, side)}`}/>
    </div>)}
  </div>;

  const ready = !!track_new && loaded_ref.status !== 'loading';
  const top_db = spectrogramTop(dbfs(Math.max(track_new?.levels.peak ?? 0, track_ref?.levels.peak ?? 0)));
  const shown_region = selecting ?? region;
  const percent = t => `${(t - shown.start) / span * 100}%`;
  const ticks = timeTicks(shown.start, shown.end, width);
  const axis_color = dark ? 'rgba(255, 255, 255, 0.14)' : 'rgba(17, 20, 24, 0.14)';
  const lane_deps = [view, in_db, width, height, shown.start, shown.end, dark, top_db];
  const rows = [
    { side: 'new', loaded: loaded_new, track: track_new, caption },
    src_ref && { side: 'reference', loaded: loaded_ref, track: track_ref, caption: caption_ref },
    track_diff && { side: 'difference', loaded: { status: 'ready' }, track: track_diff, caption: `${nameOf(labels, 'new')} − ${nameOf(labels, 'reference')}` },
  ].filter(Boolean);
  const multiple = !!track_ref;
  const card = what.selected && !marking && ready ? annotations.renderSelectedRegion?.(what.selected) : null;

  // the keys of the tracks (a slider) and of the buttons bubble here
  // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- see above
  return <div className="qa-audio" ref={root} role="group" aria-label="Audio player" onKeyDown={onKeyDown}>
    <div className="qa-audio-toolbar">
      <Button
        icon={playing ? 'pause' : 'play'} intent={Intent.PRIMARY} size="small" disabled={!ready}
        aria-label={playing ? 'Pause' : 'Play'} title={playing ? 'Pause (Space)' : 'Play (Space)'}
        onClick={playback.toggle}
      />
      <span className="qa-audio-time"><span>{formatTime(time)}</span><span className="qa-audio-muted"> / {formatTime(duration)}</span></span>
      {src_ref && <SegmentedControl
        size="small" role="radiogroup" aria-label="What you hear" disabled={!ready || !track_ref}
        value={heard} onValueChange={playback.hear}
        options={sides.map((side, i) => ({ value: side, label: `${['A', 'B', 'Δ'][i]} · ${nameOf(labels, side)}` }))}
      />}
      {src_ref && <Tooltip
        content={track_new && track_ref ? `Played at the loudness of the quieter track (${formatLufs(Math.min(track_new.loudness, track_ref.loudness))}): the louder one doesn't win A/B. (M)` : 'Plays both tracks as loud'}
        placement="bottom" openOnTargetFocus={false}
      >
        <Switch inline className="qa-audio-switch" label="Match loudness" checked={match_loudness} disabled={!track_ref} onChange={event => setMatchLoudness(event.target.checked)}/>
      </Tooltip>}
      <span className="qa-audio-group">
        <Button
          icon="repeat" size="small" variant="minimal" active={looping} disabled={!region}
          aria-label="Loop the selection" aria-pressed={looping}
          title={region ? `Loop ${formatTime(region.start)}–${formatTime(region.end)} (L)` : 'Drag on a track to select a region, it loops'}
          onClick={toggleLoop}
        />
        {region && <Button icon="cross" size="small" variant="minimal" aria-label="Clear the selection" title="Clear the selection (Escape)" onClick={() => select(null)}/>}
      </span>
      <span className="qa-audio-volume">
        <Button
          icon={playback.volume === 0 ? 'volume-off' : playback.volume < 0.5 ? 'volume-down' : 'volume-up'} size="small" variant="minimal"
          aria-label={playback.volume === 0 ? 'Unmute' : 'Mute'} onClick={() => playback.setVolume(playback.volume === 0 ? 1 : 0)}
        />
        <Slider min={0} max={1} stepSize={0.01} labelRenderer={false} value={playback.volume} onChange={playback.setVolume} handleHtmlProps={{ 'aria-label': 'Volume' }}/>
      </span>
      <span className="qa-audio-spacer"/>
      {src_ref && <Tooltip
        content={no_difference ? `No difference: ${no_difference}` : 'New − reference: a waveform of what\'s left sample by sample (silent when identical), or where their spectra differ, in dB'}
        placement="bottom" openOnTargetFocus={false}
      >
        <Switch inline className="qa-audio-switch" label="Difference" checked={differing} disabled={!!no_difference} onChange={event => setShowDifference(event.target.checked)}/>
      </Tooltip>}
      {differing && <Tooltip
        content="Finds how late the new sound is, and aligns both before subtracting them: a delay of one sample looks like a regression"
        placement="bottom" openOnTargetFocus={false}
      >
        <Switch inline className="qa-audio-switch" label="Align" checked={aligns} onChange={event => setAligns(event.target.checked)}/>
      </Tooltip>}
      {tools}
      {computing_difference && <span className="qa-audio-meta" role="status">computing the difference…</span>}
      <SegmentedControl
        size="small" aria-label="View" value={view} onValueChange={setView}
        options={[{ value: 'waveform', label: 'Waveform' }, { value: 'spectrogram', label: 'Spectrogram' }]}
      />
      {view === 'waveform' && <Tooltip content="The waveform's height in dB, down to −60 dBFS: quiet sounds show" placement="bottom" openOnTargetFocus={false}>
        <Switch inline className="qa-audio-switch" label="dB scale" checked={in_db} onChange={event => setInDb(event.target.checked)}/>
      </Tooltip>}
      {onCollapse && <Button icon="minimize" size="small" variant="minimal" aria-label="Collapse" title="Back to the compact row" onClick={onCollapse}/>}
    </div>
    {playback.error && <Callout compact intent={Intent.WARNING} icon="warning-sign" className="qa-audio-callout">
      Could not play: {playback.error.message ?? String(playback.error)}
    </Callout>}

    {ready && regions.length > 0 && <div className="qa-audio-regions" role="group" aria-label="Regions">
      {regions.map((preset, i) => {
        const active = sameRegion(preset, region);
        const times = `${formatTime(preset.start)}–${formatTime(preset.end)}`;
        return <Button
          key={i} size="small" variant="minimal" active={active} aria-pressed={active} text={preset.label ?? times}
          title={active ? `${times}: clear the selection` : `${times}: select and loop ([ and ] go from one region to the next)`}
          onClick={() => active ? select(null) : selectPreset(preset)}
        />;
      })}
    </div>}

    {/* the keyboard has the slider below for what clicks do */}
    {/* oxlint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- see above */}
    <div
      ref={lanes} className="qa-audio-lanes" title="Press ? for the keyboard shortcuts"
      // a field that has the focus now took it from the same click: the label of the region just drawn
      onClick={event => !event.target.closest('button:not(.qa-timeline-bar)') && !document.activeElement?.matches('input, textarea') && focusTracks(event)}
    >
      {/* next to the tracks, not around them: a slider can't have the tracks' buttons in it */}
      <div
        ref={position} className="qa-audio-position"
        tabIndex={ready ? 0 : -1} role="slider" aria-label="Position"
        aria-valuemin={0} aria-valuemax={Math.round(duration * 1000) / 1000} aria-valuenow={Math.round(time * 1000) / 1000}
        aria-valuetext={`${formatTime(time)} of ${formatTime(duration)}`}
      />
      {rows.map(({ side, loaded, track, caption: text }) => {
        const color = colorOf(labels, side, dark);
        const name = nameOf(labels, side);
        const gain = playback.gains[side] ?? 0;
        const is_heard = multiple && heard === side;
        const difference_lane = side === 'difference';
        return <div key={side} className={`qa-audio-track${is_heard ? ' qa-audio-heard' : ''}`} style={{ '--qa-audio-color': color }}>
          <div className="qa-audio-header">
            {multiple && <Button
              size="small" variant="minimal" icon={playing && is_heard ? 'volume-up' : 'play'} disabled={!track}
              aria-label={`Play ${name}`} title={`Play ${name} (${{ new: 'A', reference: 'B', difference: 'X' }[side]})`}
              onClick={() => { playback.hear(side); if (!playing) playback.play(); }}
            />}
            <span className="qa-audio-name"><span className="qa-audio-dot"/>{name}</span>
            {text && <span className="qa-audio-caption">{text}</span>}
            {track && !difference_lane && <span className="qa-audio-meta">{describe(track)}</span>}
            {difference_lane && computed.delay !== undefined && <span className="qa-audio-meta">{
              computed.delay === null ? "not aligned: the sounds don't match"
                : computed.delay === 0 ? 'already aligned'
                : `aligned: ${nameOf(labels, 'new')} is ${formatDelay(Math.abs(computed.delay), track.sample_rate)} ${computed.delay > 0 ? 'late' : 'early'}`
            }</span>}
            {difference_lane && <span className="qa-audio-meta">{track.levels.peak === 0 ? 'identical samples' : `peak ${formatDb(dbfs(track.levels.peak))} · ${formatLufs(track.loudness)}`}</span>}
            {loaded.status === 'loading' && <span className="qa-audio-meta">decoding…</span>}
            {match_loudness && Math.abs(gain) >= 0.05 && <Tag minimal round title={`Played ${formatGain(gain)} to sound as loud as the other track. Turn off Match loudness to hear it as it is.`}>
              {formatGain(gain)} to match
            </Tag>}
            {track && !difference_lane && track.levels.clipped > 0 && <Tag minimal round intent={Intent.DANGER} title="Samples at full scale, in red on the waveform">
              {track.levels.clipped.toLocaleString('en')} clipped
            </Tag>}
          </div>
          <div
            className={`qa-audio-lane${what.drawing ? ' qa-audio-marking' : ''}`} style={{ height }}
            onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp}
            onPointerCancel={() => { drag.current = null; setSelecting(null); }}
            onPointerLeave={() => setGuide(null)}
            onDoubleClick={() => { if (!what.drawing) setZoom(null); }}
          >
            {track && <Lane height={height} near={near} deps={[track, track_ref, ...lane_deps, color]} draw={canvas => {
              const range = { width, height, start: shown.start, end: shown.end };
              if (view === 'spectrogram' && difference_lane) drawSpectrogram(canvas, computed.compared[0], { ...range, top_db, reference: computed.compared[1] });
              else if (view === 'spectrogram') drawSpectrogram(canvas, track, { ...range, top_db });
              else drawWaveform(canvas, track, { ...range, color, axis_color, in_db });
            }}/>}
            {loaded.status === 'loading' && <div className={`qa-audio-placeholder ${Classes.SKELETON}`}/>}
            {loaded.status === 'error' && <div className="qa-audio-lane-message">
              Could not load {name}: {loaded.error?.message ?? String(loaded.error)}
            </div>}
            {track && regions.filter(preset => !sameRegion(preset, region)).map((preset, i) => <div key={i} className="qa-audio-preset" style={{ left: percent(preset.start), width: `${(preset.end - preset.start) / span * 100}%` }}/>)}
            {track && shown_region && <div className={`qa-audio-region${view === 'spectrogram' ? ' qa-audio-region-outline' : ''}`} style={{ left: percent(shown_region.start), width: `${(shown_region.end - shown_region.start) / span * 100}%` }}/>}
            {track && what.editing && duration > 0 && <Bands what={what} drag={marking} startDrag={startMarking} shown={shown} width={width} guide={guide} outline={view === 'spectrogram'}/>}
            {track && side === 'new' && region && !selecting && what.can_create && region.end > shown.start && region.start < shown.end && <Button
              size="small" icon="annotation" text="Annotate" className="qa-audio-annotate" title={`Annotate ${formatTime(region.start)}–${formatTime(region.end)} (R)`}
              style={{ left: `clamp(4px, calc(${percent(region.start)} + 6px), calc(100% - 96px))` }}
              onPointerDown={event => event.stopPropagation()} onClick={annotateSelection}
            />}
            {track && time >= shown.start && time <= shown.end && <div className="qa-audio-playhead" style={{ left: percent(time) }}/>}
          </div>
        </div>;
      })}
      {what.editing && <Timeline
        what={what} drag={marking} startDrag={startMarking} shown={shown} width={width} time={time} guide={guide} onGuide={setGuide} loading={!ready}
        empty={`Drag here to annotate a part${src_ref ? '' : ' of the sound'}, or R then drag on the waveform. I and O: start and end at the playhead`}
      />}
    </div>
    <div className="qa-audio-footer">
      <div className="qa-audio-axis" aria-hidden="true">
        {ready && ticks.map(tick => <span key={tick.time} className="qa-audio-tick" style={{ left: percent(tick.time) }}>{tick.label}</span>)}
      </div>
      {zoom && track_new && <Overview
        tracks={[track_new, track_ref].filter(Boolean).map((track, i) => ({ track, color: colorOf(labels, i ? 'reference' : 'new', dark) }))}
        duration={duration} shown={shown} time={time} width={width} dark={dark}
        onMove={center => setWindow(center - span / 2, center + span / 2)}
      />}
      <div className="qa-audio-footer-bar">
        <span className="qa-audio-group">
          <Button icon="zoom-in" size="small" variant="minimal" aria-label="Zoom in" title="Zoom in (+, Ctrl + wheel)" disabled={!ready || span <= MIN_SPAN * 1.01} onClick={() => zoomBy(0.5)}/>
          <Button icon="zoom-out" size="small" variant="minimal" aria-label="Zoom out" title="Zoom out (−)" disabled={!zoom} onClick={() => zoomBy(2)}/>
          <Button
            icon={region && !zoom ? 'zoom-to-fit' : 'maximize'} size="small" variant="minimal" disabled={!zoom && !region}
            aria-label={region && !zoom ? 'Zoom on the selection' : 'Show everything'} title={`${region && !zoom ? 'Zoom on the selection' : 'Show everything'} (Z)`}
            onClick={() => region && !zoom ? setWindow(region.start, region.end) : setZoom(null)}
          />
        </span>
        {zoom && <span className="qa-audio-hint" title="Ctrl + wheel or pinch to zoom, Shift + wheel or Alt + drag to pan, double-click to show everything">
          {formatTime(shown.start)}–{formatTime(shown.end)}
        </span>}
        {what.message && <span className="qa-audio-hint" aria-hidden="true">{what.message}</span>}
        {what.editing && <span className="qa-timeline-status" role="status">{what.status}</span>}
        <span className="qa-audio-spacer"/>
        {view === 'spectrogram' && <span className="qa-audio-legends">
          <Legend colors={magma} low={`${top_db - SPECTROGRAM_RANGE}`} high={`${top_db} dBFS`} title="Level of each frequency, in dBFS: a full-scale sine is 0 dB"/>
          {track_diff && <Legend colors={diverging} low={`louder in ${nameOf(labels, 'reference')} −${DIFFERENCE_RANGE}`} high={`+${DIFFERENCE_RANGE} dB louder in ${nameOf(labels, 'new')}`} title="New − reference, in dB: blue where the new track is louder, orange where the reference is. Dim where both are quiet."/>}
        </span>}
        <Button icon="key-command" size="small" variant="minimal" aria-label="Keyboard shortcuts" title="Keyboard shortcuts (?)" active={help} onClick={() => setHelp(!help)}/>
      </div>
    </div>
    {card && <RegionCard root={root} find={() => root.current?.querySelector('.qa-timeline-selected .qa-timeline-bar') ?? root.current?.querySelector('.qa-timeline-scroll')}>{card}</RegionCard>}
    {help && <Shortcuts onClose={() => setHelp(false)} keys={what.editing ? regionShortcuts(what,
      { keys: '← / →', what: 'Move the selected region by about a pixel: less when zoomed in. Shift: 10 times more' }, { keys: 'Alt + ← / →', what: 'Move its end only' }) : []}/>}
  </div>;
};

// When zoomed in: everything, small, with the window shown. Click or drag to move it.
const Overview = ({ tracks, duration, shown, time, width, dark, onMove }) => {
  const dragging = useRef(false);
  const timeAt = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    return Math.max(0, Math.min(1, (event.clientX - rect.left) / (rect.width || 1))) * duration;
  };
  return <div
    className="qa-audio-overview" aria-hidden="true" title="Drag to move what's shown"
    onPointerDown={event => { event.currentTarget.setPointerCapture?.(event.pointerId); dragging.current = true; onMove(timeAt(event)); }}
    onPointerMove={event => dragging.current && onMove(timeAt(event))}
    onPointerUp={() => { dragging.current = false; }}
  >
    <Lane height={20} deps={[tracks[0].track, tracks[1]?.track, tracks[0].color, width, duration, dark]} draw={canvas => drawSplitWaveform(canvas, tracks, {
      width, height: 20, start: 0, end: duration, axis_color: dark ? 'rgba(255, 255, 255, 0.14)' : 'rgba(17, 20, 24, 0.14)',
    })}/>
    <div className="qa-audio-overview-window" style={{ left: `${shown.start / duration * 100}%`, width: `${(shown.end - shown.start) / duration * 100}%` }}/>
    <div className="qa-audio-playhead" style={{ left: `${time / duration * 100}%` }}/>
  </div>;
};

// The full viewer, or with `compact` a row that expands into it: in place, or with onExpand, wherever the page wants
// (e.g. full screen). See FullAudioViewer and CompactAudioViewer for the props.
export const AudioViewer = ({ compact = false, onExpand, ...props }) => {
  const [expanded, setExpanded] = useState(false);
  if (compact && !expanded) return <CompactAudioViewer {...props} onExpand={onExpand ?? (() => setExpanded(true))}/>;
  return <FullAudioViewer {...props} height={compact ? undefined : props.height} onCollapse={compact ? () => setExpanded(false) : undefined}/>;
};
