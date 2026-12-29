// Regions in time that people select, mark and change, for the viewers of sounds and videos: what's selected, being drawn
// or nudged, and the keys that do it. The app decides what they are and saves them: docs/design/annotations-editor.md has the
// props. A viewer says how to play, seek and zoom.
import { useEffect, useEffectEvent, useLayoutEffect, useRef, useState } from 'react';

import { fitInterval, isTimed, nextTo, roundTime, stepInterval, SAME_TIME } from './intervals';
import { shortTime } from './time';

// Nudges are sent once people stop for that long
const NUDGE_DELAY = 600;
const MESSAGE_DELAY = 4000;
const NO_REGIONS = [];

const useControllable = (value, initial, onChange) => {
  const [state, setState] = useState(initial);
  return [value !== undefined ? value : state, next => {
    if (value === undefined) setState(next);
    onChange?.(next);
  }];
};

// Keys typed in a field aren't the viewers'
export const isTyping = target => !!target?.closest?.('input:not([type="range"]):not([type="checkbox"]):not([type="radio"]), textarea, select, [contenteditable=""], [contenteditable="true"]');
// ... nor those of what the app shows next to a region, nor these keys on a button
const CONTROL_KEYS = [' ', 'Enter', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'];
const CONTROLS = 'button, input, select, textarea, a, summary, [role="slider"], [role="menuitem"], [role="option"], [role="tab"], [role="treeitem"]';
// Whether a key pressed out of the viewer is for it: people marking regions use the page around it too (the list of regions...).
// Not in a field, another dialog, or on a button that uses the key
export const isForEditor = (event, root) => {
  const { target } = event;
  if (!root || !(target instanceof Element) || isTyping(target)) return false;
  if (target.contains(root)) return true;
  const dialog = target.closest('[role="dialog"], [role="menu"], [role="listbox"]');
  if (dialog && !dialog.contains(root)) return false;
  return !(CONTROL_KEYS.includes(event.key) && target.closest(CONTROLS));
};

// Keys pressed out of the viewer, when people can change its regions. onKey(event) => whether it used it
export const useKeysAround = (root, enabled, onKey) => {
  const latest = useRef(onKey);
  useLayoutEffect(() => { latest.current = onKey; });
  useEffect(() => {
    if (!enabled) return undefined;
    // before the page's own keys, that listen on window
    const listener = event => {
      if (event.defaultPrevented || root.current?.contains(event.target) || !isForEditor(event, root.current)) return;
      if (latest.current(event)) event.preventDefault();
    };
    document.addEventListener('keydown', listener);
    return () => document.removeEventListener('keydown', listener);
  }, [root, enabled]);
};

// props: the viewer's, as in the contract. player:
// - duration, frames (intervals.js), time(): the playhead's, isPlaying(), seek(t), play()
// - playOnce({ start, end }): plays it, and stops at its end
// - setLoop({ start, end } or null): loops on it. Called when what's looped changes
// - show(region): zooms on it, focus(region): for focusRegion, reveal(region): it can be out of the window shown
// - onSelect(id): people pick one, before the app knows
// - nudge(region, key, shift) => { start, end } or { x, y, w, h }, or null when the key doesn't move it
// - drawing_hint: what it says when people start drawing
// - copyOf(region) => where a copy of a region without times goes, seekEnd(region): shows its end
// Returns what the viewer and its track show, and what to call. onKey(event) => whether it was for the regions.
export const useTimeRegions = (props, player) => {
  const {
    editableRegions, onRegionCreate, onRegionChange, onRegionDelete, onRegionDuplicate, onRegionCopy, onRegionPaste, onRegionToggle,
    onRegionEdit, onRegionLabelKey, onUndo, onRedo, focusRegion, drawingLabel = null,
  } = props;
  const editing = editableRegions !== undefined || !!onRegionCreate;
  const all = editableRegions ?? NO_REGIONS;
  const can_create = !!onRegionCreate;
  const canEdit = region => !!region && !region.readOnly && !!onRegionChange;
  const { duration, frames } = player;
  const limits = { duration, frames };

  const [selected_id, setSelected] = useControllable(props.selectedRegion, null, props.onRegionSelect);
  const [hovered, setHovered] = useControllable(props.hoveredRegion, null, props.onRegionHover);
  const [drawing_setting, setDrawingSetting] = useControllable(props.drawing, false, props.onDrawingChange);
  const drawing = can_create && !!drawing_setting;
  // `I` without a region selected, or a click while drawing: where the next one starts
  const [pending, setPending] = useState(null);

  const [message, setMessage] = useState(null);
  const message_timer = useRef(null);
  const say = text => {
    clearTimeout(message_timer.current);
    setMessage(text);
    if (text) message_timer.current = setTimeout(() => setMessage(null), MESSAGE_DELAY);
  };

  // Moved with the arrows: shown at once, sent once people stop, or do anything else
  const [nudged, setNudged] = useState(null);
  const nudging = useRef(null);
  const nudge_timer = useRef(null);
  const flush = () => {
    if (!nudging.current) return;
    clearTimeout(nudge_timer.current);
    const { id, ...changes } = nudging.current;
    nudging.current = null;
    setNudged(null);
    onRegionChange?.(id, changes, { reason: 'nudge' });
  };
  const flush_now = useRef(flush);
  useLayoutEffect(() => { flush_now.current = flush; });
  const has_nudge = nudged !== null;
  useEffect(() => {
    if (!has_nudge) return undefined;
    const listener = () => flush_now.current();
    window.addEventListener('pointerdown', listener, true);
    return () => window.removeEventListener('pointerdown', listener, true);
  }, [has_nudge]);
  // the viewer goes away: the change must not
  useEffect(() => () => {
    clearTimeout(message_timer.current);
    flush_now.current();
  }, []);

  const regions = nudged ? all.map(region => region.id === nudged.id ? { ...region, ...nudged } : region) : all;
  const selected = regions.find(region => region.id === selected_id) ?? null;
  // what the times' keys change: a region about the whole file has none, and stays so
  const timed = isTimed(selected) ? selected : null;

  // The region that plays in a loop: the one selected, as people go from one to the next
  const [loops, setLoops] = useState(false);
  if (loops && !timed) setLoops(false);
  const looped = loops && timed ? all.find(region => region.id === timed.id) : null;
  const loop_start = looped?.start ?? null, loop_end = looped?.end ?? null;
  const onLoop = useEffectEvent(range => player.setLoop(range));
  const was_looping = useRef(false);
  useEffect(() => {
    if (loop_start === null && !was_looping.current) return;
    was_looping.current = loop_start !== null;
    onLoop(loop_start === null ? null : { start: loop_start, end: loop_end });
  }, [loop_start, loop_end]);

  const select = id => {
    flush();
    if (id !== null) player.onSelect?.(id);
    if (id !== selected_id) setSelected(id);
  };
  // people picked it: from its start
  const go = region => {
    select(region.id);
    if (isTimed(region)) player.seek(region.start);
  };
  const step = by => {
    const next = stepInterval(regions, selected_id, by, player.time());
    if (!next) return;
    go(next);
    if (isTimed(next)) player.reveal?.(next);
  };
  const setDrawing = on => {
    if (on === drawing) return;
    setDrawingSetting(on);
    if (!on) setPending(null);
    else say(player.drawing_hint ?? 'Drag to mark a part, or press I and O while it plays. R or Esc to stop');
  };
  // drawn: with the pointer. Then Space plays it. Not when it's made at the playhead, where people go on
  const create = (region, { drawn = false, by } = {}) => {
    if (!can_create) return null;
    flush();
    setPending(null);
    say(null);
    const times = isTimed(region) ? { start: roundTime(region.start), end: roundTime(region.end) } : {};
    const id = onRegionCreate({ ...region, ...times, ...(by ? { by } : {}) }) ?? null;
    if (id !== null && props.selectedRegion === undefined) setSelected(id);
    if (drawn && isTimed(region) && !player.isPlaying()) player.seek(region.start);
    return id;
  };
  const change = (id, changes, details) => {
    flush();
    onRegionChange?.(id, changes, details);
  };
  const duplicate = (region, at) => {
    if (!onRegionDuplicate || !region) return;
    flush();
    const to = at ?? (isTimed(region) ? nextTo(region, limits) : player.copyOf?.(region));
    if (!to) return;
    const id = onRegionDuplicate(region.id, to) ?? null;
    if (id !== null && props.selectedRegion === undefined) setSelected(id);
    if (isTimed(to) && !player.isPlaying()) player.seek(to.start);
  };
  const nudge = (key, shift) => {
    const current = nudging.current?.id === selected.id ? { ...selected, ...nudging.current } : selected;
    const changes = canEdit(selected) ? player.nudge?.(current, key, shift) : null;
    if (!changes) return false;
    nudging.current = { id: selected.id, ...changes };
    setNudged(nudging.current);
    clearTimeout(nudge_timer.current);
    nudge_timer.current = setTimeout(() => flush_now.current(), NUDGE_DELAY);
    return true;
  };

  // `I`, `O`: the frame shown is in, or for sounds, exactly there
  const startHere = () => frames ? frames.at(player.time()) : player.time();
  const endHere = () => frames ? frames.next(player.time()) : player.time();
  const complete = (from, to, options) => create(fitInterval({ start: from, end: to }, limits, to < from ? 'end' : 'start'), options);
  // by: 'keys': people go on listening, the app doesn't ask them for a label
  const completeAtPlayhead = (from, to) => complete(from, to, { by: 'keys' });
  const markStart = () => {
    const at = startHere();
    if (canEdit(timed) && pending === null && at < timed.end - SAME_TIME) {
      change(timed.id, { start: fitInterval({ start: at, end: timed.end }, limits, 'end').start, end: timed.end }, { reason: 'resize' });
      return true;
    }
    if (!can_create) return false;
    select(null);
    setPending(at);
    say(`Starts at ${shortTime(at)}: O sets the end, Esc cancels`);
    return true;
  };
  const markEnd = () => {
    const at = endHere();
    if (pending !== null) {
      // the end can be marked first
      if (at < pending) completeAtPlayhead(startHere(), pending);
      else completeAtPlayhead(pending, at);
      return true;
    }
    if (canEdit(timed) && at > timed.start + SAME_TIME) {
      change(timed.id, { start: timed.start, end: fitInterval({ start: timed.start, end: at }, limits).end }, { reason: 'resize' });
      return true;
    }
    if (!can_create) return false;
    say(timed ? 'The end is after the start: play further, then O' : 'I marks the start first, then O the end');
    return true;
  };
  // While drawing, two clicks make one too
  const clickAt = time => {
    if (pending === null) {
      select(null);
      setPending(frames ? frames.at(time) : time);
      say('Click where it ends, Esc cancels');
    } else if (time < pending) complete(frames ? frames.at(time) : time, pending, { drawn: true });
    else complete(pending, frames ? frames.next(time) : time, { drawn: true });
  };

  // A press that wasn't a drag (useIntervalDrag's onClick), on a bar (region) or not
  const press = (event, { region = null, time }) => {
    if (region && event.shiftKey) return onRegionToggle?.(region.id);
    if (drawing && (!region || pending !== null)) return clickAt(time);
    if (region && region.id !== selected_id) return go(region);
    // in the one selected already: there
    if (!region) select(null);
    player.seek(time);
  };

  const playSelected = region => {
    if (!isTimed(region)) return false;
    setLoops(false);
    player.playOnce(region);
    return true;
  };
  const toggleLoop = () => {
    if (!timed) return false;
    setLoops(!looped);
    if (!looped && !player.isPlaying()) {
      player.seek(timed.start);
      player.play();
    }
    return true;
  };

  const onFocusRegion = useEffectEvent(id => {
    const region = regions.find(region => region.id === id);
    if (region) player.focus(region);
    return !!region;
  });
  const focused = useRef(null);
  const is_there = duration > 0 && !!focusRegion && all.some(region => region.id === focusRegion.id);
  useEffect(() => {
    if (!is_there || focused.current === focusRegion) return;
    if (onFocusRegion(focusRegion.id)) focused.current = focusRegion;
  }, [focusRegion, is_there]);

  const commands = event => {
    const { key, shiftKey: shift } = event;
    if (key?.toLowerCase() === 'z') {
      const act = shift ? onRedo : onUndo;
      if (!act) return false;
      act();
      return true;
    }
    if (shift || key?.length !== 1) return false;
    switch (key.toLowerCase()) {
      case 'y':
        if (!onRedo) return false;
        onRedo();
        return true;
      case 'd':
        if (!selected || !onRegionDuplicate) return false;
        duplicate(selected);
        return true;
      case 'c':
        // people copy the text they selected
        if (!selected || !onRegionCopy || String(window.getSelection?.() ?? '')) return false;
        onRegionCopy(selected.id);
        return true;
      case 'v':
        return onRegionPaste?.({ time: startHere() }) === true;
      default:
        return false;
    }
  };
  const handle = event => {
    const { key, shiftKey: shift } = event;
    if (event.ctrlKey || event.metaKey) return event.altKey ? false : commands(event);
    if (event.altKey) return false;
    if (/^[1-9]$/.test(key)) return onRegionLabelKey?.(Number(key)) === true;
    switch (key?.length === 1 ? key.toLowerCase() : key) {
      case ' ':
        return shift && playSelected(timed);
      case 'r':
        if (shift || !can_create) return false;
        setDrawing(!drawing);
        return true;
      case 'i':
        if (!shift) return markStart();
        if (!timed) return false;
        player.seek(timed.start);
        return true;
      case 'o':
        if (!shift) return markEnd();
        if (!timed) return false;
        (player.seekEnd ?? (region => player.seek(region.end)))(timed);
        return true;
      case 'l':
        return !shift && toggleLoop();
      case '[':
      case ']':
        if (regions.length === 0) return false;
        step(key === '[' ? -1 : 1);
        return true;
      case 'z':
        if (!selected || shift) return false;
        player.show(selected);
        return true;
      case 'Enter':
        if (!selected || !onRegionEdit) return false;
        onRegionEdit(selected.id);
        return true;
      case 'Delete':
      case 'Backspace':
        if (!selected || selected.readOnly || !onRegionDelete) return false;
        onRegionDelete(selected.id);
        return true;
      case 'Escape':
        if (pending !== null) {
          setPending(null);
          say(null);
        } else if (selected) select(null);
        else if (drawing) setDrawing(false);
        else return false;
        return true;
      default:
        return false;
    }
  };
  const onKey = event => {
    if (!editing || !(duration > 0)) return false;
    const plain = !event.ctrlKey && !event.metaKey && !event.altKey;
    if (plain && selected && event.key?.startsWith('Arrow') && nudge(event.key, event.shiftKey)) return true;
    // another key: what the arrows did is over
    if (!['Shift', 'Control', 'Meta', 'Alt'].includes(event.key)) flush();
    return handle(event);
  };

  return {
    editing, regions, selected, selected_id: selected?.id ?? null, select, go, step,
    hovered, hover: setHovered,
    drawing, setDrawing, drawing_label: drawing ? drawingLabel : null,
    pending, press, create, change, duplicate, flush,
    can_create, canEdit, can_duplicate: can_create && !!onRegionDuplicate,
    can_edit: !!onRegionChange, can_label: !!onRegionLabelKey, can_name: !!onRegionEdit, can_copy: !!onRegionCopy || !!onRegionPaste,
    can_tick: !!onRegionToggle, can_delete: !!onRegionDelete, can_undo: !!onUndo || !!onRedo,
    playSelected, toggleLoop, looped, toggle: onRegionToggle, edit: onRegionEdit,
    message, say, onKey,
  };
};
