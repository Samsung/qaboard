// The keys of the run pane: ↑ and ↓ go to the previous and next run, Esc closes it. Not while people type, in a dialog
// or a menu, nor when what has the focus uses the key: a list of tests, a slider, a log that scrolls...
import { useEffect } from "react";
import { Classes } from "@blueprintjs/core";

import { closeRun, stepRun } from "../../currentRun";
import { is_typing } from "../HelpSheet";
import { shrink_to_tile } from "./transition";

const steps = { ArrowUp: -1, ArrowDown: 1 };
const uses_arrows = [
  'input[type="range"]', 'input[type="radio"]', 'video', 'audio',
  ...['slider', 'menu', 'listbox', 'combobox', 'tree', 'treegrid', 'grid', 'tablist', 'radiogroup'].map(role => `[role="${role}"]`),
].join(', ');
const modal_open = () => !!document.fullscreenElement || !!document.querySelector(`.${Classes.DIALOG}, .${Classes.DRAWER}, [aria-modal="true"]`);

// An element of the pane that scrolls by itself, between the one with the focus and the pane's body
const scrolls_itself = (target, body) => {
  if (!body?.contains(target)) return false;
  for (let element = target; element && element !== body; element = element.parentElement) {
    if (element.scrollHeight > element.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(element).overflowY)) return true;
  }
  return false;
};

export const takes_key = (event, body) => {
  const { target, key } = event;
  // viewers prevent the browser's default for the keys they use
  if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return false;
  if (is_typing(target) || modal_open()) return false;
  if (!(target instanceof Element)) return true;
  if (target.closest(`.${Classes.OVERLAY}`)) return false;
  return key === 'Escape' || !(target.closest(uses_arrows) || scrolls_itself(target, body));
};

// body: a ref to what scrolls in the pane
export const useRunPaneKeys = body => {
  useEffect(() => {
    const onKeyDown = event => {
      if (!(event.key in steps) && event.key !== 'Escape') return;
      if (!takes_key(event, body.current)) return;
      event.preventDefault();
      if (event.key === 'Escape') shrink_to_tile(closeRun);
      else stepRun(steps[event.key]);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [body]);
};
