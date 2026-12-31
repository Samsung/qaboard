// Saving inputs as a new collection, or adding them to a collection (as its next version).
import { useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import styled from "styled-components";
import {
  Button, Classes, Dialog, DialogBody, DialogFooter, FormGroup, Icon, InputGroup, Intent, Menu, MenuItem,
  SegmentedControl, TextArea,
} from "@blueprintjs/core";

import { history } from "../routing/router";
import { errorMessage, http } from "../api/http";
import { toaster } from "../toaster";
import { match_query } from "../utils/runFilters";
import {
  normalize_name, name_problem, pretty_name, collection_path, collection_ref, fetchMemberIds, next_members, is_conflict,
  collection_search_text, conflict_data, members_words, plan_adding, changedRegionsQuery,
} from "./api";
import { useCollections, useCollectionActions } from "./hooks";
import { TileThumbnail } from "./InputGrid";
import { useImagesOrRegions } from "./ImagesOrRegions";
import { ref } from '../publicIds';
import { Callout } from "../components/headings";
import { NonIdealState } from "../components/states";
import { plural_number } from "../utils/plural";


const Strip = styled.div`
  display: flex;
  gap: 6px;
  align-items: center;
  margin-bottom: 16px;
  .qa-strip-thumb {
    width: 56px;
    height: 42px;
    flex: none;
    border-radius: 3px;
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(143, 153, 168, 0.15);
    font-size: 10px;
  }
  .qa-strip-thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .qa-strip-thumb .qa-input-placeholder {
    font-size: 0;
  }
`;

// The first inputs, and how many. `inputs`: those loaded, maybe fewer than `ids` (after "Select all matching")
export const InputsStrip = ({ project, inputs = [], ids }) => {
  const shown = inputs.slice(0, 6);
  const words = members_words(ids);
  return <Strip aria-label={words}>
    {shown.map((input, i) => <span key={`${input.member_key ?? input.id}-${i}`} className="qa-strip-thumb" title={input.path}><TileThumbnail project={project} input={input} about_folder={false}/></span>)}
    <span className={Classes.TEXT_MUTED} style={{ marginLeft: 4 }}>
      <strong style={{ color: 'var(--qa-text, inherit)' }}>{words}</strong>
      {ids.length > shown.length && shown.length > 0 && <>, {shown.length} shown</>}
    </span>
  </Strip>;
};

const Prefix = styled.span`
  display: inline-flex;
  align-items: center;
  /* the input's height: Blueprint positions the left element at the top */
  height: 30px;
  padding: 0 1px 0 10px;
  font-family: var(--qa-font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 13px;
  white-space: nowrap;
`;


// The ids to save, in order: `ids`, else those of `inputs`. `inputs`: [Input], the loaded ones, for the thumbnails:
// after "Select all matching", there may be fewer than ids (a selection doesn't need every Input loaded).
const ids_of = (ids, inputs) => ids ?? (inputs ?? []).map(i => i.id);

// "Added 2 regions of 1 image, replaced 1 region by its annotation as it is now". `plan`: plan_adding's
const added_notes = ({ added, replaces }) => {
  const words = [added.length > 0 && `added ${members_words(added)}`, replaces.length > 0 && `replaced ${plural_number(replaces.length, 'region')} by ${replaces.length === 1 ? 'its annotation as it is' : 'their annotations as they are'} now`].filter(Boolean).join(', ');
  return `${words[0].toUpperCase()}${words.slice(1)}`;
};
// The notes of a version that adds inputs: those users wrote, else how many were added, then where they came from
const notes_for_adding = (notes, initial_notes) => {
  const text = notes.trim();
  if (!text) return undefined;
  return text === initial_notes.trim() ? plan => `${added_notes(plan)}. ${text}` : text;
};

// Opens a collection from a toast. A link: middle and Ctrl/⌘ clicks open a tab, and when the app can't navigate (the
// click failed in the toaster's own React root), the browser still goes there
export const open_action = (project, collection) => {
  if (!collection?.id) return undefined;
  const path = collection_path(project, collection);
  return {
    text: 'Open collection',
    href: path,
    onClick: event => {
      if (event?.button > 0 || event?.metaKey || event?.ctrlKey || event?.shiftKey || event?.altKey) return;
      event?.preventDefault?.();
      history.push(path);
    },
  };
};

// `onSaved(collection)`. `notes`: the notes of version 1, prefilled (where the inputs came from), users can edit them
// Like milestones': personal first, shared by developers
const visibility_options = can_share => [
  { label: 'Only me', value: 'personal', icon: 'person' },
  { label: 'Everyone on the project', value: 'shared', icon: 'people', disabled: !can_share },
];

// `filters`: the Inputs page's, when `ids` come from it: people say whether they want the images or their regions (ImagesOrRegions.jsx)
export const SaveCollectionDialog = ({ project, ids: given_ids, inputs: given_inputs = [], notes: given_notes = '', filters, isOpen, onClose, onSaved }) => {
  const { ids, inputs, notes: initial_notes, choice, loading } = useImagesOrRegions({ project, ids: ids_of(given_ids, given_inputs), inputs: given_inputs, notes: given_notes, filters });
  const id = useId();
  const actions = useCollectionActions(project);
  const { list, refetch, can_share } = useCollections(project);
  const [visibility, setVisibility] = useState('personal');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  // null: as prefilled
  const [typed_notes, setNotes] = useState(null);
  const notes = typed_notes ?? initial_notes;
  const [touched, setTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [existing, setExisting] = useState(null);
  const [error, setError] = useState(null);
  const problem = name_problem(name);
  const normalized = normalize_name(name);
  const count = ids.length;

  const save = async event => {
    event.preventDefault();
    setTouched(true);
    if (problem || saving || loading) return;
    setSaving(true);
    setError(null);
    setExisting(null);
    try {
      const saved = await actions.create({ name: normalized, description, inputs: ids, notes: notes.trim() || undefined, shared: visibility === 'shared' });
      toaster.show({
        message: <>Saved <strong>{pretty_name(saved?.name ?? normalized)}</strong> with {members_words(ids)}</>,
        intent: Intent.SUCCESS, icon: 'folder-close', timeout: 8000,
        action: open_action(project, saved),
      });
      onSaved?.(saved);
      onClose();
    } catch (err) {
      if (is_conflict(err)) {
        // which one: the server says its id, the list may not know it yet
        const existing_id = conflict_data(err)?.id;
        const fresh = (await refetch().catch(() => null))?.data?.collections ?? list;
        const found = fresh.find(c => (existing_id !== undefined && c.id === existing_id) || (normalize_name(c.name) === normalized && !c.inherited));
        setExisting(found ?? (existing_id !== undefined ? { id: existing_id, name: normalized, latest_version: null } : { name: normalized }));
      } else {
        setError(err);
      }
    } finally {
      setSaving(false);
    }
  };

  const add_to_existing = async () => {
    setSaving(true);
    try {
      await addInputs({ actions, project, collection: existing, ids, notes: notes_for_adding(notes, initial_notes) });
      onSaved?.(existing);
      onClose();
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  return <Dialog isOpen={isOpen} onClose={onClose} title="Save as a collection" icon="folder-new" style={{ width: 560, maxWidth: 'calc(100vw - 32px)' }}>
    <form onSubmit={save}>
      <DialogBody>
        {choice}
        <InputsStrip project={project} inputs={inputs} ids={ids}/>
        <FormGroup
          label="Collection name"
          labelFor={`${id}-name`}
          intent={touched && problem ? Intent.DANGER : undefined}
          helperText={touched && problem ? problem : <>Belongs to <strong>{project}</strong> and its subprojects. Use “/” for groups, e.g. <code>night/hard-cases</code>.</>}
        >
          <InputGroup
            id={`${id}-name`}
            className={Classes.MONOSPACE_TEXT}
            leftElement={<Prefix className={Classes.TEXT_MUTED} title={`The project: elsewhere, it's ${project}:${normalized || 'name'}`}>{project}:</Prefix>}
            value={name}
            onChange={e => { setName(e.target.value); setExisting(null); }}
            onBlur={() => setTouched(!!name)}
            placeholder="night/hard-cases"
            intent={touched && problem ? Intent.DANGER : undefined}
            autoFocus
            maxLength={250}
          />
        </FormGroup>
        <FormGroup label="Description" labelFor={`${id}-description`} labelInfo="(optional)" helperText="What the inputs have in common, what the collection is for.">
          <TextArea id={`${id}-description`} fill rows={3} value={description} onChange={e => setDescription(e.target.value)} maxLength={20000}/>
        </FormGroup>
        <FormGroup label="Notes for version 1" labelFor={`${id}-notes`} labelInfo="(optional)" helperText="Shown with the version: how its inputs were chosen.">
          <TextArea id={`${id}-notes`} fill rows={2} value={notes} onChange={e => setNotes(e.target.value)} maxLength={20000}/>
        </FormGroup>
        <FormGroup
          label="Who sees it"
          helperText={visibility === 'shared'
            ? "Everyone on the project, in lists and in their batches. Developers can change it."
            : <>Only you, in your lists and your batches. Share it later from its page{can_share === false ? ': developers of the project can' : ''}.</>}
        >
          <SegmentedControl options={visibility_options(can_share)} value={visibility} onValueChange={setVisibility} size="small" aria-label="Who sees it"/>
        </FormGroup>
        {!!existing && <Callout intent={Intent.WARNING} icon="duplicate" title={`${pretty_name(existing.name)} already exists`}>
          {/* no id: someone else's personal collection, that the server doesn't show */}
          <p>{existing.id ? 'Pick another name, or use the existing collection.' : 'Pick another name: a collection you don\'t see has it.'}</p>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {existing.id && <Button icon="folder-open" text="Open it" onClick={() => { onClose(); history.push(collection_path(project, existing)); }}/>}
            {existing.id && <Button icon="add" intent={Intent.PRIMARY} text={`Add the ${members_words(ids)} to it`} loading={saving} onClick={add_to_existing}/>}
          </div>
        </Callout>}
        {!!error && <Callout intent={Intent.DANGER} icon="error">{errorMessage(error)}</Callout>}
      </DialogBody>
      <DialogFooter actions={<>
        <Button text="Cancel" onClick={onClose} style={{ whiteSpace: 'nowrap' }}/>
        <Button type="submit" intent={Intent.PRIMARY} icon="floppy-disk" text="Save collection" loading={saving} disabled={count === 0 || loading} style={{ whiteSpace: 'nowrap' }}/>
      </>}>
        <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>Saved as version 1: changes make new versions, older ones never change.</span>
      </DialogFooter>
    </form>
  </Dialog>;
};


// Adds inputs to a collection: its next version has its latest inputs, then these. A region that is already in it as it was before
// its annotation changed is replaced: a second one would test the old place too. Answers the saved collection.
// `notes`: text, or a function of what's added (plan_adding; prefilled notes say it)
// A 409 (someone saved meanwhile) is retried once on top of the new latest version: adding doesn't depend on what's there.
export const addInputs = async ({ actions, project, collection, ids, notes }) => {
  const attempt = async base_version => {
    const members = await fetchMemberIds(collection.id, base_version, { project });
    const changed = ids.some(id => id?.region?.annotation?.id) ? (await http.get(`/api/v1/collections/${ref(collection)}/changed-regions`, { params: { version: base_version, project } })).data : null;
    const plan = plan_adding(members, ids, changed);
    const inputs = next_members(members, { added: plan.added });
    if (plan.added.length === 0 && plan.replaces.length === 0) {
      toaster.show({ message: `All these are already in ${pretty_name(collection.name)}`, intent: Intent.PRIMARY, icon: 'info-sign', timeout: 4000 });
      return collection;
    }
    const text = typeof notes === 'function' ? notes(plan) : notes;
    const saved = await actions.save(collection, { inputs, base_version, notes: text || added_notes(plan), update_regions: plan.replaces.length > 0 ? plan.replaces : undefined });
    toaster.show({
      message: <>{added_notes(plan)}, in <strong>{pretty_name(collection.name)}</strong>: version {saved?.latest_version ?? base_version + 1}</>,
      intent: Intent.SUCCESS, icon: 'folder-close', timeout: 8000,
      action: open_action(project, collection),
    });
    return saved;
  };
  let latest = collection.latest_version;
  if (!latest) latest = (await http.get(`/api/v1/collections/${ref(collection)}`, { params: { project } })).data.latest_version;
  try {
    return await attempt(latest);
  } catch (error) {
    if (!is_conflict(error)) throw error;
    return attempt(conflict_data(error).latest_version ?? (await http.get(`/api/v1/collections/${ref(collection)}`, { params: { project } })).data.latest_version);
  }
};


// Picks a collection, then adds the inputs to it. `ids`, `inputs`, `notes`: like SaveCollectionDialog's
export const AddToCollectionDialog = ({ project, ids: given_ids, inputs: given_inputs = [], notes: given_notes = '', filters, isOpen, onClose, onSaved, initial }) => {
  const { ids, inputs, notes: initial_notes, choice, loading } = useImagesOrRegions({ project, ids: ids_of(given_ids, given_inputs), inputs: given_inputs, notes: given_notes, filters });
  const id = useId();
  const actions = useCollectionActions(project);
  const { list, isPending, error: list_error } = useCollections(project);
  const [search, setSearch] = useState('');
  const [picked_id, setPicked] = useState(initial ?? null);
  // null: as prefilled
  const [typed_notes, setNotes] = useState(null);
  const notes = typed_notes ?? initial_notes;
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const count = ids.length;
  const matcher = match_query(search);
  // collections of ancestor projects can be written only by their own developers: the server says
  // those the user can save versions of: shared ones for developers, their own personal ones
  const candidates = list.filter(c => !c.archived && c.can_edit !== false && matcher(collection_search_text(c)))
    .sort((a, b) => Number(!!b.favorite) - Number(!!a.favorite) || a.name.localeCompare(b.name));
  const picked = list.find(c => c.id === picked_id);
  const members = useQuery({
    queryKey: ['collection-member-ids', picked?.id, picked?.latest_version],
    queryFn: () => fetchMemberIds(picked.id, picked.latest_version, { project }),
    enabled: !!picked,
    staleTime: 60 * 1000,
  });
  // the regions that changed since they were saved: when regions are added
  const with_regions = ids.some(member => member?.region?.annotation?.id);
  const changed = useQuery({ ...changedRegionsQuery(picked?.id, picked?.latest_version, project), enabled: !!picked && with_regions });
  const checking = members.isPending || (with_regions && changed.isPending);
  const plan = members.data && !checking ? plan_adding(members.data, ids, changed.data) : null;
  const nothing_new = !!plan && plan.added.length === 0 && plan.replaces.length === 0;

  const add = async event => {
    event.preventDefault();
    if (!picked || loading) return;
    setSaving(true);
    setError(null);
    try {
      await addInputs({ actions, project, collection: picked, ids, notes: notes_for_adding(notes, initial_notes) });
      onSaved?.();
      onClose();
    } catch (err) {
      setError(err);
    } finally {
      setSaving(false);
    }
  };

  return <Dialog isOpen={isOpen} onClose={onClose} title="Add to a collection" icon="add-to-folder" style={{ width: 560, maxWidth: 'calc(100vw - 32px)' }}>
    <form onSubmit={add}>
      <DialogBody>
        {choice}
        <InputsStrip project={project} inputs={inputs} ids={ids}/>
        <FormGroup label="Collection" labelFor={`${id}-search`}>
          <InputGroup
            id={`${id}-search`}
            leftIcon="search"
            placeholder={`Search ${list.length} collection${list.length === 1 ? '' : 's'}`}
            value={search}
            onChange={e => setSearch(e.target.value)}
            autoFocus
            aria-controls={`${id}-list`}
          />
        </FormGroup>
        <div style={{ maxHeight: 240, overflowY: 'auto', marginTop: -8, marginBottom: 16, border: '1px solid rgba(143, 153, 168, 0.3)', borderRadius: 3 }}>
          {isPending && <Menu><MenuItem disabled text={<span className={Classes.SKELETON}>Loading the collections</span>}/></Menu>}
          {list_error && <Callout intent={Intent.DANGER}>Could not load the collections: {errorMessage(list_error)}</Callout>}
          {!isPending && !list_error && candidates.length === 0 && <NonIdealState icon="folder-close" description={list.length === 0 ? 'No collections yet: save these inputs as a new one.' : <>No collection matches “{search}”</>} layout="horizontal"/>}
          {candidates.length > 0 && <Menu id={`${id}-list`} role="listbox" aria-label="Collections">
            {candidates.map(c => <MenuItem
              key={c.id}
              roleStructure="listoption"
              selected={c.id === picked_id}
              icon={c.favorite ? <Icon icon="heart" color="#cd4246"/> : 'folder-close'}
              text={<span className={Classes.MONOSPACE_TEXT}>{collection_ref(c)}</span>}
              label={`@${c.latest_version} · ${members_words(c)}`}
              onClick={() => setPicked(c.id)}
              shouldDismissPopover={false}
            />)}
          </Menu>}
        </div>
        {!!picked && <FormGroup label="Notes for the new version" labelFor={`${id}-notes`} labelInfo="(optional)">
          <TextArea id={`${id}-notes`} fill rows={2} value={notes} onChange={e => setNotes(e.target.value)} placeholder={plan && !nothing_new ? added_notes(plan) : `Added ${members_words(ids)}`} maxLength={20000}/>
        </FormGroup>}
        {!!picked && <p aria-live="polite" style={{ marginBottom: 4 }}>
          {checking ? <span className={Classes.TEXT_MUTED}>Checking which are already in it…</span>
            : !plan ? <span className={Classes.TEXT_MUTED}>Those already in it won't be added twice.</span>
            : nothing_new ? <strong>{count === 1 ? 'It is already in it' : `All ${count.toLocaleString('en')} are already in it`}: nothing to add.</strong>
            : <>
                <strong>{plan.already > 0 ? `${plan.already.toLocaleString('en')} already in it, ` : ''}{plan.added.length > 0 || plan.replaces.length === 0 ? `${plan.added.length.toLocaleString('en')} will be added` : ''}</strong>
                {plan.replaces.length > 0 && <>{plan.added.length > 0 && <>, </>}<strong>{plan.replaces.length.toLocaleString('en')} replaced</strong>: {plan.replaces.length === 1 ? 'it is in it as it was before its annotation changed' : 'they are in it as they were before their annotations changed'}</>}.
              </>}
        </p>}
        {!!picked && <p className={Classes.TEXT_MUTED}>
          Saves <strong>{pretty_name(picked.name)}@{picked.latest_version + 1}</strong>: its {members.data ? members_words(members.data) : ''}, then the new ones. @{picked.latest_version} doesn't change.
        </p>}
        {!!error && <Callout intent={Intent.DANGER} icon="error">{errorMessage(error)}</Callout>}
      </DialogBody>
      <DialogFooter actions={<>
        <Button text="Cancel" onClick={onClose}/>
        <Button type="submit" intent={Intent.PRIMARY} icon="add" text={picked ? `Save version ${picked.latest_version + 1}` : 'Add'} disabled={!picked || nothing_new || loading} loading={saving}/>
      </>}/>
    </form>
  </Dialog>;
};
