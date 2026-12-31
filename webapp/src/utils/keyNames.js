// @ts-check
// What the modifier keys are called on people's keyboard, in the texts that name shortcuts
const is_mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
export const ctrl_key = is_mac ? '⌘' : 'Ctrl';
export const alt_key = is_mac ? '⌥' : 'Alt';
