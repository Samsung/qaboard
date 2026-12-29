// The run cards and the current run (src/routing/currentRun.js): j and k, the buttons of the sections and links (?run=) go to a
// run's card. Its section unfolds, it's rendered if it wasn't yet, and it comes to the top of the page.
import { useEffect, useEffectEvent } from "react";

import { goToRun, run_after, run_element, shown_now, useCurrentRunStore } from "../routing/currentRun";
import { is_named } from "../publicIds";
import { shown_sections } from "../attention/sectionElements";
import { controls_defaults } from "./controls";

// Cards grow as their files load: the one people went to is kept in place for a moment, until they scroll
const settle_ms = 4000;
const user_scrolls = ['wheel', 'touchmove', 'keydown', 'mousedown'];

let stop_holding = null;
const hold_in_place = run => {
  stop_holding?.();
  // scroll-margin-top (attention.css) leaves room for the headers that stick above it
  const show = () => run_element(run)?.scrollIntoView?.({ block: 'start', behavior: 'instant' });
  show();
  // people may go on with the Tab key from there, and screen readers say which run it is
  run_element(run)?.focus({ preventScroll: true });
  if (typeof ResizeObserver === 'undefined') return;
  const observer = new ResizeObserver(show);
  observer.observe(document.querySelector('.qa-content-area') ?? document.body);
  const stop = () => {
    observer.disconnect();
    clearTimeout(timer);
    for (const event of user_scrolls) window.removeEventListener(event, stop);
    stop_holding = null;
  };
  const timer = setTimeout(stop, settle_ms);
  for (const event of user_scrolls) window.addEventListener(event, stop, { passive: true });
  stop_holding = stop;
};

// A card that isn't rendered is a few frames after onReveal
const show_card = (run, tries = 10) => {
  if (run_element(run)) return hold_in_place(run);
  return tries > 0 ? requestAnimationFrame(() => show_card(run, tries - 1)) : undefined;
};

// The run whose sound or point cloud the link opens at a moment or from a camera (fileState.js), else null
const linked_file_run = () => {
  const { audio_region, cloud_camera } = controls_defaults();
  return audio_region?.run ?? cloud_camera?.run ?? null;
};

// outputs: the runs of the cards, [[id, output]]. onReveal(id): renders the card of a run that isn't
export const useRunCards = ({ outputs, onReveal, enabled = true }) => {
  const show = useEffectEvent(run => {
    const id = outputs.find(([, output]) => is_named(output, run))?.[0];
    if (id === undefined) return;
    onReveal(id);
    show_card(run);
  });
  useEffect(() => {
    if (!enabled) return undefined;
    const run = useCurrentRunStore.getState().run ?? linked_file_run();
    if (run !== null) show(run);
    const unsubscribe = useCurrentRunStore.subscribe((state, previous) => {
      if (state.run !== null && state.run !== previous.run) show(state.run);
    });
    return () => {
      unsubscribe();
      stop_holding?.();
    };
  }, [enabled]);
};


// Which of the sections has the focus on its header, as after Shift+j, if people still see it, else -1
export const focused_section = (sections, top) => {
  const toggle = document.activeElement?.closest?.('.qa-runs-section-toggle');
  const rect = toggle?.getBoundingClientRect();
  return rect && rect.bottom > top - 1 && rect.top < window.innerHeight ? sections.findIndex(({ header }) => header.contains(toggle)) : -1;
};

// What people look at: the first card under `top`, where the page's headers end, and whether they see its beginning
const card_at = top => {
  for (const card of document.querySelectorAll('.output-card[data-run]')) {
    const rect = card.getBoundingClientRect();
    if (rect.bottom > top + 60) return { run: card.dataset.run, from_start: rect.top >= top - 8, visible: rect.top < window.innerHeight };
  }
  return null;
};
const is_on_screen = (run, top) => {
  const rect = run_element(run)?.getBoundingClientRect();
  return !!rect && rect.bottom > top && rect.top < window.innerHeight;
};

// by: 1 for the next run, -1 for the previous one. People may have scrolled since the last one they went to: from
// what they look at
export const stepCard = (by, top = 0) => {
  const { run } = useCurrentRunStore.getState();
  const shown = shown_now();
  if (run !== null && shown.includes(run) && is_on_screen(run, top)) {
    const next = run_after(shown, run, by);
    if (next !== null) goToRun(next);
    return;
  }
  const sections = shown_sections();
  const section = sections[focused_section(sections, top)];
  const first = section?.runs[0];
  // folded: Enter unfolds it
  if (section && !first && by > 0) return;
  const at = first ? { run: first.dataset.run, from_start: true } : card_at(top);
  const seen = shown.find(run => String(run) === at?.run);
  if (seen === undefined) return;
  // the card they see the beginning of is the next one. The one they're in the middle of is the previous one
  const next = (by > 0) === at.from_start ? seen : run_after(shown, seen, by);
  if (next !== null) goToRun(next);
};
