// OpenSeadragon updates each open viewer at every frame, forever, to see if something changed: a page of images kept a
// fifth of a core busy while nobody touched it. Here its viewers get frames while something happens (people's gestures,
// draws, tiles that arrive, a new size) and for a moment after. Then they only check a few times per second, without
// asking the browser for frames: what we wouldn't know about shows a bit late, not never.
import OpenSeadragon from 'openseadragon';

// longer than OpenSeadragon's animations and fades
export const AWAKE_MS = 1000;
export const REST_MS = 100;

let awake_until = 0;
// what waits for the next frame: { [id]: callback }
const waiting = new Map();
let last_id = 0;
// the next frame, or the next check: { cancel }
let next = null;
let is_resting = false;

const run = () => {
  next = null;
  // only those that wait now: they ask for the next frame. One may cancel another's (a viewer is destroyed)
  const ids = Array.from(waiting.keys());
  for (const id of ids) {
    const callback = waiting.get(id);
    if (!callback) continue;
    waiting.delete(id);
    try {
      callback(performance.now());
    } catch (error) {
      reportError(error);
    }
  }
};

const schedule = () => {
  if (next || waiting.size === 0) return;
  is_resting = performance.now() > awake_until;
  if (is_resting) {
    const timer = setTimeout(run, REST_MS);
    next = { cancel: () => clearTimeout(timer) };
  } else {
    const frame = requestAnimationFrame(run);
    next = { cancel: () => cancelAnimationFrame(frame) };
  }
};

// Something may move: frames again
export const wake = () => {
  awake_until = performance.now() + AWAKE_MS;
  if (!next || !is_resting) return;
  next.cancel();
  next = null;
  schedule();
};

export const requestFrame = callback => {
  last_id += 1;
  waiting.set(last_id, callback);
  schedule();
  return last_id;
};
export const cancelFrame = id => {
  waiting.delete(id);
  if (waiting.size > 0 || !next) return;
  next.cancel();
  next = null;
};

// Gestures. A mouse that only moves over the images changes nothing in them
const on_gesture = event => {
  if (event.type === 'pointermove' && event.buttons === 0) return;
  // scrolling the page isn't zooming the images
  if (event.type === 'wheel' && !event.target?.closest?.('.openseadragon-container')) return;
  wake();
};
const gestures = ['pointerdown', 'pointermove', 'pointerup', 'wheel', 'keydown', 'resize'];

let is_installed = false;
const install = () => {
  if (is_installed) return;
  is_installed = true;
  OpenSeadragon.requestAnimationFrame = requestFrame;
  OpenSeadragon.cancelAnimationFrame = cancelFrame;
  for (const gesture of gestures) window.addEventListener(gesture, on_gesture, { capture: true, passive: true });
};

// like OpenSeadragon(options): a viewer that rests while nothing happens in it
export const restingViewer = options => {
  install();
  wake();
  const viewer = OpenSeadragon(options);
  // pan, zoom: also those that follow another viewer. update-viewport: it drew
  for (const event of ['open', 'pan', 'zoom', 'update-viewport', 'tile-loaded']) viewer.addHandler(event, wake);
  if (typeof ResizeObserver !== 'undefined') {
    const observer = new ResizeObserver(wake);
    observer.observe(viewer.element);
    viewer.addHandler('before-destroy', () => observer.disconnect());
  }
  return viewer;
};
