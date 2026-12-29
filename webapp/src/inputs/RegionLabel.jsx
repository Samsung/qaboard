// What shows next to the region selected, in the image, audio and video viewers (`renderSelectedRegion`): its label, one click or Enter
// away from being changed, and what people do most. Just drawn, its field is open: type, Enter, draw the next one.
// - Labels are text, separated by commas: what's there is selected, so typing replaces it.
// - Enter takes the suggestion that's marked, else the text. Tab goes to why it's there.
// - What's typed is saved when people go elsewhere, e.g. draw the next region. Esc leaves without saving it.
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Classes, Icon } from "@blueprintjs/core";

import { annotation_label, clean_labels, groupLabelsQuery, group_owner } from "./annotations";
import { suggest } from "./labelKeys";
import styles from "./RegionLabel.module.css";

const cx = (...names) => names.filter(Boolean).join(' ');

export const RegionLabel = ({ editor }) => {
  const { annotation, labeling } = editor;
  if (!annotation) return null;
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
  const touched = text !== written;
  const parts = text.split(',');
  const typed = touched ? parts.at(-1) : '';
  const before = touched ? clean_labels(parts.slice(0, -1)) : [];
  const { data: known } = useQuery(groupLabelsQuery(annotation.group, typed, editor.project));
  const { options, first } = suggest(typed, { ...editor.label_keys, known, taken: touched ? before : annotation.labels });
  // nothing is changed yet: Enter leaves the label it has. After a comma, it doesn't add one that people didn't ask for
  const takes_first = first && (touched ? !!typed.trim() || before.length === 0 : !written);
  const marked = chosen !== null && options[chosen] ? chosen : takes_first ? 0 : null;

  // what's typed now, saved when people go elsewhere: another region drawn or selected, the next input. Once, and not after Esc
  const latest = useRef(null);
  const over = useRef(false);
  // the field has one line: a longer description is only replaced when people change it here
  const save = labels => editor.label(annotation.id, { labels, description: why === (annotation.description ?? '') ? undefined : why.trim() });
  const as_typed = touched ? parts : annotation.labels;
  useLayoutEffect(() => { latest.current = () => save(as_typed); });
  useEffect(() => () => { if (!over.current) latest.current?.(); }, []);

  const close = () => {
    over.current = true;
    // the keys are the viewer's again
    root.current?.closest('[role="dialog"]')?.focus({ preventScroll: true });
    editor.stopLabeling();
  };
  const take = option => [...before, option.label];
  const labels_now = () => marked !== null ? take(options[marked]) : as_typed;
  const done = labels => {
    save(labels);
    close();
  };

  useEffect(() => {
    input.current?.focus({ preventScroll: true });
    input.current?.select();
  }, []);

  const onKeyDown = event => {
    // not the viewer's keys
    event.stopPropagation();
    const { key } = event;
    if (key === 'Escape') {
      event.preventDefault();
      return close();
    }
    if (key === 'Enter' && !event.nativeEvent.isComposing) {
      event.preventDefault();
      return done(event.target === input.current ? labels_now() : as_typed);
    }
    if (event.target !== input.current) return;
    if ((key === 'ArrowDown' || key === 'ArrowUp') && options.length > 0) {
      event.preventDefault();
      const step = key === 'ArrowDown' ? 1 : -1;
      return setChosen(((marked ?? (step > 0 ? -1 : 0)) + step + options.length) % options.length);
    }
    if (key === 'Tab' && !event.shiftKey) {
      const labels = labels_now();
      setText(clean_labels(labels).join(', '));
      setChosen(null);
      return;
    }
    // the labels' keys, before anything is typed
    if (/^[1-9]$/.test(key) && (!touched || !text) && !event.ctrlKey && !event.metaKey && !event.altKey) {
      const label = editor.label_keys.keys[Number(key) - 1];
      if (!label) return;
      event.preventDefault();
      done([label, ...annotation.labels.slice(1).filter(l => l !== label)]);
    }
  };
  // out of both fields: saved. Not when the page itself loses the focus
  const onBlur = event => {
    if (root.current?.contains(event.relatedTarget) || !document.hasFocus() || over.current) return;
    done(as_typed);
  };

  // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- the keys of both fields
  return <div ref={root} className={cx(styles.field, Classes.DARK)} role="group" aria-label="Label the region" onKeyDown={onKeyDown} onBlur={onBlur} data-label-field="">
    <input
      ref={input}
      className={cx(Classes.INPUT, Classes.SMALL, Classes.FILL)}
      value={text}
      onChange={event => { setText(event.target.value); setChosen(null); }}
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
      {options.map((option, i) => <div
        key={option.is_new ? '+' : option.label}
        id={`${id}-${i}`}
        role="option"
        tabIndex={-1}
        aria-selected={i === marked}
        className={cx(styles.option, i === marked && styles.marked)}
        // before the field loses the focus
        onMouseDown={event => { event.preventDefault(); done(take(option)); }}
      >
        <span className={styles.text}>{option.is_new ? <>New label <strong>{option.label}</strong></> : option.label}</span>
        {i === marked ? <kbd className={styles.key}>↵</kbd> : option.key ? <kbd className={styles.key}>{option.key}</kbd> : null}
      </div>)}
    </div>}
    <input
      className={cx(Classes.INPUT, Classes.SMALL, Classes.FILL)}
      value={why}
      onChange={event => setWhy(event.target.value)}
      placeholder="Why, what to look at (Tab)"
      aria-label="Description"
      maxLength={10000}
    />
  </div>;
};
