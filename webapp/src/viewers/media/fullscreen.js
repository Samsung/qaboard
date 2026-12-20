// `f` in the "Logged media" section: the sample's viewer takes the whole screen (the Fullscreen API: Esc leaves it, and
// the viewer stays open under the sample's row). The viewer opens there first, and can take a moment to load: we wait
// for it. Browsers allow full screen only for a few seconds after a key press (5 s in Chrome and Firefox).

// What takes the screen in what opened: the image viewer (it has its own full screen: toolbar, keys, the images as
// big as they fit), else an element a viewer marks as its own (the playground's). When neither shows up in time, what
// opened itself.
export const FULLSCREEN_TARGET = '.qiv, [data-media-fullscreen]';
const WAIT = 3500;

export const can_fullscreen = () => typeof document !== 'undefined' && !!document.fullscreenEnabled;

// container(): what opened, once it's there, else null. Returns a function that stops waiting.
export const fullscreenWhenThere = (root, container, wait = WAIT) => {
  if (!root || !can_fullscreen() || typeof MutationObserver === 'undefined') return () => {};
  const started = Date.now();
  let done = false;
  let observer = null, timer = null;
  const stop = () => {
    done = true;
    observer?.disconnect();
    clearInterval(timer);
  };
  const attempt = () => {
    if (done) return;
    const opened = container();
    const late = Date.now() - started >= wait;
    const target = opened?.querySelector(FULLSCREEN_TARGET) ?? (late ? opened : null);
    if (!target) {
      if (late) stop();
      return;
    }
    stop();
    target.requestFullscreen?.()?.catch?.(() => {});
  };
  observer = new MutationObserver(attempt);
  observer.observe(root, { childList: true, subtree: true });
  // past the wait, without changes to the page
  timer = setInterval(attempt, 100);
  attempt();
  return stop;
};
