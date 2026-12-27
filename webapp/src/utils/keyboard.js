// Is the target of a key where people type? "?" in a text box, a select or an editor must type it.
// Monaco types in a <div class="native-edit-context"> where browsers have the EditContext API (Chrome, Edge), in a textarea elsewhere.
export const is_typing = target => target instanceof Element
  && !!target.closest('input:not([type="checkbox"]):not([type="radio"]):not([type="range"]):not([type="button"]), textarea, select, [contenteditable=""], [contenteditable="true"], .monaco-editor');
