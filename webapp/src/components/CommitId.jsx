// A commit's short id, in the comparison header's rows: click to copy the full id
import { Classes, Icon } from "@blueprintjs/core";

import { toaster } from "../toaster";
import { is_placeholder_commit, placeholder_hint } from "../utils";


// also in the rows' ⋯ menu: narrow headers hide the id
export const copy_commit_id = id => (navigator.clipboard?.writeText(id) ?? Promise.reject(new Error('no clipboard')))
  .then(() => toaster.show({ message: <>Copied <code>{id}</code></>, icon: 'clipboard', timeout: 2000 }, 'copy-commit-id'))
  .catch(() => toaster.show({ message: `Could not copy ${id}`, intent: 'danger' }, 'copy-commit-id'));

export const CommitId = ({ id }) => {
  if (!id) return <span className="qa-row-sha"/>;
  // runs outside git: no commit id to copy, the row says whose runs they are
  if (is_placeholder_commit(id)) return <span className="qa-row-sha">
    <Icon icon="desktop" size={12} className={Classes.TEXT_MUTED} title={placeholder_hint}/>
  </span>;
  const short = id.slice(0, 7);
  const copy = () => copy_commit_id(id);
  return <span className="qa-row-sha">
    <button className={`${Classes.MONOSPACE_TEXT} qa-sha`} title={`${id}: click to copy`} aria-label={`Copy the commit id ${short}`} onClick={copy}>{short}</button>
  </span>;
};
