// Admin → Settings → Smart search: where the indexing of the inputs stands (backend/api/admin_smart_search.py): how
// many are indexed, waiting, or skipped and why (which files, examples), per project, and the job's latest runs.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, HTMLTable, Icon, Intent, Tag, Tooltip } from "@blueprintjs/core";
import styled from "styled-components";

import { errorMessage } from "../../api/http";
import { toaster } from "../../toaster";
import { Link } from "../../routing/router";
import { Time } from "../../settings/format";
import { Callout } from "../../components/headings";
import { smartSearchQuery, retrySmartSearch } from "../api";
import { JobStatus, jobUrl, number, progressSummary } from "../jobs";
import { plural_number } from "../../utils/plural";


const Panel = styled.div`
  border: 1px solid var(--qa-border);
  border-radius: 6px;
  background: var(--qa-surface);
  padding: 14px 16px;
  margin-bottom: 16px;
  .facts {
    display: grid;
    grid-template-columns: max-content minmax(0, 1fr);
    gap: 6px 16px;
    margin: 10px 0 0;
    dt { color: var(--qa-text-muted); }
    dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
  }
  .bp6-callout { margin-top: 12px; }
  h3 { font-size: 14px; margin: 18px 0 8px; }
  table { width: 100%; }
  td.n, th.n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
  @media (max-width: 520px) {
    .facts { grid-template-columns: minmax(0, 1fr); dd { margin-bottom: 6px; } }
  }
`;

// One bar: the inputs by state, a 2px gap between segments
const Meter = styled.div`
  display: flex;
  gap: 2px;
  height: 10px;
  margin: 14px 0 8px;
  > div { border-radius: 2px; min-width: 3px; }
`;

const Legend = styled.ul`
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  list-style: none;
  padding: 0;
  margin: 0;
  font-size: 13px;
  .item { display: inline-flex; align-items: center; gap: 6px; }
  .swatch { width: 10px; height: 10px; border-radius: 2px; flex: none; }
  .n { font-weight: 600; font-variant-numeric: tabular-nums; }
`;

const states = [
  { key: 'indexed', label: 'Indexed', color: 'var(--qa-text-success)', hint: "Searchable: they have an embedding of the service's model." },
  { key: 'waiting', label: 'Waiting', color: 'var(--qa-intent-primary)', hint: "New inputs, and those to try again: the next runs of the job index them." },
  { key: 'skipped', label: 'Skipped', color: 'var(--qa-side-other)', hint: "No image to index: why below." },
  { key: 'missing', label: 'Files missing', color: 'var(--qa-border)', hint: "QA-Board knows their file is gone: not tried until it's back." },
];

const percent = (part, whole) => whole ? `${Math.round(100 * part / whole)}%` : '';
const extensionLabel = extension => extension ? `.${extension}` : 'no extension';


const Reason = ({ reason, retry_after_days, onRetry, busy }) => {
  const [open, setOpen] = useState(false);
  return <>
    <tr>
      <td>
        <Button size="small" variant="minimal" icon={open ? 'chevron-down' : 'chevron-right'} text={reason.label} onClick={() => setOpen(!open)} aria-expanded={open} style={{ marginLeft: -6 }}/>
      </td>
      <td className="n">{number(reason.count)}</td>
      <td style={{ fontSize: 12 }}>
        {reason.extensions.map(e => <Tag key={e.extension} minimal style={{ margin: '0 4px 2px 0' }}>{extensionLabel(e.extension)} {number(e.count)}</Tag>)}
      </td>
      <td className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>
        {reason.final
          ? <Tooltip content="Their file won't turn into an image: the job doesn't try them again, unless runs send a preview of them, or you ask." hoverOpenDelay={300}><span>Not tried again</span></Tooltip>
          : <>Tried again after {plural_number(retry_after_days, 'day')}</>}
      </td>
      <td style={{ textAlign: 'right' }}>
        {reason.final && <Button size="small" variant="minimal" icon="refresh" text="Try again" onClick={() => onRetry([reason.reason])} loading={busy}/>}
      </td>
    </tr>
    {open && <tr>
      <td colSpan={5} style={{ background: 'var(--qa-surface-alt)' }}>
        <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginBottom: 4 }}>The latest ones</div>
        <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12 }}>
          {reason.examples.map(example => <li key={example.input_id} style={{ overflowWrap: 'anywhere' }}>
            <code>{example.database}/{example.path}</code>
            {reason.reason === 'thumbnail_failed' && example.error && <span className={Classes.TEXT_MUTED}> — {example.error.replace(/^thumbnail_failed:\s*/, '')}</span>}
          </li>)}
        </ul>
      </td>
    </tr>}
  </>;
};


const Projects = ({ projects, total }) => {
  const [all, setAll] = useState(false);
  const shown = all ? projects : projects.slice(0, 8);
  return <>
    <HTMLTable compact aria-label="Inputs by project">
      <thead><tr><th>Project</th><th className="n">Inputs</th><th className="n">Indexed</th><th className="n">Waiting</th><th className="n">Skipped</th></tr></thead>
      <tbody>
        {shown.map(p => <tr key={p.project_id}>
          <td style={{ overflowWrap: 'anywhere' }}><Link to={`/${p.project_id}/inputs`}>{p.project_id}</Link></td>
          <td className="n">{number(p.inputs)}</td>
          <td className="n">{number(p.indexed)} <span className={Classes.TEXT_MUTED}>{percent(p.indexed, p.inputs)}</span></td>
          <td className="n">{p.waiting ? number(p.waiting) : '—'}</td>
          <td className="n">{p.skipped ? number(p.skipped) : '—'}</td>
        </tr>)}
      </tbody>
    </HTMLTable>
    {projects.length > 8 && <Button size="small" variant="minimal" text={all ? 'Show fewer' : `Show all ${number(total)} projects`} onClick={() => setAll(!all)} style={{ marginTop: 4 }}/>}
  </>;
};


export const SmartSearchPanel = () => {
  const queryClient = useQueryClient();
  const { data, error, isPending, refetch, isFetching } = useQuery(smartSearchQuery);
  const [busy, setBusy] = useState(false);
  if (isPending) return null;
  if (error) return <Callout intent={Intent.WARNING} icon="warning-sign" title="Can't show the indexing of the inputs" style={{ marginBottom: 16 }}>{errorMessage(error)}</Callout>;
  const { service, enabled, stats, jobs = [], schedule } = data;

  const retry = reasons => {
    setBusy(true);
    retrySmartSearch(queryClient, reasons)
      .then(answer => toaster.show({ message: `The next runs try ${plural_number(answer.inputs, 'input')} again`, intent: Intent.SUCCESS, icon: 'tick' }))
      .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 10000 }))
      .finally(() => setBusy(false));
  };

  const status = !service.configured ? { label: 'No service', intent: Intent.NONE }
    : !enabled ? { label: 'Off', intent: Intent.NONE }
    : !service.available ? { label: 'Service unavailable', intent: Intent.DANGER }
    : stats?.waiting ? { label: 'Indexing', intent: Intent.PRIMARY }
    : { label: 'Up to date', intent: Intent.SUCCESS };

  const counts = stats ? { indexed: stats.indexed.total, waiting: stats.waiting + stats.to_retry, skipped: stats.skipped.total - stats.to_retry, missing: stats.missing_files } : {};
  const covered = stats?.inputs.covered ?? 0;
  const last_job = jobs[0];
  const last_done = jobs.find(job => job.finished_at && job.progress?.inputs_indexed !== undefined);
  const older_models = (stats?.models ?? []).filter(m => m.model !== stats.model);
  const retry_after_days = schedule?.params?.retry_after_days ?? 7;
  const final_skipped = (stats?.skipped.reasons ?? []).filter(r => r.final).reduce((total, r) => total + r.count, 0);

  return <Panel aria-label="Indexing of the inputs" data-testid="smart-search-panel">
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      <Icon icon="search-template" className={Classes.TEXT_MUTED}/>
      <strong>Indexing of the inputs</strong>
      <Tag minimal round intent={status.intent}>{status.label}</Tag>
      <Button size="small" variant="minimal" icon="refresh" aria-label="Refresh" onClick={() => refetch()} loading={isFetching} style={{ marginLeft: 'auto' }}/>
    </div>

    {!service.configured && <p className={Classes.TEXT_MUTED} style={{ margin: '10px 0 0' }}>
      Smart search needs an embeddings service: set <code>QABOARD_EMBEDDINGS_URL</code> in the server's environment, e.g. the CLIP service of <code>services/embeddings/</code>.
    </p>}
    {service.configured && !service.available && <Callout intent={Intent.DANGER} icon="error" title="The embeddings service doesn't answer">
      {service.error} The job indexes nothing until it does{stats?.model ? <>; what's below is for {stats.model}, the model it ran last</> : null}.
    </Callout>}

    {stats && <>
      <dl className="facts">
        <dt>Model</dt>
        <dd>{stats.model ? <code>{stats.model}</code> : <span className={Classes.TEXT_MUTED}>Unknown until the service answers</span>}</dd>
        <dt>Inputs</dt>
        <dd>{number(covered)} {covered !== stats.inputs.all && <span className={Classes.TEXT_MUTED}>of the {number(stats.inputs.all)} on the server, in the projects chosen below</span>}</dd>
        <dt>The job</dt>
        <dd>
          {schedule
            ? <>{schedule.enabled ? <>Scheduled <code>{schedule.cron}</code> ({schedule.timezone})</> : <strong>Its schedule is off</strong>}: {schedule.description}. <Link to="/admin/jobs?kind=index_inputs">Its runs</Link></>
            : <span className={Classes.TEXT_MUTED}>Not scheduled yet: the jobs worker schedules it when it starts with a service.</span>}
        </dd>
        {last_job && <>
          <dt>Last run</dt>
          <dd>
            <Link to={jobUrl(last_job)}>#{last_job.id}</Link> <JobStatus job={last_job}/> <Time iso={last_job.finished_at ?? last_job.started_at ?? last_job.created_at}/>
            {progressSummary(last_job) && <span className={Classes.TEXT_MUTED}> · {progressSummary(last_job)}</span>}
          </dd>
        </>}
      </dl>

      {covered > 0 && <>
        <Meter role="img" aria-label={states.map(s => `${s.label}: ${number(counts[s.key])}`).join(', ')}>
          {states.filter(s => counts[s.key] > 0).map(s => <div key={s.key} title={`${s.label}: ${number(counts[s.key])} (${percent(counts[s.key], covered)})`} style={{ flex: counts[s.key], background: s.color }}/>)}
        </Meter>
        <Legend aria-label="Inputs by state">
          {states.map(s => <li key={s.key}>
            <Tooltip content={s.hint} hoverOpenDelay={300}>
              <span className="item">
                <span className="swatch" style={{ background: s.color }}/>
                <span>{s.label}</span> <span className="n">{number(counts[s.key])}</span>
                <span className={Classes.TEXT_MUTED}>{percent(counts[s.key], covered)}</span>
              </span>
            </Tooltip>
          </li>)}
        </Legend>
        {stats.indexed.from_previews > 0 && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '6px 0 0' }}>
          {number(stats.indexed.from_files)} from their files, {number(stats.indexed.from_previews)} from previews runs sent.
        </p>}
        {last_done && counts.waiting > 0 && last_done.progress.inputs_indexed > 0 && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '6px 0 0' }}>
          The last run indexed {plural_number(last_done.progress.inputs_indexed, 'input')}: about {plural_number(Math.ceil(counts.waiting / (last_done.progress.inputs_indexed + (last_done.progress.inputs_without_image ?? 0))), 'run')} to go at that pace.
        </p>}
      </>}
      {covered === 0 && <p className={Classes.TEXT_MUTED} style={{ margin: '10px 0 0' }}>No inputs yet: runs add them.</p>}

      {stats.skipped.reasons.length > 0 && <>
        <h3>Skipped: no image to index</h3>
        <div style={{ overflowX: 'auto' }}>
          <HTMLTable compact aria-label="Skipped inputs by reason">
            <thead><tr><th>Why</th><th className="n">Inputs</th><th>Files</th><th>Next</th><th><span className={Classes.TEXT_MUTED} style={{ fontWeight: 400 }}>Action</span></th></tr></thead>
            <tbody>
              {stats.skipped.reasons.map(reason => <Reason key={reason.reason} reason={reason} retry_after_days={retry_after_days} onRetry={retry} busy={busy}/>)}
            </tbody>
          </HTMLTable>
        </div>
        {final_skipped > 0 && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '6px 0 0' }}>
          Files that aren't images aren't sent to the model, nor tried again: after you install a decoder for their format, try them again.
        </p>}
      </>}

      {stats.projects.length > 0 && <>
        <h3>By project</h3>
        <div style={{ overflowX: 'auto' }}><Projects projects={stats.projects} total={stats.projects_total}/></div>
      </>}

      {older_models.length > 0 && <Callout icon="history" title="Embeddings of other models">
        {older_models.map(m => <div key={m.model}><code>{m.model}</code>: {plural_number(m.indexed, 'input')}, last <Time iso={m.last_at}/></div>)}
        <div className={Classes.TEXT_MUTED} style={{ marginTop: 4 }}>Unused since the service runs {stats.model}: they stay in the database if you switch back.</div>
      </Callout>}
    </>}
  </Panel>;
};

export default SmartSearchPanel;
