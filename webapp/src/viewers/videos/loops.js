// When the videos differ: a period (frames 38–42, 0.2 s) or an instant (frame 74 only), said in words, and the part of
// the video that plays again and again to look at it.
// Frames are the file's here, counted from 0: only the texts use the project's numbers (numbering.js).
import { frameNumber, FROM_ZERO } from './numbering';

// To see a change come and go, its loop has some of the video around it
const CONTEXT = 0.25;
// Shorter, the loop flickers. Longer, people wait: we loop around the frame that differs most
const SHORTEST = 1;
const LONGEST = 4;
// A loop that starts at a keyframe starts right away, else the browser decodes from the keyframe before: we start
// up to that much earlier for one
const KEYFRAME_REACH = 0.5;

const clamp = (x, min, max) => Math.min(max, Math.max(min, x));

const secondsPerFrame = times => times?.length > 1 ? (times[times.length - 1] - times[0]) / (times.length - 1) : null;

// How long frames start to end show, in seconds, or null when we don't know the frames' times
export const durationOf = ({ start, end }, times) => {
  const frame = secondsPerFrame(times);
  if (!frame || !Number.isFinite(times[start])) return null;
  return (times[end + 1] ?? times[Math.min(end, times.length - 1)] + frame) - times[start];
};
export const formatDuration = seconds => `${seconds < 0.095 ? seconds.toFixed(2) : seconds.toFixed(1)} s`;

const framesText = ({ start, end }, numbering) => start === end ? `frame ${frameNumber(start, numbering)}`
  : `frames ${frameNumber(start, numbering)}–${frameNumber(end, numbering)}`;

// "frames 28–52 (1.0 s)"
export const describePeriod = (period, times, numbering = FROM_ZERO) => {
  const duration = period.start === period.end ? null : durationOf(period, times);
  return `${framesText(period, numbering)}${duration ? ` (${formatDuration(duration)})` : ''}`;
};

// When a region differs: { start, end, frame: where it differs most }. An instant never looks like a period
export const describeWhen = ({ start, end, frame }, times, numbering = FROM_ZERO) => {
  if (start === end) return `${framesText({ start, end }, numbering)} only`;
  if (start === 0 && end === times?.length - 1) return `every frame, most at ${frameNumber(frame, numbering)}`;
  return describePeriod({ start, end }, times, numbering);
};

// The frames to loop on for a region: { start, end }, or null without the frames' times
export const loopOf = ({ start, end, frame }, times, keyframes = []) => {
  const seconds = secondsPerFrame(times);
  if (!seconds) return null;
  const last = times.length - 1;
  const context = Math.round(CONTEXT / seconds);
  let from = start - context;
  let to = end + context;
  const missing = Math.round(SHORTEST / seconds) - (to - from + 1);
  if (missing > 0) {
    from -= Math.ceil(missing / 2);
    to += Math.floor(missing / 2);
  }
  const longest = Math.round(LONGEST / seconds);
  if (to - from + 1 > longest) {
    from = clamp(frame - Math.floor(longest / 2), from, to - longest + 1);
    to = from + longest - 1;
  }
  // at the start or end of the video: the same length, as far as we can
  if (from < 0) [from, to] = [0, to - from];
  if (to > last) [from, to] = [Math.max(0, from - (to - last)), last];
  const keyframe = keyframes.findLast(k => k <= from);
  if (keyframe !== undefined && (from - keyframe) * seconds <= KEYFRAME_REACH) from = keyframe;
  return { start: from, end: to };
};
