// Compares a video with a reference, or with another video the app offers (e.g. the run's input): they play in sync, frame by frame, side by side, with a wipe, one at a time
// (single), or as their difference, between them or alone. Zoom (wheel, pinch) and pan (drag) apply to all.
// It looks and works like the image viewer (src/image-viewer/), with its styles, difference methods and display
// adjustments, and doesn't depend on QA-Board: VideoViewer.jsx gives it the runs' files and the server's data.
//
// The values of the pixels are the decoded ones (the file's, from `getPixels`), else those displayed (the browser's 8-bit
// RGB). We say what can mislead: a lossy file, videos that show different frames. Not that all is well: people expect it.
import { memo, useCallback, useEffect, useEffectEvent, useId, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import { DEFAULT_DIFF, normalizeDiff } from '../../image-viewer/metrics';
import { ALL_CHANNELS } from '../../image-viewer/histogram';
import { MODES } from '../../image-viewer/modes';
import { changedAdjustments, filterPrimitives, normalizeAdjustments } from '../../image-viewer/adjustments';
import { AdjustmentsPanel, DiffLegend, DiffSettings, Histogram, RegionsMenu, RegionsStrip } from '../../image-viewer/panels';
import { PixelTiles } from '../../image-viewer/pixelTiles';
import { regionAsYaml, scaleRegion } from '../../image-viewer/regions';
import { imageColors } from '../../image-viewer/sources';
import { formatSize, sizesDiffer } from '../../image-viewer/grid';
import { compareTag, CompareWithMenu, pickedImage } from '../../image-viewer/compareWith';
import { Button, FilterPrimitive, Icon, MenuDivider, MenuItem, Popover, Segmented, Spinner, useControllable } from '../../image-viewer/ui';
import { clampRect, nudgeRect, rectToScreen, regionFrame } from '../../image-viewer/regionEditing';
import '../../image-viewer/image-viewer.css';

import { fitInterval, isTimed, windowAround, windowWith } from '../timeline/intervals';
import { regionShortcuts } from '../timeline/shortcuts';
import { isForEditor, useTimeRegions } from '../timeline/useTimeRegions';

import { SyncedPlayback } from './syncedPlayback';
import { endOfFrames, framesIn, framesOf, isAway, isBox, moveEnd, PictureRegions, resizeBox, VideoTrack, WholeRegions } from './annotations';
import { videoSurface } from './surface';
import { FIT, clampView, fitRegion, panBy, regionRect, transformOf, videoPointAt, zoomAt, zoomLimits, zoomTo } from './viewTransform';
import { Transport, RATES } from './Transport';
import { DiffLayer, HighlightLayer, Minimap, PixelValues, RegionOutline } from './overlays';
import { FrameBadge, InfoPanel, lossyNote, Readout, Shortcuts, ValuesBadge, ValuesPanel } from './panels';
import { frameCanvas } from './frames';
import { layoutPanes, paneAt } from './layout';
import { loopOf } from './loops';
import { frameIndex, frameNumber, frameRange, FROM_ZERO } from './numbering';
import { copyFrame, mediaErrorMessage, saveFrame, usePreference } from './utils';
import './videos.css';

const GAP = 4;
const ZOOM_STEP = 1.5;
// a press that moves less is a click
const CLICK_SLOP = 4;
// grab the wipe's divider that close
const WIPE_GRAB = 14;
// what the track of the regions people mark takes under the videos, with two lanes
const TRACK_ROOM = 68;

const NO_ANNOTATIONS = {};
const basename = url => decodeURIComponent((url ?? 'video').split(/[?#]/)[0].split('/').pop()).replace(/\.[^.]+$/, '');
const clamp = (x, min, max) => Math.min(max, Math.max(min, x));
const other_letter = letter => letter === 'A' ? 'B' : 'A';
// What picking a region where the videos differ does: they differ for some time (a loop shows it), and there's an instant
// where they differ most (to read its pixels)
const REGION_PLAYS = [
  { value: 'loop', label: 'Loop', icon: 'repeat', title: 'Picking a region plays the frames where it differs in a loop, with a bit of the video before and after (l)' },
  { value: 'frame', label: 'Worst frame', icon: 'pause', title: 'Picking a region pauses on the one frame where it differs most (l)' },
];
// Blind comparisons: which side is A
const coin_flip = () => Math.random() < 0.5;
// Touch screens have no tooltips: they keep the gestures' hint (like the image viewer's touchFirst)
const touch_first = () => typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  && window.matchMedia('(hover: none) and (pointer: coarse)').matches;
// With quietToolbar: the tools that show only when the pointer is over the viewer or it has the focus, like the image
// viewer's (image-viewer.css). Not the ones that say what's on, e.g. a blind test or adjusted colors
const SECONDARY = 'qiv-secondary';

// The size, duration and error of a <video> or <img>. We read them from the element:
// it can load before React commits it, and React drops the events of elements it hasn't committed.
const MEDIA_EVENTS = ['loadedmetadata', 'loadeddata', 'resize', 'durationchange', 'error', 'emptied', 'load'];
const useMediaInfo = element => {
  const subscribe = useCallback(onChange => {
    if (!element) return () => {};
    MEDIA_EVENTS.forEach(type => element.addEventListener(type, onChange));
    return () => MEDIA_EVENTS.forEach(type => element.removeEventListener(type, onChange));
  }, [element]);
  const state = useSyncExternalStore(subscribe, () => {
    if (!element) return '';
    if (element instanceof HTMLImageElement) {
      const failed = element.complete && !element.naturalWidth && !!element.getAttribute('src');
      return JSON.stringify([element.naturalWidth, element.naturalHeight, null, failed ? 4 : null, null]);
    }
    const loaded = element.readyState >= 1;
    return JSON.stringify([loaded ? element.videoWidth : 0, loaded ? element.videoHeight : 0, loaded ? element.duration : null, element.error?.code ?? null, element.error?.message ?? null]);
  });
  return useMemo(() => {
    if (!state) return undefined;
    const [width, height, duration, code, message] = JSON.parse(state);
    return { width, height, duration, error: code ? { code, message } : null };
  }, [state]);
};

const VideoError = ({ error, src, name }) => <div className="qiv-message qiv-pane-message video-message">
  <strong>Can't play {name ? `the ${name} video` : 'this video'}</strong>
  <span>{mediaErrorMessage(error)}</span>
  {(error.code === 3 || error.code === 4) && <span className="video-message-hint">
    Browsers play H.264, VP9 or AV1 videos (.mp4, .webm). To convert:{' '}
    <code>ffmpeg -i input -c:v libx264 -pix_fmt yuv420p -movflags +faststart output.mp4</code>
  </span>}
  {src && <a href={src} target="_blank" rel="noopener noreferrer">Open the file</a>}
</div>;

// Keyboard shortcuts work for the viewer in full screen, else under the mouse, else with the focus
let hovered_viewer = null;


export const VideoCompare = ({
  // { url, label?, color?, textColor?, href?, info?, size?, numbering? }: info is what's in the file (backend/videos.py),
  // size its bytes, numbering how the project numbers its frames (numbering.js)
  video,
  reference: reference_video = null,
  // Other videos to compare with instead of the reference, like the image viewer's (image-viewer/compareWith.jsx), e.g.
  // the run's input: [{ id, video, label?, group?, detail?, title? }], `video` like `reference`. The one picked
  // (`compared`, its id, controlled with onComparedChange) takes the reference's place. `differences`, `regionSets`...
  // are for the videos shown: the app gives those of the pair picked.
  compareWith = [],
  compared: compared_prop,
  defaultCompared = null,
  onComparedChange,
  // where a pick applies, e.g. every run of a page or this one: [{ value, label, title?, phrase? }]
  compareScopes = [],
  compareScope: compare_scope_prop,
  onCompareScopeChange,
  // e.g. "this run", when it compares with another video than the others
  comparedNote,
  // when the reference is the same file: shown once, and said
  same = false,
  fps,
  poster,
  posterReference,
  // the decoded values of a frame: (frame, { x, y, w, h }, { signal }) => Promise, frame: { ...video, frame }
  getPixels,
  // without getPixels: why the decoded values aren't available
  decodedUnavailable,
  // how much the videos differ, frame by frame: { frames: [{ time, value, regions, ... }], loading, error, load() }
  differences,
  // regions of interest, like the image viewer's: [{ id, label, regions, loading, error, load, perFrame }]
  regionSets = [],
  infoLoading = false,
  infoError = null,
  // why there's no info, when nothing failed: e.g. visitors have to sign in
  infoUnavailable,
  maxHeight = window_height => window_height - 300,
  // the videos pause when it becomes true, e.g. when the page hides them
  paused = false,
  // the frame to go to: { frame }, its number. Again when the object changes
  goTo,
  notice,
  className = '',
  style,
  // many viewers on a page: the secondary tools show on hover, like the image viewer's
  quietToolbar = false,
  // animated images (.webp, .gif): the browser plays them on its own
  animation = false,
  // editableRegions, selectedRegion, onRegionSelect, onRegionCreate, onRegionChange...: regions of the video people mark, a box and
  // the frames where it's there, over the new video and on a track under the controls (annotations.jsx). The same props for all
  // the viewers: docs/design/annotations-editor.md
  // onMedia({ duration, snap(time), frameAt(time) }): the duration and the frames are known, or known better. snap: the start of a
  // frame, for the times people type. onMarkingChange(bool): a start is marked and waits for its end: Esc is for the viewer
  // pageKeys: the page is about this video. The keys work wherever the focus is, but in fields, menus and lists
  pageKeys = false,
  ...annotations
}) => {
  const [compared_id, setCompared] = useControllable(compared_prop, defaultCompared, onComparedChange);
  const alternative = compared_id != null ? compareWith.find(candidate => candidate.id === compared_id) ?? null : null;
  // e.g. a file the other runs have, but not this one: we show the reference and say it
  const missing = compared_id != null && !alternative ? compared_id : null;
  const reference = alternative ? pickedImage(alternative, alternative.video) : reference_video;
  const reference_name = reference_video?.label ?? 'reference';
  const the_reference = reference_name === 'reference' ? 'the reference' : reference_name;
  const comparing = !!reference;
  const labels = { new: video.label ?? 'new', reference: reference?.label ?? 'reference' };
  const [controller] = useState(() => new SyncedPlayback({ fps: Number(fps) }));
  useEffect(() => controller.setFps(Number(fps)), [controller, fps]);

  // the <video> (or <img>) elements. The videos are attached to the controller
  const [element_new, setElementNew] = useState(null);
  const [element_ref, setElementRef] = useState(null);
  const video_new = animation ? null : element_new;
  const video_ref = animation || !comparing ? null : element_ref;
  useEffect(() => {
    if (!video_new) return;
    controller.attach(video_new, video_ref);
    return () => controller.detach();
  }, [controller, video_new, video_ref]);
  // the frames' timestamps: exact frame numbers
  const times_new = video.info?.times;
  const times_ref = reference?.info?.times;
  useEffect(() => controller.setFrameTimes(video_new, times_new), [controller, video_new, times_new]);
  useEffect(() => controller.setFrameTimes(video_ref, times_ref), [controller, video_ref, times_ref]);
  const info_new = useMediaInfo(element_new);
  const info_ref = useMediaInfo(comparing ? element_ref : null);
  const sizes = { new: info_new?.width ? info_new : null, reference: info_ref?.width ? info_ref : null };

  const [stored_mode, setMode] = usePreference('mode', 'side-by-side');
  const modes = animation ? MODES.filter(m => m.value !== 'difference') : MODES;
  const mode = comparing ? (modes.some(m => m.value === stored_mode) ? stored_mode : 'side-by-side') : 'no-reference';
  const [diff_setting, setDiff] = usePreference('diff', DEFAULT_DIFF);
  const diff = normalizeDiff(diff_setting);
  const diff_layout = diff_setting?.layout === 'alone' ? 'alone' : 'between';
  const toggleDiffLayout = () => setDiff({ ...diff, layout: diff_layout === 'alone' ? 'between' : 'alone' });
  const [adjustments_setting, setAdjustments] = useState(undefined);
  const adjustments = normalizeAdjustments(adjustments_setting);
  const [values_setting, setValuesSetting] = usePreference('values', 'decoded');
  const values_source = values_setting === 'off' ? 'off' : (values_setting === 'display' || !getPixels) ? 'display' : 'decoded';
  const last_values = useRef('decoded');
  const [values_drawn, setValuesDrawn] = useState(null);
  const [tiles] = useState(() => new PixelTiles());
  useLayoutEffect(() => tiles.setGetPixels(getPixels));
  useEffect(() => () => tiles.dispose(), [tiles]);
  const [touch] = useState(touch_first);
  const [swapped, setSwapped] = useState(false);
  const [blind, setBlind] = useState(null);
  const hidden = !!blind && !blind.revealed;
  const names = !blind ? labels
    : blind.revealed ? { new: `${labels.new} · ${blind.a}`, reference: `${labels.reference} · ${other_letter(blind.a)}` }
    : { new: blind.a, reference: other_letter(blind.a) };
  const nextBlindStep = () => {
    if (!blind) {
      const coin = coin_flip();
      setSwapped(coin);
      setBlind({ a: coin ? 'B' : 'A', revealed: false });
    } else if (!blind.revealed) setBlind({ ...blind, revealed: true });
    else {
      setBlind(null);
      setSwapped(false);
    }
  };
  const [wipe, setWipe] = useState(0.5);
  const [view, setView] = useState(FIT);
  const [base, setBase] = useState(10);
  const [show_histogram, setShowHistogram] = useState(false);
  // The channels the histogram shows, and the range of values it highlights on the videos (with the channels shown)
  const [histogram_channels, setHistogramChannels] = useState(ALL_CHANNELS);
  const [highlight_range, setHighlightRange] = useState(null);
  const highlight = show_histogram && !animation && highlight_range ? { ...highlight_range, channels: histogram_channels } : null;
  const [diff_error, setDiffError] = useState(null);
  const [message, setMessage] = useState(null);
  // where the pointer is: { x, y, pane... }, from `local`
  const [pointer, setPointer] = useState(null);
  // The pixel users pinned with a click (Shift+click in Single), { u, v } in [0, 1] of the frames: its values stay while the mouse moves,
  // e.g. to select them or switch modes, until users unpin it or the mouse leaves the viewer and comes back
  const [pinned, setPinned] = useState(null);
  const left_pinned = useRef(false);
  const unpin = () => {
    left_pinned.current = false;
    setPinned(null);
  };
  const [gesture_kind, setGestureKind] = useState(null);
  const diff_canvas = useRef(null);

  // Layout: as wide as we can, as high as the window allows
  const root = useRef(null);
  const header = useRef(null);
  const [available, setAvailable] = useState(0);
  const [header_height, setHeaderHeight] = useState(0);
  const [window_height, setWindowHeight] = useState(() => window.innerHeight);
  useLayoutEffect(() => {
    const element = header.current;
    const measure = () => {
      setAvailable(element.clientWidth);
      setHeaderHeight(element.offsetHeight);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const onResize = () => setWindowHeight(window.innerHeight);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const [fullscreen, setFullscreen] = useState(false);
  useEffect(() => {
    const onChange = () => setFullscreen(!!root.current && document.fullscreenElement === root.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);
  const can_fullscreen = typeof document !== 'undefined' && !!document.fullscreenEnabled;
  // In full screen, the videos take the room left by the header, the transport and the histogram, centered in it
  const area = useRef(null);
  const [area_height, setAreaHeight] = useState(0);
  useLayoutEffect(() => {
    const element = area.current;
    if (!fullscreen || !element) return;
    const measure = () => setAreaHeight(element.clientHeight);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [fullscreen]);

  // the zoom, pan and layout follow the new video, or the reference's if the new one can't play
  const main = sizes.new ?? sizes.reference;
  const aspect = main ? main.width / main.height : 16 / 9;
  const side_by_side = mode === 'side-by-side';
  const diff_between = mode === 'difference' && diff_layout === 'between';
  const columns = side_by_side ? 2 : diff_between ? 3 : 1;
  // the transport fits in the window too
  const has_track = !animation && (!!annotations.onRegionCreate || !!annotations.editableRegions?.some(isTimed));
  const max_height = Math.max(160, fullscreen
    ? area_height || window_height - header_height - 90
    : (typeof maxHeight === 'function' ? maxHeight(window_height) : maxHeight) - (has_track ? TRACK_ROOM : 0));
  // in full screen, the panes stack when it makes them much larger, e.g. wide videos on a portrait screen, and they grow
  // as we zoom, to fill the screen
  const grid = layoutPanes({ count: columns, width: available, height: max_height, aspect, gap: GAP, stack: fullscreen, grow: fullscreen ? view.zoom : null });
  // `pane` is what shows. We zoom and pan in `max_pane`, whose size doesn't change with the zoom
  const { pane, max_pane } = grid;
  const current_view = clampView(view, max_pane, main);
  const limits = zoomLimits(pane, main);
  const zoom_percent = Math.round(100 * current_view.zoom / limits.native);

  const first = swapped ? 'reference' : 'new';
  const second = swapped ? 'new' : 'reference';
  const order = [first, second];
  const swap = () => setSwapped(s => !s);
  // The toggle, like the image viewer's, never changes the mode: in single mode it shows the other video, else the
  // videos swap sides, or the difference its order
  const single = mode === 'single';
  const diff_alone = mode === 'difference' && diff_layout === 'alone';
  const flip = swap;
  const flip_title = single ? `Show the ${names[second]} video`
    : diff_alone ? `Swap the difference: ${names[second]} − ${names[first]}`
    : `Swap the sides: ${names[second]} | ${names[first]}`;
  const pickMode = value => {
    if (value === mode && value === 'single') swap();
    else if (value === mode && value === 'difference') toggleDiffLayout();
    else setMode(value);
    // the keys go to the videos, not to the buttons (arrows would change the mode)
    stage.current?.focus({ preventScroll: true });
  };

  // What each pane shows: 'new', 'reference' or 'diff', from the left
  const contents = side_by_side ? order
    : diff_between ? [first, 'diff', second]
    : mode === 'difference' ? ['diff']
    : mode === 'wipe' ? [first, second]
    : [first];

  // what event handlers need
  const layout = useRef({});
  useLayoutEffect(() => {
    layout.current = { pane, max_pane, grid, main, view: current_view, mode, wipe, comparing, limits, modes };
  });

  // where a mouse event is, in the coordinates of `max_pane`: it stays right when the panes grow under the pointer
  const stage = useRef(null);
  const local = event => {
    const rect = stage.current.getBoundingClientRect();
    const { grid } = layout.current;
    const at = paneAt(grid, event.clientX - rect.left, event.clientY - rect.top);
    return { ...at, x: at.x + grid.margin.x, y: at.y + grid.margin.y, clientX: event.clientX, clientY: event.clientY };
  };

  // Only viewers near the screen compute their difference
  const [visible, setVisible] = useState(true);
  useEffect(() => {
    if (typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { rootMargin: '200px 0px' });
    observer.observe(stage.current);
    return () => observer.disconnect();
  }, []);

  // The regions people mark, their boxes in the pixels of the new video
  const region_editor = useRef(null);
  const [surface] = useState(videoSurface);
  const [frames_in_time] = useState(() => framesOf(controller));
  const frame_duration = useSyncExternalStore(controller.subscribe, () => controller.frameDuration);
  // the part of the video the track shows, null for everything
  const [track_window, setTrackWindow] = useState(null);
  // those that browsers record often don't say how long they are
  const duration = animation || !info_new?.width ? 0 : info_new.duration > 0 ? info_new.duration : endOfFrames(times_new);
  const no_times = !animation && !!info_new?.width && !duration && !infoLoading ? "The file doesn't say how long it is: times can't be marked" : undefined;
  const showTimes = (region, around) => {
    const next = around ? windowAround(region, duration) : track_window && windowWith(region, track_window, duration);
    if (next) setTrackWindow(next.end - next.start >= duration ? null : next);
  };
  const what = useTimeRegions(animation ? NO_ANNOTATIONS : annotations, {
    duration,
    no_times,
    frames: frames_in_time,
    frames_key: times_new ?? frame_duration,
    frameAt: time => controller.frameAt(time),
    time: () => controller.time,
    isPlaying: () => controller.playing,
    seek: time => controller.seek(time),
    play: () => controller.play(),
    playOnce: region => {
      const range = framesIn(region, controller);
      if (range) controller.playOnce(range);
    },
    setLoop: region => controller.setRange(region ? framesIn(region, controller) : null),
    // the last frame it has: the end is the next one's
    seekEnd: region => controller.seek(controller.timeOfFrame(framesIn(region, controller)?.end ?? 0)),
    drawing_hint: 'Drag on the picture for an area, or on the track for a moment. R or Esc to stop',
    show: region => {
      const box = isBox(region) && sizes.new ? fitRegion(scaleRegion(region, sizes.new), layout.current.max_pane, sizes.new, 0.6) : null;
      // again: everything
      const is_large = box ? Math.abs(view.zoom - box.zoom) < 1e-3 && Math.abs(view.cx - box.cx) < 1e-3 && Math.abs(view.cy - box.cy) < 1e-3 : track_window !== null;
      if (is_large) {
        setView(FIT);
        setTrackWindow(null);
        return;
      }
      if (box) setView(box);
      if (isTimed(region)) showTimes(region, true);
    },
    reveal: region => showTimes(region, false),
    focus: region => {
      if (isTimed(region)) {
        controller.seek(region.start);
        showTimes(region, false);
      }
      if (!isBox(region) || !sizes.new) return;
      const { max_pane } = layout.current;
      const box = scaleRegion(region, sizes.new);
      const { left, top, width, height } = regionRect(box, current_view, max_pane, sizes.new);
      // out of view, or too small to see
      if (left < 0 || top < 0 || left + width > max_pane.width || top + height > max_pane.height || Math.max(width, height) < 24)
        setView(fitRegion(box, max_pane, sizes.new, 0.4));
    },
    nudge: (region, key, { shift, alt }) => {
      if (!isBox(region)) {
        const by = { ArrowLeft: -1, ArrowRight: 1 }[key];
        return alt && by && isTimed(region) ? moveEnd(region, by, shift, { duration, frames: frames_in_time }) : null;
      }
      if (isAway(region, controller)) {
        controller.seek(region.start);
        return true;
      }
      const bounds = regionFrame(region, sizes.new);
      return alt ? resizeBox(region, key, shift, bounds) : nudgeRect(region, key, { shift }, bounds);
    },
    copyOf: region => isBox(region) ? clampRect({ ...region, x: region.x + 10, y: region.y + 10 }, regionFrame(region, sizes.new)) : null,
  });
  useLayoutEffect(() => {
    surface.update(current_view, pane, sizes.new, {
      zoomBy: (client_x, client_y, factor) => {
        const point = local({ clientX: client_x, clientY: client_y });
        setView(view => zoomAt(view, factor, point, max_pane, main));
      },
      panBy: (dx, dy) => setView(view => panBy(view, dx, dy, max_pane, main)),
    });
  });
  // A box drawn is on the frame shown, that people see now: then they play or step, and O sets its end
  const told_end = useRef(false);
  const createBox = box => {
    if (!(duration > 0)) {
      what.say(no_times ?? null);
      return null;
    }
    const now = controller.time;
    const at = frames_in_time.at(now);
    const times = fitInterval({ start: what.pending !== null ? Math.min(what.pending, at) : at, end: frames_in_time.next(now) }, { duration, frames: frames_in_time });
    picked.current = true;
    const id = what.create({ ...box, ...times });
    if (!told_end.current) what.say('On this frame only. Play or step to where it ends, then press O');
    told_end.current = true;
    return id;
  };
  const marks_frames = (what.can_create || what.can_edit) && duration > 0 && !infoLoading && !times_new;
  // Without the frames' timestamps, we need their rate to say which one people mark: it takes some seeks, once, before they start
  useEffect(() => {
    if (marks_frames) controller.learnFrames();
  }, [controller, marks_frames, video_new]);

  // Gestures: click to pin a pixel (in Single, to show the other video), drag to pan (or move the wipe), pinch to zoom
  const gesture = useRef(null);
  const pointers = useRef(new Map());
  const startGesture = next => {
    gesture.current = next;
    setGestureKind(next?.kind ?? null);
  };
  // The selected region's box, out of its time: a click on it goes there. The editor doesn't tell, it's selected already
  const picked = useRef(false);
  const pressed_away = useRef(null);
  const onPressAnything = event => {
    picked.current = false;
    pressed_away.current = null;
    const region = what.selected;
    const transform = surface.getTransform();
    const editor = root.current.querySelector('.qiv-editor');
    if (event.button !== 0 || !isAway(region, controller) || !transform?.scale || !editor) return;
    const label = event.target.closest('.qiv-outline-label');
    if (!label && event.target.closest('a, button, input, textarea, .qiv-edit-panel, .qiv-minimap')) return;
    const pane = editor.getBoundingClientRect();
    const { left, top, width, height } = rectToScreen(region, regionFrame(region, sizes.new), transform);
    const x = event.clientX - pane.left - left, y = event.clientY - pane.top - top;
    if (label ? label.dataset.region === String(region.id) : x >= 0 && y >= 0 && x <= width && y <= height) pressed_away.current = { x: event.clientX, y: event.clientY };
  };
  const goToAway = event => {
    const pressed = pressed_away.current;
    pressed_away.current = null;
    if (pressed && !picked.current && Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y) < CLICK_SLOP) what.go(what.selected);
  };
  const onPointerDown = event => {
    // links in error messages, the minimap...
    if (event.button !== 0 || event.target.closest('a, button, .video-message, .qiv-minimap')) return;
    stage.current.focus({ preventScroll: true });
    event.currentTarget.setPointerCapture?.(event.pointerId);
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    const { view, mode, wipe, pane, grid } = layout.current;
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      startGesture({ kind: 'pinch', distance: Math.hypot(a.x - b.x, a.y - b.y), view });
      return;
    }
    const point = local(event);
    if (mode === 'wipe' && Math.abs(point.x - grid.margin.x - wipe * pane.width) < WIPE_GRAB) {
      startGesture({ kind: 'wipe' });
      return;
    }
    startGesture({ kind: 'press', x: event.clientX, y: event.clientY, view });
  };
  const onPointerMove = event => {
    const point = local(event);
    setPointer(point);
    // back on the videos after leaving them: follow the pointer again
    if (left_pinned.current) unpin();
    const g = gesture.current;
    if (!g) return;
    const { pane, max_pane, grid, main, mode, limits } = layout.current;
    if (pointers.current.has(event.pointerId)) pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (g.kind === 'pinch') {
      const [a, b] = [...pointers.current.values()];
      if (!b) return;
      const center = local({ clientX: (a.x + b.x) / 2, clientY: (a.y + b.y) / 2 });
      setView(zoomAt(g.view, Math.hypot(a.x - b.x, a.y - b.y) / g.distance, center, max_pane, main));
      return;
    }
    if (g.kind === 'press') {
      if (Math.hypot(event.clientX - g.x, event.clientY - g.y) < CLICK_SLOP) return;
      const zoomed = g.view.zoom > Math.max(1, limits.min) + 1e-3;
      startGesture({ ...g, kind: zoomed ? 'pan' : mode === 'wipe' ? 'wipe' : 'none' });
    }
    if (gesture.current.kind === 'pan') setView(panBy(g.view, event.clientX - g.x, event.clientY - g.y, max_pane, main));
    if (gesture.current.kind === 'wipe') setWipe(clamp((point.x - grid.margin.x) / pane.width, 0, 1));
  };
  // A click pins the pixel, like in the image viewer, or unpins it: on it again, or outside the frames.
  // In Single, a click shows the other video, and Shift+click pins
  const pinAt = event => {
    const { view, max_pane, main } = layout.current;
    if (!main) return;
    const { u, v } = videoPointAt(local(event), view, max_pane, main);
    const width = sizes.new?.width ?? 1;
    const height = sizes.new?.height ?? 1;
    const same = pinned && Math.floor(u * width) === Math.floor(pinned.u * width) && Math.floor(v * height) === Math.floor(pinned.v * height);
    left_pinned.current = false;
    setPinned(u < 0 || u >= 1 || v < 0 || v >= 1 || same ? null : { u, v });
  };
  const onPointerUp = event => {
    pointers.current.delete(event.pointerId);
    if (gesture.current?.kind === 'press') {
      // a region there, or out of the one selected
      const on_region = region_editor.current?.click(event);
      if (on_region) setPointer(local(event));
      else if (mode === 'single' && !event.shiftKey) flip();
      else if (!animation) pinAt(event);
    }
    startGesture(pointers.current.size > 0 && gesture.current?.kind === 'pinch' ? { kind: 'none' } : null);
    goToAway(event);
  };
  const onPointerCancel = event => {
    pointers.current.delete(event.pointerId);
    startGesture(null);
  };

  // The wheel zooms. React's onWheel is passive: it can't stop the page from scrolling
  useEffect(() => {
    const element = stage.current;
    const onWheel = event => {
      if (event.target.closest('.qiv-minimap')) return;
      event.preventDefault();
      const lines = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1;
      // trackpad pinches are wheel events with ctrlKey, and small deltas
      const factor = Math.exp(-event.deltaY * lines * (event.ctrlKey ? 0.01 : 0.002));
      const { max_pane, main } = layout.current;
      const point = local(event);
      // many wheel events can come before we render again
      setView(view => zoomAt(view, factor, point, max_pane, main));
    };
    element.addEventListener('wheel', onWheel, { passive: false });
    return () => element.removeEventListener('wheel', onWheel);
  }, []);
  const zoomBy = factor => {
    const { max_pane, main } = layout.current;
    setView(view => zoomTo(view, view.zoom * factor, max_pane, main));
  };
  const actualSize = () => {
    const { max_pane, main, limits } = layout.current;
    setView(view => zoomTo(view, limits.native, max_pane, main));
  };

  // Regions of interest: the set shown, and its region. Picking a region shows it: zoomed on, at its frame.
  const [selected_set, setSelectedSet] = useState(() => regionSets.some(set => set.id === 'presets') ? 'presets' : null);
  const [region_index, setRegionIndex] = useState(0);
  const active_set = selected_set ? regionSets.find(set => set.id === selected_set) ?? null : null;
  const snapshot_frame = useFrameIndex(controller, !!active_set?.perFrame);
  const set_regions = active_set?.perFrame ? active_set.regionsAt?.(snapshot_frame) ?? null : active_set?.regions ?? null;
  const index = Math.min(region_index, Math.max(0, (set_regions?.length ?? 1) - 1));
  const active_region = set_regions?.[index] ?? null;
  const [stored_plays, setRegionPlays] = usePreference('region-plays', 'loop');
  const region_plays = stored_plays === 'frame' ? 'frame' : 'loop';
  const difference_times = differences?.frames?.map(frame => frame.time);
  const loopFor = region => Number.isInteger(region?.start) && Number.isInteger(region.frame)
    ? loopOf(region, controller.times ?? difference_times, video.info?.keyframes) : null;
  const showRegion = (region, plays = region_plays) => {
    if (!region || !main) return;
    const { max_pane } = layout.current;
    setView(fitRegion(scaleRegion(region, main), max_pane, main));
    const loop = plays === 'loop' ? loopFor(region) : null;
    if (loop) controller.loopOver(loop);
    else {
      controller.setRange(null);
      if (Number.isInteger(region.frame)) controller.seekFrame(region.frame);
    }
  };
  const pickRegionPlays = plays => {
    setRegionPlays(plays);
    showRegion(active_region, plays);
  };
  const has_moments = !active_set?.perFrame && !!loopFor(active_region);
  // the loop was for a region of the videos compared until then
  useEffect(() => controller.setRange(null), [controller, reference?.url]);
  // regions that people asked for, once they're found
  const awaited_set = useRef(null);
  const onRegionsFound = useEffectEvent(() => {
    awaited_set.current = null;
    showRegion(set_regions?.[0]);
  });
  const found = !!active_set?.regions;
  const active_id = active_set?.id ?? null;
  useEffect(() => {
    if (found && awaited_set.current === active_id) onRegionsFound();
  }, [found, active_id]);
  useEffect(() => {
    if (active_set && !active_set.regions && !active_set.loading && !active_set.error) active_set.load?.();
  }, [active_set]);
  const selectSet = id => {
    setSelectedSet(id);
    setRegionIndex(0);
    if (!id) {
      setView(FIT);
      controller.setRange(null);
    }
    const set = regionSets.find(s => s.id === id);
    const frame = controller.getSnapshot().frame;
    const regions = set?.perFrame ? set.regionsAt?.(frame) : set?.regions;
    awaited_set.current = set && !set.regions ? id : null;
    if (regions?.[0]) showRegion(regions[0]);
  };
  const selectRegion = next => {
    setRegionIndex(next);
    showRegion(set_regions?.[next]);
  };
  const stepRegion = step => {
    const count = set_regions?.length ?? 0;
    if (count > 0) selectRegion((index + step + count) % count);
  };

  // The frames where the videos differ most: n and N go from one to the next
  const difference_frames = differences?.frames;
  const peaks = useMemo(() => differencePeaks(difference_frames), [difference_frames]);
  const stepDifference = step => {
    if (!peaks.length) return false;
    const current = controller.frameAt(controller.time) ?? 0;
    const next = step > 0 ? peaks.find(i => i > current) ?? peaks[0] : [...peaks].reverse().find(i => i < current) ?? peaks[peaks.length - 1];
    controller.seekFrame(next);
    return true;
  };

  const notify = text => {
    setMessage(text);
    setTimeout(() => setMessage(m => m === text ? null : m), 2500);
  };
  // Frames are numbered like the project does: only what people read and type, the rest counts from 0
  const numbering = video.numbering ?? FROM_ZERO;
  const numberings = { new: numbering, reference: reference?.numbering ?? FROM_ZERO };
  const [asking_frame, setAskingFrame] = useState(false);
  const goToNumber = async number => {
    const found = await controller.goToFrame(frameIndex(number, numbering));
    const count = controller.frameCount;
    if (found === false) notify(`Frame ${number} isn't in this video${count ? `: it has ${frameRange(count, numbering)}` : ''}`);
    return found;
  };
  const onGoToEvent = useEffectEvent(goToNumber);
  // once we can: the video is there, and we know its frames' timestamps, or that we won't
  const can_go = !!video_new && !!sizes.new && !infoLoading;
  const went_to = useRef(null);
  useEffect(() => {
    if (!goTo || !can_go || went_to.current === goTo) return;
    onGoToEvent(goTo.frame).then(found => { if (found !== undefined) went_to.current = goTo; });
    // again when the reference's video comes meanwhile
  }, [goTo, can_go, video_ref]);

  // Picking what to compare with. c goes back to the reference, then to the video picked last.
  const [picker_open, setPickerOpen] = useState(false);
  const [compare_scope, setCompareScope] = useControllable(compare_scope_prop, compareScopes[0]?.value, onCompareScopeChange);
  const scope_phrase = compareScopes.find(option => option.value === compare_scope)?.phrase;
  const last_other = useRef(null);
  const alternative_id = alternative?.id ?? null;
  useEffect(() => {
    if (alternative_id !== null) last_other.current = alternative_id;
  }, [alternative_id]);
  const pickCompared = id => {
    if (id === (compared_id ?? null)) return;
    if (id !== null) last_other.current = id;
    setCompared(id);
    const candidate = id !== null ? compareWith.find(c => c.id === id) : null;
    const what = candidate ? `Comparing with ${compareTag(candidate)}` : reference_video ? `Comparing with ${the_reference} again` : 'The video alone again';
    notify(scope_phrase ? `${what} ${scope_phrase}` : what);
  };
  const toggleCompared = () => {
    if (compared_id != null) return pickCompared(null);
    if (compareWith.some(c => c.id === last_other.current)) return pickCompared(last_other.current);
    setPickerOpen(true);
  };
  const toggleFullscreen = () => {
    if (document.fullscreenElement === root.current) document.exitFullscreen?.();
    else root.current?.requestFullscreen?.().catch(error => notify(`Can't go full screen: ${error.message}`));
  };
  const setValues = value => {
    if (value !== 'off') last_values.current = value;
    setValuesSetting(value);
  };
  const toggleValues = () => setValues(values_setting === 'off' ? last_values.current : 'off');

  // Keyboard shortcuts
  const onKey = useRef(null);
  const edits = what.can_create || what.can_edit;
  useLayoutEffect(() => {
    // around: pressed elsewhere on the page, that is for the viewer because people mark regions on it
    onKey.current = (event, around) => {
      const { key, shiftKey } = event;
      // the arrows are the page's then, but to move a region
      if (around && !pageKeys && ['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(key) && !what.canEdit(what.selected)) return false;
      // a set of regions people picked keeps [ and ] until they select one they marked, like on images
      const steps_set = (key === '[' || key === ']') && !!active_set && !what.selected;
      if (!steps_set && what.onKey(event)) return true;
      if (event.ctrlKey || event.metaKey || event.altKey) return false;
      switch (key) {
        case ' ':
        case 'k':
          controller.toggle();
          return true;
        case 'ArrowLeft':
        case ',':
          if (shiftKey) controller.seek(controller.time - 1);
          else controller.stepFrames(-1);
          return true;
        case 'ArrowRight':
        case '.':
          if (shiftKey) controller.seek(controller.time + 1);
          else controller.stepFrames(1);
          return true;
        case 'Home':
          controller.seek(0);
          return true;
        case 'End':
          controller.seek(Infinity);
          return true;
        case 'g':
          if (animation) return false;
          setAskingFrame(true);
          return true;
        case '<':
        case '>': {
          const i = RATES.indexOf(controller.rate);
          const next = i === -1 ? RATES.indexOf(1) : clamp(i + (key === '<' ? -1 : 1), 0, RATES.length - 1);
          controller.setRate(RATES[next]);
          return true;
        }
        case '+':
        case '=':
          zoomBy(ZOOM_STEP);
          return true;
        case '-':
          zoomBy(1 / ZOOM_STEP);
          return true;
        case '0':
          setView(FIT);
          return true;
        case 'm':
          controller.setMuted(!controller.muted);
          return true;
        case 'p':
          toggleValues();
          return true;
        case 'Escape':
          if (!pinned) return false;
          unpin();
          return true;
        case 'f':
          if (!can_fullscreen) return false;
          toggleFullscreen();
          return true;
        case 'h':
          if (!comparing) return false;
          nextBlindStep();
          return true;
        case 't':
          if (!comparing) return false;
          flip();
          return true;
        case 'c':
          if (compareWith.length === 0 || hidden || animation) return false;
          toggleCompared();
          return true;
        case '[':
        case ']':
          if (!set_regions?.length) return false;
          stepRegion(key === '[' ? -1 : 1);
          return true;
        case 'l':
          if (!has_moments) return false;
          pickRegionPlays(region_plays === 'loop' ? 'frame' : 'loop');
          return true;
        case 'n':
        case 'N':
          return stepDifference(key === 'n' ? 1 : -1);
        case '1':
        case '2':
        case '3':
        case '4': {
          if (!comparing || !modes[Number(key) - 1]) return false;
          pickMode(modes[Number(key) - 1].value);
          return true;
        }
        default:
          return false;
      }
    };
  });
  // whether the keys pressed around the viewer can be for it
  const marking = useRef({});
  useLayoutEffect(() => { marking.current = { around: edits || pageKeys, main: pageKeys }; });
  useEffect(() => {
    let handled_space = false;
    const onKeyDown = event => {
      if (event.defaultPrevented) return;
      const element = root.current;
      const target = event.target;
      if (target instanceof Element && target.closest('input:not([type="range"]):not([type="checkbox"]):not([type="radio"]), textarea, select, [contenteditable="true"]')) return;
      const focus = document.activeElement;
      const active = document.fullscreenElement === element
        || (!document.fullscreenElement && (element.contains(focus) || (hovered_viewer === element && (!focus || focus === document.body))));
      const around = !active && marking.current.around && !document.fullscreenElement && isForEditor(event, element, marking.current.main);
      if (!active && !around) return;
      // a region's bar is a button: it selects it, then the keys are the viewer's. So are those of the other buttons, but Enter
      const button = target instanceof Element ? target.closest('button, a') : null;
      if (target instanceof Element && target.closest('.qa-timeline-card')) return;
      if (event.key === 'Enter' && button && !button.matches('.qa-timeline-bar[aria-pressed="true"]')) return;
      if (event.key === ' ' && button?.matches('.qa-timeline-bar[aria-pressed="false"]')) return;
      if (!onKey.current(event, around)) return;
      // it also stops the image viewers from handling the key (they listen on window, after document)
      event.preventDefault();
      handled_space = event.key === ' ';
      // nothing is selected anymore: Space is not for the bar
      if (event.key === 'Escape' && button?.matches('.qa-timeline-bar')) stage.current?.focus({ preventScroll: true });
    };
    // else a focused button would be clicked too
    const onKeyUp = event => {
      if (event.key !== ' ' || !handled_space) return;
      event.preventDefault();
      handled_space = false;
    };
    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('keyup', onKeyUp);
    const element = root.current;
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('keyup', onKeyUp);
      if (hovered_viewer === element) hovered_viewer = null;
    };
  }, []);

  // Display adjustments: an SVG filter on the videos. The values, the difference and the histograms aren't adjusted.
  const filter_id = `video-filter-${useId().replace(/:/g, '')}`;
  const primitives = filterPrimitives(adjustments);
  const filter = primitives.length > 0 ? `url(#${filter_id})` : undefined;
  const adjusted = changedAdjustments(adjustments).length > 0;

  // Copy and save
  const elements = { new: video_new, reference: video_ref };
  const copy = (source, what) => copyFrame(source).then(() => notify(`Copied the ${what}`), error => notify(`Can't copy the ${what}: ${error.message}`));
  const save = (source, label) => {
    const frame = controller.getSnapshot().frame;
    saveFrame(source, `${basename(video.href ?? video.url)}.${label}${frame !== null ? `.frame${frameNumber(frame, numbering)}` : ''}.png`)
      .catch(error => notify(`Can't save the frame: ${error.message}`));
  };
  const export_menu = ({ close }) => <div className="qiv-menu" role="menu">
    <MenuItem icon="duplicate" text={`Copy the ${names.new} frame`} disabled={!video_new} onClick={() => { copy(video_new, `${names.new} frame`); close(); }} />
    {comparing && <MenuItem icon="duplicate" text={`Copy the ${names.reference} frame`} disabled={!video_ref} onClick={() => { copy(video_ref, `${names.reference} frame`); close(); }} />}
    {mode === 'difference' && <MenuItem icon="duplicate" text="Copy the difference" onClick={() => { copy(diff_canvas.current, 'difference'); close(); }} />}
    <MenuDivider />
    <MenuItem icon="download" text={`Save the ${names.new} frame (PNG)`} disabled={!video_new} onClick={() => { save(video_new, hidden ? names.new : 'new'); close(); }} />
    {comparing && <MenuItem icon="download" text={`Save the ${names.reference} frame (PNG)`} disabled={!video_ref} onClick={() => { save(video_ref, hidden ? names.reference : 'reference'); close(); }} />}
    {mode === 'difference' && <MenuItem icon="download" text="Save the difference (PNG)" onClick={() => { save(diff_canvas.current, 'difference'); close(); }} />}
    {/* their URLs would tell which is which during a blind test */}
    {!hidden && <MenuDivider />}
    {!hidden && <MenuItem icon="video" text={`Open the ${names.new} video`} href={video.href ?? video.url} onClick={close} />}
    {!hidden && comparing && <MenuItem icon="video" text={`Open the ${names.reference} video`} href={reference.href ?? reference.url} onClick={close} />}
    <div className="qiv-hint">Frames are copied as decoded by your browser: 8-bit RGB, without the adjustments.</div>
  </div>;
  const copyRegion = () => {
    if (!main) return;
    const t = transformOf(current_view, pane, main);
    const sx = main.width / (t.width * t.scale);
    const sy = main.height / (t.height * t.scale);
    const x = Math.max(0, -t.x * sx);
    const y = Math.max(0, -t.y * sy);
    const region = { x, y, w: Math.min(main.width - x, pane.width * sx), h: Math.min(main.height - y, pane.height * sy) };
    navigator.clipboard?.writeText(regionAsYaml(region, main)).then(() => notify('Copied the region in view'), error => notify(`Can't copy: ${error.message}`));
  };

  // The histograms of the frames shown, by the image viewer's: a, the first, b, the second
  const shown_elements = useRef({});
  useLayoutEffect(() => {
    shown_elements.current = { a: elements[first], b: elements[second] };
  });
  const [histogram_source] = useState(() => {
    const canvases = { a: document.createElement('canvas'), b: document.createElement('canvas') };
    return {
      onDraw: listener => controller.onFrames(listener),
      canvas: name => frameCanvas(shown_elements.current[name], 480, canvases[name]) ?? { width: 0, height: 0 },
    };
  });

  // The pixel under the pointer, or pinned, in [0, 1] of the frames
  const point = pinned ?? (pointer && main && !gesture_kind ? (() => {
    const { u, v } = videoPointAt(pointer, current_view, max_pane, main);
    return u >= 0 && u < 1 && v >= 0 && v < 1 ? { u, v } : null;
  })() : null);
  const playback = usePlayback(controller);
  const onPaused = useEffectEvent(() => { if (playback.playing) controller.pause(); });
  useEffect(() => { if (paused) onPaused(); }, [paused]);
  // The frames whose decoded values we read: the very frames shown, once paused
  const decodedFrame = (which, presented) => {
    const source = which === 'new' ? video : reference;
    if (!getPixels || !source || !presented?.exact) return null;
    return { ...source, url: `${source.url}#frame=${presented.index}`, frame: presented.index };
  };
  const frames = {
    new: decodedFrame('new', playback.presented),
    reference: comparing ? decodedFrame('reference', playback.presentedReference) : null,
  };
  const why_not_decoded = !getPixels ? null
    : playback.playing ? 'pause for decoded values'
    : !video.info?.times ? (infoLoading ? 'reading the file…' : 'decoded values unavailable')
    : null;
  const frameType = index => {
    const type = differences?.frames?.[index]?.type;
    if (type) return type;
    return video.info?.keyframes?.includes(index) ? 'I' : null;
  };

  // Where each video shows: its pane, or hidden under the others (it still plays: the difference reads it)
  const origin = which => (columns > 1 ? grid.origins[contents.indexOf(which)] : null) ?? grid.origins[0];
  const slotStyle = which => {
    const base_style = { width: pane.width, height: pane.height, left: 0, top: 0 };
    if (mode === 'wipe' && which === second) return { ...base_style, clipPath: `inset(0 0 0 ${wipe * pane.width}px)`, zIndex: 1 };
    if (mode === 'wipe') return base_style;
    if (!contents.includes(which)) return { ...base_style, opacity: 0 };
    return { ...base_style, ...origin(which) };
  };
  const contentStyle = media => {
    const t = transformOf(current_view, pane, media);
    if (!media?.width) return { width: t.width, height: t.height, transform: `translate(${t.x}px, ${t.y}px) scale(${t.scale})` };
    // CSS pixels per video pixel: zoomed in, we want to see the actual pixels
    const magnification = t.width * t.scale / media.width;
    return {
      // Not the size it shows at: browsers round boxes to whole pixels, and the zoom makes that error larger than the
      // video's pixels. The values we write would be on their neighbors
      width: media.width,
      height: media.height,
      transform: `translate(${t.x}px, ${t.y}px) scale(${magnification}, ${t.height * t.scale / media.height})`,
      imageRendering: magnification >= 2 ? 'pixelated' : undefined,
    };
  };
  // the sizes, only when they differ, like the image viewer
  const sizes_differ = comparing && sizesDiffer(sizes.new, sizes.reference);
  const label = (which, position) => {
    if (!comparing) return null;
    const size = sizes[which];
    const size_title = !hidden && formatSize(size) ? ` ${names[which]}: ${formatSize(size)}.` : '';
    return <button
      key={`label-${which}-${position}`}
      type="button"
      className={`qiv-label qiv-label-${position} ${hidden ? 'qiv-neutral' : which === 'new' ? 'qiv-primary' : 'qiv-warning'}`}
      title={`${flip_title} (t). ${hidden ? 'Blind test: which is new? Reveal with h' : 'Blind test: h'}.${size_title}`}
      onClick={flip}
      onPointerDown={event => event.stopPropagation()}
    >
      {names[which]}{sizes_differ && <span className="qiv-label-detail">{formatSize(size)}</span>}
      {which === 'reference' && sizes.new?.duration && size?.duration && Math.abs(sizes.new.duration - size.duration) >= 0.05 && <span className="qiv-label-detail">
        {size.duration < sizes.new.duration ? 'shorter' : 'longer'}: {size.duration.toFixed(2)}s
      </span>}
    </button>;
  };

  const region_for = which => {
    if (!active_region || !sizes[which]) return null;
    const { name, label, color, start, end } = active_region;
    return { ...scaleRegion(active_region, sizes[which]), name, label, color, start, end };
  };
  const pixelValues = (content, position) => <PixelValues
    key={`values-${content}`}
    controller={controller}
    tiles={tiles}
    content={content}
    videos={elements}
    frames={frames}
    order={order}
    view={current_view}
    pane={pane}
    source={visible ? values_source : 'off'}
    base={base}
    playing={playback.playing}
    onDrawn={position === 0 ? setValuesDrawn : undefined}
  />;

  const slot = (which, src, setElement, media, video_poster) => <div key={which} className="video-slot" style={slotStyle(which)}>
    <div className="video-content" style={{ ...contentStyle(media), filter }}>
      {animation ? <img ref={setElement} key={src} src={src} alt={which === 'new' ? 'New' : 'Reference'} />
        : <video
          ref={setElement}
          key={src}
          src={src}
          poster={video_poster}
          preload="metadata"
          crossOrigin={video.crossOrigin}
          muted
          playsInline
          disableRemotePlayback
          aria-label={which === 'new' ? 'New video' : 'Reference video'}
        />}
    </div>
    {visible && (mode === 'wipe' || contents.includes(which)) && <HighlightLayer
      controller={controller}
      video={elements[which]}
      highlight={highlight}
      view={current_view}
      pane={pane}
      media={media}
    />}
    {contents.includes(which) && !animation && pixelValues(which, contents.indexOf(which))}
    {contents.includes(which) && <RegionOutline controller={controller} region={region_for(which)} view={current_view} pane={pane} media={media} />}
    {which === 'new' && what.editing && contents.includes('new') && <>
      <WholeRegions controller={controller} what={what} view={current_view} pane={pane} media={sizes.new} />
      <PictureRegions
        ref={region_editor}
        controller={controller}
        what={what}
        surface={surface}
        media={sizes.new}
        onCreate={createBox}
        onPick={() => { picked.current = true; }}
        onChange={what.change}
        onDuplicate={what.can_duplicate ? (id, rect) => what.duplicate(what.regions.find(region => region.id === id), rect) : undefined}
        onDragStart={() => {
          what.flush();
          // the frame they mark is the one they see
          if (controller.playing) controller.pause();
        }}
        // the app's region: not with the label that says when it is
        renderSelected={annotations.renderSelectedRegion && (({ id }) => annotations.renderSelectedRegion(what.regions.find(region => region.id === id) ?? null))}
      />
    </>}
    {(side_by_side || diff_between) && label(which, 'left')}
    {media?.error && <VideoError error={media.error} src={which === 'new' ? video.href ?? video.url : reference.href ?? reference.url} name={comparing ? names[which] : null} />}
  </div>;

  // a cross where the pointer is, on the other panes. The pixel pinned is framed, on all of them
  const pinned_at = pinned && main ? (() => {
    const t = transformOf(current_view, pane, main);
    return { x: t.x + pinned.u * t.width * t.scale, y: t.y + pinned.v * t.height * t.scale };
  })() : null;
  const crosshairs = pinned_at ? grid.origins.map(({ left, top }, i) => <svg key={`cross-${i}`} className="qiv-crosshair qiv-pinned" style={{ left: left + pinned_at.x, top: top + pinned_at.y }} width="25" height="25" viewBox="0 0 25 25" aria-hidden="true">
    <path d={CROSS + FRAME} stroke="rgba(0, 0, 0, 0.75)" strokeWidth="3" fill="none" />
    <path d={CROSS + FRAME} stroke="#fff" strokeWidth="1" fill="none" />
  </svg>) : columns > 1 && point && pointer && grid.origins.map(({ left, top }, i) => {
    if (i === pointer.pane) return null;
    return <svg key={`cross-${i}`} className="qiv-crosshair" style={{ left: left + pointer.x - grid.margin.x, top: top + pointer.y - grid.margin.y }} width="25" height="25" viewBox="0 0 25 25" aria-hidden="true">
      <path d={CROSS} stroke="rgba(0, 0, 0, 0.75)" strokeWidth="3" />
      <path d={CROSS} stroke="#fff" strokeWidth="1" />
    </svg>;
  });

  const can_pan = current_view.zoom > Math.max(1, limits.min) + 1e-3;
  const stage_class = ['qiv-stage', 'video-stage', grid.stacked && 'video-stacked', can_pan && 'can-pan', gesture_kind === 'pan' && 'panning', gesture_kind === 'wipe' && 'wiping']
    .filter(Boolean).join(' ');
  // the same objects while they don't change: the timeline is drawn again when they do
  const keyframe_times = useMemo(() => video.info?.keyframes?.map(i => video.info.times?.[i]).filter(Number.isFinite), [video.info]);
  const timeline = {
    frames: difference_frames,
    keyframes: keyframe_times,
    describe: i => describeFrame(difference_frames?.[i], frameType(i)),
    // when the region shown differs. Not when it's always
    differs: has_moments && (active_region.start > 0 || active_region.end < difference_frames?.length - 1) ? active_region : null,
  };
  const lossy = lossyNote([video.info, comparing ? reference.info : null]);
  const infos = {
    new: { ...video.info, size: video.size },
    reference: reference ? { ...reference.info, size: reference.size } : null,
  };
  const loading = !animation && !!video_new && !sizes.new && !info_new?.error;

  return <div
    ref={root}
    className={`qiv video-viewer ${fullscreen ? 'qiv-fullscreen' : ''} ${alternative && !hidden ? 'qiv-vs-other' : ''} ${quietToolbar && !fullscreen ? 'qiv-quiet' : ''} ${className}`}
    style={{ ...imageColors(video, reference), ...style }}
    onPointerEnter={() => { hovered_viewer = root.current; }}
    onPointerLeave={() => {
      if (hovered_viewer === root.current) hovered_viewer = null;
      setPointer(null);
      // back on the videos, a pixel pinned follows the mouse again. Not after the viewer's controls, e.g. its modes
      if (pinned) left_pinned.current = true;
    }}
  >
    <svg className="qiv-filters" aria-hidden="true" width="0" height="0">
      <filter id={filter_id} colorInterpolationFilters="sRGB">
        {primitives.map((primitive, i) => <FilterPrimitive key={i} primitive={primitive} />)}
      </filter>
    </svg>
    <div className="qiv-header" ref={header}>
      <div className="qiv-toolbar video-toolbar">
        {comparing && <Segmented label="Comparison" options={modes} value={mode} onChange={pickMode} />}
        {compareWith.length > 0 && !animation && <span className="qiv-group qiv-compare-with">
          <Popover open={picker_open} onOpenChange={setPickerOpen} button={props => <Button
            {...props}
            icon={alternative ? 'document' : 'comparison'}
            className={`qiv-compare-button ${alternative ? 'qiv-intent' : SECONDARY}`}
            disabled={hidden}
            title={hidden ? 'Pick what to compare with after the blind test'
              : `Compare with ${alternative ? compareTag(alternative) : reference_video ? the_reference : 'another video'}. Click to compare with another video (c: ${alternative ? `back to ${the_reference}` : 'the video picked last'})`}
          >
            {comparing ? <><span className="qiv-compare-vs">vs</span> <span className="qiv-compare-current">{alternative ? compareTag(alternative) : reference_name}</span>{comparedNote && <span className="qiv-compare-note">{comparedNote}</span>}</> : 'Compare with…'}
            <Icon icon="chevron-down" size={12} />
          </Button>}>
            {({ close }) => <CompareWithMenu
              noun="video"
              reference={reference_video}
              referenceName={reference_name}
              theReference={the_reference}
              candidates={compareWith}
              selected={alternative?.id ?? null}
              onSelect={pickCompared}
              close={close}
              scopes={compareScopes}
              scope={compare_scope}
              onScopeChange={setCompareScope}
            />}
          </Popover>
          {alternative && !hidden && <Button
            icon="undo"
            title={reference_video ? `Back to ${the_reference} (c)` : 'Show the video alone (c)'}
            label={reference_video ? `Back to ${the_reference}` : 'Show the video alone'}
            onClick={() => pickCompared(null)}
          />}
        </span>}
        {mode === 'difference' && <Button
          icon="three-columns"
          text="With the videos"
          title={diff_between ? 'Show the difference alone (4)' : `Show the videos on each side of the difference: ${names[first]} | difference | ${names[second]} (4)`}
          active={diff_between}
          aria-pressed={diff_between}
          onClick={toggleDiffLayout}
        />}
        {comparing && <Button icon="exchange" text="Swap" title={`${flip_title} (t)`} label={`${flip_title} (t)`} onClick={flip} active={swapped && !hidden} aria-pressed={swapped && !hidden} className={swapped && !hidden ? '' : SECONDARY} />}
        {comparing && <Button
          icon={!blind ? 'eye-off' : blind.revealed ? 'tick' : 'eye-open'}
          text={!blind ? 'Blind test' : blind.revealed ? 'Done' : 'Reveal'}
          title={!blind ? 'Blind test: the videos in a random order, called A and B (h)'
            : blind.revealed ? 'End the blind test: new and reference again, new first (h)'
            : 'Blind test: reveal which video is which (h)'}
          className={blind ? 'qiv-intent' : SECONDARY}
          active={!!blind}
          aria-pressed={!!blind}
          onClick={nextBlindStep}
        />}
        {mode === 'difference' && <DiffSettings diff={diff} onChange={value => setDiff({ ...value, layout: diff_layout })} />}
        {same && !alternative && <span className="qiv-chip video-same" title="Both runs created exactly the same file"><Icon icon="duplicate" size={12} /> same video as the reference</span>}
        {missing && <span className="qiv-warning-text" title={`${missing} isn't available here: ${reference_video ? `comparing with ${the_reference}` : 'the video shows alone'}`}>
          <Icon icon="warning-sign" size={12} /> no {missing.split('/').pop()} here
        </span>}
        {notice}
        <span className="qiv-spacer" />
        <span className="qiv-tools">
          {message ? <output className="qiv-toast">{message}</output> : what.message && <span className="qiv-toast" aria-hidden="true">{what.message}</span>}
          {loading && <Spinner label="Loading the videos" />}
          {comparing && sizes.new && sizes.reference && Math.abs(sizes.new.width / sizes.new.height - sizes.reference.width / sizes.reference.height) > 1e-3 && <span className="qiv-warning-text" title="The videos are compared at the same width: their bottoms don't match.">
            <Icon icon="warning-sign" size={12} /> different aspect ratios
          </span>}
          {!animation && <Popover align="end" button={props => <Button
            {...props}
            icon="properties"
            label="What's in the files"
            title="What's in the files: codec, pixel format, color range, frame rate… and what your browser does with them"
            className={infoError ? 'qiv-warning' : SECONDARY}
          />}>
            <InfoPanel infos={infos} names={names} comparing={comparing && !hidden} loading={infoLoading} error={infoError} unavailable={infoUnavailable} elements={elements} />
          </Popover>}
          {regionSets.length > 0 && !animation && <Popover align="end" button={props => <Button
            {...props}
            icon="detection"
            text={active_set ? active_set.label : undefined}
            label="Regions of interest"
            title="Regions of interest, and where the videos differ"
            className={active_set ? 'qiv-intent' : SECONDARY}
          />}>
            {({ close }) => <RegionsMenu sets={regionSets} selected={active_set?.id ?? null} onSelect={selectSet} onCopy={copyRegion} close={close} />}
          </Popover>}
          {!animation && <Popover align="end" button={props => <Button {...props} icon="flash" title="Adjust the display: brightness, contrast, gamma, channels…" className={adjusted ? 'qiv-intent qiv-dot' : SECONDARY} />}>
            <AdjustmentsPanel adjustments={adjustments} onChange={setAdjustments} />
          </Popover>}
          {!animation && <Popover align="end" button={props => <Button
            {...props}
            icon="numerical"
            label="Pixel values"
            title={`Values of the pixels, written on them when you pause and zoom in: ${values_source === 'decoded' ? 'decoded' : values_source === 'display' ? 'displayed' : 'off'} (p)`}
            className={`${values_source !== 'off' ? 'qiv-intent' : ''} ${SECONDARY}`}
          />}>
            <ValuesPanel source={values_source} available={!!getPixels} unavailable={decodedUnavailable} onChange={setValues} lossy={lossy} />
          </Popover>}
          {!animation && <Button icon="timeline-area-chart" title="Histogram of the frames" className={show_histogram ? '' : SECONDARY} active={show_histogram} aria-pressed={show_histogram} onClick={() => setShowHistogram(!show_histogram)} />}
          <span className={`qiv-group ${SECONDARY}`}>
            <Button icon="search" className="qiv-zoom video-zoom" text={`${zoom_percent}%`} title="Fit (0). Scroll or pinch to zoom, + and − too, drag to pan. 100%: one video pixel per screen pixel" onClick={() => setView(FIT)} />
            <Button text="1:1" title="Actual pixels: one video pixel per screen pixel" onClick={actualSize} />
          </span>
          {!animation && <Popover align="end" button={props => <Button {...props} icon="camera" label="Frames" title="Copy or save the frames" className={SECONDARY} />}>
            {export_menu}
          </Popover>}
          <Popover align="end" button={props => <Button {...props} icon="key-command" label="Keyboard shortcuts" title="Keyboard shortcuts" className={`qiv-shortcuts-button ${SECONDARY}`} />}>
            <Shortcuts regions={what.editing ? regionShortcuts(what, { keys: '← → ↑ ↓', what: "Move the selected region's box by a pixel (10 with Shift). , and . step through frames" },
              { keys: 'Alt + ← → ↑ ↓', what: 'Change the size of its box. Without a box: ← → move its end by a frame' }) : undefined} />
          </Popover>
          {can_fullscreen && <Button
            icon={fullscreen ? 'minimize' : 'fullscreen'}
            label={fullscreen ? 'Exit full screen' : 'Full screen'}
            title={fullscreen ? 'Exit full screen (f or Esc)' : 'Full screen (f)'}
            onClick={toggleFullscreen}
          />}
        </span>
      </div>
      {active_set && <RegionsStrip
        set={{
          ...active_set,
          settings: has_moments ? <Segmented label="Picking a region shows" className="video-region-plays" options={REGION_PLAYS} value={region_plays} onChange={pickRegionPlays} /> : active_set.settings,
          regions: set_regions ?? undefined,
          empty: active_set.perFrame && active_set.regions ? 'No difference in this frame' : active_set.empty,
        }}
        index={index}
        image={null}
        size={main}
        onSelect={selectRegion}
        onRetry={() => active_set.load?.()}
      />}
      {!animation && <Readout
        controller={controller}
        point={point}
        videos={elements}
        sizes={sizes}
        frames={frames}
        why={why_not_decoded}
        order={order}
        comparing={comparing}
        names={names}
        neutral={hidden}
        diff={diff}
        source={values_setting === 'display' ? 'display' : 'decoded'}
        lossy={lossy}
        base={base}
        onToggleBase={() => setBase(b => b === 10 ? 16 : 10)}
        tiles={tiles}
        pinned={!!pinned}
        pinHint={single ? 'Shift+click a pixel to pin it' : 'click a pixel to pin it'}
        onUnpin={unpin}
        labeled={comparing && !diff_alone}
        hint={touch ? `${single ? 'Tap to show the other video' : 'Tap a pixel for its values'} · pinch to zoom · drag to move` : undefined}
      />}
    </div>
    <div className="video-stage-area" ref={area}>
      {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- a custom widget: its keys are handled on the document (onKeyDown above) */}
      <div
        ref={stage}
        className={stage_class}
        style={{ width: grid.width, height: grid.height }}
        // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- focusable, for its keyboard shortcuts
        tabIndex={0}
        role="application"
        aria-label={`Videos: ${single ? "click to show the other video, Shift+click to pin a pixel's values" : "click to pin a pixel's values"}, double-click for full screen, scroll to zoom, drag to pan, space to play or pause`}
        onPointerDownCapture={onPressAnything}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerCancel}
        onContextMenu={event => gesture.current && event.preventDefault()}
      // like video players: double-click for full screen (its two clicks pin and unpin, or flip twice)
      onDoubleClick={event => {
        if (can_fullscreen && !event.shiftKey && !what.drawing && !event.target.closest('a, button, .video-message, .qiv-minimap, .qiv-editor')) toggleFullscreen();
      }}
      >
        {slot('new', video.url, setElementNew, info_new, poster)}
        {comparing && slot('reference', reference.url, setElementRef, info_ref, posterReference)}
        {mode === 'difference' && video_new && video_ref && <div className="video-slot video-diff-slot" style={{ width: pane.width, height: pane.height, ...origin('diff'), zIndex: 2 }}>
          <div className="video-content" style={contentStyle(main)}>
            {visible && <DiffLayer
              first={elements[first]}
              second={elements[second]}
              diff={diff}
              controller={controller}
              canvasRef={diff_canvas}
              onError={setDiffError}
            />}
          </div>
          {pixelValues('diff', contents.indexOf('diff'))}
          <RegionOutline controller={controller} region={region_for('new')} view={current_view} pane={pane} media={main} />
          <span className="qiv-label qiv-label-left qiv-label-diff" title={`${names[first]} − ${names[second]}`}>
            difference
            {!diff_between && <>{' '}<span className="qiv-label-detail">{names[first]} − {names[second]}</span></>}
          </span>
          {diff_between && <div className="qiv-stage-notes"><DiffLegend diff={diff} names={[names[first], names[second]]} /></div>}
          {diff_error && <div className="qiv-message qiv-pane-message">{diff_error}</div>}
        </div>}
        {mode === 'wipe' && <>
          {label(first, 'left')}
          {label(second, 'right')}
          <div className="video-wipe" style={{ left: wipe * pane.width }}>
            <div className="video-wipe-handle"><Icon icon="arrows-horizontal" size={14} /></div>
          </div>
        </>}
        {mode === 'single' && label(first, 'left')}
        <div className="qiv-stage-notes">
          {mode === 'difference' && !diff_between && <DiffLegend diff={diff} names={[names[first], names[second]]} />}
          <ValuesBadge drawn={values_source !== 'off' ? values_drawn : null} lossy={lossy} />
          {!animation && <FrameBadge controller={controller} comparing={comparing} names={names} numbering={numberings} />}
        </div>
        {crosshairs}
        {!animation && <StageOverlay controller={controller} />}
        {!animation && main && <Minimap
          controller={controller}
          video={elements[first] ?? video_new}
          view={current_view}
          pane={pane}
          media={main}
          onPan={(u, v) => setView(view => clampView({ ...view, cx: u, cy: v }, max_pane, main))}
        />}
      </div>
    </div>
    {!animation && <Transport
      controller={controller}
      timeline={timeline}
      numbering={numbering}
      numberings={numberings}
      comparing={comparing}
      names={names}
      asking={asking_frame}
      onAsk={(asking, is_done) => {
        setAskingFrame(asking);
        // the keys go to the videos again. Not when people clicked elsewhere
        if (is_done) stage.current?.focus({ preventScroll: true });
      }}
      onGo={goToNumber}
    >
      {differences && !differences.frames && <Button
        icon="timeline-bar-chart"
        text={differences.loading ? 'Comparing…' : 'Differences'}
        title={differences.error ?? 'Compare the decoded frames of the videos on the server: how much they differ, frame by frame, and where'}
        // it failed: not that it can't be asked, e.g. by visitors who didn't sign in
        className={differences.error && differences.load ? 'qiv-warning' : ''}
        disabled={differences.loading || !differences.load}
        onClick={() => differences.load?.()}
      />}
      {differences?.frames && <span className="video-difference-summary qiv-muted" title={differences.summaryTitle}>{differences.summary}</span>}
    </Transport>}
    {/* there before what it says, or screen readers miss it */}
    <span className="qa-timeline-status" role="status">{what.status}</span>
    {what.editing && <VideoTrack
      controller={controller}
      what={what}
      duration={duration}
      no_times={no_times}
      frames={frames_in_time}
      zoomed={track_window}
      setZoomed={setTrackWindow}
      // a box has it next to it, on the picture
      renderCard={region => isBox(region) && contents.includes('new') ? null : annotations.renderSelectedRegion?.(region)}
    />}
    {show_histogram && !animation && <Histogram
      controller={histogram_source}
      comparing={comparing}
      names={{ a: names[first], b: names[second] }}
      channels={histogram_channels}
      onChannelsChange={setHistogramChannels}
      title="Histogram of the frames"
      range={highlight_range}
      onRangeChange={setHighlightRange}
    />}
  </div>;
};

const CROSS = 'M12.5 0v9M12.5 16v9M0 12.5h9M16 12.5h9';
const FRAME = 'M8.5 8.5h8v8h-8z';

// What the videos show, updated when it changes (not when their time does)
const usePlayback = controller => {
  const key = useSyncExternalStore(controller.subscribe, () => {
    const s = controller.getSnapshot();
    return JSON.stringify([s.playing, s.presented, s.presentedReference]);
  });
  const [playing, presented, presentedReference] = JSON.parse(key);
  return { playing, presented, presentedReference };
};

// The frame shown, updated when it changes: only when `enabled`, since the whole viewer renders with it
const useFrameIndex = (controller, enabled) => useSyncExternalStore(controller.subscribe, () => {
  if (!enabled) return null;
  const s = controller.getSnapshot();
  return s.presented?.index ?? s.frame;
});

// The play hint until the videos play or move, a spinner while buffering,
// and how many frames the reference is off while it catches up (it shouldn't be visible)
const StageOverlay = memo(({ controller }) => {
  const key = useSyncExternalStore(controller.subscribe, () => {
    const s = controller.getSnapshot();
    const drift = s.drift !== null && s.frameDuration ? Math.round(s.drift / s.frameDuration) : 0;
    return JSON.stringify([s.buffering, !s.buffering && !s.played && s.ready && s.time < 1e-3, Math.abs(drift) >= 2 ? drift : 0]);
  });
  const [buffering, hint, drift] = JSON.parse(key);
  return <>
    {/* shown after a moment (videos.css): not each time a loop starts again */}
    {buffering && <div className="video-overlay-center video-buffering"><Spinner size={36} label="Loading" /></div>}
    {/* clicks on the videos pin pixels: the hint is a button */}
    {hint && <div className="video-overlay-center video-play-hint">
      <button type="button" aria-label="Play the videos" title="Play (space)" onClick={() => controller.play()}><Icon icon="play" size={32} /></button>
    </div>}
    {drift !== 0 && <span className="video-drift" title="The reference is catching up with the new video">
      reference {drift > 0 ? '+' : ''}{drift} frames
    </span>}
  </>;
});

// The frames where the videos differ most: the local peaks of the difference, frames that differ more than the frames
// before and after them, halfway or more from the typical difference (the median) to the largest. When the videos
// differ in a few places, it's the worst frame of each; when every frame differs, e.g. with a new denoiser, the frames
// that stand out.
export const differencePeaks = frames => {
  if (!frames?.length) return [];
  const values = frames.map(f => f.value ?? 0);
  const top = Math.max(...values);
  if (!(top > 0)) return [];
  const sorted = [...values].sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  const threshold = median + (top - median) / 2;
  const peaks = [];
  for (let i = 0; i < values.length; i++) {
    const value = values[i];
    if (value < threshold) continue;
    // more than the frame before, at least as much as the next: the first frame of a flat peak
    if (i > 0 && values[i - 1] >= value) continue;
    if (i < values.length - 1 && values[i + 1] > value) continue;
    peaks.push(i);
  }
  return peaks;
};

const describeFrame = (frame, type) => {
  if (!frame) return type ? `${type}-frame` : null;
  const parts = [];
  if (frame.max === 0) parts.push('identical');
  else {
    parts.push(`largest difference ${frame.max}`);
    if (frame.psnr !== null && frame.psnr !== undefined) parts.push(`PSNR ${frame.psnr.toFixed(1)} dB`);
    if (frame.changed !== null && frame.changed !== undefined) parts.push(`${(100 * frame.changed).toFixed(frame.changed < 0.01 ? 2 : 1)}% of pixels`);
  }
  const types = frame.type && frame.ref_type ? (frame.type === frame.ref_type ? `${frame.type}-frames` : `${frame.type} / ${frame.ref_type}-frames`) : type;
  if (types) parts.push(types);
  return parts.join(' · ');
};

export default VideoCompare;
