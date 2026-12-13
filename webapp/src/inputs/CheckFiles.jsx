// "Check files": whether the files of the inputs the Inputs page's filters match are still there. The server marks
// those missing (only when their folder is reachable: an unmounted folder isn't deleted files) and clears those found
// again, a chunk of inputs per request (backend/input_files.py): we ask for the next until it's done, and say what it
// found. The page then hides the inputs marked (its `missing` filter), and those in folders it found unmounted (`unreachable`).
import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button, Classes, Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { checkFiles, add_checks } from "./api";
import { Callout } from "../components/headings";

const plural = (n, word) => `${n.toLocaleString('en')} ${word}${n === 1 ? '' : 's'}`;

// {start, cancel, running, result, error, dismiss}
export const useCheckFiles = (project, filters) => {
  const queryClient = useQueryClient();
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const controller = useRef(null);
  const start = async () => {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    setRunning(true);
    setError(null);
    setResult(null);
    let total = null;
    try {
      do {
        const chunk = await checkFiles(project, filters, total?.after ?? 0, { signal: abort.signal });
        total = add_checks(total, chunk);
        setResult(total);
      } while (!total.done && !abort.signal.aborted);
    } catch (e) {
      if (!abort.signal.aborted) setError(errorMessage(e));
    } finally {
      if (controller.current === abort) {
        setRunning(false);
        controller.current = null;
      }
      // what it marked or cleared shows (and is counted) now, even when it stopped halfway
      if (total && (total.marked || total.cleared || total.hidden_folders || total.folders_back)) queryClient.invalidateQueries({ queryKey: ['inputs', project] });
    }
  };
  const cancel = () => {
    controller.current?.abort();
    controller.current = null;
    setRunning(false);
  };
  const dismiss = () => {
    setResult(null);
    setError(null);
  };
  return { start, cancel, running, result, error, dismiss };
};

// What a check found, in words
export const check_summary = result => {
  const found = [
    result.missing
      ? `${result.missing.toLocaleString('en')} ${result.missing === 1 ? 'file is' : 'files are'} missing${result.marked ? ` (${result.marked.toLocaleString('en')} newly hidden)` : ''}`
      : 'no file is missing',
    result.cleared > 0 && `${plural(result.cleared, 'file')} ${result.cleared === 1 ? 'is' : 'are'} back`,
  ].filter(Boolean);
  return `Checked ${plural(result.checked, 'input')}: ${found.join(', ')}`;
};

// Below the toolbar while it runs, then what it found
export const CheckFilesStatus = ({ check, onShowMissing }) => {
  const { running, result, error, cancel, dismiss } = check;
  if (error) {
    return <Callout intent={Intent.DANGER} icon="error" title="Could not check the files" role="alert">
      <p style={{ margin: 0 }}>{error}</p>
      <Button variant="minimal" size="small" text="Close" onClick={dismiss}/>
    </Callout>;
  }
  if (running) {
    return <Callout intent={Intent.PRIMARY} icon="search" role="status" title="Checking the files…">
      <span className={Classes.TEXT_MUTED}>{result ? `${plural(result.checked, 'input')} checked, ${result.missing.toLocaleString('en')} missing so far.` : 'Starting.'}</span>{' '}
      <Button variant="minimal" size="small" text="Stop" onClick={cancel}/>
    </Callout>;
  }
  if (!result) return null;
  return <Callout intent={result.unknown ? Intent.WARNING : Intent.SUCCESS} icon={result.unknown ? 'warning-sign' : 'tick'} role="status" title={result.done ? 'Files checked' : 'Stopped'}>
    <p style={{ margin: '0 0 4px' }}>{check_summary(result)}.{result.missing > 0 && ' They are hidden from the list, until their file is back or a run uses them.'}</p>
    {result.unknown > 0 && <p style={{ margin: '0 0 4px' }}>
      {plural(result.unknown, 'input')} not checked: {result.unreachable.length > 0 ? 'their folder looks unmounted (it is empty or gone), or you can’t read them, e.g. ' : 'you can’t read them.'}
      {result.unreachable.map((u, i) => <span key={u.folder}>{i > 0 && ', '}<code style={{ wordBreak: 'break-all' }}>{u.folder}</code> ({u.count.toLocaleString('en')})</span>)}
      {result.unreachable.length > 0 && '. They are hidden (“not on the server”), but in your own home folder, until the folder is mounted: they show again by themselves.'}
    </p>}
    <div style={{ display: 'flex', gap: 4 }}>
      {result.missing > 0 && <Button variant="minimal" size="small" text="Show only the missing ones" onClick={() => { onShowMissing?.(); dismiss(); }}/>}
      <Button variant="minimal" size="small" text="Close" onClick={dismiss}/>
    </div>
  </Callout>;
};
