// Tiles grow into the run pane, and the pane goes back to the tile of the run people ended on: it says which one it was
// after they went through a few. From one run to the next nothing moves: people hold the arrows.
// The browser's View Transitions, not React's <ViewTransition>: it only sees updates made in a React transition, and those
// of stores (src/routing/currentRun.js) never are. Without them, or for people who prefer less motion, the pane slides in as it
// does from the tables, and closes at once.
import { flushSync } from "react-dom";

import { useCurrentRunStore } from "../../routing/currentRun";
import "./transition.css";

const name = 'qa-run';
const can_animate = () => typeof document.startViewTransition === 'function' && document.visibilityState === 'visible'
  && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

// The image of the run's tile, if it's on the screen
const cover_of = run => {
  const cover = document.querySelector(`[data-runs-layout="tiles"] li[data-run="${CSS.escape(String(run))}"] [data-run-cover]`);
  if (!cover) return null;
  const { top, bottom } = cover.getBoundingClientRect();
  return bottom > 0 && top < window.innerHeight ? cover : null;
};
const pane = () => document.getElementById('run-pane');
const set_name = (element, value) => { if (element) element.style.viewTransitionName = value; };

// the transition that shows, or the last one
let latest = null;
// from, to: the elements before and after `change`, that turn into one another
const animate = (from, change, to) => {
  const root = document.documentElement;
  set_name(from, name);
  root.dataset.runTransition = '';
  let after = null;
  const transition = document.startViewTransition(() => {
    set_name(from, '');
    flushSync(change);
    after = to();
    set_name(after, name);
  });
  const clean = () => {
    set_name(after, '');
    // another one may have started
    if (latest === transition) delete root.dataset.runTransition;
  };
  latest = transition;
  transition.finished.then(clean, clean);
  transition.ready.catch(() => {}); // skipped: the window was resized, another one started...
};
// open: opens the pane on this run, if it isn't open
export const grow_from_tile = (run, open) => {
  const cover = useCurrentRunStore.getState().run === null && can_animate() ? cover_of(run) : null;
  if (!cover) return open();
  animate(cover, open, () => {
    const aside = pane();
    // it doesn't slide in too
    if (aside) aside.style.animation = 'none';
    return aside;
  });
};

export const shrink_to_tile = close => {
  const { run } = useCurrentRunStore.getState();
  if (run === null || !pane() || !can_animate() || !cover_of(run)) return close();
  animate(pane(), close, () => cover_of(run));
};
