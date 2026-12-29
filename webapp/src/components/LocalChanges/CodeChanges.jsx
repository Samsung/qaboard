// The code of a run in place, on the commit page and in the Runs page's panel: the lines it changed that matter most, against
// its commit or against its reference's code. The dialog has the rest.
import { useState } from "react";
import { SegmentedControl } from "@blueprintjs/core";

import { ChangedCode, ComparedCode } from "./CodeDiff";
import { LocalChangesDialogLoader } from "./LocalChangesTag";
import { changes_sentence, compare_code, is_dirty, local_changes_of, patch_url } from "./localChanges";

// Whether there is code to show for a run and its reference
export const has_code_changes = (output, output_ref) => is_dirty(local_changes_of(output)) === true || is_dirty(local_changes_of(output_ref)) === true;

// names: what the run and its reference are called, { reference, new }.
// picked: people chose what it is compared with. Else a reference on another commit isn't compared at first: most of what
// differs is then in the commits
export const CodeChanges = ({ output, output_ref, names, picked = false, limits }) => {
  const changes = local_changes_of(output);
  const ref_changes = local_changes_of(output_ref);
  const dirty = is_dirty(changes) === true;
  const ref_dirty = is_dirty(ref_changes) === true;
  const { status, same_commit, url_ref, url } = compare_code(output, output_ref);
  // without changes in the reference's code, it is its commit
  const comparable = status === 'comparable' && ref_dirty;
  const [chosen, setChosen] = useState(null);
  const against = !comparable ? 'commit' : !dirty ? 'reference' : chosen ?? (same_commit || picked ? 'reference' : 'commit');
  const [open, setOpen] = useState(false);
  if (!dirty && !ref_dirty) return null;
  const script = output?.data?.sdk?.script;
  const show_all = () => setOpen(true);
  return <div style={{ minWidth: 0 }}>
    {comparable && dirty && <div style={{ display: 'flex', marginBottom: 6 }}><SegmentedControl
      size="small"
      aria-label="Compare the code with"
      value={against}
      onValueChange={setChosen}
      options={[{ value: 'reference', label: `Against ${names.reference}` }, { value: 'commit', label: 'Against its commit' }]}
    /></div>}
    {status === 'same' && <p style={{ margin: '0 0 6px' }}>{names.reference} ran the same code.</p>}
    {ref_dirty && !comparable && status !== 'same' && <p style={{ margin: '0 0 6px' }}>
      {names.reference} ran uncommitted changes too: {changes_sentence(ref_changes)}. They can't be compared: a patch is missing.
    </p>}
    {against === 'reference'
      ? <ComparedCode {...{ url_ref, url, same_commit, names, script, limits }} onMore={show_all}/>
      : dirty && <ChangedCode changes={changes} url={patch_url(output, changes)} script={script} limits={limits} onMore={show_all}/>}
    <LocalChangesDialogLoader isOpen={open} onClose={() => setOpen(false)} output={output} output_ref={output_ref} names={names} compare={against === 'reference'}/>
  </div>;
};
