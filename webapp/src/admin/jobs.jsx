// Admin → Jobs: how we show server jobs (api/admin_jobs.py): their status, what they did, their errors.
import { Intent, Spinner, Tag, Tooltip } from "@blueprintjs/core";

import { parseDate } from "../settings/format";
import { ref } from "../publicIds";
import { plural_number } from "../utils/plural";


// Decimal units, like IT's quotas
export const formatBytes = bytes => {
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let size = Number(bytes ?? 0);
  let unit = 0;
  while (size >= 1000 && unit < units.length - 1) {
    size /= 1000;
    unit += 1;
  }
  return unit === 0 ? `${size} B` : `${size >= 100 ? size.toFixed(0) : size.toFixed(1)} ${units[unit]}`;
};


export const kind_labels = {
  hard_delete: 'Hard-delete runs',
  garbage_collect: 'Delete old results',
  delete_artifacts: 'Delete artifacts',
  scan_storage: 'Scan the storage',
  measure_deleted: 'Measure what deleted runs left',
  fail_stuck_runs: 'Fail stuck runs',
  index_inputs: 'Index inputs for smart search',
  input_dates: 'Read the dates of inputs',
  clean_history: 'Delete old scans and jobs',
};

// A job's page. Older links, /admin/storage/jobs/<id> (in emails...), open it too
export const jobUrl = job => `/admin/jobs/${typeof job === 'object' ? ref(job) : job}`;

// Admin → Jobs' filter (?kind=): a kind, or a group of kinds. "storage": those the Storage section starts or that clean
// the storage (backend/jobs/kinds.py)
export const job_groups = {
  storage: {
    label: 'Storage',
    kinds: ['hard_delete', 'garbage_collect', 'delete_artifacts', 'storage_usage', 'delete_runs', 'measure_deleted', 'scan_storage', 'delete_paths', 'delete_exports', 'import_runs', 'clean_history'],
  },
};
// what /api/v1/admin/jobs's `kind` reads: kinds separated by commas
export const kindsOf = filter => job_groups[filter]?.kinds.join(',') ?? filter ?? '';

const statuses = {
  queued: { label: 'Queued', icon: 'time' },
  running: { label: 'Running', intent: Intent.PRIMARY },
  done: { label: 'Done', intent: Intent.SUCCESS, icon: 'tick' },
  done_with_errors: { label: 'Done with errors', intent: Intent.WARNING, icon: 'warning-sign' },
  failed: { label: 'Failed', intent: Intent.DANGER, icon: 'error' },
  cancelled: { label: 'Cancelled', icon: 'disable' },
};

export const nbErrors = job => Object.values(job?.progress?.errors ?? {}).reduce((total, count) => total + count, 0);

export const JobStatus = ({ job }) => {
  const status = statuses[job.status] ?? { label: job.status };
  const label = job.status === 'running' && job.cancel_requested ? 'Cancelling' : status.label;
  return <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center', whiteSpace: 'nowrap' }}>
    <Tag minimal intent={status.intent} icon={job.status === 'running' ? <Spinner size={12}/> : status.icon}>{label}</Tag>
    {job.dry_run && <Tooltip content="Nothing was deleted: it says what would be" hoverOpenDelay={300}><Tag minimal round>dry run</Tag></Tooltip>}
  </span>;
};

export const number = value => (value ?? 0).toLocaleString('en-US');

// One line: what the job did so far
export const progressSummary = job => {
  const progress = job.progress ?? {};
  const parts = [];
  if (progress.bytes_deleted && ['hard_delete', 'delete_artifacts', 'garbage_collect'].includes(job.kind))
    parts.push(`${formatBytes(progress.bytes_deleted)} ${job.dry_run ? 'to free' : 'freed'}`);
  if (job.kind === 'hard_delete') {
    parts.push(`${plural_number(progress.runs_deleted ?? 0, 'run')} ${job.dry_run ? 'to delete' : 'deleted'}`);
    if (progress.runs_protected) parts.push(`${number(progress.runs_protected)} kept in milestones`);
  } else if (job.kind === 'delete_artifacts') {
    parts.push(`artifacts of ${plural_number(progress.commits_deleted ?? 0, 'commit')} ${job.dry_run ? 'to delete' : 'deleted'}`);
    if (progress.artifacts_files) parts.push(`${plural_number(progress.artifacts_files, 'file')}`);
  } else if (job.kind === 'garbage_collect') {
    parts.push(`${plural_number(progress.outputs ?? 0, 'run')} ${job.dry_run ? 'to clean' : 'cleaned'}`);
    if (progress.artifacts) parts.push(`artifacts of ${plural_number(progress.artifacts, 'commit')}`);
  } else if (job.kind === 'scan_storage') {
    parts.push(`${formatBytes(progress.bytes ?? 0)} in ${plural_number(progress.files ?? 0, 'file')}`);
    if (progress.folders_total) parts.push(`${number(progress.folders_done ?? 0)}/${plural_number(progress.folders_total, 'folder')}`);
    if (progress.dirs_explored) parts.push(`${plural_number(progress.dirs_explored, 'folder')} read`);
  } else if (job.kind === 'measure_deleted') {
    parts.push(`${plural_number(progress.runs_checked ?? 0, 'run')} measured, ${formatBytes(progress.bytes_left ?? 0)} left`);
  } else if (job.kind === 'fail_stuck_runs') {
    parts.push(`${plural_number(progress.runs_failed ?? 0, 'run')} ${job.dry_run ? 'to mark as failed' : 'marked as failed'}`);
  } else if (['delete_runs', 'delete_exports', 'delete_paths'].includes(job.kind)) {
    parts.push(`${formatBytes(progress.bytes_deleted ?? 0)} freed`);
  } else if (job.kind === 'export') {
    parts.push(progress.files !== undefined ? `${plural_number(progress.files, 'file')}, ${formatBytes(progress.bytes ?? 0)}` : `${plural_number(progress.files_planned ?? 0, 'file')} to export`);
  } else if (job.kind === 'import_runs') {
    parts.push(`${plural_number(progress.runs_imported ?? 0, 'run')} added`);
  } else if (job.kind === 'index_inputs') {
    parts.push(`${plural_number(progress.inputs_indexed ?? 0, 'input')} indexed`);
    if (progress.inputs_without_image) parts.push(`${number(progress.inputs_without_image)} without an image`);
    if (progress.inputs_left !== undefined) parts.push(progress.inputs_left ? `${number(progress.inputs_left)} left` : 'none left');
  } else if (job.kind === 'input_dates') {
    parts.push(`${plural_number(progress.inputs_checked ?? 0, 'input')} checked`);
    if (progress.inputs_changed) parts.push(`${number(progress.inputs_changed)} with new dates`);
    if (progress.inputs_left) parts.push(`${number(progress.inputs_left)} left`);
  } else if (job.kind === 'clean_history') {
    parts.push(`${plural_number(progress.scans_deleted ?? 0, 'scan')} and ${plural_number(progress.jobs_deleted ?? 0, 'job')} ${job.dry_run ? 'to delete' : 'deleted'}`);
    if (progress.database_bytes_freed) parts.push(`the database is ${formatBytes(progress.database_bytes_freed)} smaller`);
  } else if (job.kind === 'sync_groups' && progress.users !== undefined) {
    parts.push(`${plural_number(progress.users_changed ?? 0, 'user')} changed groups`);
  }
  if (progress.projects_total) parts.push(`${number(progress.projects_done ?? 0)}/${plural_number(progress.projects_total, 'project')}`);
  return parts.join(', ');
};

// The counters of the job page, in order. `dry`: the label of dry runs. `measured`: shown only when the job counted it
// (jobs from before it was counted don't have it)
export const counters = {
  hard_delete: [
    { key: 'bytes_deleted', measured: true, label: 'Freed', dry: 'To free', main: true, format: 'bytes', hint: "What soft deletes had left of the runs (manifests, logs...), as measured then. The runs' outputs were freed when they were deleted, e.g. by \"Delete old results\"." },
    { key: 'runs_deleted', label: 'Runs deleted', dry: 'Runs to delete', main: true },
    { key: 'runs_without_files', label: 'had no files left', hint: "Their folders were already gone: only their metadata was deleted (the fast path)." },
    { key: 'runs_with_files', label: 'had files', hint: "What soft deletes left, e.g. their manifest." },
    { key: 'live_runs_without_files', label: "weren't deleted, but had no files", hint: "Their folders were deleted outside QA-Board, e.g. by a quota script." },
    { key: 'runs_protected', label: 'Runs kept in milestones', hint: "In batches saved as milestones, or commits that qaboard.yaml protects." },
    { key: 'folders_kept', label: 'Folders kept for other runs', hint: "Other runs have files in the same folder, e.g. a milestone's: the job's log lists them." },
    { key: 'runs_failed', label: 'Runs kept because of errors', intent: Intent.DANGER, hint: "They'll be tried again by the next job: see the errors." },
    { key: 'batches_deleted', label: 'Empty batches deleted', dry: 'Batches checked', dry_key: 'batches_checked' },
    { key: 'batches_checked', label: 'Batches checked' },
  ],
  delete_artifacts: [
    { key: 'bytes_deleted', measured: true, label: 'Freed', dry: 'To free', main: true, format: 'bytes', hint: "In the server's storage, measured before deleting. Files with other hard links don't count. Buckets' files aren't measured." },
    { key: 'commits_deleted', label: 'Commits without artifacts', dry: 'Commits whose artifacts would be deleted', main: true },
    { key: 'commits_without_files', label: 'were already gone', hint: "Their artifacts folder was already deleted: they're only marked as such (the fast path)." },
    { key: 'artifacts_files', label: 'Files deleted', dry: 'Files to delete' },
    { key: 'artifacts_files_kept', label: 'Files kept', hint: "Listed in `keep`, or used by other subprojects of the same commit." },
    { key: 'commits_protected', label: 'Commits kept for milestones', hint: "Their artifacts are needed to redo or compare milestones." },
    { key: 'commits_busy', label: 'Commits with runs in progress' },
    { key: 'commits_with_runs', label: "Commits kept for their runs' files", hint: "The folder of their artifacts also has runs' files, and no manifest says which is which." },
    { key: 'commits_failed', label: 'Commits with errors', intent: Intent.DANGER, hint: "The next job tries them again: see the errors." },
    { key: 'commits_checked', label: 'Commits checked' },
  ],
  scan_storage: [
    { key: 'bytes', label: 'Scanned', main: true, format: 'bytes' },
    { key: 'files', label: 'Files' },
    { key: 'folders_done', label: 'Folders done' },
    { key: 'folders_total', label: 'Folders to scan' },
    { key: 'dirs_explored', label: 'Folders read', hint: "Inside them too: big folders take a while to be done, this shows the scan is moving." },
  ],
  measure_deleted: [
    { key: 'runs_checked', label: 'Deleted runs checked', main: true },
    { key: 'runs_measured', label: 'had files left' },
    { key: 'bytes_left', label: 'Left on disk', format: 'bytes' },
    { key: 'runs_without_files', label: 'had no files left', hint: "Their folders were gone." },
  ],
  fail_stuck_runs: [
    { key: 'runs_failed', label: 'Runs marked as failed', dry: 'Runs to mark as failed', main: true },
    { key: 'batches', label: 'Batches' },
    { key: 'projects', label: 'Projects' },
  ],
  delete_paths: [
    { key: 'bytes_deleted', label: 'Freed', main: true, format: 'bytes' },
    { key: 'paths_deleted', label: 'Folders and files deleted' },
    { key: 'paths_failed', label: 'Not deleted, because of errors', intent: Intent.DANGER },
  ],
  delete_exports: [
    { key: 'bytes_deleted', label: 'Freed', main: true, format: 'bytes', hint: "At most: hard links free their space only when the runs are deleted too." },
    { key: 'exports_deleted', label: 'Exports deleted' },
    { key: 'exports_failed', label: 'Not deleted, because of errors', intent: Intent.DANGER },
  ],
  export: [
    { key: 'files', label: 'Files exported', main: true },
    { key: 'bytes', label: 'Size', format: 'bytes' },
    { key: 'files_planned', label: 'Files to export' },
  ],
  import_runs: [
    { key: 'runs_imported', label: 'Runs added to QA-Board', main: true },
    { key: 'bytes', label: 'Their size', format: 'bytes' },
  ],
  sync_groups: [
    { key: 'users_changed', label: 'Users who changed groups', main: true },
    { key: 'users', label: 'Users checked' },
    { key: 'ldap_accounts', label: 'LDAP accounts updated' },
    { key: 'ldap_unknown', label: "LDAP accounts the directory doesn't know", hint: "They lost their directory groups." },
    { key: 'sso_refreshed', label: 'Single sign-on accounts refreshed' },
    { key: 'sso_refused', label: 'Refresh tokens refused', hint: "Their groups from that provider ended, and their sessions from it: signing in again gives them back." },
  ],
  index_inputs: [
    { key: 'inputs_indexed', label: 'Inputs indexed', main: true, hint: "Their thumbnails went through the model: smart search finds them." },
    { key: 'indexed_from_files', label: 'from their files' },
    { key: 'indexed_from_previews', label: 'from previews runs sent', hint: "Inputs the server doesn't read: their runs sent a preview." },
    { key: 'inputs_without_image', label: 'Without an image', hint: "Not sent to the model. Files that aren't images aren't tried again: Admin → Settings → Smart search." },
    { key: 'skipped_no_thumbnail', label: 'not images', hint: "No decoder reads their format (tables, text, archives...)." },
    { key: 'skipped_folder', label: 'folders without images', hint: "Folder inputs are indexed by one image, the one that shows them best: these have none." },
    { key: 'skipped_thumbnail_failed', label: 'unreadable', hint: "A decoder reads their format, but failed on the file." },
    { key: 'skipped_not_on_server', label: 'not on the server', hint: "The server can't read their file, and no run sent a preview: tried again later." },
    { key: 'skipped_missing_file', label: 'missing files' },
    { key: 'inputs_left', label: 'Left to index', main: true, hint: "When the run ended: the next runs go on." },
    { key: 'inputs_indexed_total', label: 'Indexed in all', main: true },
  ],
  input_dates: [
    { key: 'inputs_checked', label: 'Inputs checked', main: true, hint: "When they were recorded (metadata, EXIF) and when their file was modified: people find inputs by date. Also who owns it, to sort by." },
    { key: 'inputs_changed', label: 'With new dates', main: true },
    { key: 'inputs_not_read', label: 'Not read', hint: "The server doesn't see their file: without a date in their metadata, they have their first run's." },
    { key: 'inputs_left', label: 'Left to check', main: true, hint: "When the run ended: the next runs go on." },
  ],
  clean_history: [
    { key: 'database_bytes_freed', measured: true, label: "Smaller database", main: true, format: 'bytes', hint: "What its files on disk lost. Without \"Give the space back to the disk\", they rarely shrink: new rows reuse the space of the deleted ones." },
    { key: 'bytes_after', measured: true, label: 'Scans and jobs, now', format: 'bytes' },
    { key: 'scans_deleted', label: 'Scans deleted', dry: 'Scans to delete', main: true },
    { key: 'scan_rows', label: 'Rows of those scans', hint: "The folders and files they found, one row each in the database." },
    { key: 'jobs_deleted', label: 'Jobs deleted, with their logs', dry: 'Jobs to delete, with their logs', main: true },
    { key: 'job_errors', label: 'Errors of those jobs' },
  ],
  garbage_collect: [
    { key: 'bytes_deleted', measured: true, label: 'Freed', dry: 'To free, at most', main: true, format: 'bytes', hint: "The runs' sizes, as recorded when they ended, less what soft deletes keep (manifests...), and the artifacts' files measured before deleting them." },
    { key: 'outputs_unmeasured', label: 'Runs of unknown size', hint: "Their size was never recorded: what deleting them freed isn't counted above." },
    { key: 'outputs', label: 'Runs cleaned', dry: 'Runs to clean', main: true, hint: "Their files are deleted, their metadata stays: a hard delete removes it later." },
    { key: 'folders_kept', label: "Runs kept for others' files", hint: "Other runs have files in the same folder, e.g. a milestone's: the job's log lists them." },
    { key: 'commits', label: 'Commits' },
    { key: 'artifacts', label: 'Commits without artifacts', dry: 'Commits whose artifacts would be deleted' },
    { key: 'artifacts_files', label: 'Artifact files deleted', dry: 'Artifact files to delete' },
    { key: 'commits_deleted', label: 'Commits deleted', hint: "Nothing was left of them: no batches, no artifacts." },
  ],
};

export const error_kinds = {
  permission: { label: 'Permissions', hint: "The server could not delete files: fix who owns them or their permissions, then run the job again." },
  unsafe_path: { label: 'Outside the storage', hint: "The folder is outside $QABOARD_STORAGE_ROOTS: QA-Board never deletes there. Add the storage, or delete it yourself." },
  storage: { label: 'Storage not mounted?', hint: "A folder is missing right under a storage root, or outside the storage: the storage may not be mounted, so QA-Board kept the runs. Check the mounts of the backend's container." },
  git: { label: 'Git', hint: "The project's git repository can't be read: the server can't know which commits qaboard.yaml protects, so the project was skipped." },
  config: { label: 'Retention', hint: "QA-Board can't tell how long the project keeps its results, so it was skipped: its owners choose in its Admin → Retention page." },
  database: { label: 'Database' },
  other: { label: 'Other' },
};
export const errorKindLabel = kind => error_kinds[kind]?.label ?? kind;

// "2h 5min", "45s"
export const formatDuration = seconds => {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return '';
  const s = Math.max(0, Math.round(seconds));
  const days = Math.floor(s / 86400), hours = Math.floor(s % 86400 / 3600), minutes = Math.floor(s % 3600 / 60);
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}min`;
  if (minutes) return `${minutes}min ${s % 60}s`;
  return `${s}s`;
};

export const jobDuration = job => {
  const start = parseDate(job.started_at);
  if (!start?.isValid) return null;
  const end = parseDate(job.finished_at);
  return ((end?.isValid ? end : null) ?? parseDate(new Date().toISOString())).diff(start, 'seconds').seconds;
};

// Running jobs whose worker stopped saying it's alive
export const isStale = job => {
  if (job.status !== 'running') return false;
  const heartbeat = parseDate(job.heartbeat_at);
  return !!heartbeat?.isValid && -heartbeat.diffNow('minutes').minutes > 3;
};
