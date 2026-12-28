// j and k: the next and previous run, in every view that shows runs. With Shift: the next and previous section.
// - run cards: goes to the card (viewers/runCards.js)
// - tables, and layouts that open the run pane: opens that run once the pane is open, else moves the focus, for Enter
import { useEffect, useEffectEvent } from "react";
import { Classes } from "@blueprintjs/core";

import { focusCursor, goToRun, moveCursor, run_element, stepRun, useCurrentRunStore } from "../currentRun";
import { is_typing } from "../components/HelpSheet";
import { focused_section, stepCard } from "../viewers/runCards";

const steps = { j: 1, k: -1 };
const modal_open = () => !!document.fullscreenElement || !!document.querySelector(`.${Classes.DIALOG}, .${Classes.DRAWER}, [aria-modal="true"]`);

// Not while people type, nor in dialogs. Viewers that use the key (k plays a video) prevent the browser's default
export const run_step = event => {
  if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return null;
  const by = steps[event.key?.toLowerCase()];
  if (!by || is_typing(event.target) || modal_open()) return null;
  return by;
};

// In tiles and rows many sections are on the screen at once, and people are at a run: the one with the focus, or open.
// Not once they scrolled away from it.
const section_of_run = top => {
  const at = document.activeElement?.closest('[data-run]') ?? run_element(useCurrentRunStore.getState().run);
  if (!at?.closest('[data-runs-layout]')) return null;
  const { top: start, bottom } = at.getBoundingClientRect();
  return bottom > top && start < window.innerHeight ? at.closest('.qa-runs-section') : null;
};

// The section after or before the one people went to, else the one at the top of the page: the last sections can't
// always get there
const section_to = (by, top) => {
  const sections = [...document.querySelectorAll('.qa-runs-section')];
  const focused = sections.indexOf(focused_section(top));
  if (focused >= 0) return sections[focused + by];
  const own = sections.indexOf(section_of_run(top));
  if (own >= 0) return sections[by > 0 ? own + 1 : own];
  const tops = sections.map(section => section.getBoundingClientRect().top - top);
  return by > 0 ? sections[tops.findIndex(at => at > 4)] : sections[tops.findLastIndex(at => at < -4)];
};
export const stepSection = (by, top = 0) => {
  const section = section_to(by, top);
  if (!section) return;
  window.scrollBy({ top: section.getBoundingClientRect().top - top, behavior: 'instant' });
  // Enter unfolds it, j goes to its first run
  section.querySelector('.qa-runs-section-toggle')?.focus({ preventScroll: true, focusVisible: true });
};

// cards: whether the view shows run cards. enabled: whether it shows runs. top: where the page's fixed headers end
export const useRunKeys = ({ enabled, cards, top }) => {
  const onKeyDown = useEffectEvent(event => {
    const by = run_step(event);
    if (by === null) return;
    event.preventDefault();
    if (event.shiftKey) {
      // from the section, not from a run left behind
      if (cards) goToRun(null);
      stepSection(by, top);
    } else if (cards) stepCard(by, top);
    else if (useCurrentRunStore.getState().run !== null) stepRun(by);
    else if (document.activeElement?.closest('[data-run]')) moveCursor(by);
    else focusCursor();
  });
  useEffect(() => {
    if (!enabled) return undefined;
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [enabled]);
};
