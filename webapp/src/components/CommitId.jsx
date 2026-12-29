// What people copy from the comparison header's rows: the commit's branch (e.g. to `git checkout` it) and its id
import { Button, Classes, Icon, MenuItem } from "@blueprintjs/core";

import { copyWithToast } from "../utils/clipboard";
import { is_placeholder_commit, placeholder_hint } from "../utils/commits";


// as git knows it in people's clones, without the remote's name
const branch_name = commit => is_placeholder_commit(commit?.id) ? undefined : commit?.branch?.replace(/^origin\//, '');
const copy_branch = branch => copyWithToast(branch, { what: `the branch name ${branch}` });
const copy_id = id => copyWithToast(id, { what: `the commit id ${id.slice(0, 7)}` });

// The short id: click to copy the full one. Before it, a button for the branch: rows don't always have room to name it.
// `id`: the commit's, also while it loads. null: not shown
export const CommitId = ({ commit, id = commit?.id }) => {
  if (!id) return <span className="qa-row-sha"/>;
  // runs outside git: no commit id to copy, the row says whose runs they are
  if (is_placeholder_commit(id)) return <span className="qa-row-sha">
    <Icon icon="desktop" size={12} className={Classes.TEXT_MUTED} title={placeholder_hint}/>
  </span>;
  const short = id.slice(0, 7);
  const branch = branch_name(commit);
  return <span className="qa-row-sha">
    {!!branch && <Button size="small" variant="minimal" icon={<Icon icon="git-branch" size={12}/>} className={`${Classes.TEXT_MUTED} qa-copy-branch`}
      title={`${branch}: click to copy the branch name`} aria-label={`Copy the branch name ${branch}`} onClick={() => copy_branch(branch)}/>}
    <button type="button" className={`${Classes.MONOSPACE_TEXT} qa-sha`} title={`${id}: click to copy`} aria-label={`Copy the commit id ${short}`} onClick={() => copy_id(id)}>{short}</button>
  </span>;
};

// The same in the rows' ⋯ menus: narrow headers hide the above
export const CopyCommitItems = ({ commit }) => {
  if (!commit?.id || is_placeholder_commit(commit.id)) return null;
  const branch = branch_name(commit);
  return <>
    {!!branch && <MenuItem icon="git-branch" text="Copy the branch name" label={<span className="qa-menu-branch" title={branch}>{branch}</span>} onClick={() => copy_branch(branch)}/>}
    <MenuItem icon="duplicate" text="Copy the commit id" label={<span className={Classes.MONOSPACE_TEXT}>{commit.id.slice(0, 7)}</span>} onClick={() => copy_id(commit.id)}/>
  </>;
};
