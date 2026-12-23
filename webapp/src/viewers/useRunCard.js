// The run cards open at the current run (?run=): the link of the run pane to Visualizations, or one people shared
import { useEffect, useState } from "react";

import { reveal_run } from "../attention/sections";
import { useCurrentRunStore } from "../currentRun";
import { is_named } from "../publicIds";

// The cards around it grow as their files load: it's kept in place for a moment, until people scroll
const settle_ms = 4000;
const user_scrolls = ['wheel', 'touchmove', 'keydown', 'mousedown'];

// outputs: the runs of the cards, [[id, output]]. A card that isn't rendered (its section is folded, it's further than
// those loaded) is once we ask for it
export const useRunCard = outputs => {
  const [id] = useState(() => {
    const { run } = useCurrentRunStore.getState();
    return run === null ? undefined : outputs.find(([, output]) => is_named(output, run))?.[0];
  });
  useEffect(() => {
    if (id === undefined) return undefined;
    const card = () => document.querySelector(`.output-card[data-output-id="${CSS.escape(id)}"]`);
    const show = () => card()?.scrollIntoView?.({ block: 'start' });
    if (card()) show();
    else reveal_run(id);
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(show);
    observer.observe(document.querySelector('.qa-content-area') ?? document.body);
    const stop = () => {
      observer.disconnect();
      clearTimeout(timer);
      for (const event of user_scrolls) window.removeEventListener(event, stop);
    };
    const timer = setTimeout(stop, settle_ms);
    for (const event of user_scrolls) window.addEventListener(event, stop, { passive: true });
    return stop;
  }, [id]);
};
