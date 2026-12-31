// Sets of annotations, wherever people manage them: the panel of the image viewer (AnnotationsPanel.jsx) and the project's page of
// sets (AnnotationSetsPage.jsx). Making or editing one, who sees it and who edits it, its color. They're "groups" in the code (annotations.js).
// `dark`: over an image, whatever the app's theme.
import { Fragment, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import styled, { css } from "styled-components";
import {
  Alert, Button, Classes, Colors, Dialog, DialogBody, DialogFooter, FormGroup, Icon, InputGroup, Intent, Menu, MenuDivider, MenuItem,
  PopoverNext, Radio, RadioGroup, Switch, TextArea,
} from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { Callout } from "../components/headings";
import { plural_number } from "../utils/plural";
import { LABEL_COLORS } from "../viewers/media/media";
import { annotationGroupQuery, from_set, group_name_problem, group_owner, is_narrower, normalize_group_name, other_annotators, person, SEEN_BY } from "./annotations";


export const color_styles = css`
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

// LABEL_COLORS', for screen readers
const COLOR_NAMES = ['Blue', 'Orange', 'Green', 'Pink', 'Violet', 'Sky', 'Yellow', 'Lime', 'Coral', 'Gray'];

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

// The dialog to render: `dialog`, or the last one while it closes. Kept there closed (`isOpen`), it gives the focus back to what opened it.
// `key`: another each time one opens, so that its fields start again
export const useKeptDialog = dialog => {
  const [kept, setKept] = useState({ dialog, key: 0 });
  if (dialog && dialog !== kept.dialog) setKept({ dialog, key: kept.key + 1 });
  return { dialog: kept.dialog, key: kept.key, isOpen: !!dialog };
};

const run_copies = 'Runs and collections that used its regions keep their copy.';

// Who sees a set and who edits its annotations: whoever may change it does, in a menu. `onShare(group, {visibility} or {editors})`,
// `onSettings(group)`: its dialog, for sets that are made. `text`: the button's
export const SharingMenu = ({ group, project, dark, text, onShare, onSettings }) => {
  const owner = group.project ?? project;
  const choice = (title, text, chosen, fields, props) => <MenuItem
    multiline text={text} icon={chosen ? 'tick' : 'blank'} aria-label={`${title}: ${text}`} aria-current={chosen || undefined}
    onClick={() => !chosen && onShare(group, fields)} {...props}
  />;
  return <PopoverNext placement="bottom-start" popoverClassName={dark ? Classes.DARK : undefined} content={<Menu aria-label={`Who sees and edits ${group.name}`} style={{ maxWidth: 320 }}>
      <MenuDivider title="Who sees it"/>
      {SEEN_BY.filter(({ visibility }) => visibility !== 'personal' || group.mine).map(({ visibility, icon, label }) => <Fragment key={visibility}>
        {choice('Who sees it', label(owner), group.visibility === visibility, { visibility }, { labelElement: <Icon icon={icon}/> })}
      </Fragment>)}
      <MenuDivider title="Who can edit its annotations"/>
      {choice('Who can edit its annotations', group.mine ? 'Only me' : `Only ${group_owner(group)}`, group.editors !== 'everyone', { editors: 'creator' })}
      {choice('Who can edit its annotations', 'Everyone who sees it', group.editors === 'everyone', { editors: 'everyone' }, { disabled: group.visibility === 'personal' })}
      {!!onSettings && <>
        <MenuDivider/>
        <MenuItem icon="cog" text="Rename, describe, archive…" onClick={() => onSettings(group)}/>
      </>}
      <li className={Classes.TEXT_MUTED} style={{ padding: '6px 7px 2px', fontSize: 12 }}>{run_copies}</li>
    </Menu>}>
      <Button size="small" variant="minimal" endIcon="caret-down" title="Change who sees it and who edits it" style={{ fontSize: 12, padding: '0 4px', whiteSpace: 'normal', textAlign: 'left', lineHeight: 1.35 }} text={text}/>
  </PopoverNext>;
};

// Restricting who sees a set that others annotated in
const NarrowingNote = ({ group, visibility, project }) => {
  const others = other_annotators(group);
  const count = others.reduce((n, a) => n + a.count, 0);
  const names = others.slice(0, 3).map(a => person(a.user) ?? 'someone who left');
  return <>
    <p>{others.length > 3 ? `${names.join(', ')} and ${others.length - 3} more` : names.join(' and ')} made {plural_number(count, 'annotation')} in {group.name}. {visibility === 'personal'
      ? "They won't see it anymore, nor their regions in it."
      : `The set, and their regions, will only be seen from ${project} and the projects under it.`}</p>
    <p style={{ marginBottom: 0 }}>{run_copies}</p>
  </>;
};

// `onConfirm()`: they were told
export const NarrowAlert = ({ isOpen = true, group, fields, project, dark, onClose, onClosed, onConfirm }) => {
  return <Alert
    isOpen={isOpen} onClosed={onClosed} className={dark ? Classes.DARK : undefined} icon="eye-off" intent={Intent.WARNING} canEscapeKeyCancel cancelButtonText="Cancel"
    confirmButtonText={fields.visibility === 'personal' ? 'Make it only mine' : `Only show it in ${project}`}
    onCancel={onClose} onConfirm={() => { onClose(); onConfirm(); }}
  >
    <NarrowingNote group={group} visibility={fields.visibility} project={project}/>
  </Alert>;
};

// A new set (name, description, who sees it and edits its annotations), or a set's settings (also archiving it): its creator's, or an admin's
// `group_info`: useAnnotationGroups'. `onCreated(group)`: it was made. For a name that's taken: `onBringBack(group)`, an archived set of theirs, and
// `onUse(group)`, with `use_text`, one they can edit
export const GroupDialog = ({ isOpen = true, onClosed, project, group_info, group = null, dark, onCreated, onBringBack, onUse, use_text, onClose }) => {
  const id = useId();
  const editing = !!group;
  const [name, setName] = useState(group?.name ?? '');
  const [description, setDescription] = useState(group?.description ?? '');
  const [color, setColor] = useState(group?.color ?? null);
  const [visibility, setVisibility] = useState(group?.visibility ?? 'everyone');
  const [editors, setEditors] = useState(group?.editors ?? 'creator');
  const [archived, setArchived] = useState(!!group?.archived);
  const [touched, setTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  // the set that has the name, when users can draw into it, or bring it back
  const [taken, setTaken] = useState(null);
  const name_input = useRef(null);
  const narrows = editing && is_narrower(visibility, group);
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
        if (visibility !== group.visibility) fields.visibility = visibility;
        if (editors !== group.editors && visibility !== 'personal') fields.editors = editors;
        if (archived !== !!group.archived) fields.archived = archived;
        if (Object.keys(fields).length) await group_info.update(group, fields);
      } else {
        const created = await group_info.create({ name: full_name, description, color: color ?? undefined, visibility, editors: visibility === 'personal' ? 'creator' : editors });
        onCreated?.(created);
      }
      onClose();
    } catch (err) {
      setError(errorMessage(err));
      // Save was disabled meanwhile, and lost the focus: Esc wouldn't close the dialog
      name_input.current?.focus();
      const has_it = err?.response?.status === 409 ? from_set(err.response.data?.set) : null;
      if (!editing && (has_it?.archived ? has_it.can_share : !!onUse && has_it?.can_edit)) setTaken(has_it);
    } finally {
      setSaving(false);
    }
  };

  const bringBack = async () => {
    setSaving(true);
    try {
      await onBringBack(taken);
      onClose();
    } catch (err) {
      setError(errorMessage(err));
      setSaving(false);
    }
  };

  return <Dialog isOpen={isOpen} onClose={onClose} onClosed={onClosed} title={editing ? `Set ${group.name}` : 'New set of annotations'} icon={editing ? 'cog' : 'new-object'} className={dark ? Classes.DARK : undefined} style={{ width: 520, maxWidth: 'calc(100vw - 32px)' }}>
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
            inputRef={name_input}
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
        <RadioGroup label="Who sees it" selectedValue={visibility} onChange={event => setVisibility(event.currentTarget.value)}>
          {SEEN_BY.filter(seen => seen.visibility !== 'personal' || !editing || group.mine).map(seen => <Radio key={seen.visibility} value={seen.visibility} label={seen.label(group?.project ?? project)}/>)}
        </RadioGroup>
        {narrows && <Callout intent={Intent.WARNING} icon="eye-off" compact style={{ marginBottom: 15 }}>
          {other_annotators(with_annotators).length > 0 ? <NarrowingNote group={with_annotators} visibility={visibility} project={project}/> : run_copies}
        </Callout>}
        <RadioGroup label="Who can edit its annotations" selectedValue={visibility === 'personal' || editors !== 'everyone' ? 'owner' : 'all'} disabled={visibility === 'personal'} onChange={event => setEditors(event.currentTarget.value === 'all' ? 'everyone' : 'creator')}>
          <Radio value="owner" label={!editing || group.mine ? 'Only me' : `Only ${group_owner(group)}`}/>
          <Radio value="all" label="Everyone who sees it"/>
        </RadioGroup>
        {editors === 'everyone' && visibility !== 'personal' && (!editing || group.mine) && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: -6 }}>The set stays yours: its name, its color and archiving it.</p>}
        {editing && <Switch checked={archived} onChange={event => setArchived(event.target.checked)} label="Archived: hidden from the lists and the set picker, its annotations stay readable"/>}
        {!!error && <Callout intent={Intent.DANGER} icon="error">
          {error}
          {!!taken && <div style={{ marginTop: 6 }}>{taken.archived
            ? <Button size="small" icon="unarchive" text="Bring it back, with its annotations" loading={saving} onClick={bringBack}/>
            : <Button size="small" icon="draw" text={`${use_text} ${taken.name}`} onClick={() => { onUse(taken); onClose(); }}/>}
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
