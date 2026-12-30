// What to do with the regions ticked in the Annotations panel, on any image (picked.js): save them as a collection, add them to
// one, copy them to one's set, change their labels, delete them. Each is one thing to undo.
import { useId, useState } from "react";
import { Button, Classes, Dialog, DialogBody, DialogFooter, FormGroup, Intent, SegmentedControl, Tag, TagInput } from "@blueprintjs/core";

import { SaveCollectionDialog, AddToCollectionDialog } from "./CollectionDialogs";
import { members_words } from "./api";
import { clean_labels } from "./annotations";
import { crop_member, relabel } from "./picked";
import { plural_number } from "../utils/plural";

// "a.png and 2 others"
const images_of = picked => {
  const paths = [...new Set(picked.map(pick => pick.input.path ?? 'an input'))];
  return paths.length === 1 ? paths[0] : `${paths[0]} and ${plural_number(paths.length - 1, 'other')}`;
};

// `editor`: the viewer's (useAnnotationEditor), to change the regions: without it, on a page, only collections
export const PickedRegions = ({ project, ticks, editor, set_name, style }) => {
  const [dialog, setDialog] = useState(null);
  const { picked, clear } = ticks;
  if (picked.length === 0) return null;
  const chosen = picked.map(pick => crop_member(pick.input, pick.annotation, pick.frame)).filter(Boolean);
  const ids = chosen.map(c => c.member), inputs = chosen.map(c => c.input);
  const names = [...new Set(picked.map(pick => pick.set_name ?? set_name?.(pick.annotation)).filter(Boolean))];
  const notes = `Regions of ${images_of(picked)}, from the annotations of ${names.join(', ') || 'QA-Board'}`;
  const close = () => setDialog(null);
  const mine = editor ? picked.filter(editor.can_change) : [];
  // copies: of those that aren't in the set already
  const to_copy = editor?.draw_group ? picked.filter(pick => pick.annotation.group !== editor.draw_group.id) : [];
  const run = task => { close(); task(); };
  return <div className="qa-crop-actions" role="group" aria-label="Ticked regions" style={style}>
    <strong aria-live="polite">{members_words(ids.length ? ids : picked.map(pick => ({ input: pick.input.id, region: {} })))} ticked</strong>
    <Button size="small" variant="minimal" text="Clear" onClick={clear}/>
    <span style={editor ? { flexBasis: '100%', height: 0 } : { flex: 1 }}/>
    <Button size="small" icon="folder-new" text="Save as collection" disabled={ids.length === 0} onClick={() => setDialog('save')}/>
    <Button size="small" icon="add-to-folder" text="Add to collection…" disabled={ids.length === 0} onClick={() => setDialog('add')}/>
    {to_copy.length > 0 && <Button size="small" icon="duplicate" text={`Copy to ${editor.draw_group.name}`} title={to_copy.length < picked.length ? `${to_copy.length} of them: the others are in it` : undefined} onClick={() => run(() => editor.copyMany(to_copy))}/>}
    {mine.length > 0 && <>
      <Button size="small" icon="tag" text="Labels…" onClick={() => setDialog('labels')}/>
      <Button size="small" icon="trash" intent={Intent.DANGER} variant="outlined" text={mine.length < picked.length ? `Delete ${mine.length}` : 'Delete'} title={mine.length < picked.length ? `You can't change the other ${picked.length - mine.length}` : undefined} onClick={() => run(() => editor.removeMany(mine))}/>
    </>}
    {dialog === 'save' && <SaveCollectionDialog project={project} ids={ids} inputs={inputs} notes={notes} isOpen onClose={close} onSaved={clear}/>}
    {dialog === 'add' && <AddToCollectionDialog project={project} ids={ids} inputs={inputs} notes={notes} isOpen onClose={close} onSaved={clear}/>}
    {dialog === 'labels' && <LabelsDialog picks={mine} others={picked.length - mine.length} onClose={close} known={editor.label_keys.keys} onSave={labels_of => run(() => editor.relabelMany(mine, labels_of))}/>}
  </div>;
};

// The labels of the ticked regions: replaced, which is what people do most (as a key 1-9 does), or some added and some removed.
// `known`: the labels at hand. `onSave(labels_of)`: labels => the new ones
const LabelsDialog = ({ picks, others, known = [], onSave, onClose }) => {
  const [replaces, setReplaces] = useState(true);
  const id = useId();
  const [removed, setRemoved] = useState([]);
  const [added, setAdded] = useState([]);
  const [text, setText] = useState('');
  const counts = new Map();
  for (const { annotation } of picks) for (const label of annotation.labels) counts.set(label, (counts.get(label) ?? 0) + 1);
  const toggle = label => setRemoved(removed.includes(label) ? removed.filter(l => l !== label) : [...removed, label]);
  const to_add = clean_labels([...added, ...text.split(',')]);
  const suggested = clean_labels([...known, ...counts.keys()]).filter(label => !added.includes(label));
  return <Dialog isOpen onClose={onClose} className={Classes.DARK} title={`Labels of ${plural_number(picks.length, 'region')}`} icon="tag" style={{ width: 460, maxWidth: 'calc(100vw - 32px)' }}>
    <form onSubmit={event => { event.preventDefault(); onSave(replaces ? () => to_add : labels => relabel(labels, { added: to_add, removed })); }}>
      <DialogBody>
        {others > 0 && <p className={Classes.TEXT_MUTED}>You can't change the other {others.toLocaleString('en')}.</p>}
        <SegmentedControl
          size="small" value={replaces ? 'replace' : 'add'} onValueChange={value => setReplaces(value === 'replace')} style={{ marginBottom: 12 }}
          options={[{ value: 'replace', label: 'Replace their labels' }, { value: 'add', label: 'Add or remove some' }]}
        />
        {!replaces && counts.size > 0 && <FormGroup label="Remove" helperText="Click the labels to remove.">
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {[...counts].sort((a, b) => b[1] - a[1]).map(([label, count]) => <Tag
              key={label} interactive minimal={!removed.includes(label)} intent={removed.includes(label) ? Intent.DANGER : undefined} aria-pressed={removed.includes(label)}
              icon={removed.includes(label) ? 'cross' : undefined} onClick={() => toggle(label)}
            >{label} {count}</Tag>)}
          </div>
        </FormGroup>}
        <FormGroup label={replaces ? 'Label them all' : 'Add to all of them'} labelFor={`${id}-add`}>
          <TagInput
            values={added} onChange={values => setAdded(clean_labels(values))} inputValue={text} onInputChange={event => setText(event.target.value)}
            separator={/[,\n\r]/} addOnBlur placeholder="e.g. car" fill tagProps={{ minimal: true }} inputProps={{ id: `${id}-add`, autoFocus: true }}
          />
          {suggested.length > 0 && <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 6 }} role="group" aria-label="Labels at hand">
            {suggested.map(label => <Tag key={label} interactive minimal icon="plus" onClick={() => setAdded(clean_labels([...added, label]))}>{label}</Tag>)}
          </div>}
        </FormGroup>
      </DialogBody>
      <DialogFooter actions={<>
        <Button text="Cancel" onClick={onClose}/>
        <Button type="submit" intent={Intent.PRIMARY} icon="tag" text="Change the labels" disabled={to_add.length === 0 && (replaces || removed.length === 0)}/>
      </>}/>
    </form>
  </Dialog>;
};
