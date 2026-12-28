// Admin → Storage → Database: what takes space in QA-Board's own database (backend/database_size.py), and deleting what
// the server's jobs leave in it: what old scans found, old jobs with their logs (backend/jobs/clean_history.py).
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Card, Classes, HTMLTable, Intent } from "@blueprintjs/core";
import styled from "styled-components";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { history, Link } from "../router";
import { Time } from "../settings/format";
import { Loading } from "../components/states";
import { Heading } from "../components/headings";
import { SortHeader, sortRows, useSort } from "../components/sortable";
import { ref } from "../publicIds";
import { AdminError } from "./states";
import { databaseQuery, estimateQuery, isActiveJob, startJob } from "./api";
import { CompactSwitch, JobDialog, ScheduleDialog } from "./JobForm";
import { JobStatus, formatBytes, jobUrl, number, progressSummary } from "./jobs";
import { Meter, NumberCell, Tile, Tiles } from "./tiles";


const areas = {
  scans: 'Scans of the storage',
  jobs: 'Jobs, logs and errors',
  runs: 'Runs and commits',
  inputs: 'Inputs',
  search: 'Smart search',
  usage: 'Usage and audit',
  other: 'Everything else',
};
const plural = (count, word) => `${number(count)} ${word}${count === 1 ? '' : 's'}`;
// what the quick cleanup and the suggested schedule do. "Options…" changes it
const quick = { delete_scans: true, keep_scans: 1, delete_jobs: true, jobs_older_than: '3months' };
const weekly = { name: 'Old scans and jobs', kind: 'clean_history', cron: '40 4 * * 0', params: { ...quick, dry_run: false } };

const Row = styled.div`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
`;

const CleanHistory = ({ schedule, last_job }) => {
  const queryClient = useQueryClient();
  const { data: estimate, isPending, error } = useQuery(estimateQuery('clean_history', quick));
  const [confirming, setConfirming] = useState(false);
  const [compact, setCompact] = useState(false);
  const [busy, setBusy] = useState(false);
  const [options, setOptions] = useState(false);
  const [scheduling, setScheduling] = useState(null);
  const running = isActiveJob(last_job);
  const nothing = estimate && !estimate.timeout && !estimate.scans && !estimate.jobs;
  const what = estimate && !estimate.timeout
    ? <><strong>{plural(estimate.scans, 'old scan')}</strong>{estimate.scan_bytes > 0 && ` (about ${formatBytes(estimate.scan_bytes)}, ${plural(estimate.scan_rows, 'row')})`} and <strong>{plural(estimate.jobs, 'job')}</strong> that ended over 3 months ago</>
    : <>all the scans but the latest, and the jobs that ended over 3 months ago</>;
  const start = () => {
    setBusy(true);
    startJob(queryClient, 'clean_history', { ...quick, compact, dry_run: false })
      .then(job => history.push(jobUrl(job)))
      .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => { setBusy(false); setConfirming(false); });
  };
  return <Card compact role="region" aria-label="Old scans and jobs" style={{ marginBottom: 24 }}>
    <Heading look={5}>Old scans and jobs</Heading>
    <p>
      Each scan saves the folders it finds, and each job its log and errors. They stay until you delete them.
      {' '}{isPending ? 'Counting the old ones…'
        : error ? <span className={Classes.INTENT_DANGER}>{errorMessage(error)}</span>
          : nothing ? 'There are no old ones to delete.'
            : <>You can delete {what}. No file, run or result is deleted.</>}
    </p>
    <Row>
      <Button icon="trash" intent={Intent.DANGER} variant="outlined" text="Delete them…" disabled={isPending || nothing || running} onClick={() => setConfirming(true)}/>
      <Button icon="cog" variant="minimal" text="Options…" onClick={() => setOptions(true)}/>
      {!schedule && <Button icon="time" variant="minimal" text="Do it every week…" onClick={() => setScheduling(weekly)}/>}
    </Row>
    {schedule && <p style={{ margin: '12px 0 0' }}>
      {schedule.enabled ? <>Scheduled: <strong>{schedule.name}</strong>, next <Time iso={schedule.next_run_at} never="—"/>.</> : <>The schedule <strong>{schedule.name}</strong> is disabled.</>}
      {' '}<Button variant="minimal" size="small" text="Edit" aria-label={`Edit ${schedule.name}`} onClick={() => setScheduling(schedule)}/>
    </p>}
    {last_job && <p style={{ margin: '12px 0 0' }}>
      Last cleanup: <Link to={jobUrl(last_job)}>#{ref(last_job)}</Link> <JobStatus job={last_job}/> <Time iso={last_job.created_at}/>
      <span className={Classes.TEXT_MUTED}> · {progressSummary(last_job)}</span>
    </p>}
    <Alert isOpen={confirming} intent={Intent.DANGER} icon="trash" confirmButtonText="Delete them" cancelButtonText="Cancel" loading={busy} onConfirm={start} onCancel={() => setConfirming(false)} style={{ maxWidth: 520 }}>
      <p>Delete {what}? It can't be undone.</p>
      <CompactSwitch checked={compact} onChange={() => setCompact(!compact)}/>
    </Alert>
    {options && <JobDialog kind="clean_history" initial={{ ...quick, dry_run: true }} isOpen onClose={() => setOptions(false)}/>}
    {scheduling && <ScheduleDialog isOpen schedule={scheduling} onClose={() => setScheduling(null)}/>}
  </Card>;
};

const SHOWN = 12;
const Tables = ({ tables }) => {
  const [all, setAll] = useState(false);
  const [sort, onSort] = useSort({ key: 'bytes', desc: true });
  const max = Math.max(1, ...tables.map(table => table.bytes));
  const sorted = sortRows(tables, sort, (row, key) => key === 'area' ? areas[row.area] : row[key]);
  return <section aria-label="Tables">
    <Heading look={4}>Tables</Heading>
    <div style={{ overflowX: 'auto' }}>
      <HTMLTable compact style={{ width: '100%' }} aria-label="Tables">
        <thead><tr>
          <SortHeader column="name" sort={sort} onSort={onSort}>Table</SortHeader>
          <SortHeader column="area" sort={sort} onSort={onSort}>What it's for</SortHeader>
          <SortHeader column="bytes" sort={sort} onSort={onSort} first="desc">On disk</SortHeader>
          <SortHeader column="index_bytes" sort={sort} onSort={onSort} numeric>of which indexes</SortHeader>
          <SortHeader column="rows" sort={sort} onSort={onSort} numeric title="PostgreSQL's estimate">Rows</SortHeader>
          <SortHeader column="dead_rows" sort={sort} onSort={onSort} numeric title="Deleted or changed rows whose space PostgreSQL hasn't made reusable yet: it does by itself">Dead rows</SortHeader>
        </tr></thead>
        <tbody>
          {(all ? sorted : sorted.slice(0, SHOWN)).map(table => <tr key={table.name}>
            <td><code>{table.name}</code></td>
            <td>{areas[table.area] ?? table.area}</td>
            <td><Meter value={table.bytes / max}>{formatBytes(table.bytes)}</Meter></td>
            <NumberCell>{formatBytes(table.index_bytes)}</NumberCell>
            <NumberCell>{number(table.rows)}</NumberCell>
            <NumberCell>{number(table.dead_rows)}</NumberCell>
          </tr>)}
        </tbody>
      </HTMLTable>
    </div>
    {tables.length > SHOWN && <Button variant="minimal" style={{ marginTop: 8 }} icon={all ? 'chevron-up' : 'chevron-down'} text={all ? `Show the first ${SHOWN}` : `Show all ${tables.length}`} onClick={() => setAll(!all)}/>}
  </section>;
};

export const Database = () => {
  const { data, isPending, error, refetch } = useQuery(databaseQuery);
  if (isPending) return <Loading label="Measuring the database"/>;
  if (error) return <AdminError error={error} refetch={refetch} what="the database's size"/>;
  const by_area = data.areas ?? {};
  const share = bytes => data.bytes ? `${Math.round(100 * (bytes ?? 0) / data.bytes)}% of the database` : undefined;
  return <>
    <p className={Classes.TEXT_MUTED} style={{ marginTop: 0 }}>
      The PostgreSQL database where QA-Board keeps runs, metrics, inputs... Runs' files are elsewhere: see <Link to="/admin/storage">Clean up</Link>.
    </p>
    <Tiles>
      <Tile label="The whole database" value={formatBytes(data.bytes)}/>
      {['scans', 'jobs', 'runs', 'inputs'].map(area => <Tile key={area} label={areas[area]} value={formatBytes(by_area[area])} detail={share(by_area[area])}/>)}
    </Tiles>
    <CleanHistory schedule={data.schedule} last_job={data.last_job}/>
    <Tables tables={data.tables ?? []}/>
  </>;
};
