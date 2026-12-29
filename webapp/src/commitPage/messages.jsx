import { Fragment, useState } from "react";

import {
  Classes,
  Intent,
  Button,
  Tooltip,
  } from "@blueprintjs/core";
import { ConfigurationsTags } from '../components/tags'
import { RunName } from '../components/runNames'
import { http, errorMessage, isArtifactsError } from "../api/http";
import { useRefreshCommit } from "../hooks/commits";
import { updateSelected } from "../routing/selection";
import { useUser } from "../hooks/server";
import { pretty_label } from "../utils/batchName";
import { shows_only_failed, only_failed_filter, without_failed_filter, only_run_filter, run_ref } from "../utils/runFilters";
import { is_placeholder_commit } from "../utils/commits";
import { toaster } from "../toaster"
import { track } from "../telemetry/analytics"
import { SubmissionCallout } from "../components/logs/SubmissionCallout"
import { ArtifactsCallout } from "./ArtifactsCallout"
import { LoginHint } from "../components/authentication/login"
import { BatchesUnavailableHint } from "../batches/BatchesUnavailable"
import { useBatchSituation } from "../batches/batchSituation"
import { LocalChangesCallout } from "../components/LocalChanges/LocalChangesCallout"
import { group_local_changes } from "../components/LocalChanges/localChanges"
import { ref } from '../publicIds';
import { Callout } from "../components/headings";
import { files_missing, files_missing_text, SendMissingFiles } from "../components/FilesMissing";
import { region_not_read, ReadTheRegion } from "../components/RegionNotRead";
import { Details, NonIdealState } from "../components/states";
import { PointOfView, PointOfViewText } from "../pointOfView/PointOfView";


const CommitWarningMessages = ({ project, commit }) => {
  const [waiting, setWaiting] = useState(false);
  const refreshCommit = useRefreshCommit();

  const restore_artifacts = () => {
    if (commit === undefined || commit === null) return;
    const refresh = () => refreshCommit(project, commit.id)
    setWaiting(true)
    const message = commit.artifacts?.recreate ? "Asking to recreate the artifacts…" : "Restoring the artifacts from the source code…"
    toaster.show({message, icon: 'time'}, 'restore-artifacts');
    http.post(`/api/v1/commit/save-artifacts/`, {hexsha: commit.id, project})
      .then(response => {
        toaster.show({
          message: response.data?.message ?? "Restored the artifacts.",
          intent: response.data?.status === 'restored' ? Intent.SUCCESS : Intent.PRIMARY,
          timeout: 10000,
        }, 'restore-artifacts');
      })
      .catch(error => {
        toaster.show({message: `Could not restore the artifacts: ${errorMessage(error)}`, intent: Intent.DANGER, timeout: 15000}, 'restore-artifacts');
      })
      .finally(() => {
        setWaiting(false)
        refresh()
      });
  }

  if (commit?.id === null) {
    return <NonIdealState
      title="No commit selected"
      description="Select a commit to see its results."
      icon="folder-open"
    />;
  }
  if (!commit) return <span></span>
  return <ArtifactsCallout
    deleted={commit.artifacts_deleted ?? commit.deleted}
    artifacts={commit.artifacts}
    waiting={waiting}
    onRestore={restore_artifacts}
  />
}




// link_logs: the run names open their log, actions: what's shown after each run, e.g. buttons
const SimpleOutputList = ({outputs, intent, link_logs = false, actions}) => {
  return <ul className={Classes.LIST}>
    {outputs.map(o => {
      // after its batch and database when the runs come from several, like everywhere
      const run_path = <RunName output={o} hover={false}/>
      return <li key={o.id}>
        <strong style={{paddingRight: '5px'}}>
          {link_logs && !!o.output_dir_url
            ? <a href={`${o.output_dir_url}/log.txt`} target="_blank" rel="noopener noreferrer" title="Open its log">{run_path}</a>
            : run_path}
        </strong>
        <ConfigurationsTags intent={intent} configurations={o.configurations} tuning={o.extra_parameters}/>
        {actions?.(o)}
      </li>
      }
    )}
  </ul>
}



// Up to this many failed runs, we list them. When more fail, it's often for a common reason: the list would push
// the page down, users rather filter the page to show only the runs that failed, and list them on demand.
const few_failed_runs = 5

// Filters the page to show only this run (Back shows them all again)
const goToRun = (id, filter) => updateSelected({ filter_batch_new: only_run_filter(filter, id) })

// The runs that failed, among those the filter keeps, and what else there is to say of the results: one box, not two
const FailedRunsCallout = ({ runs, filter, onShowLogs, point_of_view }) => {
  const [expanded, setExpanded] = useState(false)
  if (runs.length === 0) return null
  const is_long = runs.length > few_failed_runs
  const only_failed = shows_only_failed(filter)
  const setFilter = value => updateSelected({ filter_batch_new: value })
  return <Callout icon="error" intent={Intent.DANGER} title={`${runs.length} failed`}>
    {point_of_view && <PointOfViewText view={point_of_view}/>}
    {(!is_long || expanded) && <SimpleOutputList
      outputs={runs}
      intent={Intent.DANGER}
      link_logs
      actions={o => <Tooltip content="Show only this run" placement="right">
        <Button size="small" variant="minimal" icon="locate" aria-label="Show only this run" onClick={() => goToRun(run_ref(o), filter)}/>
      </Tooltip>}
    />}
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
      {only_failed
        ? <Button size="small" icon="filter-remove" onClick={() => setFilter(without_failed_filter(filter))}>Show all the runs</Button>
        : <Button size="small" icon="filter" intent={is_long ? Intent.DANGER : Intent.NONE} onClick={() => setFilter(only_failed_filter(filter))}>
            Show only the failed runs
          </Button>}
      {is_long && <Button size="small" variant="minimal" icon={expanded ? 'chevron-up' : 'chevron-down'} onClick={() => setExpanded(!expanded)}>
        {expanded ? 'Hide the list' : `List the ${runs.length} runs`}
      </Button>}
      <Button size="small" icon="console" onClick={onShowLogs}>Open the logs</Button>
    </div>
  </Callout>
}


// The runs that couldn't send all their files to the server, whether they failed or not
const FilesMissingCallout = ({ runs }) => {
  if (runs.length === 0) return null
  const list = <SimpleOutputList outputs={runs} link_logs actions={o => files_missing_text(files_missing(o))}/>
  return <Callout icon="warning-sign" intent={Intent.WARNING} title={`${runs.length} ${runs.length > 1 ? 'runs without all their' : 'run without all its'} files`}>
    {runs.length <= few_failed_runs && list}
    QA-Board didn't get them. <SendMissingFiles/>
    {runs.length > few_failed_runs && <Details summary={`List the ${runs.length} runs`}>{list}</Details>}
  </Callout>
}


// The runs about a region of their input whose code didn't read which one
const RegionNotReadCallout = ({ runs }) => runs.length > 0 &&
  <Callout icon="warning-sign" intent={Intent.WARNING} title={`${runs.length} ${runs.length > 1 ? 'runs' : 'run'} about a region ran on the whole input`}>
    <ReadTheRegion/>
  </Callout>


// Runs started from the commit's saved artifacts say which (data.artifacts, a hash): saved again in between, its runs
// don't run the same files, and their differences may come from there
const MixedArtifactsCallout = ({ runs }) => {
  const groups = new Map();
  for (const run of runs)
    if (run.data?.artifacts && !run.deleted) groups.set(run.data.artifacts, [...(groups.get(run.data.artifacts) ?? []), run]);
  if (groups.size < 2) return null;
  return <Callout icon="box" intent={Intent.WARNING} title="These runs used different artifacts">
    The commit's artifacts were saved again between them. Redo the older ones to compare like with like:{' '}
    {[...groups].map(([hash, used], index) => <Fragment key={hash}>
      {index > 0 && ', '}
      <Tooltip content={<SimpleOutputList outputs={used}/>}><span>{used.length} {used.length === 1 ? 'run' : 'runs'} with <code>{hash.slice(0, 8)}</code></span></Tooltip>
    </Fragment>)}.
  </Callout>;
};

// local_changes: group_local_changes(the runs shown), when the page computed it already. shows_code: false when a view of the
// page lists the versions of the code
// point_of_view: usePointOfView(), or null
const BatchStatusMessages = ({ project, commit, batch, ref_batch, filter, local_changes: local_changes_, shows_code = true, point_of_view = null }) => {
  const [waiting_stop, setWaitingStop] = useState(false);
  const [waiting_redo, setWaitingRedo] = useState(false);
  const refreshCommit = useRefreshCommit();
  const is_logged = useUser().is_logged;
  // whether anything can redo runs from here: if not, the button says why
  const redo_situation = useBatchSituation(project, { redo: true, commit });

  const refresh = (refresh_again = true) => {
    if (!commit?.id) return
    refreshCommit(project, commit.id)
    if (refresh_again) {
      setTimeout(() => refreshCommit(project, commit.id),  1*1000)
      setTimeout(() => refreshCommit(project, commit.id),  5*1000)
      setTimeout(() => refreshCommit(project, commit.id), 10*1000)
    }
  }

  const stop_batch = () => {
    if (batch === undefined || batch === null) return;
    setWaitingStop(true)
    const key = `stop-${batch.id}`
    toaster.show({message: `Stopping the runs of ${pretty_label(batch)}…`, icon: 'time'}, key);
    http.post(`/api/v1/batch/stop/`, {id: ref(batch)})
      .then(() => {
        toaster.show({message: `Stopping the runs of ${pretty_label(batch)}`, intent: Intent.SUCCESS}, key);
        track('batch_stop', { commit_id: commit?.id }, { project_id: project })
        refresh()
      })
      .catch(error => {
        toaster.show({message: `Could not stop the runs: ${errorMessage(error)}`, intent: Intent.DANGER}, key);
      })
      .finally(() => setWaitingStop(false));
  }

  const redo_batch = () => {
    if (batch === undefined || batch === null) return;
    setWaitingRedo(true)
    const key = `redo-deleted-${batch.id}`
    const show_logs = { text: "Show the logs", onClick: () => updateSelected({ selected_views: 'logs' }) }
    toaster.show({message: `Starting the deleted runs of ${pretty_label(batch)} again…`, icon: 'time'}, key);
    http.post(`/api/v1/batch/redo/`, {id: ref(batch), only_deleted: true})
      .then(({ data }) => {
        toaster.show({message: `Redoing the deleted runs of ${pretty_label(batch)}`, intent: Intent.SUCCESS, action: show_logs}, key);
        track('batch_start', { kind: 'redo', commit_id: commit?.id, n_runs: typeof data?.submission?.runs === 'number' ? data.submission.runs : undefined }, { project_id: project })
        // e.g. only the source files of the artifacts could be restored
        if (data?.warning) toaster.show({message: data.warning, intent: Intent.WARNING, timeout: 15000});
      })
      .catch(error => {
        // 409: the artifacts are missing, maybe being recreated by the CI
        toaster.show({message: errorMessage(error), intent: isArtifactsError(error) ? Intent.WARNING : Intent.DANGER, timeout: 15000, action: error.response?.data?.submission ? show_logs : undefined}, key);
      })
      .finally(() => {
        setWaitingRedo(false)
        refresh()
      });
  }

  if (batch === null || batch === undefined  || batch.batch_dir_url === undefined)
    return <span></span>

  const outputs = batch.filtered.outputs.map(id => batch.outputs[id])
  // Runs that recorded their local changes say which code they ran. Older local runs can't say: we tell, without
  // alarm. Runs outside git have no commit their code could differ from: nothing to say.
  const local_changes = local_changes_ ?? group_local_changes(outputs)
  const find_reference = output => ref_batch?.outputs?.[output.reference_id]
  // the code of what they are compared with matters as much
  const ref_changes = group_local_changes(outputs.map(find_reference).filter(Boolean))
  let local_batch_message = !shows_code ? null : local_changes.has_data || ref_changes.groups.some(group => group.kind === 'changes')
    ? <LocalChangesCallout groups={local_changes} ref_groups={ref_changes} find_reference={find_reference}/>
    : batch.data?.type === 'local' && !is_placeholder_commit(commit?.id) && (
    <Callout icon="desktop" title="Local runs">
      They ran on a computer, not in the CI: their code may differ from the commit.
      <Details summary="Why it isn't known">
        They were run by an older version of <code>qa</code>, or with <code>outputs.local_changes: off</code> in <em>qaboard.yaml</em>.
      </Details>
    </Callout>
  )

  let some_pending = outputs.some(o => o.is_pending);
  const nb_running = batch.filtered.running_outputs;
  const nb_pending = batch.filtered.pending_outputs - batch.filtered.running_outputs;
  const show_logs = () => updateSelected({ selected_views: 'logs' })

  // The runs in progress, and how to stop them
  let progress_message = (nb_running > 0 || nb_pending > 0 || some_pending) && (
    <Callout
      icon="time"
      intent={Intent.PRIMARY}
      title={<>
        {nb_running > 0 && <Tooltip content={<SimpleOutputList outputs={outputs.filter(o => o.is_running)}/>}>
          <span>{nb_running} running</span>
        </Tooltip>}
        {nb_running > 0 && nb_pending > 0 && ' · '}
        {nb_pending > 0 && <Tooltip content={<SimpleOutputList outputs={outputs.filter(o => o.is_pending && !o.is_running)}/>}>
          <span>{nb_pending} pending</span>
        </Tooltip>}
      </>}
    >
      {some_pending && <Button size="small" icon="stop" disabled={waiting_stop || !is_logged} onClick={stop_batch}>Stop runs</Button>}
      {some_pending && !is_logged && <LoginHint text="Sign in to stop runs"/>}
    </Callout>
  )
  // A failed evaluation of an automated tuning isn't one of the batch's runs: Tuning analysis explains it
  const failed_runs = outputs.filter(o => o.is_failed && o.output_type !== 'optim_iteration')
  let failed_message = failed_runs.length > 0
    ? <FailedRunsCallout runs={failed_runs} filter={filter} onShowLogs={show_logs} point_of_view={point_of_view}/>
    : point_of_view && <PointOfView view={point_of_view}/>

  let deleted_message = batch.filtered.deleted_outputs > 0 && (
    <Callout
      icon="trash"
      title={`${batch.filtered.deleted_outputs} of the runs below were deleted`}
    >
      <Button
        icon="redo"
        text={`Redo deleted runs${(commit?.artifacts_deleted ?? commit?.deleted) ? ' (restores the artifacts first)' : ''}`}
        minimal
        disabled={waiting_redo || !is_logged || redo_situation.blocked}
        onClick={redo_batch}
      />
      {!is_logged && <LoginHint text="Sign in to redo runs"/>}
      {is_logged && <BatchesUnavailableHint situation={redo_situation} project={project} style={{ marginLeft: 8 }}/>}
    </Callout>
  )


  return <Fragment>
    <SubmissionCallout
      project={project}
      batch={batch}
      has_runs={Object.keys(batch.outputs ?? {}).length > 0}
      onFinished={refresh}
    />
    {local_batch_message}
    {progress_message}
    {failed_message}
    <FilesMissingCallout runs={outputs.filter(o => files_missing(o))}/>
    <RegionNotReadCallout runs={outputs.filter(region_not_read)}/>
    <MixedArtifactsCallout runs={outputs}/>
    {deleted_message}
  </Fragment>;
}




export { CommitWarningMessages, BatchStatusMessages, MixedArtifactsCallout }