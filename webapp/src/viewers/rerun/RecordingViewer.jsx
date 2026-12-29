// The recording viewer: robotics recordings (MCAP, with ROS 2 or Foxglove messages, and Rerun's .rrd) in the Rerun
// viewer (https://rerun.io, MIT or Apache 2.0), the new run's next to the reference's, at the same time.
// - The Rerun viewer is WebAssembly (75 MB, 19 MB gzipped): loaded when the viewer is first on screen, then cached.
// - Large recordings open when people ask, one at a time when both don't fit in memory, or not at all (files.js).
//   Off screen, they're closed to free memory (openCards.js).
// - Time: the viewer people use leads, the other follows its time cursor (sync.js). Play in either.
// - Cameras: the 3D views of the viewer people use lead too (CameraSync in sync.js).
// - 3D views show the data's own frames (map, odom...) when Rerun's default shows nothing of them (sync.js).
// - The viewer sends no usage data and doesn't check for updates: servers can be offline.
// Standalone: it imports nothing from the app (viewers/__tests__/isolation.test.js), QA-Board uses it through
// ../recording-viewer.jsx. On its own: npm start, then /recording-viewer.html (playground.jsx).
import { useEffect, useEffectEvent, useImperativeHandle, useRef, useState } from 'react';
import { Button, ButtonGroup, Classes, Intent, Tooltip } from '@blueprintjs/core';

import './recording.css';
import { MEMORY, formatMemory, heldBack, measure, planFor } from './files';
import { SIDES, colorOf, formatSize, nameOf } from './format';
import { openCards } from './openCards';
import { RerunPane } from './RerunPane';
import {
  CameraSync, TimeSync, activeTimelineOf, aspectOf, canAlignTimestamps, eyeOf, eyeSeeing, initialTime, lookFrom, sameEye, sceneBounds, timelinesOf, unionOf, within,
} from './sync';

const FIRST_VIEW_TIMEOUT = 15_000;

// The app's dark theme, from the closest .bp6-dark
const useDark = ref => {
  const [dark, setDark] = useState(false);
  useEffect(() => {
    const detect = () => setDark(!!ref.current?.closest(`.${Classes.DARK}`));
    detect();
    if (typeof MutationObserver === 'undefined') return undefined;
    const observer = new MutationObserver(detect);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    observer.observe(document.body, { attributes: true, attributeFilter: ['class'] });
    return () => observer.disconnect();
  }, [ref]);
  return dark;
};

// Whether the element is on screen (or close). Without IntersectionObserver, it is.
const useOnScreen = ref => {
  const [visible, setVisible] = useState(typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    if (typeof IntersectionObserver === 'undefined') return undefined;
    const observer = new IntersectionObserver(entries => setVisible(entries.at(-1).isIntersecting), { rootMargin: '200px' });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [ref]);
  return visible;
};

// What we know of the files (planFor in files.js says what to open), once `active`. undefined until we know their sizes.
const useMeasures = ({ src, src_ref, sizes, active }) => {
  const [files, setFiles] = useState();
  const [size, size_ref] = [sizes?.new, sizes?.reference];
  useEffect(() => {
    if (!active) return undefined;
    const abort = new AbortController();
    const { signal } = abort;
    (async () => {
      const sides = [['new', src, size], ['reference', src_ref, size_ref]].filter(([, url]) => url);
      const measured = await Promise.all(sides.map(async ([side, url, known]) => [side, { src: url, ...await measure(url, { size: known, signal }) }]));
      if (!signal.aborted) setFiles(Object.fromEntries(measured));
    })();
    return () => {
      abort.abort();
      setFiles(undefined);
    };
  }, [active, src, src_ref, size, size_ref]);
  return files;
};

// Shown before large recordings open
const Ask = ({ plan, labels, side, over, onOpen }) => {
  const files = Object.values(plan.files).filter(file => !file.too_large);
  const sizes = files.map(file => formatSize(file.size) ?? 'of unknown size');
  const alone = plan.mode === 'alone';
  return <div className={`qa-recording-ask${over ? ` qa-recording-ask-${over}` : ''}`}>
    <p>{sizes.length > 1 ? `These recordings are ${sizes.join(' and ')}.` : `This recording is ${sizes[0]}.`} {alone
      ? 'They are too large to open together: open one, then switch with A/B.'
      : `Opening ${sizes.length > 1 ? 'them' : 'it'} takes ${formatMemory(plan.memory)} of memory.`}</p>
    <Button intent={Intent.PRIMARY} onClick={onOpen}>{alone ? `Open ${nameOf(labels, side)}` : sizes.length > 1 ? 'Open both' : 'Open'}</Button>
  </div>;
};

// Props:
// - src, src_ref: URLs of the recordings (.mcap, .rrd); without src_ref, the new one alone
// - labels: { new, reference, colors: { new, reference } }: names, and CSS colors or the app's side colors
// - sizes: { new, reference } in bytes, shown next to the names
// - height: of the viewers, in pixels (default 560)
// - target_frame: the coordinate frame the 3D views show, else the data's root frame (map, odom...)
// - blueprint, blueprint_ref: URLs of Rerun blueprints (.rbl) for the layout of the views
// - align: how times match: 'start' (the same time since the start of each recording) or 'same' (the same timestamps)
// - time: where the viewers start, paused: 'start', 'end', or seconds since the start. Else they play from the start
// - camera: 'above' to see the 3D views from above, both from the same place. Else Rerun's default
// - ref: { seek(seconds, side) }: goes to this time since the start of the new recording (or of side: 'reference'),
//   paused, once it's loaded. It opens nothing by itself
// - onOutcome: ({ side, size, outcome, anyway }) => {}, once per recording and outcome: opened, failed, crashed, out_of_memory, or
//   what heldBack (files.js) says. anyway: people opened it although it may not fit
// - loader: () => import('@rerun-io/web-viewer'), for tests
export const RecordingViewer = ({ src, src_ref, labels, sizes, height = 560, target_frame, blueprint, blueprint_ref, align: align_ = 'start', time, camera, onOutcome, loader, ref }) => {
  const root = useRef(null);
  const panes = useRef(null);
  const dark = useDark(root);
  const visible = useOnScreen(root);
  const [seen, setSeen] = useState(false);
  if (visible && !seen) setSeen(true);
  const single = !src_ref;
  const shown = single ? ['new'] : SIDES;

  // the recordings people chose to open
  const pair = `${src} ${src_ref}`;
  const [accepted, setAccepted] = useState();
  // the sides they opened although we said they're too large
  const [anyway_, setAnyway] = useState({ pair, sides: [] });
  const anyway = anyway_.pair === pair ? anyway_.sides : [];
  const files = useMeasures({ src, src_ref, sizes, active: seen });
  const plan = files && planFor(files, anyway);
  const [freed, setFreed] = useState(false);
  if (visible && freed) setFreed(false);
  const open = !!plan && (!plan.ask || accepted === pair) && !freed;
  const alone = plan?.mode === 'alone';

  const told = useRef(new Set());
  const tell = (side, outcome) => {
    const key = `${side} ${side === 'new' ? src : src_ref} ${outcome}`;
    if (!outcome || told.current.has(key)) return;
    told.current.add(key);
    onOutcome?.({ side, size: plan?.files[side]?.size, outcome, anyway: anyway.includes(side) });
  };
  const held = plan && shown.map(side => heldBack(plan, side, { accepted: accepted === pair }) ?? '').join();
  const onHeld = useEffectEvent(() => held.split(',').forEach((outcome, i) => tell(shown[i], outcome)));
  useEffect(() => { if (held) onHeld(); }, [held, pair]);

  // two viewers to keep together
  const both = !single && !alone && !Object.values(plan?.files ?? {}).some(file => file.too_large);

  const [layout_, setLayout] = useState();
  const [narrow, setNarrow] = useState(false);
  const layout = alone ? 'flip' : layout_ ?? (narrow ? 'flip' : 'side-by-side');
  const [flip, setFlip] = useState('new');
  const [compact, setCompact] = useState(true);
  const [synced, setSynced] = useState(true);
  const [align, setAlign] = useState(align_);
  const [can_align, setCanAlign] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [sync] = useState(() => new TimeSync({ align: align_ }));
  const [cameras] = useState(() => new CameraSync());
  useImperativeHandle(ref, () => ({ seek: (seconds, side = 'new') => {
    // A/B shows the recording where it happened. Not when it would have to open it
    if (both) setFlip(side);
    return sync.seek(seconds, side).catch(() => false);
  } }), [sync, both]);

  useEffect(() => () => { sync.dispose(); cameras.dispose(); }, [sync, cameras]);
  useEffect(() => { sync.setEnabled(synced); cameras.setEnabled(synced); }, [sync, cameras, synced]);
  useEffect(() => { sync.setAlign(align); }, [sync, align]);
  // a drag that ends outside the viewer
  useEffect(() => {
    const release = () => cameras.release();
    window.addEventListener('pointerup', release);
    window.addEventListener('pointercancel', release);
    return () => {
      window.removeEventListener('pointerup', release);
      window.removeEventListener('pointercancel', release);
    };
  }, [cameras]);
  // the Rerun viewers, for tests and the browser's console: document.querySelector('.qa-recording').rerunViewers
  useEffect(() => {
    if (root.current) root.current.rerunViewers = sync.viewers;
  });
  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === root.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);

  // The viewers whose recording is loaded, and for rendering, the sides that are done: true, or false when they failed
  const viewers = useRef({});
  const [done, setDone] = useState({});
  const active = side => open && !plan.files[side].too_large && (!alone || flip === side);
  const waited = shown.filter(active);
  const all_done = open && waited.every(side => side in done);
  // when the other one is too large and says so
  const beside = !single && plan && SIDES.find(side => !plan.files[side].too_large && plan.files[side === 'new' ? 'reference' : 'new'].too_large);
  const any_loaded = shown.some(side => done[side]);

  // The first view shows the whole scene, both recordings from the same place. `view`: its camera, and the scene
  const view = useRef({ boxes: {} });
  const aspects = useRef({});
  const showAll = async (from = view.current.from ?? camera) => {
    const sides = Object.entries(viewers.current);
    const { boxes } = view.current;
    const findBoxes = () => Promise.all(sides.map(async ([side, viewer]) => { boxes[side] ??= await sceneBounds(viewer).catch(() => undefined); }));
    await Promise.all([
      ...sides.map(async ([side, viewer]) => { aspects.current[side] ??= await aspectOf(viewer).catch(() => undefined); }),
      from && findBoxes(),
    ]);
    const aspect = Math.min(...sides.map(([side]) => aspects.current[side]).filter(Boolean), 16);
    // Rerun's own first view shows everything, except in views taller than wide
    if (!from && !view.current.eye && aspect >= 1) return;
    await findBoxes();
    const box = unionOf(boxes.new, boxes.reference);
    if (!box) return;
    const eye = eyeSeeing(box, { aspect, camera: from });
    view.current = { boxes, eye, from };
    await Promise.all(sides.map(([, viewer]) => lookFrom(viewer, eye).catch(() => undefined)));
  };
  const [above_busy, setAboveBusy] = useState(false);
  const fromAbove = async () => {
    setAboveBusy(true);
    // maps grow: what it shows now
    view.current = { boxes: {} };
    await showAll('above').catch(() => undefined);
    setAboveBusy(false);
  };
  // Again when the views change shape, unless people moved the camera
  const onResize = useEffectEvent(async () => {
    const [viewer] = Object.values(viewers.current);
    aspects.current = {};
    if (!viewer || !all_done) return;
    const { eye } = view.current;
    const now = await eyeOf(viewer).catch(() => null);
    if (now === null || (eye ? !sameEye({ ...now, ...eye }, now) : now?.position)) return;
    await showAll().catch(() => undefined);
  });
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return undefined;
    let timer;
    const observer = new ResizeObserver(() => {
      setNarrow(panes.current.clientWidth < 640);
      clearTimeout(timer);
      timer = setTimeout(() => onResize(), 300);
    });
    observer.observe(panes.current);
    return () => { clearTimeout(timer); observer.disconnect(); };
  }, []);
  useEffect(() => {
    const timer = setTimeout(() => onResize(), 300);
    return () => clearTimeout(timer);
  }, [layout, compact]);

  const onReady = (side, viewer) => {
    sync.attach(side, viewer).catch(() => undefined);
    cameras.attach(side, viewer);
  };
  // where people were when we closed the viewers
  const place = useRef(null);
  // the first one starts where asked, the other joins it
  const startAt = async (side, state) => {
    const others = Object.keys(viewers.current).length > 0;
    if (place.current && !others) sync.resumeAt(place.current.seconds);
    return await sync.loaded(side, state, others) ?? initialTime(timelinesOf(state), activeTimelineOf(state), time);
  };
  const onLoaded = async (side, viewer) => {
    viewers.current[side] = viewer;
    // the other recording waits for this one: a first view that takes too long doesn't stop it
    await within((place.current?.eye ? lookFrom(viewer, place.current.eye) : showAll()).catch(() => undefined), FIRST_VIEW_TIMEOUT);
    setCanAlign(canAlignTimestamps(sync.timelines.new, sync.timelines.reference, sync.timeline.new));
    setDone(d => ({ ...d, [side]: true }));
    tell(side, 'opened');
  };
  const onFailed = (side, outcome) => {
    setDone(d => ({ ...d, [side]: false }));
    tell(side, outcome);
  };
  const onStopped = side => {
    sync.detach(side);
    cameras.detach(side);
    delete viewers.current[side];
    delete view.current.boxes[side];
    delete aspects.current[side];
    setDone(d => Object.fromEntries(Object.entries(d).filter(([s]) => s !== side)));
  };
  const onAllDone = useEffectEvent(() => {
    if (time === undefined && !place.current && !sync.sought && visible) sync.play().catch(() => undefined);
    place.current = null;
  });
  useEffect(() => { if (all_done) onAllDone(); }, [all_done]);

  // Closing viewers frees their memory: off screen (openCards.js), and to switch when only one fits
  const remember = async () => {
    const viewer = viewers.current[sync.leader] ?? Object.values(viewers.current)[0];
    if (!viewer) return;
    const [seconds, eye] = await Promise.all([sync.position(), eyeOf(viewer)]);
    if (seconds !== undefined) place.current = { seconds, eye };
  };
  const show = async side => {
    if (alone && side !== flip) await remember().catch(() => undefined);
    setFlip(side);
  };
  const openAnyway = async side => {
    await remember().catch(() => undefined);
    setAnyway({ pair, sides: [...anyway, side] });
    setFlip(side);
  };
  const free = useRef(null);
  const onFree = useEffectEvent(async () => {
    await remember().catch(() => undefined);
    setFreed(true);
  });
  useEffect(() => {
    if (!open) return undefined;
    const card = free.current = () => onFree();
    openCards.opened(card);
    return () => {
      openCards.closed(card);
      free.current = null;
    };
  }, [open]);
  useEffect(() => {
    if (free.current) openCards.setVisible(free.current, visible);
    if (!visible) sync.pause().catch(() => undefined);
  }, [visible, sync]);

  const toggleFullscreen = () => {
    if (document.fullscreenElement) document.exitFullscreen?.();
    else root.current?.requestFullscreen?.();
  };
  // A/B: one viewer at a time, at the same time
  const onKey = useEffectEvent(event => {
    if (!root.current?.contains(document.activeElement) && document.activeElement !== document.body) return;
    if (event.key === 'a' || event.key === 'A') show('new');
    if (event.key === 'b' || event.key === 'B') show('reference');
  });
  useEffect(() => {
    if (layout !== 'flip' || single) return undefined;
    const listener = event => onKey(event);
    window.addEventListener('keydown', listener);
    return () => window.removeEventListener('keydown', listener);
  }, [layout, single]);

  // data-loaded: the viewer is settled, for tests and screenshots
  return <div className={`qa-recording${fullscreen ? ' qa-recording-fullscreen' : ''}`} ref={root} data-loaded={all_done || undefined}>
    <div className="qa-recording-toolbar">
      {!single && !alone && <ButtonGroup variant="outlined" size="small">
        <Button active={layout === 'side-by-side'} icon="column-layout" onClick={() => setLayout('side-by-side')}>Side by side</Button>
        <Tooltip content="One recording at a time, in the same place: A and B switch" placement="top">
          <Button active={layout === 'flip'} icon="swap-horizontal" onClick={() => setLayout('flip')}>A/B</Button>
        </Tooltip>
      </ButtonGroup>}
      {!single && layout === 'flip' && <ButtonGroup size="small">
        {SIDES.map(side => <Button key={side} active={flip === side} onClick={() => show(side)} style={{ color: colorOf(labels, side, dark) }}>
          {side === 'new' ? 'A' : 'B'}: {nameOf(labels, side)}
        </Button>)}
      </ButtonGroup>}
      {both && <Tooltip content={synced ? 'Play or move one recording: the other follows' : 'Each recording has its own time and camera'} placement="top">
        <Button size="small" variant="minimal" icon={synced ? 'link' : 'unlink'} active={synced} onClick={() => setSynced(s => !s)}>
          {synced ? 'Synced' : 'Not synced'}
        </Button>
      </Tooltip>}
      {can_align && both && synced && <ButtonGroup size="small" variant="minimal">
        <Tooltip content="The same time since the start of each recording" placement="top">
          <Button active={align === 'start'} onClick={() => setAlign('start')}>From start</Button>
        </Tooltip>
        <Tooltip content="The same timestamps: both replay the same log" placement="top">
          <Button active={align === 'same'} onClick={() => setAlign('same')}>Same timestamps</Button>
        </Tooltip>
      </ButtonGroup>}
      <span className="qa-recording-spacer"/>
      <Tooltip content="See the whole scene from above, both recordings from the same place" placement="top">
        <Button size="small" variant="minimal" icon="arrow-down" loading={above_busy} disabled={!any_loaded} onClick={fromAbove}>From above</Button>
      </Tooltip>
      <Button size="small" variant="minimal" icon="panel-stats" active={!compact} disabled={!any_loaded} onClick={() => setCompact(c => !c)}>{compact ? 'Show panels' : 'Hide panels'}</Button>
      <Button size="small" variant="minimal" icon={fullscreen ? 'minimize' : 'fullscreen'} onClick={toggleFullscreen} aria-label={fullscreen ? 'Exit full screen' : 'Full screen'}/>
    </div>
    <div className={`qa-recording-panes qa-recording-${single ? 'single' : layout}`} ref={panes} style={{ height: fullscreen ? undefined : height }}>
      {shown.map(side => <RerunPane
        key={side} single={single}
        src={side === 'new' ? src : src_ref}
        blueprint={side === 'new' ? blueprint : blueprint_ref ?? blueprint}
        file={plan?.files[side] ?? { size: sizes?.[side] }}
        label={nameOf(labels, side)} color={colorOf(labels, side, dark)}
        active={active(side)} dark={dark} compact={compact} loader={loader}
        memoryLimit={single || alone ? MEMORY.alone : MEMORY.pair}
        hidden={!single && layout === 'flip' && flip !== side}
        target_frame={target_frame}
        onReady={viewer => onReady(side, viewer)}
        startAt={state => startAt(side, state)}
        onLoaded={viewer => onLoaded(side, viewer)}
        onFailed={outcome => onFailed(side, outcome)}
        onStopped={() => onStopped(side)}
        onOpenAnyway={() => openAnyway(side)}
        onUse={options => { sync.touch(side); if (!single) cameras.touch(side, options); }}
      />)}
      {plan?.ask && accepted !== pair && !(layout === 'flip' && plan.files[flip]?.too_large) && <Ask plan={plan} labels={labels} side={flip} over={layout === 'side-by-side' ? beside : undefined} onOpen={() => setAccepted(pair)}/>}
    </div>
  </div>;
};

export { formatSize };
export default RecordingViewer;
