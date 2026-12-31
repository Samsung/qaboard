// Above the runs of local batches: which code they ran, said once for all the runs when they share it, with the lines that
// matter. Quiet when they, and their references, ran their commit.
import { useState } from "react";
import { Button, Intent } from "@blueprintjs/core";

import { updateSelected } from "../../routing/selection";
import { useLabels } from "../../comparison/useComparison";
import { usePrefsStore } from "../../stores/prefs";
import { CodeChanges, has_code_changes } from "./CodeChanges";
import { ChangedFiles } from "./CodeDiff";
import { LocalChangesDialogLoader } from "./LocalChangesTag";
import { changes_sentence, code_letters, local_changes_view, saved_file, short_sha, unpushed_text } from "./localChanges";
import { Callout } from "../headings";
import "./LocalChanges.css";

// above the results: enough to recognize a change, not a page of code
const limits = { max_files: 2, per_file: 10, lines: 16 };

const showLocalChangesView = () => updateSelected({ selected_views: local_changes_view });

// "2 with different uncommitted changes, 1 without, 1 unknown, 1 didn't record it"
const mixed_sentence = groups => {
  let changes = 0, sets = 0, exact = true, clean = 0, unknown = 0;
  for (const group of groups.groups) {
    if (group.kind === 'changes') {
      changes += group.count;
      sets += 1;
      exact = exact && group.exact;
    } else if (group.kind === 'clean') clean += group.count;
    else unknown += group.count;
  }
  const parts = [];
  if (changes > 0)
    parts.push(changes === 1 ? '1 with uncommitted changes'
      : sets > 1 ? `${changes} with different uncommitted changes`
      : exact ? `${changes} with the same uncommitted changes` : `${changes} with uncommitted changes`);
  if (clean > 0) parts.push(`${clean} without`);
  if (unknown > 0) parts.push(`${unknown} unknown`);
  if (groups.missing > 0) parts.push(`${groups.missing} didn't record it`);
  return parts.join(', ');
};

// The versions of the code, by their letter, with their runs: people compare them in the "Local changes" view
const max_versions = 5;
const Versions = ({ groups }) => {
  const letters = code_letters(groups);
  return <ul className="local-changes-versions" aria-label="Versions of the code">
    {groups.groups.slice(0, max_versions).map(({ key, kind, changes, output, count }) => <li key={key}>
      <strong>{letters.get(key) ?? '–'}</strong>
      <span>{count} run{count === 1 ? '' : 's'}</span>
      <span>{kind === 'changes' ? <ChangedFiles changes={changes} script={output.data?.sdk?.script}/> : kind === 'clean' ? 'no local changes' : 'unknown'}</span>
    </li>)}
    {groups.groups.length > max_versions && <li>and {groups.groups.length - max_versions} more</li>}
  </ul>;
};

// The code a reference ran, when it isn't its commit's: { group, several: its runs didn't all run it }, null else
const reference_code = groups => {
  const changed = groups?.groups.filter(group => group.kind === 'changes') ?? [];
  return changed.length > 0 ? { group: changed[0], several: !groups.single } : null;
};

// groups: group_local_changes(the runs shown); ref_groups: of their reference runs;
// find_reference: output => its reference run, for the comparison
export const LocalChangesCallout = ({ groups, ref_groups, find_reference }) => {
  const [open, setOpen] = useState(false);
  const folded = usePrefsStore(prefs => !!prefs.codeFolded);
  const setFolded = usePrefsStore(prefs => prefs.setCodeFolded);
  const labels = useLabels();
  const names = { reference: labels?.reference ?? 'the reference', new: labels?.new ?? 'these runs' };
  const reference = reference_code(ref_groups);
  const reference_note = reference && (reference.several
    ? `Some of ${names.reference}'s runs ran uncommitted changes`
    : `${names.reference} ran uncommitted changes: ${changes_sentence(reference.group.changes)}`);

  if (groups?.has_data && !groups.single) {
    const sentence = mixed_sentence(groups);
    return <Callout icon="git-new-branch" title={groups.groups.length > 1 ? `These runs didn't all run the same code: ${sentence}` : `Not all these runs recorded their code: ${sentence}`}>
      {groups.groups.length > 1 && <Versions groups={groups}/>}
      {reference_note && <p style={{ margin: '0 0 6px' }}>{reference_note}.</p>}
      <Button size="small" icon="comparison" text={groups.groups.length > 1 ? 'Compare the versions' : 'See which runs'} onClick={showLocalChangesView}/>
    </Callout>;
  }
  const { changes, output, kind } = groups?.groups[0] ?? {};
  // it ran its commit, and so did its reference: as expected, nothing to say
  if ((!changes || (kind === 'clean' && changes.pushed !== false)) && !reference) return null;
  const fold = <Button size="small" variant="minimal" icon={folded ? 'chevron-right' : 'chevron-down'} aria-expanded={!folded} text={folded ? 'Show the code' : 'Hide the code'} onClick={() => setFolded(!folded)}/>;

  if (!changes || (kind === 'clean' && changes.pushed !== false)) {
    // the runs are clean, what they are compared with isn't
    const ref_output = reference.group.output;
    // runs that recorded nothing, like the CI's, can't be compared: the reference's own changes then
    const compared = output ? { output, output_ref: find_reference?.(output) } : { output: ref_output };
    return <Callout icon="git-new-branch" title={<>{reference_note}{unpushed_text(reference.group.changes) && ` · ${unpushed_text(reference.group.changes)}`}</>}>
      <div className="local-changes-actions">
        {!reference.several && <Button size="small" icon="eye-open" text="View its changes" onClick={() => setOpen(true)}/>}
        {!reference.several && fold}
      </div>
      {!reference.several && !folded && <CodeChanges {...compared} names={names} limits={limits}/>}
      <LocalChangesDialogLoader isOpen={open} onClose={() => setOpen(false)} output={ref_output}/>
    </Callout>;
  }

  const sha = <code>{short_sha(changes.head) || '?'}</code>;
  const unpushed = unpushed_text(changes);
  const unpushed_suffix = unpushed ? ` · ${unpushed}` : '';
  const title = kind === 'changes'
    ? <>Local runs on {sha} with uncommitted changes: {changes_sentence(changes)}{unpushed_suffix}</>
    : kind === 'clean'
      ? <>Local runs on {sha}, without local changes{unpushed_suffix}</>
      : <>Local runs on {sha}: git couldn't tell whether they had local changes{unpushed_suffix}</>;
  // a fact, a warning only when we can't say which code ran: changes whose patch the server didn't keep are still
  // listed (files, lines) in the dialog
  const viewable = kind !== 'clean' || !!saved_file(changes, 'unpushed');
  const output_ref = find_reference?.(output);
  const has_code = has_code_changes(output, output_ref);
  return <Callout
    icon={kind === 'changes' ? 'git-new-branch' : kind === 'clean' ? 'git-commit' : 'help'}
    intent={kind === 'unknown' ? Intent.WARNING : Intent.NONE}
    title={title}
  >
    <div className="local-changes-actions">
      {viewable && <Button size="small" icon="eye-open" text={kind === 'changes' ? 'View changes' : 'View'} onClick={() => setOpen(true)}/>}
      {has_code && fold}
    </div>
    {reference?.several && <p style={{ margin: '0 0 6px' }}>{reference_note}.</p>}
    {has_code && !folded && <CodeChanges output={output} output_ref={output_ref} names={names} limits={limits}/>}
    <LocalChangesDialogLoader isOpen={open} onClose={() => setOpen(false)} output={output} output_ref={output_ref}/>
  </Callout>;
};
