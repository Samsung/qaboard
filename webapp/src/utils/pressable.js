// @ts-check
// Props that make something users click, e.g. a <Card interactive>, a button for keyboards and screen readers too:
// it gets the focus with Tab, and Enter or Space press it. <Card interactive {...pressable(() => open())}>
/** @param {(event: import("react").MouseEvent | import("react").KeyboardEvent) => void} onPress */
export const pressable = onPress => ({
  role: 'button',
  tabIndex: 0,
  onClick: onPress,
  /** @param {import("react").KeyboardEvent} event */
  onKeyDown: event => {
    // not when users type in, or press, something inside
    if (event.target !== event.currentTarget) return;
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    onPress(event);
  },
});
