// Exports QA-Board makes later (backend/export_jobs.py): a zip the server prepares, then downloaded from a link, files
// it writes in the project's bucket for exports, or files a team machine writes (`qa agent run --export-to`).
// The export dialog follows the one it just asked for; Storage usage → Exports lists them with the others; while the
// app is open, ExportWatcher says when the exports people asked for end, also when the server sends no emails.
// What each destination shows: destinations.jsx.
import { useEffect } from "react";
import { queryOptions, useQuery } from "@tanstack/react-query";
import { Button, Classes, Intent, ProgressBar, Tag } from "@blueprintjs/core";

import { http, errorMessage } from "../api/http";
import { Link, history } from "../routing/router";
import { Callout } from "../components/headings";
import { toaster } from "../toaster";
import { ref } from "../publicIds";
import { kind_of, state_label } from "./destinations";
import { useWatched } from "./watched";
import { plural } from "../utils/plural";

export const is_active = item => item?.state === 'queued' || item?.state === 'running';
export const is_on_agent = item => item?.destination === 'agent';

// An export, its state and progress, asked again every 2 s until it's done or failed, or is gone (deleted: 410)
export const exportQuery = id => queryOptions({
  queryKey: ['export', id],
  queryFn: async ({ signal }) => (await http.get(`/api/v1/exports/${id}`, { signal, background: true })).data,
  refetchInterval: query => query.state.status !== 'error' && is_active(query.state.data) ? 2000 : false,
});

// The project's bucket for exports, if its owners connected one: its s3:// URL, else null
export const useExportsBucket = (project, enabled = true) => useQuery({
  queryKey: ['exports-bucket', project],
  queryFn: async ({ signal }) => (await http.get('/api/v1/project/storage/destination', { params: { project }, signal, background: true })).data?.exports?.url ?? null,
  enabled: enabled && !!project,
  staleTime: 60 * 1000,
}).data ?? null;

const intents = { running: Intent.PRIMARY, done: Intent.SUCCESS, failed: Intent.DANGER };
const icons = { queued: 'time', running: 'refresh', done: 'tick', failed: 'error' };

// Exports into folders have no state worth showing: they're done when they're listed
export const ExportStateTag = ({ item }) => {
  if (!item || (item.destination ?? 'folder') === 'folder' || !item.state) return null;
  return <Tag minimal intent={intents[item.state]} icon={icons[item.state]}>{state_label(item)}</Tag>;
};

const Progress = ({ item }) => {
  const { files, done } = item.progress ?? {};
  if (item.state === 'queued') return <p style={{ margin: '6px 0 0' }} className={Classes.TEXT_MUTED}>{kind_of(item).waiting(item)}</p>;
  return <div style={{ marginTop: 6 }}>
    <ProgressBar intent="primary" value={files ? (done ?? 0) / files : undefined} animate stripes/>
    {files > 0 && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 4 }}>{done ?? 0} of {plural(files, 'file')}</div>}
  </div>;
};

// An export made later, where it's at: being made (with `note`, e.g. where people find it), failed (with `again`, what
// exports it again), or done, with how to get it (destinations.jsx KINDS)
export const ExportCallout = ({ item, note, again }) => {
  const kind = kind_of(item);
  if (item.state === 'failed')
    return <Callout intent="danger" icon="error" title="The export failed">
      <p style={{ margin: 0 }}>{item.message ?? 'Export again, or tell your QA-Board admins.'}</p>
      {again && <div style={{ marginTop: 6 }}>{again}</div>}
    </Callout>;
  if (item.state === 'done' || !item.state)
    return <Callout intent={item.message ? 'warning' : 'success'} icon={item.message ? 'warning-sign' : 'tick'} title={kind.done_title(item)}>
      {item.message && <p style={{ margin: '0 0 6px' }}>{item.message}</p>}
      <kind.Done item={item}/>
    </Callout>;
  return <Callout intent="primary" icon="time" title={kind.title(item)}>
    {note && <p style={{ margin: 0 }}>{note}</p>}
    <Progress item={item}/>
  </Callout>;
};

// What the dialog shows once it asked for an export: where it's at, then how to get it. `email`: whom QA-Board emails
// when it's ready, if it sends emails. `onAgain`: asks for the same export again, once it failed
export const ExportLaterStatus = ({ asked, email, onAgain }) => {
  const id = ref(asked);
  const { data, error } = useQuery({ ...exportQuery(id), initialData: asked });
  // deleted meanwhile (410 says when, and why), or no longer theirs
  if (error) return <Callout intent="warning" icon="disable" title="This export isn't here anymore">{errorMessage(error)}</Callout>;
  const item = data ?? asked;
  const listed = <Link to={`/storage/exports?export=${id}`}>Storage usage → Exports</Link>;
  const note = email
    ? <>We'll email you{item.destination === 'archive' ? ' a download link' : ''} at <strong>{email}</strong> when it's ready. It's also in {listed}.</>
    : <>Keep QA-Board open to be told when it's ready, or find it later in {listed}.</>;
  return <ExportCallout item={item} note={note} again={onAgain && <Button size="small" icon="refresh" text="Export again" onClick={onAgain}/>}/>;
};


const named = item => item.name ? `Your export "${item.name}"` : 'Your export';
const see = id => () => history.push(`/storage/exports?export=${id}`);

// One export asked for in this tab (watched.jsx): a toast says when it ends
export const Watched = ({ id }) => {
  const { data, error } = useQuery(exportQuery(id));
  const forget = useWatched(state => state.forget);
  const state = data?.state;
  useEffect(() => {
    if (state === 'done')
      toaster.show({
        message: `${named(data)} ${kind_of(data).ready(data)}`,
        intent: Intent.SUCCESS, icon: 'tick', timeout: 20000,
        action: data.download_url ? { text: 'Download', icon: 'download', href: data.download_url } : { text: 'See it', onClick: see(id) },
      }, `export-${id}`);
    if (state === 'failed')
      toaster.show({ message: `${named(data)} failed${data.message ? `: ${data.message}` : '.'}`, intent: Intent.DANGER, icon: 'error', timeout: 20000, action: { text: 'See why', onClick: see(id) } }, `export-${id}`);
    if (error || state === 'done' || state === 'failed') forget(id);
  }, [id, state, error, data, forget]);
  return null;
};
