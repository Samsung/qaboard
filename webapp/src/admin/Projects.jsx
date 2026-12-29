// Admin → Projects: every project's runs, the share that was deleted, what they take on disk, inputs, people: which are
// alive, which to clean (backend/projects_overview.py). Select some to clean them right there, without filling in a
// job's form: the jobs are Storage's (hard_delete, garbage_collect, measure_deleted).
import { useMemo, useState } from "react";
import { useLocation } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnchorButton, Button, Checkbox, Classes, Dialog, DialogBody, DialogFooter, FormGroup, HTMLSelect, HTMLTable, InputGroup, Intent, Tag } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { history, Link } from "../routing/router";
import { Time } from "../settings/format";
import { Loading } from "../components/states";
import { Callout } from "../components/headings";
import { SortHeader, sortRows, useSort } from "../components/sortable";
import { project_url } from "../routing/selection";
import { ref } from "../publicIds";
import { AdminError } from "./states";
import { estimateQuery, projectsOverviewQuery, projects_csv_url, startJob, usageProjectsQuery } from "./api";
import { JobDialog } from "./JobForm";
import { formatBytes, jobUrl, number } from "./jobs";
import { Status, paramsFor } from "./Usage";
import { Meter, NumberCell, Tile, Tiles } from "./tiles";
import { plural_number } from "../utils/plural";


const percent = value => value === null || value === undefined ? '—' : `${value > 0 && value < 1 ? '<1' : value > 99 && value < 100 ? '>99' : Math.round(value)}%`;

// The pattern that selects only this project (jobs/params.py `exactly`): ids can have the characters of patterns
export const exactly = project_id => project_id.replace(/[*?[]/g, '[$&]');

const year = 365 * 24 * 3600 * 1000;
export const filters = {
  all: { label: 'All projects', matches: () => true },
  deleted: { label: 'With deleted runs', matches: project => project.deleted_runs > 0 },
  mostly_deleted: { label: 'Mostly deleted runs (over 50%)', matches: project => project.deleted_percent > 50 },
  idle: { label: 'No new runs for a year', matches: (project, now) => !project.last_run_at || now - Date.parse(project.last_run_at) > year },
  empty: { label: 'Without runs', matches: project => !project.runs && !project.deleted_runs },
  archived: { label: 'Archived', matches: project => !!project.archived_at },
};

const age_options = [
  { value: '1week', label: '1 week' },
  { value: '1month', label: '1 month' },
  { value: '3months', label: '3 months' },
  { value: '6months', label: '6 months' },
  { value: '1year', label: '1 year' },
];

// What people do with the projects they selected
const cleanups = {
  hard_delete: {
    title: 'Purge deleted runs',
    icon: 'trash',
    age: 'Runs created over',
    ages: [{ value: '', label: 'Any time' }, ...age_options],
    params: (projects, age) => ({ projects, runs: 'deleted', ...(age ? { created_before: age } : {}) }),
    description: "Removes for good the runs people or schedules already deleted: their rows, and what's left of their files. Milestones are kept. It can't be undone.",
  },
  garbage_collect: {
    title: 'Delete old results',
    icon: 'clean',
    age: 'Commits without new runs for',
    ages: age_options,
    params: (projects, age) => ({ projects, older_than: age }),
    description: "Deletes the files of old runs, however long the projects keep them, unless an administrator overrode a project's retention to keep them longer. The runs stay listed, as deleted: purge them later. Milestones and the reference branch are kept.",
  },
};

export const CleanupDialog = ({ kind, projects, onClose }) => {
  const queryClient = useQueryClient();
  const cleanup = cleanups[kind];
  const [age, setAge] = useState(kind === 'hard_delete' ? '1month' : '3months');
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const [options, setOptions] = useState(false);
  const params = cleanup.params(projects.map(project => exactly(project.project_id)), age);
  const estimate = useQuery({ ...estimateQuery(kind, params), enabled: kind === 'hard_delete' });
  const count = estimate.data?.timeout ? undefined : estimate.data?.total;
  const start = dry_run => {
    setBusy(dry_run ? 'dry' : 'real');
    setError(null);
    startJob(queryClient, kind, { ...params, dry_run })
      .then(job => { onClose(); history.push(jobUrl(job)); })
      .catch(error => { setError(error); setBusy(null); });
  };
  if (options) return <JobDialog kind={kind} initial={{ ...params, dry_run: true }} isOpen onClose={onClose}/>;
  const names = projects.map(project => project.project_id);
  const busy_job = error?.response?.data?.job;
  return <Dialog isOpen onClose={onClose} title={cleanup.title} icon={cleanup.icon} style={{ width: 560, maxWidth: 'calc(100vw - 32px)' }}>
    <DialogBody>
      {error && <Callout intent={Intent.DANGER} role="alert" title="The server refused it" style={{ marginBottom: 16 }}>
        {errorMessage(error)} {busy_job && <Link to={jobUrl(busy_job)}>See job #{ref(busy_job)}</Link>}
      </Callout>}
      <p>{cleanup.description}</p>
      <p style={{ overflowWrap: 'anywhere', maxHeight: 120, overflowY: 'auto' }}><strong>{plural_number(names.length, 'project')}:</strong> {names.join(', ')}</p>
      <FormGroup label={cleanup.age} labelFor="cleanup-age" inline>
        <HTMLSelect id="cleanup-age" value={age} onChange={event => setAge(event.target.value)} options={cleanup.ages}/>
        {kind === 'hard_delete' && age && ' ago'}
      </FormGroup>
      {kind === 'hard_delete' && <p role="status">
        {estimate.isPending ? 'Counting…'
          : estimate.error ? <span className={Classes.INTENT_DANGER}>{errorMessage(estimate.error)}</span>
            : count === undefined ? 'Too many to count quickly: a dry run says how many.'
              : <><strong>{plural_number(count, 'deleted run')}</strong> to purge, before leaving out the milestones.</>}
      </p>}
    </DialogBody>
    <DialogFooter actions={<>
      <Button text="Dry run" onClick={() => start(true)} loading={busy === 'dry'} disabled={!!busy || count === 0}/>
      <Button intent={Intent.DANGER} icon={cleanup.icon} text={kind === 'hard_delete' ? (count ? `Purge ${plural_number(count, 'run')}` : 'Purge') : 'Delete old results'} onClick={() => start(false)} loading={busy === 'real'} disabled={!!busy || count === 0}/>
    </>}>
      <Button variant="minimal" text="More options…" onClick={() => setOptions(true)}/>
    </DialogFooter>
  </Dialog>;
};

const sum = (rows, key) => rows.reduce((total, row) => total + (row[key] ?? 0), 0);

const SelectionBar = ({ picked, clear }) => {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState(null);
  const [busy, setBusy] = useState(false);
  const deleted = sum(picked, 'deleted_runs'), unmeasured = sum(picked, 'deleted_unmeasured');
  const measure = () => {
    setBusy(true);
    startJob(queryClient, 'measure_deleted', { projects: picked.map(project => exactly(project.project_id)) })
      .then(job => history.push(jobUrl(job)))
      .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => setBusy(false));
  };
  return <>
    <section aria-label="Selected projects" className={`${Classes.CARD} ${Classes.ELEVATION_3}`} style={{ position: 'sticky', bottom: 12, zIndex: 10, display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', marginTop: 16, padding: '10px 16px' }}>
      <span><strong>{plural_number(picked.length, 'project')}</strong>: {plural_number(sum(picked, 'runs'), 'run')} ({formatBytes(sum(picked, 'bytes'))}), {number(deleted)} deleted ({formatBytes(sum(picked, 'deleted_bytes'))} left)</span>
      <span style={{ marginLeft: 'auto', display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        {unmeasured > 0 && <Button icon="calculator" variant="minimal" text="Measure what's left" title={`What ${plural_number(unmeasured, 'deleted run')} left on disk was never measured`} loading={busy} onClick={measure}/>}
        <Button icon="clean" text="Delete old results…" onClick={() => setKind('garbage_collect')}/>
        <Button icon="trash" intent={Intent.DANGER} text="Purge deleted runs…" disabled={!deleted} onClick={() => setKind('hard_delete')}/>
        <Button icon="cross" variant="minimal" aria-label="Clear the selection" onClick={clear}/>
      </span>
    </section>
    {kind && <CleanupDialog kind={kind} projects={picked} onClose={() => setKind(null)}/>}
  </>;
};


const SHOWN = 100;
const readSearch = search => {
  const params = new URLSearchParams(search);
  return { q: params.get('q') ?? '', show: filters[params.get('show')] ? params.get('show') : 'all' };
};

export const Projects = () => {
  const location = useLocation();
  const { q, show } = readSearch(location.search);
  const setSearch = changes => {
    const next = { q, show, ...changes };
    const params = new URLSearchParams();
    if (next.q) params.set('q', next.q);
    if (next.show !== 'all') params.set('show', next.show);
    const query = params.toString();
    history.replace(`${location.pathname}${query ? `?${query}` : ''}`);
  };
  const { data, isPending, error, refetch } = useQuery(projectsOverviewQuery);
  // who used them lately: counted from the events and runs of the period, it comes later on big servers
  const [usage_params] = useState(() => paramsFor({ period: '30d' }));
  const usage = useQuery(usageProjectsQuery(usage_params));
  const [now] = useState(() => Date.now());
  const [sort, onSort] = useSort({ key: 'runs', desc: true });
  const [selected, setSelected] = useState(() => new Set());
  const [all, setAll] = useState(false);

  const projects = useMemo(() => {
    const recent = new Map((usage.data?.projects ?? []).map(project => [project.project_id, project]));
    return (data?.projects ?? []).map(project => {
      const used = recent.get(project.project_id);
      return { ...project, status: used?.status, recent_people: used?.people ?? 0, recent_runs: (used?.ci_runs ?? 0) + (used?.people_runs ?? 0) };
    });
  }, [data, usage.data]);
  if (isPending) return <Loading label="Loading the projects"/>;
  if (error) return <AdminError error={error} refetch={refetch} what="the projects"/>;

  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const listed = sortRows(projects.filter(project => filters[show].matches(project, now) && words.every(word => project.project_id.toLowerCase().includes(word))), sort);
  const shown = all ? listed : listed.slice(0, SHOWN);
  // only what people see is cleaned: filtering drops the others from the selection
  const picked = listed.filter(project => selected.has(project.project_id));
  const toggle = id => setSelected(current => {
    const next = new Set(current);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  const { totals } = data;
  const archived = projects.filter(project => project.archived_at).length;
  const recent = value => usage.data ? number(value) : usage.error ? '—' : '…';
  const max_bytes = Math.max(1, ...projects.map(project => project.bytes));
  return <section aria-label="Projects">
    <Tiles>
      <Tile label="Projects" value={number(projects.length)} detail={archived ? `${number(archived)} archived` : undefined}/>
      <Tile label="Runs" value={number(totals.runs)} detail={`${number(totals.batches)} batches, ${plural_number(totals.commits, 'commit')}`}/>
      <Tile label="Deleted runs" value={number(totals.deleted_runs)} detail={totals.deleted_percent === null ? undefined : `${percent(totals.deleted_percent)} of all runs, still in the database`}/>
      <Tile label="Runs' files" value={formatBytes(totals.bytes)}/>
      <Tile label="Left by deleted runs" value={formatBytes(totals.deleted_bytes)} detail={totals.deleted_unmeasured ? `without ${plural_number(totals.deleted_unmeasured, 'run')} never measured` : undefined}/>
      <Tile label="Inputs" value={number(totals.inputs)}/>
    </Tiles>
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', marginBottom: 12 }}>
      <InputGroup type="search" leftIcon="search" placeholder="Find projects…" aria-label="Find projects" value={q} onChange={event => setSearch({ q: event.target.value })} style={{ width: 260 }}/>
      <HTMLSelect aria-label="Which projects" value={show} onChange={event => setSearch({ show: event.target.value })} options={Object.entries(filters).map(([value, { label }]) => ({ value, label }))}/>
      <span className={Classes.TEXT_MUTED}>{plural_number(listed.length, 'project')}</span>
      <AnchorButton size="small" variant="minimal" icon="download" text="CSV" href={projects_csv_url} download/>
      {data.updated_at && <span className={Classes.TEXT_MUTED} style={{ marginLeft: 'auto', fontSize: 12 }}>Runs counted <Time iso={data.updated_at}/></span>}
    </div>
    <div style={{ overflowX: 'auto' }}>
      <HTMLTable compact style={{ width: '100%' }} aria-label="Projects">
        <thead><tr>
          <th style={{ width: 30 }}>
            <Checkbox aria-label="Select the projects listed" style={{ margin: 0 }} checked={picked.length > 0 && picked.length === listed.length} indeterminate={picked.length > 0 && picked.length < listed.length}
              onChange={() => setSelected(new Set(picked.length === listed.length ? [] : listed.map(project => project.project_id)))}/>
          </th>
          <SortHeader column="project_id" sort={sort} onSort={onSort}>Project</SortHeader>
          <SortHeader column="runs" sort={sort} onSort={onSort} numeric title="Without the deleted ones">Runs</SortHeader>
          <SortHeader column="deleted_percent" sort={sort} onSort={onSort} first="desc" title="The share of its runs that were deleted, and still are in the database">Deleted</SortHeader>
          <SortHeader column="deleted_bytes" sort={sort} onSort={onSort} numeric title="What deleted runs left on disk: manifests, files they didn't list…">Left by deleted</SortHeader>
          <SortHeader column="bytes" sort={sort} onSort={onSort} first="desc" title="What its runs' files take">On disk</SortHeader>
          <SortHeader column="inputs" sort={sort} onSort={onSort} numeric>Inputs</SortHeader>
          <SortHeader column="recent_runs" sort={sort} onSort={onSort} numeric title="In the last 30 days, with those deleted since">New runs</SortHeader>
          <SortHeader column="recent_people" sort={sort} onSort={onSort} numeric title="Who used it in the last 30 days">People</SortHeader>
          <SortHeader column="last_run_at" sort={sort} onSort={onSort} first="desc">Last run</SortHeader>
        </tr></thead>
        <tbody>
          {shown.map(project => <tr key={project.project_id}>
            <td><Checkbox aria-label={`Select ${project.project_id}`} style={{ margin: 0 }} checked={selected.has(project.project_id)} onChange={() => toggle(project.project_id)}/></td>
            <td style={{ minWidth: 180, overflowWrap: 'anywhere' }}>
              <Link to={project_url(project.project_id)}>{project.project_id}</Link>
              {' '}{project.status && project.status !== 'active' && <Status status={project.status}/>}
              {' '}{project.archived_at && <Tag minimal>Archived</Tag>}
            </td>
            <NumberCell>{number(project.runs)}</NumberCell>
            <td>{project.deleted_runs > 0
              ? <Meter value={project.deleted_percent / 100}>{percent(project.deleted_percent)} <span className={Classes.TEXT_MUTED}>({number(project.deleted_runs)})</span></Meter>
              : <span className={Classes.TEXT_MUTED}>—</span>}</td>
            <NumberCell>{project.deleted_runs > 0
              ? <span title={project.deleted_unmeasured ? `${plural_number(project.deleted_unmeasured, 'deleted run')} never measured` : undefined}>{project.deleted_unmeasured === project.deleted_runs ? 'Not measured' : `${project.deleted_unmeasured ? '≥ ' : ''}${formatBytes(project.deleted_bytes)}`}</span>
              : <span className={Classes.TEXT_MUTED}>—</span>}</NumberCell>
            <td><Meter value={project.bytes / max_bytes}>{formatBytes(project.bytes)}</Meter></td>
            <NumberCell>{number(project.inputs)}</NumberCell>
            <NumberCell>{recent(project.recent_runs)}</NumberCell>
            <NumberCell>{recent(project.recent_people)}</NumberCell>
            <td><Time iso={project.last_run_at} never="—"/></td>
          </tr>)}
        </tbody>
      </HTMLTable>
    </div>
    {listed.length === 0 && <p className={Classes.TEXT_MUTED}>No project matches.</p>}
    {listed.length > SHOWN && <Button variant="minimal" style={{ marginTop: 8 }} icon={all ? 'chevron-up' : 'chevron-down'} text={all ? `Show the first ${SHOWN}` : `Show all ${number(listed.length)}`} onClick={() => setAll(!all)}/>}
    {picked.length > 0 && <SelectionBar picked={picked} clear={() => setSelected(new Set())}/>}
    <p className={Classes.TEXT_MUTED} style={{ marginTop: 16 }}>
      New runs and people are those of the last 30 days. Runs that were purged are gone from the database, and from these numbers. Other periods: <Link to="/admin/usage/projects">Usage</Link>.
    </p>
  </section>;
};
