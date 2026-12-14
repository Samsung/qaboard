// The recording viewer: robotics recordings (MCAP, with ROS 2 or Foxglove messages, and Rerun's .rrd) in the Rerun
// viewer (https://rerun.io, MIT or Apache 2.0), the new run's next to the reference's, at the same time.
// - The Rerun viewer is WebAssembly (75 MB, 19 MB gzipped): loaded when the viewer is first on screen, then cached.
// - Time: the viewer people use leads, the other follows its time cursor (sync.js). Play in either.
// - Cameras: the 3D views of the viewer people use lead too (CameraSync in sync.js).
// - 3D views show the data's own frames (map, odom...) when Rerun's default shows nothing of them (sync.js).
// - The viewer sends no usage data and doesn't check for updates: servers can be offline.
// Standalone: it imports nothing from the app (viewers/__tests__/isolation.test.js), QA-Board uses it through
// ../recording-viewer.jsx. On its own: npm start, then /recording-viewer.html (playground.jsx).
import { useEffect, useRef, useState } from 'react';
import { AnchorButton, Button, ButtonGroup, Callout, Classes, Intent, Spinner, Tooltip } from '@blueprintjs/core';

import './recording.css';
import { SIDES, colorOf, fileName, formatSize, nameOf } from './format';
import { CameraSync, TimeSync, activeTimelineOf, initialTime, pointBounds, showDataFrames, showMain3D, timelinesOf, unionOf, viewFromAbove } from './sync';

const absolute = url => new URL(url, document.baseURI).href;

// Panels of the Rerun viewer hidden in the card, to leave room to the views. "Show panels" shows Rerun's defaults.
const COMPACT_PANELS = { top: 'hidden', blueprint: 'hidden', selection: 'hidden', time: 'collapsed' };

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

// true once the element was on screen (or close): then it loads the Rerun viewer
const useSeen = ref => {
  const [seen, setSeen] = useState(typeof IntersectionObserver === 'undefined');
  useEffect(() => {
    if (seen || !ref.current) return undefined;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) setSeen(true);
    }, { rootMargin: '200px' });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [ref, seen]);
  return seen;
};

// One Rerun viewer, in `container`, showing `src` (and the blueprint `blueprint` if given).
// onReady(viewer) once it shows the recording, onError(error) if it can't start.
const useRerun = ({ container, src, blueprint, active, dark, compact, onReady, onError, memoryLimit, loader }) => {
  const viewer = useRef(null);
  const [status, setStatus] = useState('idle');
  const ready = useRef(onReady);
  const failed = useRef(onError);
  useEffect(() => {
    ready.current = onReady;
    failed.current = onError;
  });
  useEffect(() => {
    if (!active || !src || !container.current) return undefined;
    let stopped = false;
    let instance;
    (async () => {
      setStatus('loading');
      try {
        const { WebViewer } = await (loader ?? (() => import('@rerun-io/web-viewer')))();
        if (stopped) return;
        instance = new WebViewer();
        // Rerun reads a path like /s/run/file.mcap as http://s/run/file.mcap: give it absolute URLs
        const sources = blueprint ? [absolute(src), absolute(blueprint)] : absolute(src);
        await instance.start(sources, container.current, {
          hideWelcomeScreen: true,
          analytics: 'off',
          checkForUpdatesOnStartup: false,
          theme: dark ? 'dark' : 'light',
          width: '100%',
          height: '100%',
          memoryLimit,
        });
        if (stopped) {
          instance.stop();
          return;
        }
        viewer.current = instance;
        setStatus('ready');
        ready.current?.(instance);
      } catch (error) {
        if (stopped) return;
        setStatus('error');
        failed.current?.(error);
      }
    })();
    return () => {
      stopped = true;
      viewer.current = null;
      try {
        instance?.stop();
      } catch {
        // already stopped
      }
    };
    // the theme is the one at start: changing it would download and parse the recording again
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [active, src, blueprint, container, memoryLimit, loader]);

  // the panels, without restarting
  useEffect(() => {
    const instance = viewer.current;
    if (status !== 'ready' || !instance) return;
    for (const [panel, state] of Object.entries(COMPACT_PANELS)) {
      try {
        instance.overridePanelState(panel, compact ? state : null);
      } catch {
        // older viewers don't know a panel
      }
    }
  }, [status, compact]);
  return { viewer, status };
};

// Rerun's 3D views don't show the frames of ROS/Foxglove transforms by default: until the recording is loaded, check
// if a view shows nothing of them, and show the data's root frame there (or target_frame).
// onLoaded() once the recording is loaded.
const whenLoaded = async (viewer, target_frame, isStopped, onFrame, onLoaded) => {
  const until = Date.now() + 120_000;
  let fixed;
  // Rerun shows why a recording couldn't load (e.g. HTTP 404) in its view: then we stop waiting
  let idle = 0;
  while (Date.now() < until && !isStopped()) {
    try {
      const state = await viewer.getState();
      const loading = (state?.loading ?? []).length > 0;
      idle = loading || state?.recordings?.length ? 0 : idle + 1;
      if (idle >= 10) {
        if (!isStopped()) await onLoaded?.(viewer);
        return;
      }
      const frame = await showDataFrames(viewer, target_frame);
      if (frame) {
        fixed = frame;
        onFrame?.(frame);
      }
      if (!loading && state?.recordings?.length) {
        // the views Rerun suggests can change while data arrives: check again a little after it's done
        if (fixed === undefined) {
          await new Promise(r => setTimeout(r, 1000));
          const late = await showDataFrames(viewer, target_frame);
          if (late) onFrame?.(late);
        }
        if (!isStopped()) await onLoaded?.(viewer);
        return;
      }
    } catch {
      // not ready yet
    }
    await new Promise(r => setTimeout(r, 500));
  }
};

const Pane = ({ side, src, blueprint, size, label, color, active, dark, compact, single, hidden, memoryLimit, loader, target_frame, onReady, onLoaded, onLead, onCamera, onFrame }) => {
  const container = useRef(null);
  const [error, setError] = useState(null);
  const stopped = useRef(false);
  useEffect(() => {
    stopped.current = false;
    return () => { stopped.current = true; };
  }, [src]);
  const { status } = useRerun({
    container, src, blueprint, active, dark, compact, memoryLimit, loader,
    onReady: viewer => {
      onReady?.(side, viewer);
      whenLoaded(viewer, target_frame, () => stopped.current, frame => onFrame?.(side, frame), () => onLoaded?.(side, viewer));
    },
    onError: setError,
  });
  return <section
    className={`qa-recording-pane${hidden ? ' qa-recording-hidden' : ''}`}
    aria-label={`${label}: ${fileName(src)}`}
    aria-hidden={hidden || undefined}
    // the viewer people use leads the other's time and camera
    onPointerDownCapture={() => { onLead?.(side); onCamera?.(side, { down: true }); }}
    onPointerMoveCapture={event => { if (event.buttons) onCamera?.(side); }}
    onWheelCapture={() => { onLead?.(side); onCamera?.(side); }}
    onKeyDownCapture={() => { onLead?.(side); onCamera?.(side); }}
  >
    <header className="qa-recording-pane-header">
      {!single && <span className="qa-recording-side" style={{ borderColor: color, color }}>{label}</span>}
      <span className="qa-recording-file" title={src}>{fileName(src)}</span>
      {size && <span className="qa-recording-size">{size}</span>}
      <AnchorButton size="small" variant="minimal" icon="download" href={src} download={fileName(src)} title={`Download ${fileName(src)}: it opens in Foxglove or Rerun`} aria-label={`Download ${fileName(src)}`}/>
    </header>
    <div className="qa-recording-canvas" ref={container}>
      {status !== 'ready' && !error && <div className="qa-recording-loading">
        <Spinner size={24}/>
        <span>{status === 'idle' ? 'Waiting to be on screen…' : 'Loading the Rerun viewer and the recording…'}</span>
      </div>}
      {error && <Callout intent={Intent.WARNING} icon="error" className="qa-recording-error" title="The 3D viewer couldn't start">
        {String(error?.message ?? error)}. It needs WebGL 2 or WebGPU. Download the file to open it in Rerun or Foxglove.
      </Callout>}
    </div>
  </section>;
};

// Props:
// - src, src_ref: URLs of the recordings (.mcap, .rrd); without src_ref, the new one alone
// - labels: { new, reference, colors: { new, reference } }: names, and CSS colors or the app's side colors
// - sizes: { new, reference } in bytes, shown next to the names
// - height: of the viewers, in pixels (default 560)
// - target_frame: the coordinate frame the 3D views show, else the data's root frame (map, odom...)
// - blueprint, blueprint_ref: URLs of Rerun blueprints (.rbl) for the layout of the views
// - align: how times match: 'start' (the same time since the start of each recording) or 'same' (the same timestamps)
// - time: where the viewers start, paused: 'start', 'end', or seconds since the start. Else Rerun's default: playing
// - camera: 'above' to see the 3D views from above, both from the same place. Else Rerun's default
// - loader: () => import('@rerun-io/web-viewer'), for tests
export const RecordingViewer = ({ src, src_ref, labels, sizes, height = 560, target_frame, blueprint, blueprint_ref, align: align_ = 'start', time, camera, loader }) => {
  const root = useRef(null);
  const dark = useDark(root);
  const seen = useSeen(root);
  const [layout, setLayout] = useState('side-by-side');
  const [flip, setFlip] = useState('new');
  const [compact, setCompact] = useState(true);
  const [synced, setSynced] = useState(true);
  const [align, setAlign] = useState(align_);
  const [frames, setFrames] = useState({});
  const [fullscreen, setFullscreen] = useState(false);
  const [sync] = useState(() => new TimeSync({ align: align_ }));
  const [cameras] = useState(() => new CameraSync());
  const [cameras_synced, setCamerasSynced] = useState(true);
  const single = !src_ref;
  const shown = single ? ['new'] : SIDES;
  // two viewers share the 4 GiB a page's WebAssembly can use
  const memoryLimit = single ? undefined : '1500MiB';

  useEffect(() => () => sync.dispose(), [sync]);
  useEffect(() => { sync.setEnabled(synced); }, [sync, synced]);
  useEffect(() => () => cameras.dispose(), [cameras]);
  useEffect(() => { cameras.setEnabled(cameras_synced); }, [cameras, cameras_synced]);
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
  useEffect(() => { sync.setAlign(align); }, [sync, align]);
  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === root.current);
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);

  const [loaded, setLoaded] = useState({});
  const onReady = (side, viewer) => {
    sync.attach(side, viewer);
    cameras.attach(side, viewer);
  };
  const onLoaded = async (side, viewer) => {
    // the 3D view gets most of the room, unless a blueprint says how to lay them out
    if (!blueprint) await showMain3D(viewer).catch(() => undefined);
    // the new recording starts where asked, the reference follows it
    if (side === 'new' && time !== undefined) {
      const state = await viewer.getState();
      const options = initialTime(timelinesOf(state), activeTimelineOf(state), time);
      if (options) await viewer.setTime(options).catch(() => undefined);
    }
    await sync.resync();
    setLoaded(l => ({ ...l, [side]: true }));
  };
  // Both recordings seen from the same place, above all their points
  const [above_busy, setAboveBusy] = useState(false);
  const fromAbove = async () => {
    setAboveBusy(true);
    try {
      const viewers = shown.map(side => sync.viewers[side]).filter(Boolean);
      let box;
      for (const viewer of viewers) box = unionOf(box, await pointBounds(viewer).catch(() => undefined));
      if (box) await Promise.all(viewers.map(viewer => viewFromAbove(viewer, box).catch(() => undefined)));
    } finally {
      setAboveBusy(false);
    }
  };
  const onLead = side => { sync.setLeader(side); };
  const onCamera = (side, options) => { if (!single) cameras.touch(side, options); };
  const onFrame = (side, frame) => setFrames(f => ({ ...f, [side]: frame }));
  const toggleFullscreen = () => {
    if (document.fullscreenElement) document.exitFullscreen?.();
    else root.current?.requestFullscreen?.();
  };
  // A/B: one viewer at a time, both loaded, at the same time
  useEffect(() => {
    if (layout !== 'flip' || single) return undefined;
    const onKey = event => {
      if (!root.current?.contains(document.activeElement) && document.activeElement !== document.body) return;
      if (event.key === 'a' || event.key === 'A') setFlip('new');
      if (event.key === 'b' || event.key === 'B') setFlip('reference');
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [layout, single]);
  const frame_note = Object.values(frames).find(Boolean);

  const all_loaded = shown.every(side => loaded[side]);
  // camera: 'above', once both are loaded. Then the viewer is settled (data-loaded, for tests and screenshots)
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    if (!all_loaded || settled) return;
    (async () => {
      if (camera === 'above') await fromAbove().catch(() => undefined);
      setSettled(true);
    })();
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [all_loaded, settled, camera]);
  return <div className={`qa-recording${fullscreen ? ' qa-recording-fullscreen' : ''}`} ref={root} data-loaded={settled || undefined}>
    <div className="qa-recording-toolbar">
      {!single && <ButtonGroup variant="outlined" size="small">
        <Button active={layout === 'side-by-side'} icon="column-layout" onClick={() => setLayout('side-by-side')}>Side by side</Button>
        <Tooltip content="One recording at a time, at the same time: A and B switch" placement="top">
          <Button active={layout === 'flip'} icon="swap-horizontal" onClick={() => setLayout('flip')}>A/B</Button>
        </Tooltip>
      </ButtonGroup>}
      {!single && layout === 'flip' && <ButtonGroup size="small">
        {SIDES.map(side => <Button key={side} active={flip === side} onClick={() => setFlip(side)} style={{ color: colorOf(labels, side, dark) }}>
          {side === 'new' ? 'A' : 'B'}: {nameOf(labels, side)}
        </Button>)}
      </ButtonGroup>}
      {!single && <Tooltip content={`The viewer you use leads: the other shows the same time${align === 'start' ? ' since the start of its recording' : ''}`} placement="top">
        <Button size="small" variant="minimal" icon={synced ? 'link' : 'unlink'} active={synced} onClick={() => setSynced(s => !s)}>
          {synced ? 'Time synced' : 'Time not synced'}
        </Button>
      </Tooltip>}
      {!single && synced && <ButtonGroup size="small" variant="minimal">
        <Tooltip content="The same time since the start of each recording" placement="top">
          <Button active={align === 'start'} onClick={() => setAlign('start')}>From start</Button>
        </Tooltip>
        <Tooltip content="The same timestamps: both replay the same log" placement="top">
          <Button active={align === 'same'} onClick={() => setAlign('same')}>Same timestamps</Button>
        </Tooltip>
      </ButtonGroup>}
      {!single && <Tooltip content="Move the 3D view of either recording: the other's follows" placement="top">
        <Button size="small" variant="minimal" icon="camera" active={cameras_synced} onClick={() => setCamerasSynced(s => !s)}>
          {cameras_synced ? 'Camera synced' : 'Camera not synced'}
        </Button>
      </Tooltip>}
      <span className="qa-recording-spacer"/>
      {frame_note && <span className="qa-recording-note" title="The 3D views show this coordinate frame of the data: set target_frame to choose another">frame: {frame_note}</span>}
      <Tooltip content="See the 3D views from above, both from the same place" placement="top">
        <Button size="small" variant="minimal" icon="arrow-down" loading={above_busy} disabled={!all_loaded} onClick={fromAbove}>From above</Button>
      </Tooltip>
      <Button size="small" variant="minimal" icon="panel-stats" active={!compact} onClick={() => setCompact(c => !c)}>{compact ? 'Show panels' : 'Hide panels'}</Button>
      <Button size="small" variant="minimal" icon={fullscreen ? 'minimize' : 'fullscreen'} onClick={toggleFullscreen} aria-label={fullscreen ? 'Exit full screen' : 'Full screen'}/>
    </div>
    <div className={`qa-recording-panes qa-recording-${single ? 'single' : layout}`} style={{ height: fullscreen ? undefined : height }}>
      {shown.map(side => <Pane
        key={side} side={side} single={single}
        src={side === 'new' ? src : src_ref}
        blueprint={side === 'new' ? blueprint : blueprint_ref ?? blueprint}
        size={formatSize(sizes?.[side])}
        label={nameOf(labels, side)} color={colorOf(labels, side, dark)}
        active={seen} dark={dark} compact={compact} memoryLimit={memoryLimit} loader={loader}
        hidden={!single && layout === 'flip' && flip !== side}
        target_frame={target_frame}
        onReady={onReady} onLoaded={onLoaded} onLead={onLead} onCamera={onCamera} onFrame={onFrame}
      />)}
    </div>
  </div>;
};

export { formatSize };
export default RecordingViewer;
