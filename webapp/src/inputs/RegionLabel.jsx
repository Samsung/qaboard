// What shows next to the region selected, in the image, audio and video viewers (`renderSelectedRegion`): its label, one click or Enter
// away from being changed, and what people do most. Just drawn, its field is open: type, Enter, draw the next one.
// - Labels are text, separated by commas: what's there is selected, so typing replaces it.
// - What's marked (↵) is what's saved, by Enter or when people go elsewhere, e.g. draw the next region: what they typed, or the suggestion
//   they went to with the arrows. Tab completes it, then goes to why it's there.
// - The keys 1-9 are labels while nothing is typed. A digit can also start one ("50 Hz hum"): it waits a moment for what comes next.
// - Esc leaves without saving. Before anything is typed, Ctrl+Z and Delete are for the region, drawn by mistake, and Space plays it.
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Classes, Icon } from "@blueprintjs/core";

import { annotation_label, clean_labels, groupLabelsQuery, group_owner } from "./annotations";
import { suggest } from "./labelKeys";
import styles from "./RegionLabel.module.css";

// how long a digit waits: then it was a label's key
const digit_delay = 500;
// what goes on after a digit: "50", "1 kHz", "2.4 GHz", "3-way". Another key is the viewer's
const goes_on = /^[\d .,%:/_-]$/;

const cx = (...names) => names.filter(Boolean).join(' ');

export const RegionLabel = ({ editor }) => {
  const { annotation, labeling } = editor;
  if (!annotation) return null;
  if (editor.quiet) return null;
  if (labeling && labeling.id === annotation.id) return <LabelField key={labeling.key} editor={editor} annotation={annotation}/>;
  return <Bar editor={editor} annotation={annotation}/>;
};

const Bar = ({ editor, annotation }) => {
  const label = annotation_label(annotation);
  const group = editor.group_of(annotation.group);
  if (!editor.selected_editable) return <div className={styles.bar}>
    <span className={styles.label} title={`Only ${group_owner(group)} edits ${group?.name}`}><Icon icon="lock" size={12}/> {label || 'No label'}</span>
    {!!editor.draw_group && editor.can_draw && <Button size="small" variant="minimal" icon="duplicate" text="Copy to my set" title={`Copy to ${editor.draw_group.name}, to change it`} onClick={() => editor.copy(annotation)}/>}
  </div>;
  return <div className={styles.bar}>
    <Button size="small" variant="minimal" className={styles.label} icon="tag" text={label || <span className={Classes.TEXT_MUTED}>Label…</span>} title="Change its label (Enter)" aria-label={label ? `Change the label ${label}` : 'Label it'} onClick={() => editor.editLabel(annotation.id)}/>
    {!!annotation.description && <Icon icon="align-left" size={12} title={annotation.description} className={Classes.TEXT_MUTED}/>}
    <Button size="small" variant="minimal" icon="trash" title="Delete (Del)" aria-label="Delete the region" onClick={() => editor.remove(annotation.id)}/>
  </div>;
};

const LabelField = ({ editor, annotation }) => {
  const id = useId();
  const root = useRef(null);
  const input = useRef(null);
  const written = annotation_label(annotation);
  const [text, setText] = useState(written);
  const [why, setWhy] = useState(annotation.description ?? '');
  // the suggestion people went to with the arrows. null: the one Enter takes by itself, if any
  const [chosen, setChosen] = useState(null);
  const [edited, setEdited] = useState(false);
  const touched = edited && text !== written;
  // the digit that was typed, with the label on its key, until we know which it is
  const [digit, setDigit] = useState(null);
  const parts = text.split(',');
  const typed = touched ? parts.at(-1) : '';
  const before = touched ? clean_labels(parts.slice(0, -1)) : [];
  const { data: known } = useQuery(groupLabelsQuery(annotation.group, typed, editor.project));
  const suggested = suggest(typed, { ...editor.label_keys, known, taken: touched ? before : annotation.labels, max: window.innerHeight < 600 ? 4 : 8 });
  const { completes } = suggested;
  const options = digit ? [{ label: digit.label, key: digit.key }] : suggested.options;
  // nothing is changed yet: Enter leaves the label it has. After a comma, it doesn't add one that people didn't ask for
  const takes_first = options.length > 0 && (touched ? !!typed.trim() || (before.length === 0 && !written) : !written);
  const marked = chosen !== null && options[chosen] ? chosen : digit || takes_first ? 0 : null;

  // what's typed now, saved when people go elsewhere: another region drawn or selected, the next input. Once, and not after Esc
  const latest = useRef(null);
  const over = useRef(false);
  // the field has one line: a longer description is only replaced when people change it here
  const save = labels => editor.label(annotation.id, { labels, description: why === (annotation.description ?? '') ? undefined : why.trim() }, { finishes: !!editor.labeling?.drawn });
  const as_typed = touched ? parts : annotation.labels;
  const take = option => digit ? [option.label, ...annotation.labels.slice(1).filter(l => l !== option.label)] : [...before, option.label];
  // Enter in the field: also the last label used, on a region that has none yet. Leaving: only what people typed, or went to
  const labels_now = () => marked !== null ? take(options[marked]) : as_typed;
  const labels_left = () => digit || chosen !== null || (touched && typed.trim()) ? labels_now() : as_typed;
  useLayoutEffect(() => { latest.current = () => save(labels_left()); });
  useEffect(() => () => { if (!over.current) latest.current?.(); }, []);

  // `to_viewer`: the keys are the viewer's again. Not when people went to another field, that has them
  const close = ({ to_viewer = true } = {}) => {
    over.current = true;
    if (to_viewer) root.current?.closest('[role="dialog"]')?.focus({ preventScroll: true });
    editor.stopLabeling();
  };
  // `event`: a key that goes on to the viewer
  const done = (labels, event) => {
    const dialog = root.current?.closest('[role="dialog"]');
    save(labels);
    close();
    if (event) dialog?.dispatchEvent(new KeyboardEvent('keydown', event.nativeEvent));
  };

  const over_digit = useRef(null);
  useLayoutEffect(() => { over_digit.current = () => done(labels_now()); });
  useEffect(() => {
    if (!digit) return undefined;
    const timer = setTimeout(() => over_digit.current(), digit_delay);
    return () => clearTimeout(timer);
  }, [digit]);

  useEffect(() => {
    input.current?.focus({ preventScroll: true });
    input.current?.select();
  }, []);

  const onKeyDown = event => {
    const { key } = event;
    // the viewer's: the next input. What's typed is saved on the way
    if (key === 'PageDown' || key === 'PageUp') return;
    if (digit && key.length === 1 && !goes_on.test(key)) {
      // the key of a label, then one of the viewer's: `j`, the next input
      event.preventDefault();
      event.stopPropagation();
      return done(labels_now(), event);
    }
    // the others aren't
    event.stopPropagation();
    if (key === 'Escape') {
      event.preventDefault();
      return close();
    }
    if (key === 'Enter' && !event.nativeEvent.isComposing) {
      event.preventDefault();
      return done(event.target !== input.current ? as_typed : labels_now());
    }
    if (event.target !== input.current) return;
    if (!touched && !why && (event.ctrlKey || event.metaKey) && !event.shiftKey && key.toLowerCase() === 'z') {
      event.preventDefault();
      close();
      return editor.undoLast();
    }
    // listened to before it has a name, or while people write it
    if (key === ' ' && editor.media !== 'image' && (event.shiftKey || !text)) {
      event.preventDefault();
      return editor.focusOn(annotation.id);
    }
    if (!touched && !text && !why && key === 'Delete') {
      event.preventDefault();
      close();
      return editor.remove(annotation.id);
    }
    if ((key === 'ArrowDown' || key === 'ArrowUp') && options.length > 0) {
      event.preventDefault();
      const step = key === 'ArrowDown' ? 1 : -1;
      return setChosen(((marked ?? (step > 0 ? -1 : 0)) + step + options.length) % options.length);
    }
    if (key === 'Tab' && !event.shiftKey) {
      const labels = chosen === null && completes !== null && options[completes] ? take(options[completes]) : labels_now();
      setText(clean_labels(labels).join(', '));
      setEdited(true);
      setDigit(null);
      setChosen(null);
      return;
    }
    // the labels' keys, before anything is typed
    const on_key = /^[1-9]$/.test(key) && (!edited || !text) && !event.ctrlKey && !event.metaKey && !event.altKey && editor.label_keys.keys[Number(key) - 1];
    // typed too: its text stays if it goes on
    if (on_key) setDigit({ key, label: on_key });
  };
  // out of both fields: saved. Not when the page itself loses the focus
  const onBlur = event => {
    if (root.current?.contains(event.relatedTarget) || !document.hasFocus() || over.current) return;
    save(labels_left());
    close({ to_viewer: !event.relatedTarget });
  };

  // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- the keys of both fields
  return <div ref={root} className={cx(styles.field, Classes.DARK)} role="group" aria-label="Label the region" onKeyDown={onKeyDown} onBlur={onBlur} data-label-field="">
    <input
      ref={input}
      className={cx(Classes.INPUT, Classes.SMALL, Classes.FILL)}
      value={text}
      onChange={event => {
        setText(event.target.value);
        setEdited(true);
        setChosen(null);
        setDigit(current => current?.key === event.target.value ? current : null);
      }}
      placeholder="Label"
      aria-label="Label"
      role="combobox"
      aria-expanded={options.length > 0}
      aria-controls={`${id}-options`}
      aria-activedescendant={marked !== null ? `${id}-${marked}` : undefined}
      aria-autocomplete="list"
      autoComplete="off"
      spellCheck={false}
      maxLength={500}
    />
    {options.length > 0 && <div id={`${id}-options`} className={styles.options} role="listbox" aria-label="Labels">
      {/* its keys are the field's */}
      {/* oxlint-disable-next-line jsx-a11y/click-events-have-key-events */}
      {options.map((option, i) => <div
        key={option.is_new ? '+' : option.label}
        id={`${id}-${i}`}
        role="option"
        tabIndex={-1}
        aria-selected={i === marked}
        className={cx(styles.option, i === marked && styles.marked)}
        // the field keeps the focus until the click
        onMouseDown={event => event.preventDefault()}
        onClick={() => done(take(option))}
      >
        <span className={styles.text}>{option.is_new ? <>New label <strong>{option.label}</strong></> : option.label}</span>
        {i === marked ? <kbd className={styles.key}>↵</kbd> : i === completes ? <kbd className={styles.key}>Tab</kbd> : option.key ? <kbd className={styles.key}>{option.key}</kbd> : null}
      </div>)}
    </div>}
    <input
      className={cx(Classes.INPUT, Classes.SMALL, Classes.FILL)}
      value={why}
      onChange={event => setWhy(event.target.value)}
      placeholder="Why, what to look at"
      aria-label="Description"
      maxLength={10000}
    />
  </div>;
};
