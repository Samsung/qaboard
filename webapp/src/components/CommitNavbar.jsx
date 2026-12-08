import { useEffect, useRef, useState } from "react";
import { reference_branch_of } from '../defaults';
import { useQueryClient } from "@tanstack/react-query";

import {
  Alert,
  Classes,
  Icon,
  Intent,
  Menu,
  MenuItem,
  MenuDivider,
  Tag,
  Button,
  InputGroup,
  ControlGroup,
  Dialog,
  Tooltip,
  PopoverNext,
  Switch,
} from "@blueprintjs/core";
import { MultiSelect } from "@blueprintjs/select";

import { CommitAvatar } from "./avatars";
import { DoneAtTag } from "./DoneAtTag";
import { SelectBatchesNav } from "./tuning/SelectBatches";
import { openAddReference, removeReference } from "./AddReference";
import { CommitId } from "./CommitId";
import { SideLabel, milestone_label_hint } from "./SideLabel";
import { MilestonesPanel } from "../milestones/MilestonesPanel"
import { CommitMilestoneButton } from "../milestones/CommitMilestone"
import { milestone_name, milestones_of, milestone_selection_changes, stack_milestone_changes, prefetch_milestone } from "../milestones/api"
import { useMilestones } from "../milestones/hooks"

import { shortId, pretty_label, is_placeholder_commit } from "../utils";
import { http, errorMessage, isArtifactsError } from "../api/http";
import { commitQuery } from "../api/queries";
import { useRefreshCommit, useUrlText, updateSelected, useSiteConfig, useUser } from "../hooks";
import { is_default_name, switch_new_and_reference } from "../selection";
import { LoginMenuItem } from "./authentication/login";
import { useBatchSituation } from "../batchSituation";
import { BatchesUnavailableMenuItem } from "./BatchesUnavailable";
import { redo_local_note } from "./LocalChanges/localChanges";
import { toaster } from "../toaster"
import { history } from "../router"
import { target_audit_location } from "../projectAdmin/api"
import { track } from "../analytics"
import { copyDirectory } from "./logs/DirectoryActions"
import { hasPathMappings } from "../utils/paths"
import { CopyLinkButton } from "./CopyLinkButton"
import { changeWithUndo } from "../selectionUndo"
import { usePickerFromMenu, usePickerRow } from "./HeaderPickers"
import { ref } from '../publicIds';
import { Callout } from "./headings";


// error: why we could not load the commit, e.g. "404 ..."
const CommitMessage = ({ commit, error, style: extra_style }) => {
  const user = useUser();
  const style = { whiteSpace: 'nowrap', textOverflow: 'ellipsis', overflow: 'hidden', ...extra_style }
  if (!commit?.message) {
    if (is_placeholder_commit(commit?.id))
      return <span className={Classes.TEXT_MUTED} style={style} title="qaboard.start_run() and qa upload attach the runs they start outside a git repository to a commit of their own, per user. Pass commit= to attach them to a real one.">Runs outside a git repository</span>
    if (error)
      return <span className={Classes.TEXT_MUTED} style={style}>{error.startsWith('404') ? "Could not find this commit" : !user.is_logged && /^40[13]\b/.test(error) ? "Sign in to see this commit" : "Could not load this commit"}</span>
    return <span className={Classes.SKELETON} style={style} aria-busy="true">Loading the commit's message…</span>
  }
  return <span style={style} title={commit.message}>
    {commit.message}
  </span>
}

const CommitBranchButton = ({ commit, error, onClick, style }) => {
  const has_branch = !!commit?.branch
  // we won't learn the branch: no placeholder
  if (!has_branch && (error || is_placeholder_commit(commit?.id)))
    return null
  return <span style={style}>
    <Tooltip content={<span>Click to select the latest commit from <code>{has_branch ? commit.branch : 'the branch'}</code></span>}>
      <Button style={{marginLeft: '10px'}} size="small" variant="minimal" onClick={() => { if (has_branch) onClick(commit.branch) }} className={has_branch ? null : Classes.SKELETON} icon="git-branch" >
        <span className="commit-header-branch">{has_branch ? commit.branch : 'master'}</span>
      </Button>
    </Tooltip>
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
// link: {text, details} for the Copy link button, on the new commit's bar
// slot: what's before the name (the swap button, the radio of the reference compared), context: what we say about
// the commit instead of its message, extra: more actions at the end of the row, handle: to drag the row by its name,
// badge: after the name (e.g. "base"), match: after the batch (how the new runs found their run in this one)
const CommitNavbar = ({ update, loading, commit, batch, filter, project, project_data, selected, type, same_as_new = false, references, side, link, slot, context, extra, handle, badge, match }) => {
  const queryClient = useQueryClient();
  const refreshCommit = useRefreshCommit();
  const [waiting, setWaiting] = useState(false);
  const is_logged = useUser().is_logged;
  // in the commit page's header: the row's pickers (HeaderPickers.jsx), also opened from the Change menu
  const picker_row = usePickerRow();
  const menu_picker = usePickerFromMenu(picker_row?.key);
  const [soft_delete, setSoftDelete] = useState(false);
  const { docs_root } = useSiteConfig();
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
  const [project_input, setProjectInput] = useState(null);
  const [files_delete_filter, setFilesDeleteFilter] = useState(null);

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
      .then(() => {
        setWaiting(false)
        toaster.show({message: done, intent: Intent.SUCCESS}, key);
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
      .then(() => {
        if (requests.length > 0) {
          toaster.show({message: `Deleted ${deleted}`, intent: Intent.SUCCESS}, 'delete-batches');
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


  // While users type a commit id, the first change adds a browser history entry, the next ones replace it
  const [typing, setTyping] = useState(false)
  // The page fetches the commit, then replaces the short id with the full id in the URL
  const selectCommit = (value, input = project_input) => {
    const id = value?.target?.value ?? value;
    const commit_project = input || project
    const commit_id = selected[commit_attr]
    if (commit_id && commit_id.startsWith(id) && selected[project_attr] === commit_project)
      return
    updateSelected({
      [commit_attr]: id,
      ...(input ? {[project_attr]: input} : {}),
    }, {replace: typing})
    setTyping(true)
  };

  // We wait for users to pause typing: each id we put in the URL fetches a commit with all its outputs
  const typing_timer = useRef(null)
  useEffect(() => () => clearTimeout(typing_timer.current), [])
  const typeCommit = event => {
    const id = event.target.value
    clearTimeout(typing_timer.current)
    typing_timer.current = setTimeout(() => selectCommit(id), 300)
  }

  // What the Change menu does only changes what the page shows (the URL): each change says so, with an Undo
  const row_name = type === 'new' ? 'New' : 'The reference'
  const changeProject = input => changeWithUndo(() => selectCommit(commit?.id, input), `${row_name} shows the project ${input || project} now`)

  // with several references, the next one is shown
  const removeSelection = () => references?.length > 1
    ? removeReference({ ...selected, references }, selected.ref_index, side?.label)
    : changeWithUndo(() => updateSelected({ [commit_attr]: '' }), type === 'new' ? 'Cleared the new commit' : 'Removed the reference', { icon: 'cross' })

  const showBranch = async branch => {
    const commit_project = selected[project_attr]
    try {
      const branch_commit = await queryClient.fetchQuery(commitQuery({project: commit_project, branch}))
      queryClient.setQueryData(commitQuery({project: commit_project, id: branch_commit.id}).queryKey, branch_commit)
      updateSelected({[commit_attr]: branch_commit.id})
    } catch (error) {
      toaster.show({message: `Could not find the latest commit on ${branch}: ${errorMessage(error)}`, intent: Intent.DANGER});
    }
  };
  const selectBranch = branch => changeWithUndo(() => showBranch(branch), `${row_name} shows the latest commit on ${branch} now`)

  const selectMilestone = milestone => changeWithUndo(() => {
    // milestones from qaboard.yaml are only a branch, tag or commit
    if (!milestone.commit && milestone.branch)
      return showBranch(milestone.branch)
    // the page asks for the commit once it re-rendered for the new URL: we start now
    prefetch_milestone(queryClient, milestone)
    // with several references: one of them is shown, not added twice
    updateSelected(milestone_selection_changes(milestone, type, { ...selected, references }))
  }, `${row_name} shows ${milestone_name(milestone)} now`);
  // ...or added to them: the reference row's menu stacks milestones too
  const stackMilestone = milestone => changeWithUndo(() => {
    if (!milestone.commit && milestone.branch)
      return showBranch(milestone.branch)
    prefetch_milestone(queryClient, milestone)
    updateSelected(stack_milestone_changes(milestone, { ...selected, references }))
  }, `Added ${milestone_name(milestone)} to the references`);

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
  const switchSelection = () => changeWithUndo(() => updateSelected(switch_new_and_reference(selected)), 'Swapped new and the reference')


  const reference_branch = reference_branch_of(project_data);

  const is_milestone = milestones_of(milestones, {project: selected[project_attr] ?? project, commit: commit?.id, batch: batch?.label ?? 'default'}).length > 0
  // The Change menu: quick actions, then the milestones to pick from
  const change_menu = <MilestonesPanel
    project={project}
    project_data={project_data}
    docs_root={docs_root}
    selected={{project: selected[project_attr] ?? project, commit: commit?.id, batch: batch?.label, filter: batch_filter}}
    onSelect={selectMilestone}
    onStack={type === 'ref' ? stackMilestone : undefined}
    before={<>
      <li className={`qa-view-only ${Classes.TEXT_MUTED}`} style={{ display: 'flex', gap: 6, fontSize: 12, padding: '4px 7px 6px', lineHeight: 1.4, maxWidth: 320 }}>
        <Icon icon="eye-open" size={12} style={{ marginTop: 2, flex: 'none' }}/>
        <span>Choose what this row shows. Only your view changes: nothing is saved or deleted, and <b>Undo</b> or your browser's Back brings it back.</span>
      </li>
      <MenuDivider title="Change project"/>
      <ControlGroup>
        <InputGroup
          placeholder="project"
          leftIcon="git-repo"
          value={project_input ?? selected[project_attr]}
          onChange={e => setProjectInput(e.target.value)}
          onBlur={e => {
            setProjectInput(e.target.value)
            changeProject(e.target.value)
          }}
          fill
        />
        <Button icon="arrow-right" aria-label="Show this commit in the project" onClick={() => changeProject(project_input)}></Button>
      </ControlGroup>
      <MenuDivider title="Quick actions"/>
      {!!picker_row && <>
        <MenuItem text={picker_row.branch ? `Other commits on ${picker_row.branch}…` : 'Other commits…'} label="or click the message" icon="git-commit" onClick={() => menu_picker.open('commits')} />
        <MenuItem text="Recent batches…" label="or click the author" icon="history" onClick={() => menu_picker.open('batches')} />
      </>}
      <MenuItem text="Swap new and the reference" icon="swap-vertical" onClick={switchSelection} />
      <MenuItem text={type === 'ref' ? 'Show it as the new results too' : 'Compare with these results'} label={type === 'ref' ? 'replaces new' : 'replaces the reference'} icon={type === 'ref' ? "chevron-up" : "chevron-down"} onClick={copyToOtherType} />
      {type === 'ref' && <MenuItem text="Stack another reference…" icon="layers" label="compare with several" onClick={openAddReference} />}
      <MenuItem text="Remove from comparison" icon="cross" onClick={removeSelection} />
      <MenuItem text={reference_branch} label="reference branch" icon="git-branch" onClick={() => selectBranch(reference_branch)} />
      <MenuDivider/>
      {type === 'ref' && <li className={Classes.TEXT_MUTED} style={{ fontSize: 12, padding: '0 7px 6px', lineHeight: 1.4 }}>
        A milestone replaces {side?.label ? <strong>{side.label}</strong> : 'the reference'}{references?.length > 1 ? ', or shows it if it is already a reference' : ''}.
        To compare with it too, click <Icon icon="layers" size={12}/> next to it.
      </li>}
    </>}
  />

  const has_selected_batch = !!commit?.batches && !!batch && Object.keys(commit.batches).includes(batch.label)
  // With a filter, we only redo the runs that match it
  const redo_counts = (batch_filter ? batch?.filtered : batch) ?? {}
  // runs that ran local changes run their commit without them when redone: the confirmation says so
  const redo_note = confirming === 'redo-all'
    ? redo_local_note((batch_filter ? (batch?.filtered?.outputs ?? []) : Object.keys(batch?.outputs ?? {})).map(id => batch?.outputs?.[id]).filter(Boolean))
    : null
  const error_text = commit?.error ? commit_error_text(commit.error) : ''
  const confirmation = confirmations[confirming]
  const confirmation_counts = {
    n: confirming === 'redo-all'
      ? (batch_filter ? batch?.filtered?.outputs?.length ?? 0 : nb_runs(batch))
      : (confirming === 'delete-failed' ? batch?.failed_outputs ?? 0 : nb_runs(batch)),
    label: batch ? pretty_label(batch) : '',
    filter: !!batch_filter,
    soft: soft_delete,
  }
  const filter_help = <ul>
    <li>You can use negative filters: <code>-2X5</code></li>
    <li>You can use regular expressions: <code>2X5|GW1</code>, <code>.*</code></li>
    <li>You can filter runs by all their properties: path, batch, parameters (key:value), metadata, platform...</li>
    <li>Local runs: <code>changes:local</code> (with uncommitted changes), <code>changes:none</code> (without), <code>changes:unknown</code></li>
    <li>Redo and Move apply to the runs that match. Delete applies to the whole batch.</li>
  </ul>
  const project_shown = selected[project_attr] ?? project
  // What the commit is: shown on demand, next to its id (users paste ids to compare with other commits)
  const details = <div style={{ padding: '10px 12px', width: 340, display: 'grid', gap: 8 }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
      <CommitAvatar size='20px' commit={commit} project={project_shown} />
      <CommitMessage commit={commit} error={error_text} style={{ minWidth: 0, flex: '1 1 auto', fontWeight: 500 }} />
    </div>
    {(!error_text || !!commit?.authored_datetime) && <DoneAtTag project={project} commit={commit} className={Classes.TEXT_MUTED} />}
    <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap', marginLeft: -6 }}>
      <InputGroup
        leftIcon="git-commit"
        style={{ width: '130px' }}
        inputClassName={Classes.MONOSPACE_TEXT}
        onChange={typeCommit}
        onBlur={() => setTyping(false)}
        size="small"
        placeholder="commit id"
        aria-label={`The ${type === 'new' ? 'new' : 'reference'} commit`}
        defaultValue={commit?.id ? shortId(project, commit.id) : ''}
        key={commit?.id ? shortId(project, commit.id) : ''}
      />
      <CommitBranchButton commit={commit} error={error_text} onClick={selectBranch} style={{ minWidth: 0 }} />
    </div>
    {!!selected[project_attr] && project !== selected[project_attr] && <div><Tag minimal icon="git-repo">{selected[project_attr]}</Tag></div>}
  </div>
  return <>
    <span className="qa-row-slot">{slot}</span>
    <span className="qa-row-label" {...handle}>
      <SideLabel
        className="commit-header-side"
        color={side?.color.css}
        label={own_label}
        fallback={side?.default_label ?? type}
        onRename={label => updateSelected({ [label_key]: label })}
        tooltip={side?.milestone ? milestone_label_hint(milestone_name(side.milestone), own_label) : <span>
          {type === 'new' ? "New: the results you're looking at." : "The reference the metrics and viewers compare with."}
          {' '}Click to rename it{type === 'new' ? ', e.g. “ISP v2”' : ''}: viewers use its name.
        </span>}
      />
      {badge}
    </span>
    <CommitId id={commit?.id}/>
    <span className="qa-row-context">
      {!!selected[project_attr] && project !== selected[project_attr] && <Tag minimal icon="git-repo" title="Its results are from another project" style={{ marginRight: 6, flex: 'none' }}>{selected[project_attr]}</Tag>}
      {context ?? <>
        {(!error_text || !!commit?.committer_name) && <CommitAvatar size='18px' commit={commit} project={project_shown} style={{ marginRight: '6px', flex: 'none' }} />}
        <CommitMessage commit={commit} error={error_text} style={{ minWidth: 0, flex: '0 1 auto' }} />
      </>}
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
    <span className="qa-row-batch">
      <SelectBatchesNav
        commit={commit}
        batch={batch}
        project={project}
        milestone_batches={milestones_of(milestones, {project: project_shown, commit: commit?.id}).map(m => m.batch || 'default')}
        onChange={update(`selected_batch_${type}`)}
        compact
      />
      {match}
    </span>
    <span className="qa-row-filter">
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
            <Button size="small" variant="minimal" icon="help" className={`${Classes.TEXT_MUTED} qa-row-hover`} aria-label="How to filter runs"/>
          </Tooltip>
        </>}
      />
    </span>
    <span className="qa-row-actions">
      <CommitMilestoneButton
        name_shown={side?.label}
        project={project}
        project_shown={selected[project_attr]}
        commit={commit}
        batch={batch}
        filter={batch_filter}
        runs={commit?.batches ? (batch_filter ? batch?.filtered?.outputs?.length : nb_runs(batch)) : undefined}
        new_side={type === 'ref' ? {project: selected.new_project ?? project, commit: selected.new_commit_id, batch: selected.selected_batch_new, filter: selected.filter_batch_new} : undefined}
      />
      <PopoverNext placement="bottom-end" content={details}>
        <Tooltip content="The commit: its id, message, author, branch" hoverOpenDelay={400}>
          <Button size="small" variant="minimal" icon="info-sign" className={Classes.TEXT_MUTED} aria-label={`About the ${type === 'new' ? 'new' : 'reference'} commit`}/>
        </Tooltip>
      </PopoverNext>
      <PopoverNext placement="bottom-end" content={change_menu} onClosed={menu_picker.onClosed}>
        <Tooltip content={<span>
          <b>Show other results</b> in this row: another commit, a milestone, another project…
          <br/>Only changes what you see, nothing is modified.
        </span>} hoverOpenDelay={200}>
          {/* labelled, it's the row's main action; the caret says it opens a list to pick from, as the row's message
              and author do. Not a pencil: in QA-Board that is for what changes results, like renaming a batch */}
          <Button size="small" variant="minimal" endIcon="caret-down" className="qa-change" text="Change" aria-label={`Change what the ${type === 'new' ? 'new' : 'reference'} row shows`}/>
        </Tooltip>
      </PopoverNext>
      {!!commit && <>
        {link ? <CopyLinkButton size="small" {...link}/> : <span className="qa-action-slot"/>}
        <Tooltip content="Reload this commit's results">
          <Button
            size="small"
            className={Classes.TEXT_MUTED} minimal
            icon="refresh"
            aria-label="Reload this commit's results"
            disabled={loading}
            onClick={refresh}
          />
        </Tooltip>
        <PopoverNext placement="bottom" content={<Menu>
          <MenuDivider title="Commit"/>
          {hasPathMappings() && <MenuItem text="Copy artifacts directory" label={<Tag minimal>windows</Tag>} className={Classes.TEXT_MUTED} minimal icon="duplicate" onClick={() => copyDirectory(commit.artifacts_url, { windows: true })} />}
          <MenuItem text="Copy artifacts directory" label={hasPathMappings() ? <Tag minimal>linux</Tag> : undefined} className={Classes.TEXT_MUTED} minimal icon="duplicate" onClick={() => copyDirectory(commit.artifacts_url)} />
          <MenuItem text="View in browser" rel="noopener noreferrer" target="_blank" href={commit.artifacts_url} className={Classes.TEXT_MUTED} minimal icon="folder-shared-open"/>
          {has_selected_batch && <>
          <MenuDivider title="Batch"/>
          {hasPathMappings() && <MenuItem text="Copy output directory" label={<Tag minimal>windows</Tag>} className={Classes.TEXT_MUTED} minimal icon="duplicate" onClick={() => copyDirectory(batch.batch_dir_url, { windows: true })} />}
          <MenuItem text="Copy output directory" label={hasPathMappings() ? <Tag minimal>linux</Tag> : undefined} className={Classes.TEXT_MUTED} minimal icon="duplicate" onClick={() => copyDirectory(batch.batch_dir_url)} />
          <MenuItem text="View in browser" rel="noopener noreferrer" target="_blank" href={batch.batch_dir_url} className={Classes.TEXT_MUTED} minimal icon="folder-shared-open"/>
          {/* the project's audit log about this batch: for developers and owners, the page says so to the others */}
          {is_logged && batch.id !== undefined && batch.id !== null && <MenuItem
            text="Audit log of this batch"
            htmlTitle="Who started, redid, renamed, moved or deleted its runs"
            className={Classes.TEXT_MUTED}
            minimal
            icon="history"
            href={target_audit_location(selected[project_attr] ?? project, 'batch', ref(batch))}
            onClick={event => {
              // ctrl/cmd/shift-click open it in a new tab or window, as links do
              if (event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
              event.preventDefault();
              history.push(target_audit_location(selected[project_attr] ?? project, 'batch', ref(batch)));
            }}
          />}
          <MenuDivider/>
          {!is_logged && <LoginMenuItem/>}
          <Dialog
            isOpen={show_rename_dialog}
            onOpening={() => setDstBatchLabel(batch.label)}
            onClose={() => setShowRenameDialog(false)}
            title={batch_filter.length > 0 ? "Rename whole batch" : "Rename batch" }
            icon="edit"
          >
            <div className={Classes.DIALOG_BODY}>
              <input
                value={dst_batch_label}
                onChange={event => setDstBatchLabel(event.target.value)}
                className={Classes.INPUT}
                style={{marginBottom: '15px'}}
              />
              <p>You won't be able to rename a batch with pending runs.</p>
            </div>
            <div className={Classes.DIALOG_FOOTER}>
              <div className={Classes.DIALOG_FOOTER_ACTIONS}>
                <Button onClick={() => setShowRenameDialog(false)}>Close</Button>
                <Button onClick={renameBatch} intent={Intent.PRIMARY}>Rename</Button>
              </div>
            </div>
          </Dialog>
          <Dialog
            isOpen={show_move_dialog}
            onOpening={() => setDstBatchLabel(batch.label)}
            onClose={() => setShowMoveDialog(false)}
            title={batch_filter.length > 0 ? "Move the filtered runs to another batch" : "Move runs to another batch" }
            icon="send-to-graph"
          >
            <div className={Classes.DIALOG_BODY}>
              <input
                value={dst_batch_label}
                onChange={event => setDstBatchLabel(event.target.value)}
                className={Classes.INPUT}
                style={{marginBottom: '15px'}}
              />
              <p>The destination batch will be created if needed.</p>
            </div>
            <div className={Classes.DIALOG_FOOTER}>
              <div className={Classes.DIALOG_FOOTER_ACTIONS}>
                <Button onClick={() => setShowMoveDialog(false)}>Close</Button>
                <Button onClick={moveBatch} intent={Intent.PRIMARY}>Move</Button>
              </div>
            </div>
          </Dialog>
          <MenuItem
            icon="send-to-graph"
            text={batch_filter.length > 0 ? "Move the filtered runs to another batch" : "Move runs to another batch"}
            minimal
            disabled={waiting || !is_logged}
            shouldDismissPopover={false}
            onClick={() => setShowMoveDialog(true)}
          >
          </MenuItem>
          <MenuItem
            icon="edit"
            text={batch_filter.length > 0 ? "Rename whole batch" : "Rename batch"}
            minimal
            disabled={waiting || !is_logged}
            shouldDismissPopover={false}
            onClick={() => setShowRenameDialog(true)}
          />
          {is_logged && <BatchesUnavailableMenuItem situation={redo_situation} project={side_project}/>}
          {redo_counts.deleted_outputs > 0 && <MenuItem
            icon="redo"
            text={batch_filter ? "Redo filtered deleted runs" : "Redo deleted runs"}
            intent={Intent.WARNING}
            minimal
            disabled={waiting || !is_logged || cannot_redo}
            onClick={() => redo({only_deleted: true})}
          />}
          {redo_counts.failed_outputs > 0 && <MenuItem
            icon="redo"
            text={batch_filter ? "Redo filtered failed runs" : "Redo failed runs"}
            intent={Intent.WARNING}
            minimal
            disabled={waiting || !is_logged || cannot_redo}
            onClick={() => redo({only_failed: true})}
          />}
          <MenuItem
            icon="redo"
            text={batch_filter ? `Redo the ${runs(batch.filtered?.outputs?.length ?? 0)} that match the filter…` : "Redo all runs…"}
            intent={Intent.WARNING}
            minimal
            disabled={waiting || !is_logged || cannot_redo || (!!batch_filter && !batch.filtered?.outputs?.length)}
            onClick={() => setConfirming('redo-all')}
          />
          <MenuDivider/>
          <MenuItem
            icon="trash"
            text={`Delete failed runs${soft_delete ? "' files" : ''}…`}
            intent={Intent.DANGER}
            minimal
            disabled={waiting || !is_logged || !batch.failed_outputs}
            onClick={() => setConfirming('delete-failed')}
          />
          <MenuItem
            icon={!is_milestone ? "trash" : "star"}
            text={`Delete all runs${soft_delete ? "' files" : ''}…`}
            intent={Intent.DANGER}
            minimal
            disabled={waiting || !is_logged || (is_milestone && !soft_delete)}
            htmlTitle={(is_milestone && !soft_delete) ? "This batch is a milestone: delete the milestone first, or delete only its files (switch on “Delete files, keep metadata”)." : undefined}
            onClick={() => setConfirming('delete-all')}
          />
          <MenuItem
              text="Delete files, keep metadata"
              shouldDismissPopover={false}
              htmlTitle="Deletes the output files to free storage, keeps the runs and their metrics"
              labelElement={<Switch checked={soft_delete} innerLabelChecked="soft" aria-label="Delete files, keep metadata" onChange={() => setSoftDelete(!soft_delete)} />}
          />
          <MenuItem
            icon="trash"
            text={"Delete multiple batches"}
            intent={Intent.DANGER}
            minimal
            disabled={waiting || !is_logged}
            shouldDismissPopover={false}
            onClick={() => setShowDeleteBatchesDialog(true)}
          />
          {soft_delete && <Tooltip content="Only delete files matching these patterns, e.g. *.png, **/*.bin" fill>
            <InputGroup
              placeholder="Delete patterns (*.png, **/*.py)"
              aria-label="Only delete files matching these patterns"
              leftIcon="filter"
              value={files_delete_filter ?? ''}
              intent={files_delete_filter ? Intent.PRIMARY : undefined}
              onChange={e => setFilesDeleteFilter(e.target.value)}
              fill
            />
          </Tooltip>
          }
        </>}
        </Menu>
        }>
          <Button size="small" variant="minimal" icon="more" className={Classes.TEXT_MUTED} aria-label="Commit and batch actions"/>
        </PopoverNext>
        <Alert
          isOpen={!!confirmation}
          icon={confirmation?.icon}
          intent={confirmation?.intent}
          cancelButtonText="Cancel"
          confirmButtonText={confirmation?.confirm}
          canEscapeKeyCancel
          onCancel={() => setConfirming(null)}
          onConfirm={confirmAction}
        >
          {!!confirmation && <>
            <p><strong>{confirmation.title(confirmation_counts)}</strong></p>
            {confirming === 'redo-all'
              ? <>
                <p>{confirmation.body()}</p>
                {!!redo_note && <Callout intent={Intent.WARNING} compact>{redo_note} To run them with their changes, get their code with <code>qa restore &lt;run id&gt;</code>.</Callout>}
              </>
              : <>
                {soft_delete
                  ? <p>Their metrics are kept. {!!files_delete_filter && <>Only the files matching <code>{files_delete_filter}</code> are deleted.</>}</p>
                  : <p>Their output files and metrics will be deleted. This can't be undone.</p>}
                {!!batch_filter && <p>The filter doesn't apply: the whole batch is deleted.</p>}
              </>}
          </>}
        </Alert>
      </>}
        <Dialog
          isOpen={show_delete_batches_dialog}
          onOpening={() => setShowDeleteBatchesValues([])}
          onClose={() => setShowDeleteBatchesDialog(false)}
          title={"Delete all runs in multiple batches" }
          icon="trash"
          intent={Intent.DANGER}
        >
          <div className={Classes.DIALOG_BODY}>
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
            <p>Batches that are milestones are kept, unless you only delete their files.</p>
          </div>
          <div className={Classes.DIALOG_FOOTER}>
            <div className={Classes.DIALOG_FOOTER_ACTIONS}>
              <Button onClick={() => setShowDeleteBatchesDialog(false)}>Close</Button>
              <Button disabled={waiting || show_delete_batches_values.length === 0} onClick={deleteBatches} intent={Intent.DANGER}>
                {show_delete_batches_values.length > 0 ? `Delete ${show_delete_batches_values.length} batch${show_delete_batches_values.length === 1 ? '' : 'es'}` : 'Delete'}
              </Button>
            </div>
          </div>
        </Dialog>
      {extra}
    </span>
  </>;
}


export { CommitNavbar };
