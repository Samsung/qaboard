// The confirmation before deleting runs, one or thousands: which ones, whose, what is kept, asked to the server just
// before (a dry run), as there is no undo. It then deletes exactly those, a few at a time, and says which stayed and why.
import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, Dialog, DialogBody, DialogFooter, Intent, ProgressBar, Spinner, Switch } from "@blueprintjs/core";

import { Callout } from "../components/headings";
import { errorMessage } from "../api/http";
import { invalidateRuns } from "../api/queries";
import { formatBytes } from "../storage/format";
import { toaster } from "../toaster";
import { deletionPreviewQuery, delete_runs } from "./api";
import { absolute } from "./format";

export const runs_text = count => `${count.toLocaleString('en-US')} run${count === 1 ? '' : 's'}`;

// More names than this don't help to check
const SHOWN = 8;

const Names = ({ ids, labels }) => {
  const known = ids.filter(id => labels[id]);
  if (known.length === 0) return null;
  const more = ids.length - Math.min(known.length, SHOWN);
  return <ul style={{ margin: '0 0 10px', paddingLeft: 20 }}>
    {known.slice(0, SHOWN).map(id => <li key={id} style={{ overflowWrap: 'anywhere' }}>{labels[id]}</li>)}
    {more > 0 && <li className={Classes.TEXT_MUTED}>and {runs_text(more)} more</li>}
  </ul>;
};

// "alice (12), bob"
const people = users => Object.entries(users).map(([name, count]) => count > 1 ? `${name} (${count})` : name).join(', ');

const Preview = ({ preview, soft, labels, hidden_count }) => {
  const { ids, others, ci, running, milestones, files_already_deleted, oldest, newest, bytes, more } = preview;
  return <>
    <Names ids={ids} labels={labels}/>
    {ids.length > 1 && !!oldest && <p className={Classes.TEXT_MUTED}>
      {absolute(oldest) === absolute(newest) ? absolute(oldest) : <>From {absolute(oldest)} to {absolute(newest)}</>}{bytes > 0 && <>, {formatBytes(bytes)} of files</>}.
    </p>}
    {others.count > 0 && <Callout compact intent={Intent.WARNING} icon="people" style={{ marginBottom: 8 }}>
      {others.count === ids.length
        ? <><strong>{ids.length === 1 ? "It isn't yours" : "None of them are yours"}</strong>: run by {people(others.users)}.</>
        : <><strong>{others.count.toLocaleString('en-US')} of them {others.count === 1 ? "isn't" : "aren't"} yours</strong>: run by {people(others.users)}.</>}
    </Callout>}
    {ci > 0 && <Callout compact intent={Intent.WARNING} icon="build" style={{ marginBottom: 8 }}><strong>{runs_text(ci)}</strong> of the CI: commits are compared with their results.</Callout>}
    {hidden_count > 0 && <Callout compact intent={Intent.WARNING} icon="eye-off" style={{ marginBottom: 8 }}><strong>{runs_text(hidden_count)}</strong> you ticked before changing the filters: the table doesn't show {hidden_count === 1 ? 'it' : 'them'} now.</Callout>}
    {(running > 0 || milestones.count > 0 || files_already_deleted > 0) && <ul style={{ margin: '0 0 10px', paddingLeft: 20 }}>
      {running > 0 && <li>{runs_text(running)} still running or waiting {running === 1 ? 'is' : 'are'} kept.</li>}
      {milestones.count > 0 && <li>{runs_text(milestones.count)} in milestones ({milestones.names.join(', ')}) {milestones.count === 1 ? 'is' : 'are'} kept.</li>}
      {files_already_deleted > 0 && <li>The files of {runs_text(files_already_deleted)} were deleted before.</li>}
    </ul>}
    {more && <p>There are more: delete these first, then do it again for the others.</p>}
    {ids.length > 0 && <p>{soft
      ? "Metrics and parameters stay, in the table too. Images, logs, checkpoints and logged curves go."
      : "Metrics, curves, logs, checkpoints: everything goes."} <strong>This can't be undone.</strong></p>}
  </>;
};

// target: { ids } or the parameters of a selection (api.js), and `project`
// title: what is deleted, when it isn't a list of runs: "the experiment a/b"
// labels: the names of the runs the page knows, by id
// onDeleted({ ids, soft }): some were
export const DeleteRunsDialog = ({ target, title, soft: soft_at_first = false, labels, hidden_count = 0, onDeleted, onClose }) => {
  const queryClient = useQueryClient();
  const [soft, setSoft] = useState(soft_at_first);
  const [progress, setProgress] = useState(null);
  // what stayed: [{ id, label, error }], and what stopped it
  const [result, setResult] = useState(null);
  const controller = useRef(null);
  const { data: preview, error, isFetching, refetch } = useQuery({ ...deletionPreviewQuery({ target, soft }), enabled: progress === null && result === null, refetchOnWindowFocus: false });
  const count = preview?.ids.length ?? 0;
  const deleting = progress !== null;
  const what = title ?? (target.ids?.length === 1 ? 'this run' : `${runs_text(count || (target.ids?.length ?? 0))}`);

  const confirm = async ids => {
    controller.current = new AbortController();
    setProgress(0);
    const result = await delete_runs({ project: target.project, ids, soft, onProgress: setProgress, signal: controller.current.signal });
    if (result.deleted.length > 0) onDeleted({ ids: result.deleted, soft });
    invalidateRuns(queryClient, target.project);
    // their commits' pages, when people go there
    queryClient.invalidateQueries({ queryKey: ['commit', target.project] });
    queryClient.invalidateQueries({ queryKey: ['commits', target.project] });
    if (result.deleted.length > 0)
      toaster.show({ intent: Intent.SUCCESS, icon: 'trash', message: `Deleted ${soft ? 'the files of ' : ''}${runs_text(result.deleted.length)}${result.files_kept > 0 ? `. Files outside QA-Board's storage stay: ${runs_text(result.files_kept)}` : ''}` });
    setProgress(null);
    if (result.error || result.kept.length > 0) setResult(result);
    else onClose();
  };

  return <Dialog isOpen onClose={deleting ? undefined : onClose} title={result ? 'Some runs were kept' : `Delete ${soft ? 'the files of ' : ''}${what}?`} icon="trash"
    canEscapeKeyClose={!deleting} canOutsideClickClose={false} isCloseButtonShown={!deleting} style={{ width: 560 }}>
    <DialogBody>
      {result ? <>
        {result.error && <Callout intent={Intent.DANGER} icon="error" title="The deletion stopped" style={{ marginBottom: 8 }}>{errorMessage(result.error)}</Callout>}
        {result.kept.length > 0 && <ul style={{ margin: 0, paddingLeft: 20 }}>
          {result.kept.map(({ id, label, error }) => <li key={id} style={{ overflowWrap: 'anywhere' }}><strong>{labels[id] ?? label}</strong>: {error}</li>)}
        </ul>}
      </>
      : deleting ? <div role="status">
        <p>Deleted {progress.toLocaleString('en-US')} of {runs_text(count)}…</p>
        <ProgressBar value={count ? progress / count : 0} intent={Intent.DANGER}/>
      </div>
      : error ? <Callout intent={Intent.DANGER} icon="error" title="Could not look at what would be deleted">
        <p>{errorMessage(error)}</p>
        {[404, 405].includes(error.response?.status)
          ? <p>The server may be older than the web app: ask your admins to update it.</p>
          : <Button icon="refresh" text="Retry" onClick={() => refetch()}/>}
      </Callout>
      : isFetching || !preview ? <div style={{ minHeight: 90 }}><Spinner size={20}/></div>
      : count === 0 ? <><p><strong>Nothing to delete.</strong></p><Preview {...{ preview, soft, labels, hidden_count: 0 }}/></>
      : <Preview {...{ preview, soft, labels, hidden_count }}/>}
      {!result && !deleting && !error && <Switch checked={soft} onChange={event => setSoft(event.target.checked)} label="Only delete their files, keep their metrics" style={{ marginTop: 12, marginBottom: 0 }}/>}
    </DialogBody>
    <DialogFooter actions={result
      ? <Button text="Close" onClick={onClose}/>
      : deleting ? <Button text="Stop" onClick={() => controller.current?.abort()}/>
      : <>
        <Button text="Cancel" onClick={onClose}/>
        <Button intent={Intent.DANGER} icon="trash" disabled={isFetching || !!error || count === 0} onClick={() => confirm(preview?.ids ?? [])}
          text={count === 0 ? 'Delete' : soft ? `Delete the files of ${runs_text(count)}` : `Delete ${runs_text(count)}`}/>
      </>}/>
  </Dialog>;
};
