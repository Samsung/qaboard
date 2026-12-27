// Hold Space on a tile: the reference's image shows in place of its run's, until people let go. On the tile people used
// last: the one under the pointer, or the one with the keyboard's focus, where a short press still opens the run, as for
// any button. Everywhere else the key does what it always does: scroll, press the button with the focus, play a video...
import { useEffect } from "react";
import { create } from "zustand";
import { Classes } from "@blueprintjs/core";

import { is_typing } from "../components/HelpSheet";
import { resetAfterEachTest } from "../testState";

const tap_ms = 250;
const tile = '[data-runs-layout="tiles"] li[data-run]';

// run: as in data-run, or null
const usePeekStore = create(() => ({ run: null }));
resetAfterEachTest(() => usePeekStore.setState({ run: null }));
const peek = run => { if (usePeekStore.getState().run !== run) usePeekStore.setState({ run }); };
export const useIsPeeked = run => usePeekStore(state => state.run === String(run));

const modal_open = () => !!document.fullscreenElement || !!document.querySelector(`.${Classes.DIALOG}, .${Classes.DRAWER}, [aria-modal="true"]`);
const tile_of = target => target instanceof Element ? target.closest(tile) : null;
const by_keys = element => !!element?.matches?.(':focus-visible');

export const usePeekKey = enabled => {
  useEffect(() => {
    if (!enabled) return undefined;
    // the tile people are on, and whether they went there with the keyboard
    let at = null, by_keyboard = false;
    let held_since = null;
    // Something else that people went to with the keyboard, and that may use the key. Not what they clicked: the button of
    // the layouts has the focus once they chose Tiles. Known when the focus comes: any key makes it visible
    let key_owner = by_keys(document.activeElement) ? document.activeElement : null;
    const goTo = (element, keyboard) => {
      at = element;
      by_keyboard = keyboard;
      if (held_since !== null) peek(element?.dataset.run ?? null);
    };
    const release = () => {
      held_since = null;
      peek(null);
    };

    const onPointerMove = event => {
      // the page scrolled under the pointer: people didn't move it
      if (event.pointerType !== 'mouse' || (event.movementX === 0 && event.movementY === 0)) return;
      goTo(tile_of(event.target), false);
    };
    const onFocus = event => {
      const item = tile_of(event.target);
      key_owner = !item && by_keys(event.target) ? event.target : null;
      if (item && by_keys(event.target)) goTo(item, true);
    };
    // before the others hear it: Blueprint's buttons press themselves with the key
    const take = event => {
      event.preventDefault();
      event.stopPropagation();
    };
    const onKeyDown = event => {
      if (event.key !== ' ') return;
      if (held_since !== null) return take(event); // the key repeats
      if (event.repeat || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (!at?.isConnected || is_typing(event.target) || modal_open()) return;
      if (key_owner && key_owner === document.activeElement) return;
      take(event);
      held_since = event.timeStamp;
      peek(at.dataset.run);
    };
    const onKeyUp = event => {
      if (event.key !== ' ' || held_since === null) return;
      take(event); // Firefox presses the button with the focus when the key goes up
      const is_tap = event.timeStamp - held_since < tap_ms;
      release();
      if (is_tap && by_keyboard && at?.contains(document.activeElement)) document.activeElement.click();
    };

    window.addEventListener('pointermove', onPointerMove, { passive: true });
    window.addEventListener('focusin', onFocus);
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('keyup', onKeyUp, true);
    window.addEventListener('blur', release);
    return () => {
      release();
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('focusin', onFocus);
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('keyup', onKeyUp, true);
      window.removeEventListener('blur', release);
    };
  }, [enabled]);
};
