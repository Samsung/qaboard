// Storage usage > Exports: the folders "Export" wrote, the zips it prepared, the folders it wrote in projects' buckets
// and those written on team machines, who they belong to, how much they take, and deleting them. Those being made
// show their state, then a Download button (zips), their s3:// URL (buckets) or their folder (team machines).
// ?export=<id>: the export an email or the export dialog links to, at the top, with why it was linked
// (&problem=<reason>: what its download link refused, api/exports.py for_browsers).
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Checkbox, Classes, HTMLSelect, HTMLTable, Icon, Intent, Tag, Tooltip } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { Link, useRouter } from "../routing/router";
import { Time } from "../settings/format";
import { Loading, QueryError, NonIdealState } from "../components/states";
import { copyWithToast } from "../utils/clipboard";
import { useSharedPaths } from "../hooks/server";
import { exportsQuery, deleteExports, measureExport } from "./api";
import { formatBytes, formatNumber, SizeBar, Path } from "./format";
import { ref } from '../publicIds';
import { Callout } from "../components/headings";
import { ExportStateTag, ExportCallout, is_active, is_on_agent } from "../export/ExportLater";
import { DownloadButton, MachinePath, long_date } from "../export/destinations";
import { plural_number } from "../utils/plural";


// Exports are hard links by default: the files are the runs' files, under another name
export const LinkedTag = ({ item }) => item.linked_bytes > 0 && <Tooltip
  content={<span style={{ display: 'block', maxWidth: 340 }}>
    {formatBytes(item.linked_bytes)} are links to runs' files, not copies: they take space once, and are only freed when both the export and the runs are deleted.
  </span>}
  hoverOpenDelay={200}
>
  <Tag minimal icon="link">{item.linked_bytes >= item.bytes ? 'Links to the runs' : `${formatBytes(item.linked_bytes)} linked`}</Tag>
</Tooltip>;

const sort_options = [
  { value: 'size', label: 'Biggest first' },
  { value: 'oldest', label: 'Oldest first' },
  { value: 'newest', label: 'Newest first' },
];

// Exports found by a scan in a folder QA-Board didn't make: deleting them deletes what else is there
const ChosenFolderTag = () => <Tooltip
  content={<span style={{ display: 'block', maxWidth: 340 }}>
    A storage scan found this export in a folder someone chose, not one QA-Board made. Deleting it deletes everything in
    the folder, so only admins, or who owns all its files, can delete it.
  </span>}
  hoverOpenDelay={200}
>
  <Tag minimal intent={Intent.WARNING} icon="folder-shared">In a folder someone chose</Tag>
</Tooltip>;

// zips QA-Board prepared, folders in buckets and on team machines aren't folders of the server: no path to copy or measure
const is_folder = item => (item.destination ?? 'folder') === 'folder';
const commit_url = item => `/${item.project_id}/commit/${item.hexsha}${item.batch_label ? `?batch=${encodeURIComponent(item.batch_label)}` : ''}`;
// Failed: export again, from the commit's page (the export dialog is there)
const ExportAgain = ({ item, ...props }) => item.project_id && item.hexsha
  ? <Link to={commit_url(item)} {...props}>Export again from its commit</Link>
  : null;

// The export a link names (?export=<id>), and why people were sent here (&problem=<reason>): it's gone, failed, isn't
// ready yet, or isn't a zip. `linked`: its record, wherever it is in the list, also once deleted; null if it isn't theirs
const LinkedExport = ({ linked, problem }) => {
  if (!linked) return <Callout intent="warning" icon="search" title="This export isn't here">
    It doesn't exist, or isn't yours: only who asked for an export, and QA-Board's admins, see it.
  </Callout>;
  const what = linked.destination === 'archive' ? 'This zip' : 'This export';
  if (linked.deleted_at) {
    const expired = !!linked.expires_at && new Date(linked.deleted_at) >= new Date(linked.expires_at);
    return <Callout intent="warning" icon="time" title={expired ? `${what} expired on ${long_date(linked.expires_at)}` : `${what} was deleted on ${long_date(linked.deleted_at)}`}>
      {expired && <>QA-Board keeps {linked.destination === 'archive' ? 'prepared zips' : 'failed exports'} a few days, then deletes them. </>}
      <ExportAgain item={linked}/>
    </Callout>;
  }
  const intro = problem === 'not_a_zip' ? "This export isn't a zip to download. Here's where it went:"
    : problem === 'export_gone' && linked.state === 'done' ? `${what}'s files are gone: export it again.`
    : null;
  return <>
    {intro && <p style={{ margin: '0 0 6px' }}>{intro}</p>}
    <ExportCallout item={linked} again={<ExportAgain item={linked}/>}
      note={linked.destination === 'archive' ? "It's being prepared: its Download button shows here when it's ready." : "It's being made: how to get it shows here when it's ready."}/>
  </>;
};

export const ExportsView = ({ filters, me }) => {
  const queryClient = useQueryClient();
  const shared_paths = useSharedPaths();
  const [sort, setSort] = useState('size');
  const [selected, setSelected] = useState(new Map());
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  // ?export=<id>: the one the email or the export dialog links to; &problem=: what its download link refused
  const { location } = useRouter();
  const search = new URLSearchParams(location.search);
  const linked = search.get('export');
  const problem = search.get('problem');
  // while exports are being made, their state changes
  const { data, isPending, error, refetch, isFetching } = useQuery({
    ...exportsQuery(filters, sort, linked),
    refetchInterval: query => {
      const making = [...query.state.data?.exports ?? [], query.state.data?.linked].some(is_active);
      return making ? 3000 : false;
    },
  });
  if (isPending) return <Loading label="Loading the exports"/>;
  if (error) return <QueryError error={error} refetch={refetch} what="the exports"/>;
  const exports = data.exports;
  const max = Math.max(0, ...exports.map(e => e.bytes ?? 0));
  const mine = item => me.is_admin || item.owner === me.user_name || item.created_by === me.user_name;
  const toggle = item => setSelected(current => {
    const next = new Map(current);
    if (next.has(item.id)) next.delete(item.id);
    else next.set(item.id, item);
    return next;
  });
  const picked = [...selected.values()];
  const picked_bytes = picked.reduce((sum, e) => sum + (e.bytes ?? 0), 0);
  const picked_linked = picked.reduce((sum, e) => sum + (e.linked_bytes ?? 0), 0);
  const picked_chosen = picked.filter(e => e.in_chosen_folder);
  // exports on team machines: QA-Board forgets them (and stops those being written), their files stay on the machine
  const picked_on_agents = picked.filter(is_on_agent);
  // still being made: deleting them stops them
  const picked_active = picked.filter(is_active);
  // in buckets where QA-Board doesn't delete: their files stay
  const picked_kept = picked.filter(e => e.destination === 'bucket' && e.bucket_deletes === false);
  // only folders are shared: zips, buckets' and team machines' exports are only their owner's
  const picked_shared = picked.filter(is_folder);
  // others exported into these folders too: deleting them deletes their exports
  const picked_others = [...new Set(picked.flatMap(e => e.exported_by ?? []))].filter(user => user !== me.user_name).sort();
  const remove = () => {
    setBusy(true);
    deleteExports(queryClient, picked.map(e => e.id))
      .then(() => {
        toaster.show({ message: 'Deleting the exports: follow it above', intent: Intent.SUCCESS, icon: 'tick', timeout: 4000 });
        setSelected(new Map());
        setConfirm(false);
      })
      .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => setBusy(false));
  };
  const measure = item => measureExport(queryClient, ref(item))
    .then(measured => toaster.show({ message: `${formatBytes(measured.bytes)} in ${plural_number(measured.files, 'file')}`, timeout: 3000 }))
    .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER }));

  return <>
    {linked && <section aria-label="This export" style={{ marginBottom: 12 }}><LinkedExport linked={data.linked} problem={problem}/></section>}
    <Callout icon="info-sign" style={{ marginBottom: 12 }}>
      "Export" gathers runs' files to share them.{shared_paths && <> Exports into folders are <strong>links</strong> to the runs' files by default:
      they take no extra space, but deleting the runs doesn't free it while the export exists. Copies take space of their own.</>}{' '}
      Zips QA-Board prepares are here to download until they expire (see each one's date). Exports to the project's bucket
      and to team machines are here too: deleting one deletes its folder in the bucket (unless the bucket's owners don't let
      QA-Board delete there), but only forgets one on a team machine: its files stay there. Delete the exports you don't need anymore here.
    </Callout>
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', marginBottom: 10 }}>
      <span><strong>{plural_number(data.totals.count, 'export')}</strong>, {formatBytes(data.totals.bytes)}{data.totals.linked_bytes > 0 && <span className={Classes.TEXT_MUTED}> ({formatBytes(data.totals.linked_bytes)} linked to runs)</span>}</span>
      <span style={{ marginLeft: 'auto' }}/>
      <HTMLSelect aria-label="Sort exports" options={sort_options} value={sort} onChange={e => setSort(e.target.value)}/>
    </div>
    {exports.length === 0
      ? <NonIdealState icon="export" title="No exports" description={`Exports you make${shared_paths ? ' into folders' : ''}, the zips QA-Board prepares, and exports to the project's bucket or a team machine show up here. Zips your browser downloads at once aren't kept.${shared_paths ? ' Older exports show up after an admin scans the storage.' : ''}`}/>
      : <div style={{ overflowX: 'auto', opacity: isFetching ? 0.7 : 1 }}>
        <HTMLTable compact style={{ width: '100%' }} aria-label="Exports">
          <thead><tr><th style={{ width: 30 }}><span className={Classes.TEXT_MUTED} aria-label="Select"/></th><th>Size</th><th>Export</th><th>From</th><th>Owner</th><th>Last export</th><th><span className={Classes.TEXT_MUTED}>Actions</span></th></tr></thead>
          <tbody>
            {exports.map(item => <tr key={item.id} data-testid="export" aria-current={linked && (String(item.id) === linked || item.public_id === linked) ? 'true' : undefined}
              style={linked && (String(item.id) === linked || item.public_id === linked) ? { background: 'rgba(45, 114, 210, 0.1)' } : undefined}>
              <td>
                {item.can_delete
                  ? <Checkbox checked={selected.has(item.id)} onChange={() => toggle(item)} aria-label={`Select ${is_folder(item) ? item.path : item.filename ?? item.where ?? item.path}`} style={{ margin: 0 }}/>
                  : mine(item) && <Tooltip content="Other people have files in its folder: ask them, or an admin" hoverOpenDelay={200}><Icon icon="lock" className={Classes.TEXT_MUTED} role="img" aria-hidden={false} aria-label="Kept: other people have files in its folder"/></Tooltip>}
              </td>
              <td>
                {is_on_agent(item) ? <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>On {item.agent?.name}</span> : <SizeBar bytes={item.bytes ?? 0} max={max}/>}
                <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>{plural_number(item.files ?? 0, 'file')}</div>
              </td>
              <td style={{ minWidth: 220 }}>
                {item.name && <div style={{ fontWeight: 600 }}>{item.name}</div>}
                {is_folder(item) ? <Path path={item.path}/> : is_on_agent(item) ? <MachinePath item={item}/> : <code style={{ wordBreak: 'break-all' }}>{item.filename ?? item.where ?? item.path}</code>}
                {item.message && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>{item.message}</div>}
                {item.expires_at && item.state === 'done' && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>Kept until {long_date(item.expires_at)}</div>}
                <div style={{ marginTop: 2, display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                  <ExportStateTag item={item}/>
                  {is_active(item) && item.progress?.files > 0 && <Tag minimal>{item.progress.done ?? 0}/{plural_number(item.progress.files, 'file')}</Tag>}
                  <LinkedTag item={item}/>
                  {item.exports > 1 && <Tag minimal>{item.exports} exports in this folder</Tag>}
                  {item.source === 'scan' && <Tooltip content="Found on disk by a storage scan" hoverOpenDelay={200}><Tag minimal>Found by a scan</Tag></Tooltip>}
                  {item.in_chosen_folder && <ChosenFolderTag/>}
                </div>
                {item.state === 'failed' && <div style={{ fontSize: 12, marginTop: 2 }}><ExportAgain item={item}/></div>}
              </td>
              <td style={{ fontSize: 12 }}>
                {item.project_id
                  ? <>{item.project_id}{item.hexsha && <> · <Link to={commit_url(item)}><code>{item.hexsha.slice(0, 8)}</code></Link></>}{item.batch_label && <div className={Classes.TEXT_MUTED}>{item.batch_label}</div>}</>
                  : <span className={Classes.TEXT_MUTED}>—</span>}
              </td>
              <td style={{ fontSize: 12 }}>{item.owner ?? item.created_by ?? '—'}</td>
              <td><Time iso={item.updated_at}/></td>
              <td style={{ whiteSpace: 'nowrap' }}>
                <DownloadButton item={item} size="small" variant="minimal"/>
                {shared_paths && is_folder(item) && <Tooltip content="Copy the path" hoverOpenDelay={300}><Button variant="minimal" size="small" icon="duplicate" aria-label={`Copy ${item.path}`} onClick={() => copyWithToast(item.path, { what: 'the path' })}/></Tooltip>}
                {mine(item) && is_folder(item) && <Tooltip content={item.measured_at ? <>Measure it again (measured <Time iso={item.measured_at}/>)</> : 'Measure it'} hoverOpenDelay={300}>
                  <Button variant="minimal" size="small" icon="refresh" aria-label={`Measure ${item.path}`} onClick={() => measure(item)}/>
                </Tooltip>}
              </td>
            </tr>)}
          </tbody>
        </HTMLTable>
        {data.totals.count > exports.length && <p className={Classes.TEXT_MUTED}>The first {formatNumber(exports.length)} of {formatNumber(data.totals.count)}.</p>}
      </div>}

    {picked.length > 0 && <section aria-label="Selected exports" className={`${Classes.CARD} ${Classes.ELEVATION_3}`} style={{ position: 'sticky', bottom: 12, zIndex: 10, display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', marginTop: 16, padding: '10px 16px' }}>
      <span><strong>{plural_number(picked.length, 'export')}</strong> selected · <strong>{formatBytes(picked_bytes)}</strong></span>
      <Button variant="minimal" text="Clear" onClick={() => setSelected(new Map())}/>
      <span style={{ marginLeft: 'auto' }}/>
      <Button intent={Intent.DANGER} icon="trash" text="Delete…" onClick={() => setConfirm(true)}/>
    </section>}
    <Alert
      isOpen={confirm}
      intent={Intent.DANGER}
      icon="trash"
      confirmButtonText={picked_active.length === picked.length ? `Stop and delete ${plural_number(picked.length, 'export')}` : `Delete ${plural_number(picked.length, 'export')}`}
      cancelButtonText="Cancel"
      loading={busy}
      onConfirm={remove}
      onCancel={() => setConfirm(false)}
    >
      <p>Delete {plural_number(picked.length, 'export')} ({formatBytes(picked_bytes)})?{picked_shared.length > 0 && ' People you shared them with lose them.'} The runs are not deleted.</p>
      {picked_active.length > 0 && <p data-testid="active">{picked_active.length === picked.length ? (picked.length > 1 ? 'They are' : 'It is') : `${plural_number(picked_active.length, 'export')} ${picked_active.length > 1 ? 'are' : 'is'}`} still being made: QA-Board stops {picked_active.length > 1 ? 'them' : 'it'}.</p>}
      {picked_kept.length > 0 && <p data-testid="kept-in-bucket">The files of {plural_number(picked_kept.length, 'export')} stay in the bucket: its owners don't let QA-Board delete there.</p>}
      {picked_linked > 0 && <p className={Classes.TEXT_MUTED}>{formatBytes(picked_linked)} are links to runs' files: that space is freed only once the runs are deleted too.</p>}
      {picked_others.length > 0 && <p data-testid="others-exported"><strong>Others exported into {picked.length > 1 ? 'these folders' : 'this folder'} too: {picked_others.join(', ')}.</strong> Their exports are deleted as well: check with them first.</p>}
      {picked_on_agents.length > 0 && <p data-testid="on-agents">{plural_number(picked_on_agents.length, 'export')} {picked_on_agents.length > 1 ? 'are' : 'is'} on team machines: QA-Board forgets {picked_on_agents.length > 1 ? 'them' : 'it'}, and {picked_on_agents.length > 1 ? 'their' : 'its'} files stay there. Those still being written are stopped: their machine removes what it wrote.</p>}
      {picked_chosen.length > 0 && <p><strong>{plural_number(picked_chosen.length, 'export')} {picked_chosen.length > 1 ? 'are' : 'is'} in a folder someone chose:</strong> everything in {picked_chosen.length > 1 ? 'these folders' : 'it'} is deleted, not only what was exported.</p>}
    </Alert>
  </>;
};

export default ExportsView;
