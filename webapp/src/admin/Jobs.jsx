// Admin → Jobs: the server's background jobs, whatever they do (clean the storage, update users' groups, export files,
// index inputs...), their schedules, and the workers that run them (`qaboard-admin jobs worker`, next to the backend).
// A job's page (JobDetail.jsx) shows its progress and errors. Storage starts its own jobs, and links here.
import { useEffect, useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation } from "react-router";
import { Alert, Button, ButtonGroup, Card, Classes, Collapse, HTMLSelect, HTMLTable, InputGroup, Intent, Switch, Tag, Tooltip } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { history, Link } from "../router";
import { Time } from "../settings/format";
import { Loading, NonIdealState } from "../components/states";
import { AdminError } from "./states";
import { jobsQuery, schedulesQuery, saveSchedule, deleteSchedule, runSchedule } from "./api";
import { JobStatus, kind_labels, progressSummary, nbErrors, number, formatDuration, jobDuration, isStale, jobUrl, job_groups, kindsOf } from "./jobs";
import { JobDialog, ScheduleDialog, kind_icons } from "./JobForm";
import { ref } from '../publicIds';
import { Callout, Heading } from "../components/headings";


// Jobs only run if a worker does: admins must know when none does
export const Workers = ({ workers, queued }) => {
  const online = workers?.online ?? [];
  if (online.length > 0)
    return <span className={Classes.TEXT_MUTED} data-testid="workers">
      <Tag minimal intent={Intent.SUCCESS} round icon="pulse">{online.length} worker{online.length === 1 ? '' : 's'}</Tag>
      {' '}ready to run jobs
    </span>;
  return <Callout intent={queued ? Intent.DANGER : Intent.WARNING} title="No worker is running jobs" data-testid="workers">
    {queued ? 'Queued jobs will wait until one starts. ' : ''}
    The backend starts one next to the server, unless <code>QABOARD_JOBS_WORKER=0</code>: check the backend's logs,
    or run <code>qaboard-admin jobs worker</code>.
    {workers?.last_seen_at && <> The last one was seen <Time iso={workers.last_seen_at}/>.</>}
  </Callout>;
};


export const JobsTable = ({ jobs }) => <div style={{ overflowX: 'auto' }}>
  <HTMLTable compact interactive style={{ width: '100%' }} aria-label="Jobs">
    <thead>
      <tr>
        <th>Job</th>
        <th>Status</th>
        <th>Progress</th>
        <th>Errors</th>
        <th>Started by</th>
        <th>Created</th>
        <th>Duration</th>
      </tr>
    </thead>
    <tbody>
      {jobs.map(job => {
        const errors = nbErrors(job);
        return <tr key={job.id} onClick={event => { if (!event.target.closest('a')) history.push(jobUrl(job)); }} style={{ cursor: 'pointer' }}>
          <td style={{ minWidth: 220 }}>
            <Link to={jobUrl(job)}><strong>#{ref(job)} {job.kind_label ?? kind_labels[job.kind] ?? job.kind}</strong></Link>
            <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, overflowWrap: 'anywhere' }}>{job.description}</div>
          </td>
          <td>
            <JobStatus job={job}/>
            {job.waits_for && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>after <Link to={jobUrl(job.waits_for)}>#{ref(job.waits_for)}</Link></div>}
            {isStale(job) && <div><Tag minimal intent={Intent.WARNING}>No news from its worker</Tag></div>}
          </td>
          <td style={{ minWidth: 180 }}>{progressSummary(job)}</td>
          <td>{errors ? <Tag minimal intent={Intent.DANGER} round>{number(errors)}</Tag> : <span className={Classes.TEXT_MUTED}>—</span>}</td>
          <td style={{ overflowWrap: 'anywhere' }}>{job.created_by ?? '—'}</td>
          <td><Time iso={job.created_at}/></td>
          <td style={{ whiteSpace: 'nowrap' }}>{formatDuration(jobDuration(job)) || <span className={Classes.TEXT_MUTED}>—</span>}</td>
        </tr>;
      })}
    </tbody>
  </HTMLTable>
</div>;


// What people type, once they pause
const useDebounced = (value, delay = 300) => {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
};

const status_options = [
  { value: '', label: 'Any status' },
  { value: 'queued,running', label: 'Queued or running' },
  { value: 'queued', label: 'Queued' },
  { value: 'running', label: 'Running' },
  { value: 'done', label: 'Done' },
  { value: 'done_with_errors,failed', label: 'Went wrong' },
  { value: 'done_with_errors', label: 'Done with errors' },
  { value: 'failed', label: 'Failed' },
  { value: 'cancelled', label: 'Cancelled' },
];

// filters: {kind: "" for all of them, else a kind or a group of kinds (jobs.jsx job_groups), status, q: words to find},
// in the URL: Storage's Jobs tab links here
const JobsList = ({ filters, setFilters }) => {
  const { kind: filter, status, q } = filters;
  const searched = useDebounced(q.trim());
  const { data, isPending, error, refetch, hasNextPage, fetchNextPage, isFetchingNextPage, isFetching } = useInfiniteQuery(jobsQuery({ kind: kindsOf(filter), status, q: searched }));
  const jobs = data?.pages.flatMap(page => page.jobs) ?? [];
  const workers = data?.pages[0]?.workers;
  const kinds = data?.pages[0]?.kinds ?? {};
  const options = [
    { value: '', label: 'All kinds' },
    ...Object.entries(job_groups).map(([value, group]) => ({ value, label: `${group.label} jobs` })),
    ...Object.entries({ ...kind_labels, ...kinds }).sort(([, a], [, b]) => a.localeCompare(b)).map(([value, label]) => ({ value, label })),
  ];
  if (filter && !options.some(option => option.value === filter)) options.push({ value: filter, label: filter });
  const filtered = !!(filter || status || searched);
  return <section aria-label="Jobs" style={{ marginBottom: 32 }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 10, flexWrap: 'wrap' }}>
      <Heading look={4} style={{ margin: 0 }}>Jobs</Heading>
      <InputGroup
        type="search" leftIcon="search" aria-label="Find jobs" style={{ width: 340 }}
        placeholder="Find: project, path, user, #id, error…" value={q}
        onChange={event => setFilters({ q: event.target.value })}
        rightElement={isFetching && !isFetchingNextPage && searched ? <Tag minimal>…</Tag> : undefined}
      />
      <HTMLSelect aria-label="Which jobs" value={filter} onChange={event => setFilters({ kind: event.target.value })} options={options}/>
      <HTMLSelect aria-label="Status" value={status} onChange={event => setFilters({ status: event.target.value })} options={status_options}/>
      {filtered && <Button variant="minimal" icon="cross" text="Clear" onClick={() => setFilters({ kind: '', status: '', q: '' })}/>}
    </div>
    {isPending && <Loading label="Loading the jobs"/>}
    {error && <AdminError error={error} refetch={refetch} what="the jobs"/>}
    {!isPending && !error && <>
      <div style={{ marginBottom: 12 }}><Workers workers={workers} queued={jobs.some(job => job.status === 'queued')}/></div>
      {jobs.length === 0
        ? filtered
          ? <NonIdealState icon="filter" title="No jobs match" action={<Button text="Show all jobs" onClick={() => setFilters({ kind: '', status: '', q: '' })}/>}/>
          : <NonIdealState icon="history" title="No jobs yet" description="Jobs you start, and those of the schedules, show up here, with their progress and errors."/>
        : <>
          <JobsTable jobs={jobs}/>
          {hasNextPage && <div style={{ display: 'flex', justifyContent: 'center', marginTop: 12 }}>
            <Button variant="minimal" icon="chevron-down" text="Older jobs" loading={isFetchingNextPage} onClick={() => fetchNextPage()}/>
          </div>}
        </>}
    </>}
  </section>;
};


// Shows or hides a long list, the section's header says what's in it
export const ShowButton = ({ shown, onClick, what }) => <Button
  variant="minimal" size="small" icon={shown ? 'chevron-up' : 'chevron-down'} text={shown ? 'Hide' : `Show ${what}`}
  aria-expanded={shown} onClick={onClick}
/>;

const went_wrong = ['failed', 'done_with_errors'];

// In a line: what the schedules do next, and if some went wrong
const SchedulesSummary = ({ schedules }) => {
  const enabled = schedules.filter(schedule => schedule.enabled);
  const next = enabled.filter(schedule => schedule.next_run_at).sort((a, b) => a.next_run_at.localeCompare(b.next_run_at))[0];
  const wrong = enabled.filter(schedule => went_wrong.includes(schedule.last_job?.status)).length;
  return <span className={Classes.TEXT_MUTED} data-testid="schedules-summary">
    {enabled.length} of {schedules.length} enabled
    {next && <> · next: {next.name}, <Time iso={next.next_run_at}/></>}
    {wrong > 0 && <> · <Tag minimal intent={Intent.WARNING} round>last run went wrong for {wrong}</Tag></>}
  </span>;
};

const Schedules = () => {
  const queryClient = useQueryClient();
  const { data: schedules = [], isPending, error, refetch } = useQuery(schedulesQuery);
  const [editing, setEditing] = useState(null);  // {} for a new one
  const [deleting, setDeleting] = useState(null);
  // a few fit, more push the jobs far down
  const [expanded, setExpanded] = useState(null);
  const shown = expanded ?? schedules.length <= 3;
  const fail = error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 });

  const toggle = schedule => saveSchedule(queryClient, schedule.id, { enabled: !schedule.enabled })
    .then(saved => toaster.show({ message: `"${saved.name}" is ${saved.enabled ? 'enabled' : 'disabled'}`, intent: Intent.SUCCESS, timeout: 3000 }))
    .catch(fail);
  const run = schedule => runSchedule(queryClient, schedule.id)
    .then(job => history.push(jobUrl(job)))
    .catch(fail);
  const remove = schedule => deleteSchedule(queryClient, schedule.id)
    .then(() => toaster.show({ message: `Deleted "${schedule.name}"`, intent: Intent.SUCCESS, timeout: 3000 }))
    .catch(fail)
    .finally(() => setDeleting(null));

  return <section aria-label="Schedules" style={{ marginBottom: 32 }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 10 }}>
      <Heading look={4} style={{ margin: 0 }}>Schedules</Heading>
      {schedules.length > 0 && <SchedulesSummary schedules={schedules}/>}
      <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
        {schedules.length > 0 && <ShowButton shown={shown} onClick={() => setExpanded(!shown)} what={`the ${schedules.length} schedules`}/>}
        <Button icon="add" text="New schedule" onClick={() => setEditing({})}/>
      </span>
    </div>
    {isPending && <Loading label="Loading the schedules"/>}
    {error && <AdminError error={error} refetch={refetch} what="the schedules"/>}
    {!isPending && !error && (schedules.length === 0
      ? <p className={Classes.TEXT_MUTED}>
        No schedules. Replace the server's cron jobs (e.g. <code>qaboard_clean</code>) with schedules: their runs are listed here, with their errors.
      </p>
      : <Collapse isOpen={shown}><div style={{ overflowX: 'auto' }}>
        <HTMLTable compact style={{ width: '100%' }} aria-label="Schedules">
          <thead>
            <tr>
              <th>Schedule</th>
              <th>When</th>
              <th>Next run</th>
              <th>Last run</th>
              <th>Enabled</th>
              <th><span className={Classes.TEXT_MUTED}>Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {schedules.map(schedule => <tr key={schedule.id}>
              <td style={{ minWidth: 220, maxWidth: 420 }}>
                <strong>{schedule.name}</strong>
                {/* one line: the full description on hover */}
                <div className={`${Classes.TEXT_MUTED} ${Classes.TEXT_OVERFLOW_ELLIPSIS}`} style={{ fontSize: 12 }} title={schedule.description}>{schedule.description}{schedule.params?.dry_run ? ' (dry run)' : ''}</div>
              </td>
              <td><code>{schedule.cron}</code> <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>{schedule.timezone}</span></td>
              <td>{schedule.enabled ? <Time iso={schedule.next_run_at} never="—"/> : <span className={Classes.TEXT_MUTED}>Disabled</span>}</td>
              <td>
                {schedule.last_job
                  ? <Link to={jobUrl(schedule.last_job)} style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                    <JobStatus job={schedule.last_job}/> <Time iso={schedule.last_job.created_at}/>
                  </Link>
                  : <span className={Classes.TEXT_MUTED}>Never</span>}
                {schedule.last_message && <div style={{ fontSize: 12 }} className={Classes.INTENT_WARNING}>{schedule.last_message}</div>}
              </td>
              <td><Switch checked={schedule.enabled} onChange={() => toggle(schedule)} aria-label={`Enable ${schedule.name}`} style={{ marginBottom: 0 }}/></td>
              {/* oxlint-disable-next-line jsx-a11y/control-has-associated-label -- its buttons have their labels */}
              <td style={{ whiteSpace: 'nowrap' }}>
                <ButtonGroup variant="minimal">
                  <Tooltip content="Run it now" hoverOpenDelay={300}><Button icon="play" aria-label={`Run ${schedule.name} now`} onClick={() => run(schedule)}/></Tooltip>
                  <Tooltip content="Edit" hoverOpenDelay={300}><Button icon="edit" aria-label={`Edit ${schedule.name}`} onClick={() => setEditing(schedule)}/></Tooltip>
                  <Tooltip content="Delete" hoverOpenDelay={300}><Button icon="trash" aria-label={`Delete ${schedule.name}`} onClick={() => setDeleting(schedule)}/></Tooltip>
                </ButtonGroup>
              </td>
            </tr>)}
          </tbody>
        </HTMLTable>
      </div></Collapse>)}
    {editing && <ScheduleDialog isOpen schedule={editing} onClose={() => setEditing(null)}/>}
    <Alert
      isOpen={!!deleting}
      intent={Intent.DANGER}
      icon="trash"
      confirmButtonText="Delete"
      cancelButtonText="Cancel"
      onConfirm={() => remove(deleting)}
      onCancel={() => setDeleting(null)}
    >
      <p>Delete the schedule "{deleting?.name}"? Its past jobs stay listed.</p>
    </Alert>
  </section>;
};



// Cards that start a job, each with what it does: [{kind, initial?, title, description}]
export const JobCards = ({ actions, label }) => {
  const [starting, setStarting] = useState(null);
  return <>
    <section aria-label={label} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: 12, marginBottom: 28 }}>
      {actions.map(action => <Card key={action.title} compact style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <Heading look={5} style={{ margin: 0 }}>{action.title}</Heading>
        <p className={Classes.TEXT_MUTED} style={{ margin: 0, flex: 1 }}>{action.description}</p>
        <div><Button icon={kind_icons[action.kind]} text="Start…" aria-label={`Start: ${action.title}`} onClick={() => setStarting(action)}/></div>
      </Card>)}
    </section>
    {starting && <JobDialog kind={starting.kind} initial={starting.initial} title={starting.title} isOpen onClose={() => setStarting(null)}/>}
  </>;
};

// The jobs about runs rather than the storage. Storage's are in its section (Storage.jsx)
const maintenance = [
  {
    kind: 'fail_stuck_runs',
    title: 'Fail stuck runs',
    description: "Runs still waiting or running after a week: their job died without telling QA-Board. Mark them as failed, so they're out of the way in Runs activity, and users can redo them. Nothing is deleted.",
  },
];

// /admin/jobs, ?kind=, ?status= and ?q= filter the list
const filter_keys = ['kind', 'status', 'q'];
export const Jobs = () => {
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  const filters = Object.fromEntries(filter_keys.map(key => [key, search.get(key) ?? '']));
  const setFilters = changes => {
    const next = new URLSearchParams();
    for (const key of filter_keys) {
      const value = key in changes ? changes[key] : filters[key];
      if (value) next.set(key, value);
    }
    const query = next.toString();
    history.replace(`/admin/jobs${query ? `?${query}` : ''}`);
  };
  return <>
    <p className={Classes.TEXT_MUTED} style={{ maxWidth: 760 }}>
      What the server does in the background: cleaning the storage (started from <Link to="/admin/storage">Storage</Link>),
      updating users' groups, exports, indexing inputs... Schedules start them on their own.
    </p>
    <JobCards actions={maintenance} label="Start a job"/>
    <Schedules/>
    <JobsList filters={filters} setFilters={setFilters}/>
  </>;
};

export default Jobs;
