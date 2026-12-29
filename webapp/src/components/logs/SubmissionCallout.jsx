import { useEffect, useRef } from "react";
import styled from "styled-components";
import { DateTime } from "luxon";
import { Button, Classes, Intent, Spinner, Tooltip } from "@blueprintjs/core";

import { useAgents, waitText } from "../../batches/agents";
import { updateSelected } from "../../routing/selection";
import { withCode } from "./LsfReport";
import { lsfHint, lsfKilled, lsfReason } from "./lsf";
import { batchSubmissions, is_final, useSubmissionStatus, whereItRuns } from "./submissions";
import { Callout } from "../headings";
import { toRelative, formatDateTime } from '../../utils/dates';

// The callout above a batch's runs, on every view of the commit page: kept apart from the logs (BatchSubmissions.jsx),
// so the commit page doesn't download the log viewer until the Logs are shown.


export const LastError = styled.code.attrs({ className: Classes.MONOSPACE_TEXT })`
  display: block;
  margin-top: 4px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 12px;
`


export const relative = iso => {
  const date = DateTime.fromISO(iso ?? '', { zone: 'utc' })
  return date.isValid ? toRelative(date) : ''
}

export const absolute = iso => {
  const date = DateTime.fromISO(iso ?? '', { zone: 'utc' })
  return date.isValid ? formatDateTime(date.toLocal(), DateTime.DATETIME_FULL) : ''
}


// Why `qa batch` failed, in a few words
export function failureSummary(submission, status) {
  // e.g. qa batch was killed on the server
  if (status.error && submission.pid)
    return status.error
  if (status.error)
    return `Could not start qa batch: ${status.error}`
  if (lsfKilled(status.report))
    return `LSF: ${lsfReason(status.report)}. ${lsfHint(status.report) ?? ''}`.trim()
  if (submission.runner === 'lsf' && submission.status === 'failed')
    return "Could not submit the job to LSF."
  if (status.exit_code !== null && status.exit_code !== undefined)
    return `qa batch exited with code ${status.exit_code}.`
  return 'qa batch failed.'
}


// Until when a batch waits for an agent: the project's owners set it, and may change it while it waits
const AgentWait = ({ project }) => {
  const { wait_minutes } = useAgents(project)
  if (wait_minutes === undefined) return null
  return wait_minutes === 0
    ? <> It waits until an agent comes.</>
    : <> If no agent asks for work for {waitText(wait_minutes)}, it expires.</>
}

/**
 * Tells users how the batch they started from QA-Board is doing, when they can't see it from its runs:
 * `qa batch` is waiting for LSF, running, failed, or didn't start any run.
 */
const LatestSubmissionCallout = ({ project, submission, has_runs, onFinished }) => {
  const status = useSubmissionStatus(submission)
  const previous = useRef(status.state)
  useEffect(() => {
    if (!is_final(previous.current) && is_final(status.state))
      onFinished?.()
    previous.current = status.state
  }, [status.state, onFinished])

  const show_logs = <Button
    size="small"
    icon="console"
    onClick={() => updateSelected({ selected_views: ['logs'] })}
  >
    Show the logs
  </Button>
  const when = <Tooltip content={absolute(submission.created_at)}>{relative(submission.created_at)}</Tooltip>
  const job = whereItRuns(submission)

  if (status.state === 'failed')
    return <Callout intent={Intent.DANGER} icon="error" title="The batch you started from QA-Board failed">
      <p>{withCode(failureSummary(submission, status))}</p>
      {!!status.last_error && <p><LastError>{status.last_error}</LastError></p>}
      <p className={Classes.TEXT_MUTED}>Started {when}{submission.user ? ` by ${submission.user}` : ''}{job ? ` · ${job}` : ''}</p>
      {show_logs}
    </Callout>
  if (has_runs)
    return null
  if (status.state === 'stopped')
    return <Callout icon="stop" title="This batch was stopped">
      <p><code className={Classes.CODE}>qa batch</code> was stopped before it started any run.</p>
      {show_logs}
    </Callout>
  // an agent of the project runs it (backend/agents.py): none took it yet
  if (submission.runner === 'agent' && submission.status === 'submitting' && submission.agent_status === 'waiting')
    return <Callout intent={Intent.PRIMARY} icon="time" title="Your batch is waiting for an agent" data-testid="submission-waits-for-agent">
      <p>
        {submission.dispatched
          ? <>QA-Board started {submission.dispatched} {when}: its job runs the batch once your CI starts it.</>
          : <>Asked {when}: the project's agents (<code className={Classes.CODE}>qa agent run</code>) run it when one is free. Its runs will show up here.</>}
        <AgentWait project={project}/>
      </p>
    </Callout>
  if (status.state === 'queued') {
    const cluster = submission.runner === 'kubernetes' ? 'Kubernetes' : 'LSF'
    return <Callout intent={Intent.WARNING} icon="time" title={`Your batch is waiting for ${cluster}`}>
      <p><code className={Classes.CODE}>qa batch</code> was submitted {when}{job ? ` as ${job}` : ''}, but {cluster} didn't start it yet. The cluster may be busy.</p>
      {!!status.pending && <p><LastError>{status.pending}</LastError></p>}
      {show_logs}
    </Callout>
  }
  if (status.state === 'running')
    return <Callout intent={Intent.PRIMARY} icon={<Spinner size={16} />} title="Starting your batch…">
      <p><code className={Classes.CODE}>qa batch</code> started {when}. Its runs will show up here.</p>
      {show_logs}
    </Callout>
  return <Callout intent={Intent.WARNING} icon="warning-sign" title="qa batch didn't start any run">
    <p>It finished {when}. Maybe there were no inputs, or all the runs already existed.</p>
    {show_logs}
  </Callout>
}

export const SubmissionCallout = ({ project, batch, has_runs, onFinished }) => {
  const [latest] = batchSubmissions(batch)
  if (!latest) return null
  return <LatestSubmissionCallout key={latest.id} project={project} submission={latest} has_runs={has_runs} onFinished={onFinished} />
}
