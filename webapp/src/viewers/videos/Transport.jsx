import { memo, useEffect, useRef, useState, useSyncExternalStore } from 'react';

import { colorAt } from '../../image-viewer/colormaps';
import { Button, Select } from '../../image-viewer/ui';
import { frameNumber, frameRange, FROM_ZERO, isFromZero } from './numbering';
import { describePeriod } from './loops';
import { useFrameStatus } from './panels';
import { formatTime, formatFps } from './utils';

export const RATES = [0.1, 0.25, 0.5, 1, 1.5, 2, 4];

const clamp = (x, min, max) => Math.min(max, Math.max(min, x));

// How much the videos differ over time, frame by frame, above the timeline: the taller and darker, the more.
// memo, and drawn only when it changes: the timeline renders at each frame, and there can be thousands of bars.
// Keyframes are marked under the bars: differences often start or end there.
const DifferenceStrip = memo(({ frames, keyframes, duration }) => {
  const canvas = useRef(null);
  useEffect(() => {
    const element = canvas.current;
    if (!element || !duration) return;
    const draw = () => {
      const ratio = window.devicePixelRatio || 1;
      const width = element.clientWidth;
      const height = element.clientHeight;
      element.width = Math.round(width * ratio);
      element.height = Math.round(height * ratio);
      const context = element.getContext('2d');
      if (!context) return;
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      const top = frames.reduce((max, f) => Math.max(max, f.value ?? 0), 1e-9);
      frames.forEach((frame, i) => {
        if (!(frame.value > 0)) return;
        const end = frames[i + 1]?.time ?? frame.time + (frame.time - (frames[i - 1]?.time ?? 0));
        const x0 = frame.time / duration * width;
        const x1 = Math.max(x0 + 1, end / duration * width);
        const amount = frame.value / top;
        const [r, g, b] = colorAt('inferno', 1 - 0.85 * amount);
        context.fillStyle = `rgb(${r}, ${g}, ${b})`;
        const h = Math.max(2, amount * (height - 3));
        context.fillRect(x0, height - 3 - h, x1 - x0, h);
      });
      context.fillStyle = 'rgba(143, 153, 168, 0.9)';
      for (const time of keyframes ?? []) context.fillRect(time / duration * width, height - 2, 1, 2);
    };
    draw();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(draw);
    observer.observe(element);
    return () => observer.disconnect();
  }, [frames, keyframes, duration]);
  return <canvas ref={canvas} className="video-difference-strip" aria-hidden="true" />;
});

// The part of the video that plays in a loop: a band over the timeline. Drag its ends to change it
const LoopBand = ({ controller, range, duration, numbering }) => {
  const [dragged, setDragged] = useState(null);
  const from = controller.startOfFrame(range.start);
  const to = Math.min(duration, controller.startOfFrame(range.end + 1));
  const percent = t => 100 * clamp(t / duration, 0, 1);
  const last = (controller.frameCount ?? Infinity) - 1;
  const move = (end, frame) => controller.setRange(end === 'start'
    ? { ...range, start: clamp(frame, 0, range.end - 1) }
    : { ...range, end: clamp(frame, range.start + 1, last) });
  const handle = end => <div
    role="slider"
    tabIndex={0}
    className={`video-loop-handle video-loop-${end}`}
    aria-label={end === 'start' ? 'Start of the loop' : 'End of the loop'}
    aria-valuemin={frameNumber(0, numbering)}
    aria-valuemax={Number.isFinite(last) ? frameNumber(last, numbering) : undefined}
    aria-valuenow={frameNumber(range[end], numbering)}
    title={`${end === 'start' ? 'The loop starts' : 'The loop ends'} at frame ${frameNumber(range[end], numbering)}: drag to change it`}
    onPointerDown={event => {
      if (event.button !== 0) return;
      event.stopPropagation();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      setDragged(end);
    }}
    onPointerMove={event => {
      if (dragged !== end) return;
      event.stopPropagation();
      const rect = event.currentTarget.closest('.video-scrubber').getBoundingClientRect();
      move(end, controller.frameAt(clamp((event.clientX - rect.left) / rect.width, 0, 1) * duration));
    }}
    onPointerUp={event => { event.stopPropagation(); setDragged(null); }}
    onPointerCancel={() => setDragged(null)}
    onKeyDown={event => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
      if (!step) return;
      // not for the videos, that step through frames
      event.preventDefault();
      event.stopPropagation();
      move(end, range[end] + step);
    }}
  />;
  return <div className="video-loop" style={{ left: `${percent(from)}%`, width: `${percent(to) - percent(from)}%` }}>
    {handle('start')}
    {handle('end')}
    {dragged && <span className="video-loop-text">Loop: {describePeriod(range, controller.times, numbering)}</span>}
  </div>;
};

// The timeline: click or drag to seek. Paused while dragging, it plays again after.
// We map the pointer to the track we draw ourselves: a range input maps it with an inset for its thumb.
// The (transparent) input is there for assistive technologies.
// timeline: { frames: [{ time, value }], keyframes: [time], describe(frame), differs: { start, end } }: how much each frame
// differs, and when the region picked does
const Scrubber = ({ controller, snapshot, timeline, numbering }) => {
  const { time, duration, buffered, frameDuration, ready, range } = snapshot;
  const drag = useRef(null);
  const [hover, setHover] = useState(null);

  const timeAt = event => {
    const rect = event.currentTarget.getBoundingClientRect();
    return clamp((event.clientX - rect.left) / rect.width, 0, 1) * duration;
  };
  const onPointerDown = event => {
    if (!ready || event.button !== 0) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    drag.current = { resume: controller.playing };
    if (controller.playing) controller.pause();
    controller.seek(timeAt(event));
  };
  const onPointerMove = event => {
    if (!ready) return;
    setHover(timeAt(event));
    if (drag.current) controller.seek(timeAt(event));
  };
  const onPointerUp = () => {
    if (drag.current?.resume) controller.play();
    drag.current = null;
  };
  const percent = t => `${duration ? 100 * clamp(t / duration, 0, 1) : 0}%`;
  const hover_frame = hover === null ? null : controller.frameAt(hover);
  // not for the keyframes alone: few people care
  const strip = timeline?.frames?.length > 0;
  const { differs } = timeline ?? {};
  return (
    <div
      className={`video-scrubber ${strip ? 'video-scrubber-strip' : ''}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onPointerLeave={() => setHover(null)}
    >
      {strip && <DifferenceStrip frames={timeline.frames} keyframes={timeline.keyframes} duration={duration} />}
      {range && duration > 0 && <LoopBand controller={controller} range={range} duration={duration} numbering={numbering} />}
      <div className="video-scrubber-track">
        {buffered.map(([start, end]) =>
          <div key={start} className="video-scrubber-buffered" style={{ left: percent(start), width: `calc(${percent(end)} - ${percent(start)})` }} />
        )}
        <div className="video-scrubber-played" style={{ width: percent(time) }} />
        {differs && duration > 0 && <div
          className="video-scrubber-differs"
          style={{ left: percent(controller.startOfFrame(differs.start)), width: `calc(${percent(controller.startOfFrame(differs.end + 1))} - ${percent(controller.startOfFrame(differs.start))})` }}
        />}
      </div>
      <div className="video-scrubber-thumb" style={{ left: percent(time) }} />
      {hover !== null && <div className="video-scrubber-hover" style={{ left: percent(hover) }}>
        {formatTime(hover)}{hover_frame !== null && (frameDuration || controller.times) ? ` · frame ${frameNumber(hover_frame, numbering)}` : ''}
        {hover_frame !== null && timeline?.describe?.(hover_frame) && <div className="video-scrubber-detail">{timeline.describe(hover_frame)}</div>}
      </div>}
      <input
        type="range"
        className="video-scrubber-input"
        aria-label="Seek"
        aria-valuetext={formatTime(time)}
        min={0}
        max={duration || 0}
        step="any"
        value={Math.min(time, duration || 0)}
        disabled={!ready}
        onChange={event => controller.seek(Number(event.target.value))}
      />
    </div>
  );
};

// The frame shown. Its number is a button: type another one to go there.
// asking: whether people are typing it. onAsk(whether, is_done: with a key), onGo(number)
// data-frames: whether the videos show the very frames said (frameStatus's kind), for tests and scripts
const FrameField = ({ snapshot: s, numbering, asking, onAsk, onGo, title, status }) => {
  const number = s.frame !== null ? frameNumber(s.frame, numbering) : null;
  const from_zero = isFromZero(numbering);
  const range = s.frames ? from_zero ? ` / ${s.frames}` : ` in ${frameRange(s.frames, numbering)}` : null;
  // the longest text, so that the timeline doesn't move
  const width = `frame ${s.frames ? frameNumber(s.frames, numbering) : 999}${range ?? ' / 999'}`.length;
  const onKeyDown = event => {
    if (event.key !== 'Enter' && event.key !== 'Escape') return;
    // not for the page: Escape would also close what the viewer is in
    event.preventDefault();
    event.stopPropagation();
    const text = event.currentTarget.value.trim();
    onAsk(false, true);
    if (event.key === 'Enter' && text !== '' && Number.isFinite(Number(text))) onGo(Number(text));
  };
  return <span className="video-time" aria-label="Frame" data-frames={status?.kind} style={{ minWidth: `${width}ch` }} title={title}>
    frame{' '}
    {asking
      ? <input
        className="video-frame-input"
        aria-label="Go to frame"
        inputMode="decimal"
        defaultValue={number ?? ''}
        // people asked for it, with a click or a key
        ref={selectText}
        style={{ width: `${Math.max(4, String(number ?? '').length + 1)}ch` }}
        onKeyDown={onKeyDown}
        onBlur={() => onAsk(false)}
      />
      : <button type="button" className="video-frame-number" title="Go to a frame (g)" disabled={!s.ready} onClick={() => onAsk(true)}>{number ?? '?'}</button>}
    {range && <span className="qiv-muted">{range}</span>}
  </span>;
};
const selectText = input => {
  input?.focus({ preventScroll: true });
  input?.select();
};

// memo: it renders on its own when the playback changes, not when the viewer does (e.g. on mouse moves)
// numbering: of the new video's frames, numberings: of each. asking, onAsk, onGo: FrameField's
export const Transport = memo(({ controller, timeline, numbering = FROM_ZERO, numberings, comparing, names, asking, onAsk, onGo, children }) => {
  const s = useSyncExternalStore(controller.subscribe, controller.getSnapshot);
  const status = useFrameStatus(controller, comparing, names, numberings);
  const disabled = !s.ready;
  const fps = s.frameDuration ? 1 / s.frameDuration : null;
  const fps_help = s.fpsSource === 'config'
    ? 'From qaboard.yaml.'
    : s.fpsSource === 'file'
    ? 'From the timestamps of the file\'s frames: frames are numbered as in the file.'
    : s.fpsSource === 'measured'
    ? 'Measured while playing. Set `fps` in qaboard.yaml if it\'s wrong.'
    : 'Unknown until the video plays or you step through frames. You can set `fps` in qaboard.yaml.';
  const numbering_help = isFromZero(numbering) ? ''
    : `${s.frame !== null ? `Frame ${s.frame} of the file, counting from 0. ` : ''}Numbered from ${numbering.first}${numbering.step !== 1 ? `, by ${numbering.step}` : ''}, as the run or the project says. `;
  return (
    <div className="video-transport">
      <Button
        icon={s.playing ? 'pause' : 'play'}
        label={s.playing ? 'Pause' : 'Play'}
        title={`${s.playing ? 'Pause' : 'Play'} (space)`}
        disabled={disabled}
        onClick={() => controller.toggle()}
      />
      <Button icon="step-backward" label="Previous frame" title="Previous frame (←)" disabled={disabled} onClick={() => controller.stepFrames(-1)} />
      <Button icon="step-forward" label="Next frame" title="Next frame (→)" disabled={disabled} onClick={() => controller.stepFrames(1)} />
      <Scrubber controller={controller} snapshot={s} timeline={timeline} numbering={numbering} />
      <span className="video-time" aria-label="Time">
        {formatTime(s.time)} <span className="qiv-muted">/ {formatTime(s.duration)}</span>
      </span>
      <FrameField
        snapshot={s} numbering={numbering} asking={asking} onAsk={onAsk} onGo={onGo}
        status={status}
        title={`${status?.title ? `${status.title} ` : ''}${numbering_help}Frame rate: ${fps ? formatFps(fps) : 'unknown'}. ${fps_help}`}
      />
      {s.error && <span className="video-error-text" title={s.error}>Can't play: {s.error}</span>}
      <Select
        label="Speed"
        title="Speed (< and >)"
        value={s.rate}
        onChange={value => controller.setRate(Number(value))}
        options={RATES.map(rate => ({ value: rate, label: `${rate}×` }))}
      />
      {s.range
        ? <Button
          icon="repeat"
          active
          aria-pressed
          text={`${frameNumber(s.range.start, numbering)}–${frameNumber(s.range.end, numbering)}`}
          className="video-loop-button"
          label="Loop on the whole video"
          title={`Looping on ${describePeriod(s.range, controller.times, numbering)}: drag the ends of the band on the timeline to change it. Click to loop on the whole video again`}
          onClick={() => controller.setRange(null)}
        />
        : <Button icon="repeat" active={s.loop} aria-pressed={s.loop} label="Loop" title="Loop" onClick={() => controller.setLoop(!s.loop)} />}
      <Button
        icon={s.muted ? 'volume-off' : 'volume-up'}
        label={s.muted ? 'Unmute' : 'Mute'}
        title={`${s.muted ? 'Unmute' : 'Mute'} the new video (m)`}
        onClick={() => controller.setMuted(!s.muted)}
      />
      {children}
    </div>
  );
});
