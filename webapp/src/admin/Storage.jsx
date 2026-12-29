// Admin → Storage: clean the storage with server jobs, explore what scans found, quotas, and where files go.
// The jobs themselves, all of them, and their schedules are in Admin → Jobs (Jobs.jsx): this section shows the latest.
import { useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Classes, HTMLTable, Intent, Tag, Tooltip } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { history, Link } from "../routing/router";
import { Time } from "../settings/format";
import { AdminError } from "./states";
import { jobsQuery, scansQuery, deleteScan, pendingRequestsQuery } from "./api";
import { JobStatus, number, formatBytes, kindsOf } from "./jobs";
import { KindsBar } from "./ScanExplorer";
import { JobCards, JobsTable, ShowButton, Workers } from "./Jobs";
import { Database } from "./Database";
import { StorageLocations } from "./StorageLocations";
import { DataFolders } from "./DataFolders";
import { Buckets } from "./Buckets";
import { AdminQuotas } from "../quotas/AdminQuotas";
import { AdminTabs, useAdminTab } from "./AdminTabs";
import { Heading } from "../components/headings";


const actions = [
  {
    kind: 'hard_delete',
    initial: { runs: 'deleted' },
    title: 'Hard-delete deleted runs',
    description: "When users delete runs, QA-Board deletes their files but keeps their metadata. Delete them for good: their rows, and what's left of their files. Milestones are kept.",
  },
  {
    kind: 'hard_delete',
    initial: { runs: 'missing_files' },
    title: 'Purge runs whose files are gone',
    description: "Runs whose folder was deleted outside QA-Board (quota scripts, users...) stay listed, without files. Delete their metadata. No file is deleted, milestones are kept.",
  },
  {
    kind: 'delete_artifacts',
    title: 'Delete artifacts',
    description: "Delete what qa save-artifacts saved for commits without recent runs (builds, configurations...). Milestones' artifacts are kept, and QA-Board can recreate them.",
  },
  {
    kind: 'garbage_collect',
    title: 'Delete old results',
    description: "Delete the files of old runs, after how long each project keeps them (its Admin → Retention page), like qaboard_clean. The default and the maximum are in Settings → Storage.",
  },
  {
    kind: 'scan_storage',
    title: 'Scan the storage',
    description: "Walk the projects' folders and find what QA-Board doesn't track: exports, runs it doesn't know, leftovers of deleted runs, other files. Then explore them by size and owner, and delete them.",
  },
  {
    kind: 'measure_deleted',
    title: "Measure what deleted runs left",
    description: "Deleting runs keeps their manifests, and files the manifests didn't list. QA-Board now measures them when it deletes runs: measure those deleted before, so users see them in Storage usage.",
  },
];

const LATEST_SCANS = 3;

const Scans = () => {
  const queryClient = useQueryClient();
  const { data: scans = [], isPending, error, refetch } = useQuery(scansQuery);
  const [all, setAll] = useState(false);
  const [deleting, setDeleting] = useState(null);
  const [busy, setBusy] = useState(false);
  if (isPending) return null;
  if (error) return <AdminError error={error} refetch={refetch} what="the scans"/>;
  if (scans.length === 0) return null;
  const max = Math.max(0, ...scans.map(scan => scan.bytes));
  const shown = all ? scans : scans.slice(0, LATEST_SCANS);
  const remove = scan => {
    setBusy(true);
    deleteScan(queryClient, scan.id)
      .then(() => toaster.show({ message: `Deleted scan #${scan.id}`, intent: Intent.SUCCESS, timeout: 3000 }))
      .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => { setBusy(false); setDeleting(null); });
  };
  return <section aria-label="Scans" style={{ marginBottom: 32 }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 10 }}>
      <Heading look={4} style={{ margin: 0 }}>Scans</Heading>
      {scans.length > LATEST_SCANS && <ShowButton shown={all} onClick={() => setAll(!all)} what={`the ${scans.length - LATEST_SCANS} older scans`}/>}
      {scans.length > 1 && <Link to="/admin/storage/database">Delete old scans</Link>}
    </div>
    <div style={{ overflowX: 'auto' }}>
      <HTMLTable compact interactive style={{ width: '100%' }} aria-label="Scans">
        <thead><tr><th>Scan</th><th>Status</th><th>On disk</th><th>Not tracked</th><th>Files</th><th>Errors</th><th title="Roughly what its results take in QA-Board's database">In the database</th><th>Finished</th><th><span className={Classes.TEXT_MUTED}>Actions</span></th></tr></thead>
        <tbody>
          {shown.map(scan => {
            const running = scan.status === 'running' || ['queued', 'running'].includes(scan.job?.status);
            return <tr key={scan.id} onClick={event => { if (!event.target.closest('a, button')) history.push(`/admin/storage/scans/${scan.id}`); }} style={{ cursor: 'pointer' }}>
              <td style={{ minWidth: 200 }}>
                <Link to={`/admin/storage/scans/${scan.id}`}><strong>Scan #{scan.id}</strong></Link>
                <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, overflowWrap: 'anywhere' }}>{scan.roots.length} folders{scan.roots.length ? `: ${scan.roots.slice(0, 2).join(', ')}${scan.roots.length > 2 ? '…' : ''}` : ''}</div>
              </td>
              <td>{scan.job ? <JobStatus job={scan.job}/> : <Tag minimal>{scan.status}</Tag>}</td>
              <td><KindsBar kinds={scan.by_kind} bytes={scan.bytes} max={max}/></td>
              <td><strong>{formatBytes(scan.untracked_bytes)}</strong></td>
              <td>{number(scan.files)}</td>
              <td>{scan.errors ? <Tag minimal intent={Intent.DANGER} round>{number(scan.errors)}</Tag> : <span className={Classes.TEXT_MUTED}>—</span>}</td>
              <td>{scan.database ? <span title={`About ${number(scan.database.rows)} rows`}>~{formatBytes(scan.database.bytes)}</span> : <span className={Classes.TEXT_MUTED}>—</span>}</td>
              <td><Time iso={scan.finished_at} never="—"/></td>
              <td>
                <Tooltip content={running ? 'Cancel its job first' : 'Delete what it found (not the files)'} hoverOpenDelay={300}>
                  <Button variant="minimal" icon="trash" aria-label={`Delete scan #${scan.id}`} disabled={running} onClick={() => setDeleting(scan)}/>
                </Tooltip>
              </td>
            </tr>;
          })}
        </tbody>
      </HTMLTable>
    </div>
    <Alert
      isOpen={!!deleting}
      intent={Intent.DANGER}
      icon="trash"
      confirmButtonText="Delete the scan"
      cancelButtonText="Cancel"
      loading={busy}
      onConfirm={() => remove(deleting)}
      onCancel={() => setDeleting(null)}
    >
      <p>Delete what scan #{deleting?.id} found? The files stay on disk: only the scan's results are deleted.</p>
    </Alert>
  </section>;
};

const LATEST_JOBS = 5;
const storage_jobs = '/admin/jobs?kind=storage';

// The latest storage jobs, to follow what was just started: Admin → Jobs has them all, and the schedules
const LatestJobs = () => {
  const { data, isPending, error, refetch } = useInfiniteQuery(jobsQuery({ kind: kindsOf('storage') }));
  const jobs = data?.pages[0]?.jobs ?? [];
  return <section aria-label="Latest storage jobs" style={{ marginBottom: 32 }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 10, flexWrap: 'wrap' }}>
      <Heading look={4} style={{ margin: 0 }}>Latest jobs</Heading>
      <Link to={storage_jobs}>All storage jobs and their schedules</Link>
    </div>
    {error && <AdminError error={error} refetch={refetch} what="the jobs"/>}
    {!isPending && !error && <>
      <div style={{ marginBottom: 12 }}><Workers workers={data?.pages[0]?.workers} queued={jobs.some(job => job.status === 'queued')}/></div>
      {jobs.length === 0
        ? <p className={Classes.TEXT_MUTED}>No storage jobs yet. Those you start here, and those of the schedules, show up here and in <Link to="/admin/jobs">Jobs</Link>.</p>
        : <JobsTable jobs={jobs.slice(0, LATEST_JOBS)}/>}
    </>}
  </section>;
};

const CleanUp = () => <>
  <JobCards actions={actions} label="Clean the storage"/>
  <Scans/>
  <LatestJobs/>
</>;

// /admin/storage is the first tab. Jobs is Admin → Jobs, showing the storage's: /admin/storage/jobs, the first tab's
// URL before jobs had their section, opens it too
export const storage_tabs = [
  { id: 'clean-up', title: 'Clean up', icon: 'clean' },
  { id: 'quotas', title: 'Quotas', icon: 'pie-chart' },
  { id: 'locations', title: 'Where files go', icon: 'folder-open' },
  { id: 'database', title: 'Database', icon: 'database' },
  { id: 'jobs', title: 'Jobs', icon: 'automatic-updates', to: storage_jobs },
];

export const Storage = () => {
  const tab = useAdminTab(storage_tabs);
  const { data: pending } = useQuery(pendingRequestsQuery);
  const tabs = storage_tabs.map(t => t.id === 'quotas' && pending?.storage ? { ...t, count: pending.storage, intent: Intent.WARNING } : t);
  return <>
    <AdminTabs section="storage" tabs={tabs} selected={tab} label="Storage">
      {tab.id === 'clean-up' && <CleanUp/>}
      {tab.id === 'database' && <Database/>}
      {tab.id === 'quotas' && <AdminQuotas/>}
      {tab.id === 'locations' && <>
        <StorageLocations/>
        <Buckets/>
        <DataFolders/>
      </>}
    </AdminTabs>
  </>;
};

export default Storage;
