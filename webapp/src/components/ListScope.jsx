// Above the project's commits: whose (yours or everyone's), with or without the CI's batches, as batches or commits,
// and how many commits there are in these dates. Everyone's is always one click away: the toggle.
import { useQuery } from "@tanstack/react-query";
import { Classes, SegmentedControl, Switch, Tooltip } from "@blueprintjs/core";
import styled from "styled-components";

import { commitCountsQuery } from "../api/queries";
import { updateSelected } from "../selection";
import { useUser } from "../hooks";
import { usePrefsStore } from "../stores/prefs";


const Toolbar = styled.div`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  margin-bottom: 12px;
  .qa-scope-counts { margin-right: auto; }
  .${Classes.CONTROL} { margin-bottom: 0; }
`;

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// How many commits the list has in the dates picked. Switching to the other scope is the Yours / Everyone toggle's job.
const Counts = ({ counts, scope, hide_ci }) => {
  if (typeof counts?.all !== 'number') return <span className={`qa-scope-counts ${Classes.TEXT_MUTED}`}>&nbsp;</span>;
  const everyone = hide_ci ? counts.without_ci : counts.all;
  return <span className="qa-scope-counts">
    {scope === 'mine' ? `Your ${plural(counts.mine ?? 0, 'commit')}` : plural(everyone, 'commit')}
    {scope !== 'mine' && hide_ci && ' with batches outside the CI'}
    <span className={Classes.TEXT_MUTED}> in these dates</span>
  </span>;
};

export const ListScopeToolbar = ({ list, branch, committer, view, children }) => {
  const user = useUser();
  const setListScope = usePrefsStore(state => state.setListScope);
  const { project, scope, has_scope, hide_ci, date_range, search } = list;
  const { data: counts } = useQuery({
    ...commitCountsQuery({ project, branch: branch ?? undefined, committer: committer ?? undefined, from: date_range[0].toISOString(), to: date_range[1].toISOString() }),
    // searches look at all the commits: counts in these dates would be confusing
    enabled: !!project && !search,
  });
  const onScope = new_scope => {
    setListScope(project, new_scope);
    updateSelected({ scope: new_scope, list_view: undefined });
  };
  const show_scope = has_scope && user.is_logged;
  return <Toolbar>
    {!search && <Counts counts={counts} scope={scope} hide_ci={hide_ci}/>}
    {search && <span className="qa-scope-counts"/>}
    {show_scope && <SegmentedControl
      aria-label="Whose commits"
      size="small"
      options={[{ value: 'mine', label: 'Yours', icon: 'person' }, { value: 'all', label: 'Everyone', icon: 'people' }]}
      value={scope}
      onValueChange={onScope}
    />}
    <Tooltip content="Leave out the batches sent by CI pipelines: see what people ran, from the web app or their terminal." placement="bottom" openOnTargetFocus={false}>
      <Switch
        label="Hide the CI"
        checked={hide_ci}
        onChange={event => updateSelected({ hide_ci: event.target.checked }, { replace: true })}
      />
    </Tooltip>
    {view && <SegmentedControl
      aria-label="List batches or commits"
      size="small"
      options={[{ value: 'batches', label: 'Batches', icon: 'layers' }, { value: 'commits', label: 'Commits', icon: 'git-commit' }]}
      value={view}
      onValueChange={value => updateSelected({ list_view: value })}
    />}
    {children}
  </Toolbar>;
};

export default ListScopeToolbar;
