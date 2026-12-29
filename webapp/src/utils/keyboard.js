// @ts-check
import { Classes } from '@blueprintjs/core';

// Is the target of a key where people type? "?" in a text box, a select or an editor must type it.
// Monaco types in a <div class="native-edit-context"> where browsers have the EditContext API (Chrome, Edge), in a textarea elsewhere.
/** @type {(target: EventTarget | null) => boolean} */
export const is_typing = target => target instanceof Element
  && !!target.closest('input:not([type="checkbox"]):not([type="radio"]):not([type="range"]):not([type="button"]), textarea, select, [contenteditable=""], [contenteditable="true"], .monaco-editor');

// A dialog, a drawer or something in full screen is over the page: its keys aren't the page's
export const modal_open = () => !!document.fullscreenElement || !!document.querySelector(`.${Classes.DIALOG}, .${Classes.DRAWER}, [aria-modal="true"]`);
