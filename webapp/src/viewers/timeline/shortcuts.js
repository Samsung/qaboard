// The keys of the regions people mark (useTimeRegions.js), for the viewers' lists of shortcuts: [keys, what]
// what: useTimeRegions's result, arrows: what they move
export const regionShortcuts = (what, arrows) => [
  what.can_create && ['R', 'Mark parts: drag, or click where they start and end. R or Esc to stop'],
  what.can_create && ['Ctrl + drag', 'Mark one, without R'],
  what.can_create && ['I / O', 'Start or end at the playhead: of the region selected, or of a new one'],
  ['[ / ]', 'Previous or next region'],
  ['Shift + Space', 'Play the selected region once (or double-click its bar)'],
  ['L', 'Loop the selected region, or stop looping'],
  ['Shift + I / O', 'Go to its start or end'],
  what.can_edit && [arrows.keys, arrows.what],
  what.can_edit && ['Drag', 'The selected region, or its ends. Shift: also the end of the one that touches it. Ctrl: no snapping'],
  ['Z', 'Show it large'],
  what.can_label && ['1 – 9', 'Labels'],
  what.can_name && ['Enter', 'Its label'],
  what.can_duplicate && ['Ctrl + D, Alt + drag', 'A copy'],
  what.can_copy && ['Ctrl + C / V', 'Copy and paste, also on another file'],
  what.can_tick && ['Shift + click', 'Tick it'],
  what.can_delete && ['Del', 'Delete it'],
  what.can_undo && ['Ctrl + Z, Ctrl + Shift + Z', 'Undo, redo'],
  ['Esc', what.can_create ? 'Unselect, then stop drawing' : 'Unselect'],
].filter(Boolean);
