// The Annotations panel of the Inputs viewer (docs/design/annotations.md, "Web app"): the input's regions by set,
// QA-Board's first, then the site's external sources (read-only); which sets show; which set regions are drawn into, and the labels
// on the keys 1-9; the selected region's labels, description, color, place, how it was made and its history. Sets are "groups" in the code (see
// annotations.js) and "sets" in what users read.
// The state is useAnnotationEditor's: the image viewer edits the same annotations.
//
// Typed edits are saved on Enter or when the field loses the focus (also when the panel closes): never lost silently.
// Esc leaves a field, so that the viewer's keys work again: it keeps a description and labels, and puts numbers back.
import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import styled, { css } from "styled-components";
import {
  Alert, AnchorButton, Button, Checkbox, Classes, Colors, Dialog, DialogBody, DialogFooter, FormGroup, HTMLSelect, Icon,
  InputGroup, Intent, Menu, MenuDivider, MenuItem, PopoverNext, Radio, RadioGroup, Switch, Tag, TagInput, TextArea,
} from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { Callout } from "../components/headings";
import { PickedRegions } from "./PickedRegions";
import { full_date, relative } from "./dates";
import { toaster } from "../toaster";
import { plural_number } from "../utils/plural";
import { LABEL_COLORS } from "../viewers/media/media";
import { clampRect, sameRect, snapRect } from "../image-viewer/regionEditing";
import { usePrefsStore } from "../stores/prefs";
import { isGroupShown } from "../viewers/images/regionProviders";
import {
  annotationHistoryQuery, annotationGroupQuery, groupLabelsQuery, describe_change, made_words, person, clean_labels,
  group_name_problem, normalize_group_name, is_saved_id, annotation_label, from_set,
  SEEN_BY, OWN_GROUP, place_words, sharing_words, is_narrower, group_owner, whose_set, other_annotators, has_box, has_time, size_words,
} from "./annotations";
import { max_keys } from "./labelKeys";
import { time_text } from "../utils/runArea";


const color_styles = css`
  .qa-colors {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px;
  }
  .qa-color {
    width: 20px;
    height: 20px;
    padding: 0;
    border: 2px solid transparent;
    border-radius: 3px;
    background: var(--group-color);
    background-clip: padding-box;
    cursor: pointer;
  }
  .qa-color[aria-pressed="true"] {
    border-color: currentColor;
  }
  .qa-color:focus-visible {
    outline: 2px solid ${Colors.BLUE4};
    outline-offset: 1px;
  }
  .qa-swatch {
    flex: none;
    width: 10px;
    height: 10px;
    border-radius: 2px;
    background: var(--group-color, ${Colors.BLUE4});
  }
`;
const ColorStyles = styled.div`${color_styles}`;

const Panel = styled.section`
  ${color_styles}
  display: flex;
  flex-direction: column;
  gap: 12px;
  font-size: 13px;

  .qa-annotations-tools {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .qa-annotations-tools label {
    color: ${Colors.GRAY4};
    font-size: 12px;
  }
  .qa-annotations-tools .${Classes.HTML_SELECT} {
    flex: 1 1 140px;
    min-width: 0;
  }
  .qa-group {
    border-radius: 3px;
  }
  .qa-group-row {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }
  .qa-group-row .${Classes.CONTROL} {
    flex: 1;
    min-width: 0;
    margin: 0;
  }
  .qa-group-name {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .qa-groups-title {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin: 8px 0 2px;
    font-size: 12px;
    font-weight: 600;
    color: ${Colors.GRAY4};
  }
  .qa-owner {
    flex: none;
    max-width: 40%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 12px;
    color: ${Colors.GRAY4};
  }
  .qa-sharing {
    flex-basis: 100%;
    min-width: 0;
    font-size: 12px;
    color: ${Colors.GRAY4};
  }
  .qa-description {
    margin: 0;
    white-space: pre-line;
    overflow-wrap: anywhere;
  }
  .qa-annotation-item .qa-item-description {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: ${Colors.GRAY4};
  }
  .qa-count {
    color: ${Colors.GRAY4};
    font-variant-numeric: tabular-nums;
    font-size: 12px;
  }
  /* a shadow where there's more */
  .qa-annotation-sets {
    max-height: 44vh;
    overflow: auto;
    background:
      linear-gradient(${Colors.DARK_GRAY1} 30%, transparent) top / 100% 24px no-repeat local,
      linear-gradient(transparent, ${Colors.DARK_GRAY1} 70%) bottom / 100% 24px no-repeat local,
      linear-gradient(rgba(255, 255, 255, 0.22), transparent) top / 100% 8px no-repeat scroll,
      linear-gradient(transparent, rgba(255, 255, 255, 0.22)) bottom / 100% 8px no-repeat scroll;
  }
  .qa-shows {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 6px;
    min-height: 24px;
    cursor: pointer;
  }
  .qa-shows input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }
  .qa-shows > .${Classes.ICON} {
    flex: none;
    border-radius: 2px;
    color: ${Colors.GRAY4};
  }
  .qa-shows:hover > .${Classes.ICON} {
    color: ${Colors.LIGHT_GRAY5};
  }
  .qa-shows input:focus-visible + .${Classes.ICON} {
    outline: 2px solid ${Colors.BLUE4};
    outline-offset: 2px;
  }
  .qa-annotations-colors {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
  }
  @media (pointer: coarse) {
    .qa-annotation-item, .qa-shows {
      min-height: 36px;
    }
    .qa-pick {
      padding: 10px 10px 10px 26px;
    }
    .qa-color {
      width: 32px;
      height: 32px;
    }
  }
  .qa-annotation-sets:empty {
    display: none;
  }
  .qa-annotation-list {
    list-style: none;
    margin: 2px 0 6px 22px;
    padding: 0;
  }
  .qa-annotation-item {
    display: flex;
    gap: 6px;
    width: 100%;
    padding: 2px 6px;
    border: 0;
    border-radius: 3px;
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: 12px;
    text-align: left;
    cursor: pointer;
  }
  .qa-annotation-item:hover, .qa-annotation-item:focus-visible, .qa-annotation-item.qa-hovered {
    background: rgba(255, 255, 255, 0.1);
  }
  .qa-annotation-item[aria-current="true"] {
    background: rgba(76, 144, 240, 0.25);
  }
  .qa-annotation-row { display: flex; align-items: center; gap: 2px; }
  .qa-annotation-row .qa-pick { margin: 0 0 0 4px; }
  .qa-pick-all { margin: 0 0 0 4px; font-size: 12px; }
  .qa-annotation-row .qa-annotation-item { flex: 1; min-width: 0; }
  .qa-crop-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-top: 6px; }
  .qa-annotation-item .qa-item-label {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .qa-muted {
    color: ${Colors.GRAY4};
  }
  .qa-details {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 10px;
    border-radius: 4px;
    background: rgba(255, 255, 255, 0.04);
    box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08);
  }
  .qa-details-title {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    font-weight: 600;
  }
  .qa-rect-fields {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 6px;
  }
  .qa-rect-fields label {
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 11px;
    color: ${Colors.GRAY4};
  }
  .qa-rect-fields input {
    font-variant-numeric: tabular-nums;
  }
  .qa-rect-fields.qa-time-fields {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .qa-label-keys {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px;
  }
  .qa-label-keys .${Classes.BUTTON} {
    max-width: 100%;
  }
  .qa-label-keys kbd {
    margin-right: 5px;
    color: ${Colors.GRAY4};
    font: inherit;
    font-size: 11px;
  }
  .qa-field-row {
    display: grid;
    grid-template-columns: minmax(0, 2fr) minmax(0, 3fr) auto;
    gap: 4px;
    margin-bottom: 4px;
  }
  .qa-problem {
    color: ${Colors.RED5};
    font-size: 12px;
  }
  .qa-history {
    list-style: none;
    margin: 4px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 12px;
  }
  .qa-history-meta {
    color: ${Colors.GRAY4};
  }
  dl {
    font-size: 12px;
  }
`;

// LABEL_COLORS', for screen readers
const COLOR_NAMES = ['Blue', 'Orange', 'Green', 'Pink', 'Violet', 'Sky', 'Yellow', 'Lime', 'Coral', 'Gray'];

const Key = ({ children }) => <kbd className={Classes.KEY}>{children}</kbd>;
// annotations listed under each group, then "and N more": an input can have thousands
const MAX_LISTED = 50;


// The keys are the viewer's again: on the page's body, its Esc wouldn't be heard
const leave_field = field => {
  const dialog = field.closest('[role="dialog"]');
  if (dialog) dialog.focus({ preventScroll: true });
  else field.blur();
};

// A value users type, saved on Enter or blur, and when the field goes away. Esc leaves the field: it puts back what was
// there, or with `keep` saves like the blur.
// parse(text) => {value} or {error}. commit(value) is called when the text changed.
const useDraft = (text, commit, { parse = value => ({ value }), what = 'your change', keep = false } = {}) => {
  const [draft, setDraft] = useState(null);
  const [problem, setProblem] = useState(null);
  const latest = useRef(null);
  useLayoutEffect(() => { latest.current = { draft, text, commit, parse }; });
  const cancelled = useRef(false);
  const save = () => {
    if (draft === null || cancelled.current) return true;
    if (draft === text) {
      setDraft(null);
      return true;
    }
    const parsed = parse(draft);
    if (parsed.error) {
      setProblem(parsed.error);
      return false;
    }
    setDraft(null);
    setProblem(null);
    commit(parsed.value);
    return true;
  };
  // unmounted while typing, e.g. another annotation selected or the viewer closed: saved, or said
  useEffect(() => () => {
    const { draft, text, commit, parse } = latest.current ?? {};
    if (draft === null || draft === undefined || draft === text) return;
    const parsed = parse(draft);
    if (parsed.error) toaster.show({ message: `${what} wasn't saved: ${parsed.error}`, intent: Intent.WARNING, timeout: 8000 });
    else commit(parsed.value);
    // oxlint-disable-next-line react/exhaustive-deps
  }, []);
  return {
    value: draft ?? text,
    dirty: draft !== null && draft !== text,
    problem,
    onChange: event => {
      setDraft(event.target.value);
      setProblem(null);
    },
    onBlur: save,
    onKeyDown: event => {
      if (event.key === 'Enter') {
        event.preventDefault();
        save();
      } else if (event.key === 'Escape') {
        // not the viewer's Esc
        event.preventDefault();
        event.stopPropagation();
        if (!keep) {
          cancelled.current = true;
          setDraft(null);
          setProblem(null);
        }
        leave_field(event.currentTarget);
        cancelled.current = false;
      }
    },
  };
};

const integer = (min, name) => text => {
  const value = Number(String(text).trim());
  if (!/^-?\d+$/.test(String(text).trim())) return { error: `${name} is a whole number of pixels` };
  if (value < min) return { error: `${name} is at least ${min}` };
  return { value };
};

const NumberField = ({ name, label, value, min, onCommit, disabled }) => {
  const field = useDraft(String(value ?? ''), onCommit, { parse: integer(min, name), what: `The new ${name}` });
  // typed, then saved together: held, they don't make a change each
  const onKeyDown = event => {
    const step = { ArrowUp: 1, ArrowDown: -1 }[event.key];
    if (!step || !/^-?\d+$/.test(field.value)) return field.onKeyDown(event);
    event.preventDefault();
    field.onChange({ target: { value: String(Math.max(min, Number(field.value) + step * (event.shiftKey ? 10 : 1))) } });
  };
  return <label>
    {label}
    <input
      className={`${Classes.INPUT} ${Classes.SMALL} ${field.problem ? Classes.INTENT_DANGER : ''}`}
      inputMode="numeric"
      aria-label={`${label} (pixels)`}
      aria-invalid={!!field.problem}
      title={field.problem ?? undefined}
      disabled={disabled}
      value={field.value}
      onChange={field.onChange}
      onBlur={field.onBlur}
      onKeyDown={onKeyDown}
    />
  </label>;
};

// "12.4", "1:02.5" or "1:02:03" => seconds
const seconds = name => text => {
  const parts = String(text).trim().replace(',', '.').split(':');
  if (parts.length > 3 || !parts.every((part, i) => i === parts.length - 1 ? /^\d+(\.\d*)?$/.test(part) : /^\d+$/.test(part))) return { error: `The ${name} is a time: 12.4, or 1:02.5` };
  return { value: Number(parts.reduce((total, part) => total * 60 + Number(part), 0).toFixed(6)) };
};
const TimeField = ({ name, value, onCommit, disabled }) => {
  const id = useId();
  const field = useDraft(time_text(value), onCommit, { parse: seconds(name), what: `The new ${name}` });
  return <label>
    {name}
    <input
      className={`${Classes.INPUT} ${Classes.SMALL} ${field.problem ? Classes.INTENT_DANGER : ''}`}
      aria-label={`${name} (time)`}
      aria-invalid={!!field.problem}
      aria-describedby={field.problem ? `${id}-problem` : undefined}
      disabled={disabled}
      value={field.value}
      onChange={field.onChange}
      onBlur={field.onBlur}
      onKeyDown={field.onKeyDown}
    />
    {field.problem && <span id={`${id}-problem`} className="qa-problem" role="status">{field.problem}</span>}
  </label>;
};
const TimeFields = ({ editor, annotation, onChange, disabled }) => {
  const [problem, setProblem] = useState(null);
  const { playing, media } = editor;
  // the frames it has, the last one included: what a video's counter says
  const first = media === 'video' ? playing?.frameAt(annotation.start) ?? null : null, last = first === null ? null : Math.max(first, (playing.frameAt(annotation.end) ?? first) - 1);
  const commit = key => value => {
    const next = { start: annotation.start, end: annotation.end, [key]: value };
    // in the file, and on a frame
    const fit = editor.fit_time(next);
    const valid = fit.start < fit.end;
    setProblem(playing && value > playing.duration ? `The ${media === 'video' ? 'video' : 'sound'} ends at ${time_text(playing.duration)}` : valid ? null : 'The end is after the start');
    if (valid && fit[key] !== annotation[key]) onChange({ [key]: fit[key] });
  };
  return <div>
    <div className="qa-rect-fields qa-time-fields" role="group" aria-label="When">
      <TimeField name="start" value={annotation.start} onCommit={commit('start')} disabled={disabled}/>
      <TimeField name="end" value={annotation.end} onCommit={commit('end')} disabled={disabled}/>
      <label>length<span style={{ lineHeight: '24px', color: Colors.LIGHT_GRAY5 }}>{Number((annotation.end - annotation.start).toFixed(3))} s</span></label>
    </div>
    {first !== null && <div className="qa-muted" style={{ fontSize: 11, marginTop: 2 }}>{first === last ? `Frame ${first}` : `Frames ${first} to ${last}`}</div>}
    {problem && <div className="qa-problem" role="status">{problem}</div>}
  </div>;
};

// x, y, w, h in the input's pixels: kept inside the image when its size is known
const RectFields = ({ annotation, onChange, disabled }) => {
  const [note, setNote] = useState(null);
  const bounds = annotation.image_width && annotation.image_height ? { width: annotation.image_width, height: annotation.image_height } : null;
  const commit = key => value => {
    const current = { x: annotation.x, y: annotation.y, w: annotation.w, h: annotation.h };
    // imported boxes can have decimals: edited here, a box is on whole pixels
    const typed = snapRect({ ...current, [key]: value });
    const rect = clampRect(typed, bounds);
    setNote(!sameRect(rect, typed) ? `Kept inside the image (${bounds.width}×${bounds.height}): ${rect.w}×${rect.h} at (${rect.x}, ${rect.y})` : null);
    const changes = Object.fromEntries(Object.entries(rect).filter(([k, v]) => current[k] !== v));
    if (Object.keys(changes).length > 0) onChange(changes);
  };
  return <div>
    <div className="qa-rect-fields" role="group" aria-label="Region, in the input's pixels">
      <NumberField name="x" label="x" value={annotation.x} min={0} onCommit={commit('x')} disabled={disabled}/>
      <NumberField name="y" label="y" value={annotation.y} min={0} onCommit={commit('y')} disabled={disabled}/>
      <NumberField name="width" label="w" value={annotation.w} min={1} onCommit={commit('w')} disabled={disabled}/>
      <NumberField name="height" label="h" value={annotation.h} min={1} onCommit={commit('h')} disabled={disabled}/>
    </div>
    {note && <div className="qa-muted" role="status" style={{ fontSize: 12, marginTop: 4 }}>{note}</div>}
    {bounds && <div className="qa-muted" style={{ fontSize: 11, marginTop: 2 }}>In the pixels of the input ({bounds.width}×{bounds.height})</div>}
  </div>;
};

// Labels, autocompleted from the set's: the first is the box's main label
const LabelsField = ({ annotation, group, project, onChange, disabled }) => {
  const id = useId();
  const [text, setText] = useState('');
  const { data: suggestions = [] } = useQuery({ ...groupLabelsQuery(group?.id, text, project), enabled: !!group && !disabled });
  const labels = annotation.labels ?? [];
  const add = values => {
    const next = clean_labels([...labels, ...values]);
    if (next.length !== labels.length) onChange(next);
    setText('');
  };
  return <FormGroup label="Labels" labelFor={`${id}-labels`} style={{ margin: 0 }}>
    <TagInput
      values={labels}
      onAdd={add}
      onRemove={(_, index) => onChange(labels.filter((__, i) => i !== index))}
      inputValue={text}
      onInputChange={event => setText(event.target.value)}
      addOnBlur
      addOnPaste
      separator={/[,\n\r]/}
      disabled={disabled}
      placeholder={labels.length ? '' : disabled ? 'No labels' : 'e.g. night, street, then Enter'}
      inputProps={{ id: `${id}-labels`, list: `${id}-suggestions`, autoComplete: 'off' }}
      // Enter and Esc give the keys back to the viewer: R draws the next one. What was typed is added, like on blur
      onKeyDown={event => {
        if (event.key !== 'Enter' && event.key !== 'Escape') return;
        event.preventDefault();
        event.stopPropagation();
        leave_field(event.target);
      }}
      tagProps={{ minimal: true }}
      fill
    />
    <datalist id={`${id}-suggestions`}>
      {suggestions.filter(s => !labels.includes(s.label)).slice(0, 20).map(s => <option key={s.label} value={s.label}>{plural_number(s.count, 'annotation')}</option>)}
    </datalist>
  </FormGroup>;
};


const field_text = value => value === null || value === undefined ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value);

// Why the box is there and what to look at. Saved on blur (Enter adds a line; Esc leaves the field, and saves)
const DescriptionField = ({ description, onChange }) => {
  const id = useId();
  const field = useDraft(description ?? '', text => onChange(text.trim()), { what: 'The description', keep: true });
  return <FormGroup label="Description" labelFor={`${id}-description`} style={{ margin: 0 }}>
    <TextArea
      id={`${id}-description`}
      fill
      autoResize
      rows={2}
      maxLength={10000}
      placeholder="Why it's here, what to look at. e.g. The green tint should be gone"
      value={field.value}
      onChange={field.onChange}
      onBlur={field.onBlur}
      onKeyDown={event => {
        // Enter adds a line here: Ctrl+Enter saves
        if (event.key === 'Enter' && !(event.ctrlKey || event.metaKey)) return;
        field.onKeyDown(event);
      }}
    />
  </FormGroup>;
};

// Automatic, the colors of the app's labels, or any other. `automatic`: what it is without a choice
export const ColorField = ({ value, automatic, what, onChange, disabled }) => {
  const id = useId();
  const other = useRef(null);
  const palette = LABEL_COLORS.includes(value) || !value;
  const swatch = (color, name, chosen, onClick, props) => <button
    key={name} type="button" className="qa-color" aria-label={name} title={name} aria-pressed={chosen} disabled={disabled} style={{ '--group-color': color }} onClick={onClick} {...props}
  />;
  return <div role="group" aria-labelledby={`${id}-color`}>
    <div id={`${id}-color`} style={{ marginBottom: 5 }}>Color{!value && what ? ', ' : ''}<span className="qa-muted" style={{ fontSize: 12 }}>{value ? '' : what}</span></div>
    <div className="qa-colors">
      <Button size="small" variant={value ? 'minimal' : 'solid'} active={!value} aria-pressed={!value} disabled={disabled} icon={<span className="qa-swatch" style={{ '--group-color': automatic }}/>} text="Automatic" onClick={() => value && onChange(null)}/>
      {LABEL_COLORS.map((color, i) => swatch(color, COLOR_NAMES[i], value === color, () => onChange(color)))}
      <span style={{ position: 'relative' }}>
        <Button size="small" variant="minimal" active={!palette} aria-pressed={!palette} disabled={disabled} icon={palette ? undefined : <span className="qa-swatch" style={{ '--group-color': value }}/>} text="Other…" onClick={() => other.current?.showPicker?.() ?? other.current?.click()}/>
        {/* the browser's picker: saved when it closes, not for each color people try */}
        <ColorInput inputRef={other} value={value} onChange={onChange} disabled={disabled}/>
      </span>
    </div>
  </div>;
};
const ColorInput = ({ inputRef, value, onChange, disabled }) => {
  const latest = useRef(onChange);
  useLayoutEffect(() => { latest.current = onChange; });
  useEffect(() => {
    // React's onChange is the DOM's `input`: one per color tried. The DOM's `change` comes once, when people picked one
    const input = inputRef.current;
    const picked = event => latest.current(event.target.value);
    input.addEventListener('change', picked);
    return () => input.removeEventListener('change', picked);
  }, [inputRef]);
  return <input ref={inputRef} type="color" tabIndex={-1} aria-label="Another color" disabled={disabled} defaultValue={/^#[0-9a-f]{6}$/i.test(value ?? '') ? value : '#4c90f0'} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', opacity: 0, pointerEvents: 'none' }}/>;
};

const History = ({ annotation, project }) => {
  const [open, setOpen] = useState(false);
  const saved = is_saved_id(annotation.id);
  const { data: changes, isPending, error } = useQuery({ ...annotationHistoryQuery(annotation.id, annotation.version, project), enabled: open && saved });
  return <div>
    <Button size="small" variant="minimal" icon={open ? 'chevron-down' : 'chevron-right'} text="History" aria-expanded={open} disabled={!saved} onClick={() => setOpen(!open)}/>
    {open && (isPending ? <p className={Classes.SKELETON}>Loading its history</p>
      : error ? <p className="qa-problem">Could not load its history: {errorMessage(error)}</p>
      : <ol className="qa-history" aria-label="History">
          {changes.map(change => <li key={change.version}>
            <div className="qa-history-meta" title={full_date(change.changed_at)}>v{change.version} · {person(change.changed_by) ?? 'someone'} · {relative(change.changed_at)}</div>
            {describe_change(change).map((line, i) => <div key={i}>{line}</div>)}
          </li>)}
        </ol>)}
  </div>;
};

// Why users can't change the boxes of a set
const read_only_reason = (group, user) => !group ? 'Its set is hidden.'
  : !user?.is_logged ? 'Sign in to change it.'
  : `Only ${group_owner(group)} edits ${group.name}.`;

// A box of a set they can't edit: whose it is, and what they can do
const ReadOnlyNote = ({ editor, group, annotation }) => <div style={{ fontSize: 12 }}>
  <p className="qa-muted" style={{ margin: '0 0 6px' }}>
    {read_only_reason(group, editor.user)}{!!group && !!editor.user?.is_logged && ' Copy the region to your set to change it, or ask them to let others edit theirs.'}
  </p>
  {!!editor.draw_group && editor.can_draw && <Button size="small" icon="duplicate" text={`Copy to ${editor.draw_group.name}`} onClick={() => editor.copy(annotation)}/>}
</div>;

const AnnotationDetails = ({ editor, annotation }) => {
  const group = editor.group_of(annotation.group);
  const can_edit = !!group?.can_edit && annotation.can_edit !== false;
  const update = changes => editor.update(annotation.id, changes);
  return <div className="qa-details" role="region" aria-label="Selected annotation">
    <div className="qa-details-title">
      <span className="qa-swatch" style={{ '--group-color': annotation.color ?? group?.shown_color }}/>
      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={group ? `In the set ${group.name}` : undefined}>{group?.name ?? 'Annotation'}</span>
      {annotation.saving && <Tag minimal>saving…</Tag>}
      {!can_edit && <Tag minimal icon="lock">read-only</Tag>}
      <span style={{ flex: 1 }}/>
      <Button size="small" variant="minimal" icon="cross" aria-label="Unselect (Esc)" title="Unselect (Esc)" onClick={() => editor.setSelected(null)}/>
    </div>
    {!can_edit && <ReadOnlyNote editor={editor} group={group} annotation={annotation}/>}
    {can_edit && !group.mine && <p style={{ margin: 0, fontSize: 12 }}>
      <Icon icon="people" size={12}/> In {whose_set(group)}: your changes are for everyone who sees it.
    </p>}
    <LabelsField annotation={annotation} group={group} project={editor.project} onChange={labels => editor.label(annotation.id, { labels })} disabled={!can_edit}/>
    {can_edit
      ? <DescriptionField description={annotation.description} onChange={description => update({ description })}/>
      : !!annotation.description && <p className="qa-description">{annotation.description}</p>}
    {has_time(annotation) && <TimeFields editor={editor} annotation={annotation} onChange={update} disabled={!can_edit}/>}
    {has_box(annotation) && <RectFields annotation={annotation} onChange={update} disabled={!can_edit}/>}
    {can_edit && <ColorField value={annotation.color} automatic={group?.shown_color} what="same as its set" onChange={color => update({ color })}/>}
    <dl>
      <dt>Made</dt><dd>{made_words(annotation)}</dd>
      {!!annotation.created_at && <><dt>Created</dt><dd title={full_date(annotation.created_at)}>{person(annotation.created_by) ?? 'someone'}, {relative(annotation.created_at)}</dd></>}
      {!!annotation.updated_at && annotation.version > 1 && <><dt>Changed</dt><dd title={full_date(annotation.updated_at)}>{person(annotation.updated_by) ?? 'someone'}, {relative(annotation.updated_at)} (v{annotation.version})</dd></>}
    </dl>
    <History annotation={annotation} project={editor.project}/>
    {can_edit && <div>
      <Button size="small" intent={Intent.DANGER} variant="outlined" icon="trash" text={<>Delete <Key>Del</Key></>} onClick={() => editor.remove(annotation.id)}/>
    </div>}
  </div>;
};

const ExternalDetails = ({ editor, selected }) => {
  const { source, region, group } = selected;
  return <div className="qa-details" role="region" aria-label="Selected annotation">
    <div className="qa-details-title">
      <span className="qa-swatch" style={{ '--group-color': region.color }}/>
      <span>{region.label ?? 'Annotation'}</span>
      <Tag minimal icon="lock" title={`From ${source.label}: read-only here`}>{source.label}</Tag>
      <span style={{ flex: 1 }}/>
      <Button size="small" variant="minimal" icon="cross" aria-label="Unselect (Esc)" title="Unselect (Esc)" onClick={() => editor.setSelected(null)}/>
    </div>
    <dl>
      {group && <><dt>{source.group_noun}</dt><dd>{group.label}</dd></>}
      <dt>Rectangle</dt><dd>{region.w}×{region.h} at ({region.x}, {region.y})</dd>
      {!!region.tags?.length && <><dt>Tags</dt><dd>{region.tags.join(', ')}</dd></>}
      {Object.entries(region.fields ?? {}).map(([k, v]) => <Fragment key={k}><dt>{k}</dt><dd>{field_text(v)}</dd></Fragment>)}
    </dl>
    {region.href && <AnchorButton size="small" variant="minimal" icon="share" href={region.href} target="_blank" rel="noopener noreferrer" text={region.hrefLabel ?? `Open in ${source.label}`}/>}
  </div>;
};

// `picking`: {has(id), toggle(id), can(id)}: the regions ticked, to do something with them together (PickedRegions.jsx)
const AnnotationItem = ({ editor, id, label, detail, place, description, color, picking }) => {
  const row = useRef(null);
  const selected = editor.selected === id;
  // selected in the viewer: seen in a long list
  useEffect(() => { if (selected) row.current?.scrollIntoView?.({ block: 'nearest' }); }, [selected]);
  return <li ref={row} className="qa-annotation-row">
  {picking && is_saved_id(id) && <Checkbox
    className="qa-pick"
    checked={picking.has(id)}
    disabled={!picking.can(id)}
    onChange={() => picking.toggle(id)}
    aria-label={`Tick ${label || `the region ${place ?? ''}`.trim()}`}
    title={picking.can(id) ? 'Tick regions, on several inputs if you want, to save them as a collection, copy, relabel or delete them' : "The input's size isn't known: its region can't be saved"}
  />}
  {/* pointing at it shows which one it is on the picture, and the other way round */}
  <button
    type="button" className={`qa-annotation-item ${editor.hovered === id ? 'qa-hovered' : ''}`} aria-current={selected}
    title={`${description ? `${description}\n` : ''}Double-click: ${editor.media === 'image' ? 'zoom on it' : 'go to it'}`}
    // a double-click's second one doesn't unselect it. With the keyboard, Enter on the one selected is for its label, as in the viewer
    onClick={event => {
      if (event.detail === 0 && selected) return editor.editLabel(id);
      if (event.detail < 2) editor.setSelected(selected ? null : id);
    }}
    onDoubleClick={() => editor.focusOn(id)}
    onMouseEnter={() => editor.setHovered(id)} onMouseLeave={() => editor.setHovered(null)}
  >
    <span className="qa-item-label">
      {color && <span className="qa-swatch" style={{ '--group-color': color, display: 'inline-block', marginRight: 6 }}/>}
      {label || <span className="qa-muted">No label</span>}
      {description && <span className="qa-item-description">{description}</span>}
    </span>
    <span className="qa-muted" title={place}>{detail}</span>
  </button>
</li>;
};

// Who sees a set, unless everyone does, and whose it is
const GroupTags = ({ group }) => <>
  {group.kind === 'personal' && <Icon icon="person" size={12} title="Only you see it" className={Classes.TEXT_MUTED}/>}
  {group.kind === 'project' && <Icon icon="projects" size={12} title={`Only seen from ${group.project} and the projects under it`} className={Classes.TEXT_MUTED}/>}
  {group.archived && <Tag minimal icon="archive">archived</Tag>}
  {!group.mine && <span className="qa-owner" title={sharing_words(group)}>by {group_owner(group)}</span>}
  {group.others_can_edit && <Icon icon="people" size={12} title="Everyone who sees it can edit its annotations" className={Classes.TEXT_MUTED}/>}
  {!group.can_edit && <Icon icon="lock" size={12} title={`Only ${group_owner(group)} edits it`} className={Classes.TEXT_MUTED}/>}
</>;

// On sounds and videos, as they come: what [ and ] follow too
const in_order = list => list.some(has_time) ? list.toSorted((a, b) => (a.start ?? -1) - (b.start ?? -1)) : list;

// Whether a set's regions show on the picture: an eye, as the boxes to tick are for what to do with regions
const Shows = ({ shown, onChange, name, title, children }) => <label className="qa-shows" title={`${shown ? 'Hide' : 'Show'} its regions${title ? `\n${title}` : ''}`}>
  <input type="checkbox" checked={shown} onChange={onChange} aria-label={`Show ${name}`}/>
  <Icon icon={shown ? 'eye-open' : 'eye-off'} size={14}/>
  <span className="qa-group-name"><span className="qa-swatch"/>{name}{children}</span>
</label>;

const QaboardGroups = ({ editor }) => {
  const { ticks } = editor;
  const pick_of = a => ({ input: editor.input, annotation: a, frame: editor.frame, set_name: editor.group_of(a.group)?.name });
  const can = a => !!a && is_saved_id(a.id) && (!has_box(a) || !!(a.image_width || editor.frame));
  const find = id => editor.annotations.find(a => a.id === id);
  const picking = editor.user?.is_logged ? {
    has: ticks.has,
    can: id => can(find(id)),
    toggle: id => ticks.has(id) ? ticks.remove([id]) : ticks.add([pick_of(find(id))]),
  } : null;
  if (editor.groups.length === 0) return null;
  // one's empty sets are in "Draw into"
  const mine = editor.groups.filter(group => group.mine && (group.shown_count > 0 || group.id === editor.draw_group?.id)), others = editor.groups.filter(group => !group.mine);
  const others_shown = others.some(editor.visible);
  const list = (groups, label) => <ul className="qa-facet-list" style={{ listStyle: 'none', margin: 0, padding: 0 }} aria-label={label}>
    {groups.map(group => {
      const shown = editor.visible(group);
      const items = in_order(editor.annotations.filter(a => a.group === group.id));
      return <li key={group.id} className="qa-group">
        <div className="qa-group-row" style={{ '--group-color': group.shown_color }}>
          <Shows shown={shown} onChange={() => editor.setVisible(group, !shown)} name={group.name} title={group.description}/>
          <GroupTags group={group}/>
          <span className="qa-count" title={plural_number(items.length, 'annotation')}>{items.length}</span>
          {group.can_share && group.id !== OWN_GROUP && <Button size="small" variant="minimal" icon="cog" aria-label={`Edit the set ${group.name}`} title="Rename, describe, share, archive" onClick={() => editor.setDialog({ edit: group })}/>}
        </div>
        {shown && items.length > 0 && <ul className="qa-annotation-list">
          {picking && items.filter(can).length > 1 && <li><Checkbox
            className="qa-pick qa-pick-all" label={`All ${items.length}`} aria-label={`Tick all of ${group.name}`}
            checked={items.filter(can).every(a => ticks.has(a.id))} indeterminate={items.some(a => ticks.has(a.id)) && !items.filter(can).every(a => ticks.has(a.id))}
            onChange={() => items.filter(can).every(a => ticks.has(a.id)) ? ticks.remove(items.map(a => a.id)) : ticks.add(items.filter(a => can(a) && !ticks.has(a.id)).map(pick_of))}
          /></li>}
          {items.slice(0, MAX_LISTED).map(a => <AnnotationItem key={a.id} editor={editor} id={a.id} label={annotation_label(a)} detail={size_words(a)} place={place_words(a)} description={a.description} color={a.color} picking={picking}/>)}
          {items.length > MAX_LISTED && <li className="qa-muted" style={{ fontSize: 12, padding: '2px 6px' }}>and {items.length - MAX_LISTED} more: click them in the viewer</li>}
        </ul>}
      </li>;
    })}
  </ul>;
  return <div>
  {mine.length > 0 && list(mine, 'Your sets')}
  {others.length > 0 && <>
    <h3 className="qa-groups-title">
      {mine.length > 0 ? "Others' sets" : 'Sets'}
      {others.length > 1 && <Button size="small" variant="minimal" text={others_shown ? 'Hide all' : 'Show all'} aria-label={others_shown ? "Hide all the others' sets" : "Show all the others' sets"} onClick={() => editor.setAllVisible(others, !others_shown)}/>}
    </h3>
    {list(others, "Others' sets")}
  </>}
  </div>;
};

const ExternalSource = ({ editor, source }) => {
  const choices = usePrefsStore(state => state.annotationGroups?.[source.source]);
  const setChoices = usePrefsStore(state => state.setAnnotationGroups);
  if (!source.loading && !source.error && source.groups.length === 0) return null;
  return <section aria-label={`Annotations in ${source.label}`}>
    <h3 className="qa-muted" style={{ fontSize: 12, margin: '4px 0', fontWeight: 600 }}>{source.label} <Tag minimal icon="lock" title="Read-only here">read-only</Tag></h3>
    {source.loading && <p className={Classes.SKELETON}>Loading</p>}
    {source.error && <p className="qa-problem">Could not load them: {errorMessage(source.error)}</p>}
    <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {source.groups.map(group => {
        const shown = isGroupShown(group, choices);
        const items = source.regions.filter(r => r.group === group.id);
        return <li key={group.id}>
          <div className="qa-group-row" style={{ '--group-color': group.color }}>
            <Shows shown={shown} onChange={() => setChoices(source.source, { [group.id]: !shown })} name={group.label}>{group.mine && <span className="qa-muted"> · yours</span>}</Shows>
            <span className="qa-count">{items.length}</span>
            {group.url && <AnchorButton size="small" variant="minimal" icon="share" href={group.url} target="_blank" rel="noopener noreferrer" aria-label={`Open ${group.label} in ${source.label}`}/>}
          </div>
          {shown && items.length > 0 && <ul className="qa-annotation-list">
            {items.slice(0, MAX_LISTED).map(r => <AnnotationItem key={r.id} editor={editor} id={r.id} label={r.label} detail={`${r.w}×${r.h}`}/>)}
          </ul>}
        </li>;
      })}
    </ul>
  </section>;
};

const NEW_GROUP = '__new__';

const run_copies = 'Runs and collections that used its regions keep their copy.';

// The set drawn into: who sees it, who edits it. Who made it changes both here, without leaving the drawing
const Sharing = ({ editor, group }) => {
  const words = sharing_words(group);
  if (!group.can_share) return <div className="qa-sharing">{group_owner(group) && `By ${group_owner(group)}. `}{words}</div>;
  const owner = group.project ?? editor.project;
  const choice = (title, text, chosen, fields, props) => <MenuItem
    text={text} icon={chosen ? 'tick' : 'blank'} aria-label={`${title}: ${text}`} aria-current={chosen || undefined}
    onClick={() => !chosen && editor.share(group, fields)} {...props}
  />;
  return <div className="qa-sharing">
    <PopoverNext placement="bottom-start" popoverClassName={Classes.DARK} content={<Menu aria-label={`Who sees and edits ${group.name}`} style={{ maxWidth: 320 }}>
      <MenuDivider title="Who sees it"/>
      {SEEN_BY.filter(({ kind }) => kind !== 'personal' || group.mine).map(({ kind, icon, label }) => <Fragment key={kind}>
        {choice('Who sees it', label(owner), group.kind === kind, { kind }, { labelElement: <Icon icon={icon}/> })}
      </Fragment>)}
      <MenuDivider title="Who can edit its annotations"/>
      {choice('Who can edit its annotations', group.mine ? 'Only me' : `Only ${group_owner(group)}`, !group.others_can_edit, { others_can_edit: false })}
      {choice('Who can edit its annotations', 'Everyone who sees it', group.others_can_edit, { others_can_edit: true }, { disabled: group.kind === 'personal' })}
      {group.id !== OWN_GROUP && <>
        <MenuDivider/>
        <MenuItem icon="cog" text="Rename, describe, archive…" onClick={() => editor.setDialog({ edit: group })}/>
      </>}
      <li className={Classes.TEXT_MUTED} style={{ padding: '6px 7px 2px', fontSize: 12 }}>{run_copies}</li>
    </Menu>}>
      <Button size="small" variant="minimal" endIcon="caret-down" title="Change who sees it and who edits it" style={{ fontSize: 12, padding: '0 4px', whiteSpace: 'normal', textAlign: 'left', lineHeight: 1.35 }} text={words}/>
    </PopoverNext>
    {group.id === OWN_GROUP && <div style={{ padding: '0 4px' }}>Your first region makes this set.</div>}
  </div>;
};

// Restricting who sees a set that others annotated in
const NarrowingNote = ({ group, kind, project }) => {
  const others = other_annotators(group);
  const count = others.reduce((n, a) => n + a.count, 0);
  const names = others.slice(0, 3).map(a => person(a.user) ?? 'someone who left');
  return <>
    <p>{others.length > 3 ? `${names.join(', ')} and ${others.length - 3} more` : names.join(' and ')} made {plural_number(count, 'annotation')} in {group.name}. {kind === 'personal'
      ? "They won't see it anymore, nor their regions in it."
      : `The set, and their regions, will only be seen from ${project} and the projects under it.`}</p>
    <p style={{ marginBottom: 0 }}>{run_copies}</p>
  </>;
};

const NarrowAlert = ({ editor }) => {
  const { narrow: group, fields } = editor.dialog;
  const close = () => editor.setDialog(null);
  return <Alert
    isOpen className={Classes.DARK} icon="eye-off" intent={Intent.WARNING} canEscapeKeyCancel cancelButtonText="Cancel"
    confirmButtonText={fields.kind === 'personal' ? 'Make it only mine' : `Only show it in ${editor.project}`}
    onCancel={close} onConfirm={() => { close(); editor.share(group, fields, { told: true }); }}
  >
    <NarrowingNote group={group} kind={fields.kind} project={editor.project}/>
  </Alert>;
};

// The labels on the keys 1-9: a click does what the key does (editor.pickLabel)
const LabelKeys = ({ editor }) => {
  const { keys, setKeys } = editor.label_keys;
  const { annotation, active_label } = editor;
  const for_selected = editor.selected_editable && !active_label;
  const [text, setText] = useState('');
  return <div className="qa-label-keys" role="group" aria-label="Labels on the keys 1 to 9">
    {keys.map((label, i) => {
      const on = for_selected ? annotation?.labels[0] === label : active_label === label;
      return <Button
        key={label} size="small" variant={on ? 'solid' : 'minimal'} active={on} aria-pressed={on} aria-keyshortcuts={String(i + 1)} ellipsizeText
        text={<><kbd style={editor.color_by === 'label' ? { borderBottom: `2px solid ${editor.label_color(label)}` } : undefined}>{i + 1}</kbd>{label}</>}
        title={for_selected ? `Label the selected region ${label} (${i + 1})` : on ? `Stop labeling the next regions ${label} (${i + 1})` : `Draw regions labeled ${label} (${i + 1})`}
        onClick={() => editor.pickLabel(label, { toggle: true })}
      />;
    })}
    <PopoverNext placement="bottom-end" popoverClassName={Classes.DARK} content={<div style={{ padding: 12, width: 280 }}>
      <FormGroup label="Labels on the keys 1 to 9" labelFor="qa-label-keys-input" helperText="In their order. Only yours, for this set: labels you use go on the free keys." style={{ margin: 0 }}>
        <TagInput
          values={keys.map((label, i) => <span key={label}>{i + 1} {label}</span>)} fill addOnBlur separator={/[,\n\r]/} inputValue={text} onInputChange={event => setText(event.target.value)}
          onAdd={values => { setKeys([...keys, ...values]); setText(''); }} onRemove={(_, i) => setKeys(keys.filter((__, k) => k !== i))}
          placeholder={keys.length < max_keys ? 'Add labels' : ''} inputProps={{ id: 'qa-label-keys-input', disabled: keys.length >= max_keys }} tagProps={{ minimal: true }}
        />
      </FormGroup>
    </div>}>
      <Button size="small" variant="minimal" icon={keys.length ? 'edit' : 'tag'} text={keys.length ? undefined : 'Put labels on the keys 1–9…'} aria-label="Choose the labels on the keys 1 to 9" title="Choose the labels on the keys 1 to 9"/>
    </PopoverNext>
  </div>;
};

const how_to_draw = { image: 'drag on the image', audio: 'drag on the waveform', video: 'drag on the picture, or on the track for a time' };

// Draw into: <set> (or New set…), Draw (r), Add region
const DrawTools = ({ editor }) => {
  const id = useId();
  if (!editor.user?.is_logged) return <p className="qa-muted" style={{ margin: 0 }}>Sign in to draw annotations.</p>;
  if (editor.frame_problem) return <p className="qa-muted" role="status" style={{ margin: 0 }}>{editor.frame_problem}</p>;
  // the image is loading
  if (!editor.can_draw || !editor.draw_group) return null;
  const options = [
    ...editor.drawable.map(group => ({ value: String(group.id), label: `${group.name}${group.mine ? '' : ` (by ${group_owner(group)})`}` })),
    ...(editor.can_create_groups ? [{ value: NEW_GROUP, label: 'New set…' }] : []),
  ];
  return <div className="qa-annotations-tools">
    <label htmlFor={`${id}-group`}>Draw into</label>
    <HTMLSelect
      id={`${id}-group`}
      size="small"
      value={String(editor.draw_group.id)}
      onChange={event => event.target.value === NEW_GROUP ? editor.setDialog('new-group') : editor.pickGroup(event.target.value)}
      options={options}
    />
    <Button
      size="small"
      icon="draw"
      text={<>Draw <Key>R</Key></>}
      active={editor.drawing}
      aria-pressed={editor.drawing}
      aria-keyshortcuts="r"
      intent={editor.drawing ? Intent.PRIMARY : undefined}
      title={editor.drawing ? 'Stop drawing (R or Esc)' : `Draw regions: ${how_to_draw[editor.media]} (R)`}
      onClick={() => editor.setDrawing(!editor.drawing)}
    />
    {editor.media === 'image' && <Button size="small" icon="add" text="Add region" title="A region in the middle of the image: adjust it with its x, y, w, h, or the arrows" onClick={() => editor.addRectangle()}/>}
    <Sharing editor={editor} group={editor.draw_group}/>
    <LabelKeys editor={editor}/>
  </div>;
};


// Which pixels the annotations are in: the input's, whatever the image shown (the server's preview of a raw is smaller)
const FrameNote = ({ editor }) => {
  const { frame, image_size, preview, rendered, unplaced } = editor;
  const scaled = image_size && frame && image_size.width !== frame.width;
  if (editor.media !== 'image' || (!frame && !unplaced)) return null;
  return <p className="qa-muted" style={{ margin: 0, fontSize: 12 }} data-testid="annotations-frame">
    {frame && <>In the input's pixels, {frame.width}×{frame.height}{preview && image_size ? `: shown on its ${image_size.width}×${image_size.height} preview, scaled` : rendered && scaled ? `: the image server shows ${image_size.width}×${image_size.height}, scaled` : ''}.</>}
    {unplaced > 0 && <> {unplaced === 1 ? 'One annotation isn’t' : `${unplaced} annotations aren’t`} drawn: the input's size isn't known.</>}
  </p>;
};

export const AnnotationsPanel = ({ editor }) => {
  const total = editor.count + editor.external.reduce((n, s) => n + s.regions.length, 0);
  return <Panel aria-labelledby="qa-annotations-title">
    <h2 id="qa-annotations-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      Annotations {!editor.isPending && <span className="qa-count">{total}</span>}
    </h2>
    <FrameNote editor={editor}/>
    <DrawTools editor={editor}/>
    {editor.isPending && <p className={Classes.SKELETON}>Loading the annotations</p>}
    {editor.error && <Callout intent={Intent.DANGER} icon="error" compact>
      Could not load the annotations: {errorMessage(editor.error)} <Button size="small" variant="minimal" text="Retry" onClick={() => editor.refetch()}/>
    </Callout>}
    {editor.annotations.length > 1 && <div className="qa-annotations-colors" role="group" aria-label="Color the regions by">
      <span className="qa-muted">Color by</span>
      {[['set', 'Set'], ['label', 'Label']].map(([value, text]) => <Button key={value} size="small" variant="minimal" text={text} active={editor.color_by === value} aria-pressed={editor.color_by === value} onClick={() => editor.setColorBy(value)}/>)}
    </div>}
    {/* the list doesn't move when one is selected: its details are under it, and a long list scrolls by itself */}
    <div className="qa-annotation-sets">
      <QaboardGroups editor={editor}/>
      {editor.external.map(source => <ExternalSource key={source.source} editor={editor} source={source}/>)}
    </div>
    {editor.annotation && <AnnotationDetails key={editor.selected_key} editor={editor} annotation={editor.annotation}/>}
    {editor.external_selected && <ExternalDetails key={editor.selected} editor={editor} selected={editor.external_selected}/>}
    {/* at the bottom of what's seen of the panel: the list can be long */}
    <PickedRegions project={editor.project} ticks={editor.ticks} editor={editor} style={{ position: 'sticky', bottom: -16, zIndex: 1, margin: '0 -16px', padding: '10px 16px', background: Colors.DARK_GRAY3, borderTop: '1px solid rgba(255, 255, 255, 0.12)' }}/>
    {!editor.isPending && !editor.error && total === 0 && editor.groups.length === 0 && <p className="qa-muted" style={{ margin: 0 }}>
      No annotations yet. {editor.can_draw ? <>Press <Key>R</Key> and {how_to_draw[editor.media]}{editor.media === 'image' ? <>, or <strong>Add region</strong></> : <>. While it plays, <Key>I</Key> and <Key>O</Key> mark the start and the end</>}.</> : null}
    </p>}
    {editor.dialog?.narrow ? <NarrowAlert editor={editor}/>
      : editor.dialog && <GroupDialog editor={editor} group={editor.dialog.edit ?? null} onClose={() => editor.setDialog(null)}/>}
  </Panel>;
};


// A new set (name, description, who sees it and edits its annotations), or a set's settings (also archiving it): its creator's, or an admin's
export const GroupDialog = ({ editor, group = null, onClose }) => {
  const id = useId();
  const { project, group_info } = editor;
  const editing = !!group;
  const [name, setName] = useState(group?.name ?? '');
  const [description, setDescription] = useState(group?.description ?? '');
  const [color, setColor] = useState(group?.color ?? null);
  const [kind, setKind] = useState(group?.kind ?? 'everyone');
  const [others_can_edit, setOthersCanEdit] = useState(!!group?.others_can_edit);
  const [archived, setArchived] = useState(!!group?.archived);
  const [touched, setTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  // the set that has the name, when users can draw into it, or bring it back
  const [taken, setTaken] = useState(null);
  const narrows = editing && is_narrower(kind, group);
  const { data: with_annotators } = useQuery({ ...annotationGroupQuery(group?.id, project), enabled: narrows });
  const full_name = normalize_group_name(name);
  const problem = group_name_problem(full_name);

  const save = async event => {
    event.preventDefault();
    setTouched(true);
    if (problem || saving) return;
    setSaving(true);
    setError(null);
    setTaken(null);
    try {
      if (editing) {
        const fields = {};
        if (full_name !== group.name) fields.name = full_name;
        if (description !== (group.description ?? '')) fields.description = description;
        if (color !== (group.color ?? null)) fields.color = color;
        if (kind !== group.kind) fields.kind = kind;
        if (others_can_edit !== !!group.others_can_edit && kind !== 'personal') fields.others_can_edit = others_can_edit;
        if (archived !== !!group.archived) fields.archived = archived;
        if (Object.keys(fields).length) await group_info.update(group, fields);
      } else {
        const created = await group_info.create({ name: full_name, description, color: color ?? undefined, kind, others_can_edit: others_can_edit && kind !== 'personal' });
        if (created?.id !== undefined) editor.pickGroup(created.id);
        toaster.show({ message: <>Created <strong>{created?.name ?? full_name}</strong>. Your next regions go in it.{!editor.drawing && ' Press R to draw.'}</>, intent: Intent.SUCCESS, icon: 'draw', timeout: 6000 });
      }
      onClose();
    } catch (err) {
      setError(errorMessage(err));
      const has_it = err?.response?.status === 409 ? from_set(err.response.data?.set) : null;
      if (!editing && (has_it?.archived ? has_it.can_share : has_it?.can_edit)) setTaken(has_it);
    } finally {
      setSaving(false);
    }
  };

  const bringBack = async () => {
    setSaving(true);
    try {
      await editor.bringBack(taken);
      onClose();
    } catch (err) {
      setError(errorMessage(err));
      setSaving(false);
    }
  };

  return <Dialog isOpen onClose={onClose} title={editing ? `Set ${group.name}` : 'New set of annotations'} icon={editing ? 'cog' : 'new-object'} className={Classes.DARK} style={{ width: 520, maxWidth: 'calc(100vw - 32px)' }}>
    <form onSubmit={save}>
      <DialogBody>
        <FormGroup
          label="Name"
          labelFor={`${id}-name`}
          intent={touched && problem ? Intent.DANGER : undefined}
          helperText={touched && problem ? problem : <>Like a path: <code>noise/flat-areas</code> and <code>noise/edges</code> go together.</>}
        >
          <InputGroup
            id={`${id}-name`}
            className={Classes.MONOSPACE_TEXT}
            value={name}
            onChange={event => { setName(event.target.value); setError(null); setTaken(null); }}
            onBlur={() => setTouched(!!name)}
            placeholder="noise/flat-areas"
            intent={touched && problem ? Intent.DANGER : undefined}
            autoFocus
            maxLength={250}
          />
        </FormGroup>
        <FormGroup label="Description" labelFor={`${id}-description`} labelInfo="(optional)" helperText="What its regions mark, how to label them.">
          <TextArea id={`${id}-description`} fill rows={3} value={description} onChange={event => setDescription(event.target.value)} maxLength={20000}/>
        </FormGroup>
        <ColorStyles style={{ marginBottom: 15 }}><ColorField value={color} automatic={editing ? group.shown_color : undefined} what="for regions without their own" onChange={setColor}/></ColorStyles>
        <RadioGroup label="Who sees it" selectedValue={kind} onChange={event => setKind(event.currentTarget.value)}>
          {SEEN_BY.filter(seen => seen.kind !== 'personal' || !editing || group.mine).map(seen => <Radio key={seen.kind} value={seen.kind} label={seen.label(group?.project ?? project)}/>)}
        </RadioGroup>
        {narrows && <Callout intent={Intent.WARNING} icon="eye-off" compact style={{ marginBottom: 15 }}>
          {other_annotators(with_annotators).length > 0 ? <NarrowingNote group={with_annotators} kind={kind} project={project}/> : run_copies}
        </Callout>}
        <RadioGroup label="Who can edit its annotations" selectedValue={kind === 'personal' || !others_can_edit ? 'owner' : 'all'} disabled={kind === 'personal'} onChange={event => setOthersCanEdit(event.currentTarget.value === 'all')}>
          <Radio value="owner" label={!editing || group.mine ? 'Only me' : `Only ${group_owner(group)}`}/>
          <Radio value="all" label="Everyone who sees it"/>
        </RadioGroup>
        {others_can_edit && kind !== 'personal' && (!editing || group.mine) && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: -6 }}>The set stays yours: its name, its color and archiving it.</p>}
        {editing && <Switch checked={archived} onChange={event => setArchived(event.target.checked)} label="Archived: hidden from the lists and the set picker, its annotations stay readable"/>}
        {!!error && <Callout intent={Intent.DANGER} icon="error">
          {error}
          {!!taken && <div style={{ marginTop: 6 }}>{taken.archived
            ? <Button size="small" icon="unarchive" text="Bring it back, with its annotations" loading={saving} onClick={bringBack}/>
            : <Button size="small" icon="draw" text={`Draw into ${taken.name}`} onClick={() => { editor.drawInto(taken); onClose(); }}/>}
          </div>}
        </Callout>}
      </DialogBody>
      <DialogFooter actions={<>
        <Button text="Cancel" onClick={onClose}/>
        <Button type="submit" intent={Intent.PRIMARY} icon={editing ? 'floppy-disk' : 'add'} text={editing ? 'Save' : 'Create set'} loading={saving}/>
      </>}/>
    </form>
  </Dialog>;
};
