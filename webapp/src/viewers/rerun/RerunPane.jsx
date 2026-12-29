// One recording: its name, and the Rerun viewer that shows it, or why it doesn't. Used by RecordingViewer.jsx.
import { useEffect, useRef, useState } from 'react';
import { AnchorButton, Button, Intent, ProgressBar } from '@blueprintjs/core';

import { LARGEST_BLOB, download, formatMemory } from './files';
import { fileName, formatSize } from './format';
import { layOut, showDataFrames } from './sync';

const absolute = url => new URL(url, document.baseURI).href;
const is_rrd = src => /\.rrd$/i.test(src.split(/[?#]/)[0]);
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

// Panels of the Rerun viewer hidden in the card, to leave room to the views. "Show panels" shows Rerun's defaults.
const COMPACT_PANELS = { top: 'hidden', blueprint: 'hidden', selection: 'hidden', time: 'collapsed' };

// Rerun decodes a recording and compiles its shaders on the page's main thread: one recording at a time, so that the
// first one shows sooner, in the order they ask. `mine`: when it's our turn, `done`: to call once done.
let last_turn = Promise.resolve();
const takeTurn = () => {
  const mine = last_turn;
  let done;
  last_turn = new Promise(resolve => { done = resolve; });
  return { mine, done };
};

// The first viewer starts alone, then the others use the code it downloaded. Started together, each downloads Rerun's 75 MB
// of WebAssembly, and Chrome's private windows, that can't cache such a file, fail all but one (ERR_CACHE_WRITE_FAILURE).
const first_starts = new WeakMap(); // WebViewer => what the others wait for
const startAlone = async (WebViewer, signal, start) => {
  while (first_starts.has(WebViewer)) {
    if (await first_starts.get(WebViewer) || signal.aborted) return start();
  }
  // whether it downloaded the code: else the next one tries. People may close the card before it's done
  let settle;
  first_starts.set(WebViewer, new Promise(resolve => { settle = resolve; }));
  const give_up = () => { first_starts.delete(WebViewer); settle(false); };
  signal.addEventListener('abort', give_up, { once: true });
  try {
    await start();
    settle(true);
  } catch (error) {
    give_up();
    throw error;
  } finally {
    signal.removeEventListener('abort', give_up);
  }
};

// Waits for a recording to be loaded, paused. Returns its state, or throws with Rerun's message if it can't be loaded.
// Rerun shows .rrd files as they come. Its 3D views don't show the frames of ROS/Foxglove transforms by default:
// meanwhile, when a view shows nothing of them, show the data's root frame there (or target_frame).
const untilLoaded = async (viewer, { target_frame, isStopped, onData }) => {
  let seen = false;
  for (let idle = 0; !isStopped();) {
    try {
      const state = await viewer.getState();
      const { recordings = [], loading = [] } = state ?? {};
      if (recordings.length && !loading.length) return state;
      if (recordings.length && !seen) {
        seen = true;
        // it would play while the rest loads
        await viewer.setTime({ playState: 'paused' });
        onData();
      }
      idle = seen || loading.length ? 0 : idle + 1;
      if (seen) await showDataFrames(viewer, target_frame);
    } catch {
      // the viewer isn't ready yet
    }
    if (idle >= 10) {
      const logs = await viewer.getLogs?.().catch(() => []) ?? [];
      // without the browser's stack trace
      throw new Error(logs.findLast(log => log.level === 'ERROR')?.message.split(/: JsValue\(/)[0] ?? "Rerun found no data in it");
    }
    await wait(300);
  }
  return undefined;
};

// Narrower than this (in pixels), Rerun doesn't show the collapsed time panel, that has Play: it's expanded
const SLIM = 600;
const setPanels = (viewer, { compact, slim }) => {
  for (const [panel, state] of Object.entries({ ...COMPACT_PANELS, ...slim ? { time: 'expanded' } : {} })) {
    try {
      viewer.overridePanelState(panel, compact ? state : null);
    } catch {
      // older viewers don't know a panel
    }
  }
};

// Out of memory while it reads a file, Rerun's WebAssembly stops with an error nobody catches, and the viewer still says
// it's ready. Only one recording opens at a time: it's the one. Returns how to stop listening.
const onWasmError = callback => {
  const listener = event => { if ((event.error ?? event.reason) instanceof WebAssembly.RuntimeError) callback(); };
  window.addEventListener('error', listener);
  window.addEventListener('unhandledrejection', listener);
  let listening = true;
  return () => {
    // Called when it stops, and when it's done opening. vitest counts who listens to errors: a second call, once another recording
    // listens, would have it count that one's error as nobody's
    if (!listening) return;
    listening = false;
    window.removeEventListener('error', listener);
    window.removeEventListener('unhandledrejection', listener);
  };
};

// Starts Rerun in `container` and opens `src` while `active`. Stopping it frees its memory.
const useRerun = ({ container, src, size, blueprint, active, dark, compact, target_frame, memoryLimit, loader, attempt, onReady, startAt, onLoaded, onFailed, onStopped }) => {
  const viewer = useRef(null);
  // step: waiting, downloading, queued, opening, shown or failed
  const [status, setStatus] = useState({ step: 'waiting' });
  const [slim, setSlim] = useState(false);
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(([entry]) => setSlim(entry.contentRect.width < SLIM));
    observer.observe(container.current);
    return () => observer.disconnect();
  }, [container]);
  const callbacks = useRef({});
  useEffect(() => { callbacks.current = { onReady, startAt, onLoaded, onFailed, onStopped, panels: { compact, slim } }; });
  useEffect(() => {
    if (!active || !src || !container.current) return undefined;
    const abort = new AbortController();
    const { signal } = abort;
    // Rerun replaces its parent's content when it crashes: give it an element of its own
    const host = container.current.appendChild(document.createElement('div'));
    host.className = 'qa-recording-rerun';
    const { mine, done } = takeTurn();
    let instance, watch, object_url, stopListening;
    const stop = () => {
      clearInterval(watch);
      stopListening?.();
      done();
      if (object_url) URL.revokeObjectURL(object_url);
      viewer.current = null;
      try {
        instance?.stop();
      } catch {
        // already stopped
      }
      host.remove();
      callbacks.current.onStopped?.();
    };
    const fail = (title, error, outcome = 'failed') => {
      if (signal.aborted) return;
      abort.abort();
      stop();
      setStatus({ step: 'failed', title, message: String(error?.message ?? error).replace(/\.$/, '') });
      callbacks.current.onFailed?.(outcome);
    };
    const start = async () => {
      const { WebViewer } = await (loader ?? (() => import('@rerun-io/web-viewer')))();
      if (signal.aborted) return;
      await startAlone(WebViewer, signal, async () => {
        if (signal.aborted) return;
        instance = new WebViewer();
        await instance.start(null, host, {
          hideWelcomeScreen: true,
          analytics: 'off',
          checkForUpdatesOnStartup: false,
          theme: dark ? 'dark' : 'light',
          width: '100%',
          height: '100%',
          memoryLimit,
        });
      });
      if (signal.aborted) {
        instance?.stop();
        return;
      }
      viewer.current = instance;
      setPanels(instance, callbacks.current.panels);
      callbacks.current.onReady?.(instance);
    };
    (async () => {
      setStatus({ step: 'downloading' });
      const starting = start().then(() => undefined, error => {
        fail("The 3D viewer couldn't start", `${error?.message ?? error}. It needs WebGL 2 or WebGPU`);
      });
      // Rerun shows .rrd files while they download, and other files once they're there: we download those, to say how
      // far it is
      if (!is_rrd(src) && !(size > LARGEST_BLOB)) {
        try {
          object_url = await download(src, { signal, onProgress: (received, total) => { if (!signal.aborted) setStatus({ step: 'downloading', received, total }); } });
        } catch (error) {
          fail("The recording couldn't be downloaded", error);
        }
      }
      await starting;
      if (signal.aborted) return;
      setStatus({ step: 'queued' });
      await mine;
      if (signal.aborted) return;
      setStatus({ step: 'opening', direct: !object_url });
      // Rerun crashes when it runs out of memory: say so in our words
      watch = setInterval(() => {
        if (!instance.ready) fail('Rerun stopped', 'Its viewer crashed, maybe because the page ran out of memory', 'crashed');
      }, 1000);
      stopListening = onWasmError(() => fail('Rerun stopped', 'It ran out of memory', 'out_of_memory'));
      try {
        // it shows the message of what can't be opened
        const source = object_url ?? absolute(src);
        instance.open(blueprint ? [source, absolute(blueprint)] : source).catch(() => undefined);
        const state = await untilLoaded(instance, { target_frame, isStopped: () => signal.aborted, onData: () => setStatus({ step: 'shown' }) });
        if (!state) return;
        const options = await callbacks.current.startAt?.(state).catch(() => undefined);
        await instance.setTime(options ?? { playState: 'paused' });
        if (signal.aborted) return;
        // the 3D view gets most of the room, unless a blueprint says how to lay them out
        const [logs] = await Promise.all([instance.getLogs?.().catch(() => []) ?? [], layOut(instance, { target_frame, main3d: !blueprint }).catch(() => undefined)]);
        if (signal.aborted) return;
        setStatus({ step: 'shown', truncated: logs.some(log => /reached memory limit/i.test(log.message)) });
        await callbacks.current.onLoaded?.(instance);
      } catch (error) {
        fail("The recording couldn't be opened", error);
      } finally {
        stopListening();
        done();
        if (object_url) URL.revokeObjectURL(object_url);
      }
    })();
    return () => {
      if (signal.aborted) return;
      abort.abort();
      stop();
      setStatus({ step: 'waiting' });
    };
    // the theme is the one at start: changing it would download and parse the recording again
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [active, src, size, blueprint, container, memoryLimit, loader, target_frame, attempt]);

  // the panels, without restarting
  useEffect(() => { if (viewer.current) setPanels(viewer.current, { compact, slim }); }, [compact, slim]);
  return status;
};

const Progress = ({ step, direct, received, total, size }) => {
  const all = total ?? size;
  const known = step === 'downloading' && received !== undefined && all;
  return <div className="qa-recording-loading" role="status">
    <ProgressBar className="qa-recording-progress" value={known ? Math.min(1, received / all) : undefined} intent={Intent.PRIMARY} stripes={!known}/>
    <span>{step === 'opening' ? `${direct ? `Downloading ${formatSize(size) ?? 'the recording'} and opening it` : 'Opening the recording'}. The page may freeze for a few seconds…`
      : step === 'queued' ? 'Waiting for another recording to open…'
      : known ? `Downloading: ${formatSize(received)} of ${formatSize(all)}`
        : 'Loading the viewer…'}</span>
  </div>;
};

// What people can do with a recording that doesn't open here
const Elsewhere = ({ src, size, title, children, onOpenAnyway, onRetry }) => <div className="qa-recording-error" role="alert">
  <strong>{title}</strong>
  <p>{children} Download it, and open it in Rerun or Foxglove on your computer.</p>
  <AnchorButton icon="download" href={src} download={fileName(src)}>Download{size ? ` ${formatSize(size)}` : ''}</AnchorButton>
  {onOpenAnyway && <Button variant="minimal" onClick={onOpenAnyway}>Open anyway</Button>}
  {onRetry && <Button variant="minimal" onClick={onRetry}>Try again</Button>}
</div>;

export const RerunPane = ({ src, blueprint, file, label, color, active, dark, compact, single, hidden, memoryLimit, loader, target_frame, onReady, startAt, onLoaded, onFailed, onStopped, onOpenAnyway, onUse }) => {
  const container = useRef(null);
  const [attempt, setAttempt] = useState(0);
  const status = useRerun({ container, src, size: file?.size, blueprint, active: active && !file?.too_large, dark, compact, target_frame, memoryLimit, loader, attempt, onReady, startAt, onLoaded, onFailed, onStopped });
  return <section
    className={`qa-recording-pane${hidden ? ' qa-recording-hidden' : ''}`}
    aria-label={`${label}: ${fileName(src)}`}
    aria-hidden={hidden || undefined}
    // the viewer people use leads the other's camera, and its time when they change it
    onPointerDownCapture={() => onUse?.({ down: true })}
    onPointerMoveCapture={event => { if (event.buttons) onUse?.({}); }}
    onWheelCapture={() => onUse?.({})}
    onKeyDownCapture={() => onUse?.({})}
  >
    <header className="qa-recording-pane-header">
      {!single && <span className="qa-recording-side" style={{ borderColor: color, color }}>{label}</span>}
      <span className="qa-recording-file" title={src}>{fileName(src)}</span>
      {status.truncated && <span className="qa-recording-size" title="Rerun reached its memory limit and dropped the oldest data">only the end fits in memory</span>}
      {file?.size !== undefined && <span className="qa-recording-size">{formatSize(file.size)}</span>}
      <AnchorButton size="small" variant="minimal" icon="download" href={src} download={fileName(src)} title={`Download ${fileName(src)}: it opens in Foxglove or Rerun`} aria-label={`Download ${fileName(src)}`}/>
    </header>
    <div className="qa-recording-canvas" ref={container}>
      {active && !file?.too_large && !['shown', 'failed'].includes(status.step) && <Progress {...status} size={file?.size}/>}
      {file?.too_large && <Elsewhere src={src} size={file.size} title={`This recording ${file.can_try ? 'may be' : 'is'} too large to open here`} onOpenAnyway={file.can_try ? onOpenAnyway : undefined}>
        {file.can_try
          ? `We estimate that it needs ${formatMemory(file.memory)} of memory: the page may be slow or stop, or show only the recording's end.`
          : `Once open, it would take ${formatMemory(file.memory)} of memory, more than the viewer can use in a web page.`}
      </Elsewhere>}
      {status.step === 'failed' && <Elsewhere src={src} size={file?.size} title={status.title} onRetry={() => setAttempt(n => n + 1)}>{status.message}.</Elsewhere>}
    </div>
  </section>;
};
