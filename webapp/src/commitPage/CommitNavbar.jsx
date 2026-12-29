import { useRef, useState } from "react";

import {
  Alert,
  Classes,
  Intent,
  Menu,
  MenuItem,
  MenuDivider,
  Tag,
  Button,
  InputGroup,
  Dialog,
  DialogBody,
  DialogFooter,
  Tooltip,
  PopoverNext,
  Switch,
} from "@blueprintjs/core";
import { MultiSelect } from "@blueprintjs/select";

import { SelectBatchesNav } from "../components/tuning/SelectBatches";
import { removeReference } from "./AddReference";
import { CommitId, CopyCommitItems } from "../components/CommitId";
import { SideLabel, milestone_label_hint, reference_hint } from "../components/SideLabel";
import { CommitMilestoneButton, CommitMilestoneMenuItem } from "../milestones/CommitMilestone"
import { milestone_name, milestones_of } from "../milestones/api"
import { useMilestones } from "../milestones/hooks"

import { pretty_label } from "../utils/batchName";
import { is_placeholder_commit, placeholder_hint, placeholder_title } from "../utils/commits";
import { http, errorMessage, isArtifactsError } from "../api/http";
import { useRefreshCommit } from "../hooks/commits";
import { useUrlText } from "../hooks/useUrlText";
import { useUser } from "../hooks/server";
import { is_default_name, switch_new_and_reference } from "../comparison/references";
import { updateSelected } from "../routing/selection";
import { LoginMenuItem } from "../components/authentication/login";
import { useBatchSituation } from "../batches/batchSituation";
import { BatchesUnavailableDialog } from "../batches/BatchesUnavailable";
import { blocked_summary } from "../batches/batchSituation";
import { redo_local_note } from "../components/LocalChanges/localChanges";
import { toaster } from "../toaster"
import { history } from "../routing/router"
import { target_audit_location } from "../projectAdmin/api"
import { track } from "../telemetry/analytics"
import { CopyFolderMenuItems } from "../components/logs/DirectoryActions"
import { changeWithUndo } from "../routing/selectionUndo"
import { ResultsPick, add_batch, batches_shown, focus_after_menu, usePickerFromMenu, usePickerRow } from "./HeaderPickers"
import { ref } from '../publicIds';
import { Callout } from "../components/headings";
import { RanOnTags } from "../inputs/RanOn";


// error: why we could not load the commit, e.g. "404 ..."
const CommitMessage = ({ commit, error, style: extra_style }) => {
  const user = useUser();
  const style = { whiteSpace: 'nowrap', textOverflow: 'ellipsis', overflow: 'hidden', ...extra_style }
  // runs outside git: whose runs they are (normalize_commit), and what that means
  if (is_placeholder_commit(commit?.id))
    return <span style={style} title={placeholder_hint}>{placeholder_title(commit.id)}</span>
  if (!commit?.message) {
    if (error)
      return <span className={Classes.TEXT_MUTED} style={style}>{error.startsWith('404') ? "Could not find this commit" : !user.is_logged && /^40[13]\b/.test(error) ? "Sign in to see this commit" : "Could not load this commit"}</span>
    return <span className={Classes.SKELETON} style={style} aria-busy="true">Loading the commit's message…</span>
  }
  return <span style={style} title={commit.message}>
    {commit.message}
  </span>
}

// How the header fits the content area (it's a container, see AppNavbar): the left side shrinks and truncates,
// then labels that have an icon or a tooltip hide, then the filter and the batch selector get narrower.
// (Container queries style the container's descendants only: the variables are set on the groups.)
// useCommit gives errors as strings like "404 ..."
const commit_error_text = error => typeof error === 'string' ? error : errorMessage(error)

const runs = n => `${n} run${n === 1 ? '' : 's'}`
const nb_runs = batch => Object.keys(batch?.outputs ?? {}).length


// What the batch actions ask users to confirm
const confirmations = {
  'redo-all': {
    icon: 'redo', intent: Intent.WARNING, confirm: 'Redo runs',
    title: ({ n, label, filter }) => `Redo the ${runs(n)} of ${label}${filter ? ' that match the filter' : ''}?`,
    body: () => "Their current results are replaced when they start.",
  },
  'delete-failed': {
    icon: 'trash', intent: Intent.DANGER, confirm: 'Delete runs',
    title: ({ n, label, soft }) => `Delete ${soft ? 'the files of ' : ''}the ${n} failed run${n === 1 ? '' : 's'} of ${label}?`,
  },
  'delete-all': {
    icon: 'trash', intent: Intent.DANGER, confirm: 'Delete runs',
    title: ({ n, label, soft }) => soft ? `Delete the files of all the ${runs(n)} of ${label}?` : `Delete all the ${runs(n)} of ${label}?`,
  },
}


// The "new" or "reference" commit we compare: which commit, batch and filter.
// same_as_new: the reference shows the same results as the new commit, there is nothing to compare
// references: for the reference, all those users selected (see useComparison), we show one at a time
// side: what we compare, from useComparison().compared: its label, color, milestone...
// slot: what's before the name (the swap button, the radio of the reference compared), context: what we say about
// the commit instead of its message, who: its author and date, shows_id: its id and branch, extra: more actions at the end of the row (on new's: the
// page's link and refresh),
// handle: to drag the row by its name,
// onCopy: adds the same results to the references, to change their batch or filter
// onMove(by), canMove(by): moves the row, with several references
// new_label, reference_label: what the page calls the two results swapped
// badge: after the name (e.g. "base"), match: after the batch (how the new runs found their run in this one)
const CommitNavbar = ({ update, commit, batch, filter, project, selected, type, same_as_new = false, references, side, slot, context, who, shows_id = true, extra, handle, badge, match, onCopy, onMove, canMove, new_label = 'new', reference_label = 'the reference' }) => {
  const refreshCommit = useRefreshCommit();
  const [waiting, setWaiting] = useState(false);
  const is_logged = useUser().is_logged;
  // in the commit page's header: the row's picker (HeaderPickers.jsx), also opened from the ⋯ menu on phones
  const picker_row = usePickerRow();
  const menu_picker = usePickerFromMenu();
  const menu_button = useRef(null);
  // "Rename on this page…": the name's field opens once the menu has closed, else the menu takes the focus back
  const rename_after_close = useRef(false);
  const label_cell = useRef(null);
  const [soft_delete, setSoftDelete] = useState(false);
  // whether anything can redo the batch's runs from here: if not, the menu says why instead
  const side_project_key = `${type}_project`;
  const side_project = selected[side_project_key] ?? project;
  const redo_situation = useBatchSituation(side_project, { redo: true, commit });
  const cannot_redo = redo_situation.blocked;
  const milestones = useMilestones(project);
  // what users called the results, if they did: milestones are called by their name, also instead of "ref 2"
  // a variable, not a template literal as the key below: the React Compiler doesn't compile those
  const label_key = `label_${type}`;
  const raw_label = selected[label_key] ?? '';
  // ("ref 2" isn't a name: we call it by why it's there)
  const own_label = is_default_name(raw_label) ? '' : raw_label;
  // the batch action users need to confirm: 'redo-all', 'delete-failed' or 'delete-all'
  const [confirming, setConfirming] = useState(null);
  const [show_rename_dialog, setShowRenameDialog] = useState(false);
  const [show_move_dialog, setShowMoveDialog] = useState(false);
  const [show_delete_batches_dialog, setShowDeleteBatchesDialog] = useState(false);
  const [show_delete_batches_query, setShowDeleteBatchesQuery] = useState('');
  const [show_delete_batches_values, setShowDeleteBatchesValues] = useState([]);
  const [dst_batch_label, setDstBatchLabel] = useState('');
  const [show_project_dialog, setShowProjectDialog] = useState(false);
  const [project_input, setProjectInput] = useState('');
  const [files_delete_filter, setFilesDeleteFilter] = useState(null);
  const [show_redo_why, setShowRedoWhy] = useState(false);

  const project_attr = `${type}_project`
  const commit_attr = `${type}_commit_id`
  const batch_attr = `selected_batch_${type}`
  const filter_attr = `filter_batch_${type}`
  const other_type = type === 'new' ? 'ref' : 'new';
  const batch_filter = selected[`filter_batch_${type}`]
  const [filter_text, onFilterChange] = useUrlText(filter, update(`filter_batch_${type}`))

  const refresh = () => {
    if (commit?.id) refreshCommit(selected[project_attr] ?? project, commit.id)
  }

  // Calls the API about the batch, then refreshes the commit
  const batchAction = (request, { requested, done, error_refresh = false, onDone }) => {
    const key = `batch-action-${type}`
    setWaiting(true)
    toaster.show({message: requested, icon: 'time'}, key);
    return request()
      .then(response => {
        setWaiting(false)
        toaster.show({message: done, intent: Intent.SUCCESS}, key);
        // e.g. files were kept, because other runs' files are in the same folder
        if (response?.data?.warning) toaster.show({message: response.data.warning, intent: Intent.WARNING, timeout: 15000})
        refresh()
        onDone?.()
      })
      .catch(error => {
        setWaiting(false)
        toaster.show({message: errorMessage(error), intent: Intent.DANGER}, key);
        if (error_refresh) refresh()
      });
  }

  const renameBatch = () => {
    const label = dst_batch_label
    setShowRenameDialog(false)
    batchAction(() => http.post(`/api/v1/batch/rename/`, {id: ref(batch), label}), {
      requested: `Renaming ${batch.label}…`,
      done: `Renamed ${batch.label} to ${label}`,
    })
  }

  const moveBatch = () => {
    const label = dst_batch_label
    setShowMoveDialog(false)
    batchAction(() => http.post(`/api/v1/batch/move/`, {id: ref(batch), label, filter: batch_filter}), {
      requested: `Moving the runs of ${batch.label}…`,
      done: `Moved the runs of ${batch.label} to ${label}`,
    })
  }

  // Redo the batch's runs, or those matching the filter. QA-Board starts them with a single `qa batch`.
  const redo = ({ only_failed = false, only_deleted = false } = {}) => {
    const output_ids = batch_filter ? (batch.filtered?.outputs ?? []) : undefined
    const show_logs = { text: "Show the logs", onClick: () => updateSelected({ selected_views: 'logs' }) }
    const key = `redo-${type}`
    setWaiting(true)
    toaster.show({message: `Starting the runs of ${pretty_label(batch)} again…`, icon: 'time'}, key);
    http.post(`/api/v1/batch/redo/`, {id: ref(batch), only_failed, only_deleted, output_ids})
      .then(({ data }) => {
        setWaiting(false)
        const runs = data?.submission?.runs
        track('batch_start', { kind: 'redo', commit_id: commit?.id, n_runs: typeof runs === 'number' ? runs : undefined }, { project_id: project })
        toaster.show({message: `Redoing ${runs ?? 'the'} run${runs === 1 ? '' : 's'} of ${pretty_label(batch)}`, intent: Intent.SUCCESS, action: show_logs}, key);
        // e.g. only the source files of the artifacts could be restored
        if (data?.warning) toaster.show({message: data.warning, intent: Intent.WARNING, timeout: 15000});
        refresh()
        setTimeout(refresh,  5*1000)
        setTimeout(refresh, 10*1000)
      })
      .catch(error => {
        setWaiting(false)
        // 409: the artifacts are missing, maybe being recreated by the CI
        toaster.show({message: errorMessage(error), intent: isArtifactsError(error) ? Intent.WARNING : Intent.DANGER, timeout: isArtifactsError(error) ? 15000 : undefined, action: error.response?.data?.submission ? show_logs : undefined}, key);
        refresh()
      });
  }

  const deleteBatch = ({ only_failed = false } = {}) => {
    const what = `${only_failed ? 'the failed runs' : 'all the runs'} of ${pretty_label(batch)}`
    const files = soft_delete ? 'the files of ' : ''
    return batchAction(() => http.delete(`/api/v1/batch/${ref(batch)}/`, {
      params: {...(only_failed ? {only_failed} : {}), soft: soft_delete, filter: files_delete_filter},
    }), {
      requested: `Deleting ${files}${what}…`,
      done: `Deleted ${files}${what}`,
      error_refresh: true,
      onDone: () => {
        track('batch_delete', { files_only: soft_delete, only_failed, n_batches: 1 }, { project_id: project })
        update(`selected_batch_${type}`)('default')
      },
    })
  }

  const confirmAction = () => {
    const action = confirming
    setConfirming(null)
    if (action === 'redo-all') redo()
    else deleteBatch({ only_failed: action === 'delete-failed' })
  }

  const isDeleteBatchSelected = label => show_delete_batches_values.includes(label)

  const deleteBatches = () => {
    setWaiting(true)
    const requests = []
    for (const label of show_delete_batches_values) {
      const batch = commit.batches[label]
      if (batch === undefined)
        continue
      if (!soft_delete && milestones_of(milestones, {project: selected[project_attr] ?? project, commit: commit.id, batch: label}).length > 0) {
        toaster.show({message: `Kept ${pretty_label(batch)}: it is a milestone`, intent: Intent.WARNING});
        continue
      }
      requests.push(http.delete(`/api/v1/batch/${ref(batch)}/`, {
        params: {soft: soft_delete, filter: files_delete_filter}
      }))
    }
    const deleted = `${requests.length} batch${requests.length === 1 ? '' : 'es'}`
    if (requests.length > 0)
      toaster.show({message: `Deleting ${deleted}…`, icon: 'time'}, 'delete-batches');
    Promise.all(requests)
      .then(responses => {
        if (requests.length > 0) {
          toaster.show({message: `Deleted ${deleted}`, intent: Intent.SUCCESS}, 'delete-batches');
          for (const warning of new Set(responses.map(r => r?.data?.warning).filter(Boolean)))
            toaster.show({message: warning, intent: Intent.WARNING, timeout: 15000})
          track('batch_delete', { files_only: soft_delete, n_batches: requests.length }, { project_id: project })
        }
        refresh()
        // the selected batch was deleted
        if (isDeleteBatchSelected(selected[`selected_batch_${type}`])) {
          update(`selected_batch_${type}`)('default')
        }
      })
      .catch(error => {
        toaster.show({message: errorMessage(error), intent: Intent.DANGER}, 'delete-batches');
        refresh()
      })
      .finally(() => {
        setWaiting(false)
        setShowDeleteBatchesDialog(false)
      });
  }

  const renderBatchItem = (label, { modifiers, handleClick }) => {
    if (!modifiers.matchesPredicate)
      return null;
    return (
      <MenuItem
        active={modifiers.active}
        icon={isDeleteBatchSelected(label) ? "tick" : "blank"}
        key={label}
        onClick={handleClick}
        text={label}
        shouldDismissPopover={false}
      />
    );
  };
  const deselectDeleteBatch = index => setShowDeleteBatchesValues(values => values.filter((_, i) => i !== index))
  const handleDeleteBatchSelect = label => {
    if (!isDeleteBatchSelected(label))
      setShowDeleteBatchesValues(values => [...values, label])
    else
      deselectDeleteBatch(show_delete_batches_values.indexOf(label))
  };
  const handleDeleteBatchesPaste = labels => setShowDeleteBatchesValues(values => [...values, ...labels])


  // What the ⋯ menu does to the row only changes what the page shows (the URL): each change says so, with an Undo
  const row_name = type === 'new' ? 'New' : 'The reference'
  const changeProject = () => {
    const other = project_input.trim() || project
    setShowProjectDialog(false)
    changeWithUndo(() => updateSelected({ [commit_attr]: commit?.id ?? selected[commit_attr], [project_attr]: other }), `${row_name} shows the project ${other} now`)
  }

  // with several references, the next one is shown
  const removeSelection = () => references?.length > 1
    ? removeReference({ ...selected, references }, selected.ref_index, side?.label)
    : changeWithUndo(() => updateSelected({ [commit_attr]: '' }), 'Removed the reference', { icon: 'cross' })

  const copyToOtherType = () => changeWithUndo(() => {
    const other_commit_attr = `${other_type}_commit_id`
    const other_batch_attr = `selected_batch_${other_type}`
    const other_filter_attr = `filter_batch_${other_type}`
    const other_project_attr = `${other_type}_project`
    updateSelected({
      [other_commit_attr]: selected[commit_attr],
      [other_batch_attr]: selected[batch_attr],
      [other_filter_attr]: selected[filter_attr],
      [other_project_attr]: selected[project_attr],
    })
  }, type === 'new' ? 'The reference shows the same results as new now' : 'New shows the same results as the reference now')

  // names users gave follow their results, "new" and "ref" stay in their bars
  const switchSelection = () => changeWithUndo(() => updateSelected(switch_new_and_reference(selected)), `Swapped ${new_label} and ${reference_label}`)


  const is_milestone = milestones_of(milestones, {project: selected[project_attr] ?? project, commit: commit?.id, batch: batch?.label ?? 'default'}).length > 0
  // the row's results, to save them as a milestone
  const milestone_props = {
    project,
    project_shown: selected[project_attr],
    commit,
    batch,
    filter: batch_filter,
    runs: commit?.batches ? (batch_filter ? batch?.filtered?.outputs?.length : nb_runs(batch)) : undefined,
  };
  const has_selected_batch = !!commit?.batches && !!batch && Object.keys(commit.batches).includes(batch.label)
  // With a filter, we only redo the runs that match it
  const redo_counts = (batch_filter ? batch?.filtered : batch) ?? {}
  // runs that ran local changes run their commit without them when redone: the confirmation says so
  const redo_note = confirming === 'redo-all'
    ? redo_local_note((batch_filter ? (batch?.filtered?.outputs ?? []) : Object.keys(batch?.outputs ?? {})).map(id => batch?.outputs?.[id]).filter(Boolean))
    : null
  const error_text = commit?.error ? commit_error_text(commit.error) : ''
  const confirmation = confirmations[confirming]
  // "default of 6672aa8, release 1.0": with the row's name, when the commit's id isn't it already
  const short_id = commit?.id && !is_placeholder_commit(commit.id) ? commit.id.slice(0, 7) : null
  const row_label = side?.label && ![type, short_id].includes(side.label) ? `, ${side.label}` : ''
  const batch_of_commit = `${pretty_label(batch)}${short_id ? ` of ${short_id}${row_label}` : ''}`
  const confirmation_counts = {
    n: confirming === 'redo-all'
      ? (batch_filter ? batch?.filtered?.outputs?.length ?? 0 : nb_runs(batch))
      : (confirming === 'delete-failed' ? batch?.failed_outputs ?? 0 : nb_runs(batch)),
    // the rows' batches often have the same name
    label: batch ? batch_of_commit : '',
    filter: !!batch_filter,
    soft: soft_delete,
  }
  const filter_help = <ul>
    <li>Exclude: <code>-2X5</code></li>
    <li>Regular expressions: <code>2X5|GW1</code>, <code>.*</code></li>
    <li>Any property of the runs: path, batch, parameters (<code>key:value</code>), metadata, platform…</li>
    <li>Local runs: <code>changes:local</code> (with uncommitted changes), <code>changes:none</code> (without), <code>changes:unknown</code></li>
    <li>Redo and Move apply to the runs that match. Delete applies to the whole batch.</li>
  </ul>
  const project_shown = selected[project_attr] ?? project
  const other_project = !!selected[project_attr] && project !== selected[project_attr]
  // links in menus open in the app, ctrl/cmd/shift-click in a new tab or window, as links do
  const go = to => event => {
    if (event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    history.push(to);
  }
  const audit_location = has_selected_batch && batch.id !== undefined && batch.id !== null ? target_audit_location(project_shown, 'batch', ref(batch)) : null
  const committer_location = commit?.committer_name ? `/${project_shown}/committer/${commit.committer_name}` : null
  const is_delete = confirming === 'delete-failed' || confirming === 'delete-all'
  // a milestone's runs stay: only their files can be deleted
  const keeps_milestone = confirming === 'delete-all' && is_milestone
  // Delete files, keep metadata: asked in the delete dialogs, for each deletion
  const openDelete = action => {
    setSoftDelete(action === 'delete-all' && is_milestone)
    setFilesDeleteFilter(null)
    setConfirming(action)
  }
  const soft_delete_fields = ({ locked = false } = {}) => <>
    <Switch
      checked={soft_delete}
      disabled={locked}
      label="Delete files, keep metadata"
      onChange={() => setSoftDelete(!soft_delete)}
    />
    <p className={Classes.TEXT_MUTED} style={{ marginTop: -6 }}>Deletes the output files to free storage. The runs stay listed with their metrics, and can be redone later.</p>
    {soft_delete && <InputGroup
      placeholder="Only files matching (*.png, **/*.bin)"
      aria-label="Only delete files matching these patterns"
      leftIcon="filter"
      value={files_delete_filter ?? ''}
      intent={files_delete_filter ? Intent.PRIMARY : undefined}
      onChange={e => setFilesDeleteFilter(e.target.value)}
      style={{ marginBottom: 10 }}
    />}
  </>

  // The ⋯ menu: what to do with the row, its folders, what changes its batch, what deletes it. The dialogs are outside the menu: its
  // submenus close when the mouse leaves them.
  const more_menu = <Menu>
    <CommitMilestoneMenuItem className="qa-phones-only" {...milestone_props}/>
    <MenuItem icon="swap-vertical" text={`Swap ${new_label} and ${reference_label}`} onClick={switchSelection}/>
    <MenuItem icon={type === 'ref' ? 'chevron-up' : 'chevron-down'} text={type === 'ref' ? 'Show it as the new results too' : 'Compare with these results'} label={type === 'ref' ? 'replaces new' : 'replaces the reference'} onClick={copyToOtherType}/>
    {!!onCopy && <MenuItem icon="duplicate" text="Compare with a copy" label="to change its batch or filter" onClick={onCopy}/>}
    {!!picker_row && type === 'ref' && <MenuItem className="qa-phones-only" icon="plus" text="Add another reference…" onClick={() => menu_picker.open('add')}/>}
    <MenuItem icon="edit" text="Rename on this page…" label={type === 'ref' ? 'F2' : undefined} onClick={() => { rename_after_close.current = true; }}/>
    {!!onMove && <>
      <MenuItem icon="arrow-up" text="Move up" label="Alt ↑" disabled={!canMove(-1)} onClick={() => onMove(-1)}/>
      <MenuItem icon="arrow-down" text="Move down" label="Alt ↓" disabled={!canMove(1)} onClick={() => onMove(1)}/>
    </>}
    <MenuItem icon="git-repo" text="Show the commit in another project…" onClick={() => setShowProjectDialog(true)}/>
    {/* the page is about the new results: without them it has nothing to show */}
    {type === 'ref' && <MenuItem icon="cross" text="Remove from comparison" label={references?.length > 1 ? 'Del' : undefined} onClick={removeSelection}/>}
    <MenuDivider/>
    <CopyCommitItems commit={commit}/>
    {!!committer_location && <MenuItem icon="person" text={`Commits by ${commit.committer_name}`} href={committer_location} onClick={go(committer_location)}/>}
    {!!commit && <MenuItem icon="folder-open" text="Files">
      <MenuDivider title="The commit's artifacts"/>
      <CopyFolderMenuItems url={commit.artifacts_url} what="the commit's artifacts" text="Copy the directory"/>
      <MenuItem text="View in browser" rel="noopener noreferrer" target="_blank" href={commit.artifacts_url} icon="folder-shared-open"/>
      {has_selected_batch && <>
        <MenuDivider title={`The outputs of ${pretty_label(batch)}`}/>
        <CopyFolderMenuItems url={batch.batch_dir_url} what="the batch's outputs" text="Copy the directory"/>
        <MenuItem text="View in browser" rel="noopener noreferrer" target="_blank" href={batch.batch_dir_url} icon="folder-shared-open"/>
      </>}
    </MenuItem>}
    {has_selected_batch && <>
      <MenuItem icon="cog" text="Manage the batch">
        <MenuItem
          icon="edit"
          text={batch_filter ? "Rename the whole batch…" : "Rename the batch…"}
          disabled={waiting || !is_logged}
          onClick={() => setShowRenameDialog(true)}
        />
        <MenuItem
          icon="send-to-graph"
          text={batch_filter ? "Move the filtered runs to another batch…" : "Move runs to another batch…"}
          disabled={waiting || !is_logged}
          onClick={() => setShowMoveDialog(true)}
        />
        <MenuDivider/>
        {redo_counts.deleted_outputs > 0 && <MenuItem
          icon="redo"
          text={batch_filter ? "Redo filtered deleted runs" : "Redo deleted runs"}
          intent={Intent.WARNING}
          disabled={waiting || !is_logged || cannot_redo}
          onClick={() => redo({only_deleted: true})}
        />}
        {redo_counts.failed_outputs > 0 && <MenuItem
          icon="redo"
          text={batch_filter ? "Redo filtered failed runs" : "Redo failed runs"}
          intent={Intent.WARNING}
          disabled={waiting || !is_logged || cannot_redo}
          onClick={() => redo({only_failed: true})}
        />}
        <MenuItem
          icon="redo"
          text={batch_filter ? `Redo the ${runs(batch.filtered?.outputs?.length ?? 0)} that match the filter…` : "Redo all runs…"}
          intent={Intent.WARNING}
          disabled={waiting || !is_logged || cannot_redo || (!!batch_filter && !batch.filtered?.outputs?.length)}
          onClick={() => setConfirming('redo-all')}
        />
        {is_logged && cannot_redo && <MenuItem
          icon="info-sign"
          text="Why runs can't be redone…"
          htmlTitle={blocked_summary(redo_situation)}
          onClick={() => setShowRedoWhy(true)}
          data-testid="batches-unavailable-menu"
        />}
        {is_logged && !!audit_location && <>
          <MenuDivider/>
          {/* the project's audit log about this batch: for developers and owners, the page says so to the others */}
          <MenuItem
            text="Audit log of this batch"
            htmlTitle="Who started, redid, renamed, moved or deleted its runs"
            icon="history"
            href={audit_location}
            onClick={go(audit_location)}
          />
        </>}
      </MenuItem>
      <MenuItem icon="trash" text="Delete" intent={Intent.DANGER}>
        <MenuItem
          icon="trash"
          text="Delete failed runs…"
          intent={Intent.DANGER}
          disabled={waiting || !is_logged || !batch.failed_outputs}
          onClick={() => openDelete('delete-failed')}
        />
        <MenuItem
          icon={is_milestone ? "star" : "trash"}
          text="Delete all runs…"
          htmlTitle={is_milestone ? "This batch is a milestone: only its files can be deleted" : undefined}
          intent={Intent.DANGER}
          disabled={waiting || !is_logged}
          onClick={() => openDelete('delete-all')}
        />
        <MenuItem
          icon="trash"
          text="Delete multiple batches…"
          intent={Intent.DANGER}
          disabled={waiting || !is_logged}
          onClick={() => {
            setSoftDelete(false)
            setFilesDeleteFilter(null)
            setShowDeleteBatchesDialog(true)
          }}
        />
      </MenuItem>
    </>}
    {!is_logged && <><MenuDivider/><LoginMenuItem/></>}
  </Menu>

  return <>
    <span className="qa-row-slot">{slot}</span>
    <span className="qa-row-label" ref={label_cell} {...handle}>
      <SideLabel
        className="commit-header-side"
        color={side?.color.css}
        label={own_label}
        fallback={side?.default_label ?? type}
        id={side?.id}
        pending={side?.name_pending}
        onRename={label => updateSelected({ [label_key]: label })}
        tooltip={side?.milestone ? milestone_label_hint(milestone_name(side.milestone), own_label)
          : type === 'ref' && side?.commit?.id ? reference_hint({ ...side, batch: batch?.label }, side.label, project)
          : <span>
            {type === 'new' ? "New: the results you're looking at." : `What ${new_label} is compared with.`}
            {' '}Click to rename it{type === 'new' ? ', e.g. “ISP v2”' : ''}: viewers use its name.
          </span>}
      />
      {badge}
    </span>
    <span className="qa-row-context">
      {/* another project: its name is cut from the left, its end is what usually differs */}
      {other_project && <Tag minimal icon="git-repo" className="qa-project" title={`Results from the project ${selected[project_attr]}`}>
        <span className="qa-project-name"><bdi>{selected[project_attr]}</bdi></span>
      </Tag>}
      <ResultsPick>
        {context ?? <CommitMessage commit={commit} error={error_text} style={{ minWidth: 0, flex: '0 1 auto' }} />}
      </ResultsPick>
      {same_as_new && <Tooltip content={references?.length > 1 ? "Both rows show the same runs: nothing to compare. Compare with another reference (r), or pick another one" : "Both rows show the same runs: nothing to compare. Pick another reference"} targetProps={{style: {alignSelf: "center", flex: 'none'}}}>
        <Tag minimal intent={Intent.WARNING} icon="duplicate" style={{ marginLeft: '8px' }}>Same runs</Tag>
      </Tooltip>}
      {!!error_text && <Tooltip content={
        <span>
          <code>{error_text}</code>
          <br></br>
          {error_text.startsWith('40') && <strong>Check the commit is correct? Or the runs belong to a different project?</strong>}
          {error_text.startsWith('50') && <strong>This is a system error, contact QA-Board admins.</strong>}
        </span>
      } targetProps={{style: {alignSelf: "center", flex: 'none'}}}>
        <Tag minimal intent={Intent.DANGER} icon="error" style={{ marginLeft: '8px' }}>Error</Tag>
      </Tooltip>}
    </span>
    <span className="qa-row-who">{who}</span>
    <CommitId commit={shows_id ? commit : undefined}/>
    <span className="qa-row-batch">
      <SelectBatchesNav
        commit={commit}
        batch={batch}
        project={project}
        milestone_batches={milestones_of(milestones, {project: project_shown, commit: commit?.id}).map(m => m.batch || 'default')}
        onChange={update(`selected_batch_${type}`)}
        onAdd={add_batch(picker_row)}
        shown={batches_shown(picker_row)}
        compact
      />
      {match}
      <RanOnTags batch={batch} project={project}/>
    </span>
    <span className={`qa-row-filter ${filter_text ? 'is-filtering' : ''}`}>
      <InputGroup
        id={`filter-${type}-input`}
        size="small"
        value={filter_text}
        intent={filter_text ? 'primary' : 'default'}
        placeholder="Filter runs…"
        aria-label={type === 'ref' ? "Filter the reference's runs" : "Filter runs"}
        onChange={onFilterChange}
        type="text"
        leftIcon="filter"
        rightElement={<>
          {!!filter_text && !!batch?.filtered && <span
            className={`qa-filter-count ${batch.filtered.outputs?.length ? '' : 'is-none'}`}
            title={`${batch.filtered.outputs?.length ?? 0} of the ${nb_runs(batch)} runs match the filter`}
          >{batch.filtered.outputs?.length ?? 0} of {nb_runs(batch)}</span>}
          {!!filter_text && <Button size="small" variant="minimal" icon="cross" aria-label="Clear the filter" onClick={() => onFilterChange('')}/>}
          <Tooltip content={filter_help}>
            <Button size="small" variant="minimal" icon="help" className={`${Classes.TEXT_MUTED} qa-row-hover qa-filter-help`} aria-label="How to filter runs"/>
          </Tooltip>
        </>}
      />
    </span>
    <span className="qa-row-actions">
      {/* phones hide it: the row's batch needs the room (ComparisonHeader.jsx). The ⋯ menu has it there */}
      <span className="qa-row-milestone"><CommitMilestoneButton
        {...milestone_props}
        new_side={type === 'ref' ? {project: selected.new_project ?? project, commit: selected.new_commit_id, batch: selected.selected_batch_new, filter: selected.filter_batch_new} : undefined}
      /></span>
      <PopoverNext placement="bottom-end" content={more_menu} shouldReturnFocusOnClose={false} onClosed={node => {
        if (menu_picker.onClosed()) return;
        if (!rename_after_close.current) return focus_after_menu(node, menu_button.current);
        rename_after_close.current = false;
        label_cell.current?.querySelector('[role="button"]')?.click();
      }}>
        <Tooltip content="Swap, copy or remove the row, its files, the batch's actions" hoverOpenDelay={400}>
          <Button ref={menu_button} size="small" variant="minimal" icon="more" className={Classes.TEXT_MUTED} aria-label="Commit and batch actions"/>
        </Tooltip>
      </PopoverNext>
      {extra}
    </span>
    {/* the menu's dialogs, in portals */}
    <Dialog
      isOpen={show_project_dialog}
      onOpening={() => setProjectInput(project_shown ?? '')}
      onClose={() => setShowProjectDialog(false)}
      title="Show the commit in another project"
      icon="git-repo"
    >
      <DialogBody>
        <p>Projects of the same repository, or forks, share their commits. This only changes what you see.</p>
        <InputGroup
          autoFocus
          leftIcon="git-repo"
          aria-label="The project"
          placeholder="group/project"
          value={project_input}
          onChange={event => setProjectInput(event.target.value)}
          onKeyDown={event => event.key === 'Enter' && changeProject()}
        />
      </DialogBody>
      <DialogFooter actions={<>
        <Button onClick={() => setShowProjectDialog(false)}>Cancel</Button>
        <Button onClick={changeProject} intent={Intent.PRIMARY}>Show it</Button>
      </>}/>
    </Dialog>
    {has_selected_batch && <>
      <Dialog
        isOpen={show_rename_dialog}
        onOpening={() => setDstBatchLabel(batch.label)}
        onClose={() => setShowRenameDialog(false)}
        title={`Rename the ${batch_filter ? "whole " : ""}batch ${batch ? batch_of_commit : ""}`}
        icon="edit"
      >
        <DialogBody>
          <input
            value={dst_batch_label}
            onChange={event => setDstBatchLabel(event.target.value)}
            className={Classes.INPUT}
            aria-label="The batch's new name"
            style={{marginBottom: '15px'}}
          />
          <p>It changes for everyone. To call these results something else on this page only, click their name in the header.</p>
          <p>You won't be able to rename a batch with pending runs.</p>
        </DialogBody>
        <DialogFooter actions={<>
          <Button onClick={() => setShowRenameDialog(false)}>Close</Button>
          <Button onClick={renameBatch} intent={Intent.PRIMARY}>Rename</Button>
        </>}/>
      </Dialog>
      <Dialog
        isOpen={show_move_dialog}
        onOpening={() => setDstBatchLabel(batch.label)}
        onClose={() => setShowMoveDialog(false)}
        title={batch_filter ? "Move the filtered runs to another batch" : "Move runs to another batch"}
        icon="send-to-graph"
      >
        <DialogBody>
          <input
            value={dst_batch_label}
            onChange={event => setDstBatchLabel(event.target.value)}
            className={Classes.INPUT}
            aria-label="The destination batch"
            style={{marginBottom: '15px'}}
          />
          <p>The destination batch will be created if needed.</p>
        </DialogBody>
        <DialogFooter actions={<>
          <Button onClick={() => setShowMoveDialog(false)}>Close</Button>
          <Button onClick={moveBatch} intent={Intent.PRIMARY}>Move</Button>
        </>}/>
      </Dialog>
    </>}
    {show_redo_why && <BatchesUnavailableDialog situation={redo_situation} project={side_project} isOpen onClose={() => setShowRedoWhy(false)}/>}
    <Alert
      isOpen={confirming === 'redo-all'}
      icon="redo"
      intent={Intent.WARNING}
      cancelButtonText="Cancel"
      confirmButtonText="Redo runs"
      canEscapeKeyCancel
      onCancel={() => setConfirming(null)}
      onConfirm={confirmAction}
    >
      {confirming === 'redo-all' && <>
        <p><strong>{confirmation.title(confirmation_counts)}</strong></p>
        <p>{confirmation.body()}</p>
        {!!redo_note && <Callout intent={Intent.WARNING} compact>{redo_note} To run them with their changes, get their code with <code>qa restore &lt;run id&gt;</code>.</Callout>}
      </>}
    </Alert>
    <Dialog
      isOpen={is_delete}
      onClose={() => setConfirming(null)}
      title={soft_delete ? 'Delete files' : 'Delete runs'}
      icon="trash"
      role="alertdialog"
    >
      {is_delete && <>
        <DialogBody>
          <p><strong>{confirmation.title(confirmation_counts)}</strong></p>
          {soft_delete_fields({ locked: keeps_milestone })}
          {keeps_milestone && <Callout intent={Intent.PRIMARY} icon="star" compact style={{ marginBottom: 10 }}>This batch is a milestone: only its files can be deleted. To delete its runs, delete the milestone first.</Callout>}
          {soft_delete
            ? <p>Their metrics are kept. {!!files_delete_filter && <>Only the files matching <code>{files_delete_filter}</code> are deleted.</>}</p>
            : <p>Their output files and metrics will be deleted. This can't be undone.</p>}
          {!!batch_filter && <p>The filter doesn't apply: the whole batch is deleted.</p>}
        </DialogBody>
        <DialogFooter actions={<>
          <Button onClick={() => setConfirming(null)}>Cancel</Button>
          <Button intent={Intent.DANGER} icon="trash" onClick={confirmAction}>{soft_delete ? 'Delete files' : 'Delete runs'}</Button>
        </>}/>
      </>}
    </Dialog>
    <Dialog
      isOpen={show_delete_batches_dialog}
      onOpening={() => setShowDeleteBatchesValues([])}
      onClose={() => setShowDeleteBatchesDialog(false)}
      title="Delete all runs in multiple batches"
      icon="trash"
    >
      <DialogBody>
        <MultiSelect
          items={Object.keys(commit?.batches ?? {})}
          itemRenderer={renderBatchItem}
          tagRenderer={label => label}
          query={show_delete_batches_query}
          onQueryChange={setShowDeleteBatchesQuery}
          selectedItems={show_delete_batches_values}
          itemPredicate={(query, label) => label.toLowerCase().includes(query.toLowerCase())}
          tagInputProps={{
            tagProps: {minimal: true},
            inputProps: { 'aria-label': 'Batches to delete' },
            onRemove: (_tag, index) => deselectDeleteBatch(index),
            rightElement: show_delete_batches_values.length > 0 ? <Button icon="cross" minimal={true} aria-label="Clear the batches to delete" onClick={() => setShowDeleteBatchesValues([])} /> : undefined
          }}
          placeholder="Select batches to delete..."
          noResults={<MenuItem disabled text="No batch matches." />}
          onItemSelect={handleDeleteBatchSelect}
          onItemsPaste={handleDeleteBatchesPaste}
        >
        </MultiSelect>
        <p><Button size="small" onClick={() => setShowDeleteBatchesValues(Object.keys(commit?.batches ?? {}))}>Select all batches</Button></p>
        {soft_delete_fields()}
        <p>Batches that are milestones are kept, unless you only delete their files.</p>
      </DialogBody>
      <DialogFooter actions={<>
        <Button onClick={() => setShowDeleteBatchesDialog(false)}>Close</Button>
        <Button disabled={waiting || show_delete_batches_values.length === 0} onClick={deleteBatches} intent={Intent.DANGER}>
          {show_delete_batches_values.length > 0 ? `Delete ${soft_delete ? 'the files of ' : ''}${show_delete_batches_values.length} batch${show_delete_batches_values.length === 1 ? '' : 'es'}` : 'Delete'}
        </Button>
      </>}/>
    </Dialog>
  </>;
}


export { CommitNavbar };
