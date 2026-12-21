// Above the project's commits: whose (yours or everyone's), with or without the CI's batches, as batches or commits,
// and how many commits there are in these dates. Everyone's is always one click away: the toggle.
// The three choices are independent: picking one never changes another. The project page remembers them (prefs).
// With ?user=alice (links from /~alice), whose is alice's: a third choice, until users pick another.
// Searches look at all the commits: the choices are hidden meanwhile.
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
const Counts = ({ counts, scope, hide_ci, someone }) => {
  if (typeof counts?.all !== 'number') return <span className={`qa-scope-counts ${Classes.TEXT_MUTED}`}>&nbsp;</span>;
  const everyone = hide_ci ? counts.without_ci : counts.all;
  // servers from before mine_without_ci
  const mine = hide_ci ? counts.mine_without_ci ?? counts.mine : counts.mine;
  return <span className="qa-scope-counts">
    {scope === 'mine' ? `${someone ? `${someone}'s` : 'Your'} ${plural(mine ?? 0, 'commit')}` : plural(everyone, 'commit')}
    {hide_ci && ' with batches outside the CI'}
    <span className={Classes.TEXT_MUTED}> in these dates</span>
  </span>;
};

export const ListScopeToolbar = ({ list, branch, committer, view, children }) => {
  const user = useUser();
  const setListScope = usePrefsStore(state => state.setListScope);
  const setListHideCi = usePrefsStore(state => state.setListHideCi);
  const setListView = usePrefsStore(state => state.setListView);
  const { project, scope, has_scope, hide_ci, date_range, search, user: someone } = list;
  // the list of batches isn't about these dates: we don't count commits there
  const counted = !search && view !== 'batches';
  const { data: counts } = useQuery({
    ...commitCountsQuery({ project, branch: branch ?? undefined, committer: committer ?? undefined, from: date_range[0].toISOString(), to: date_range[1].toISOString(), user: someone ?? undefined }),
    // searches look at all the commits: counts in these dates would be confusing
    enabled: !!project && counted,
  });
  const onScope = new_scope => {
    if (new_scope === 'someone') return;
    setListScope(project, new_scope);
    updateSelected({ scope: new_scope, user: null });
  };
  const onHideCi = hide => {
    // only the project page remembers it: branch and committer pages show the CI's by default
    if (has_scope) setListHideCi(project, hide);
    updateSelected({ hide_ci: hide }, { replace: true });
  };
  const onView = new_view => {
    setListView(new_view);
    updateSelected({ list_view: new_view });
  };
  if (search)
    return <Toolbar>
      <span className="qa-scope-counts"/>
      {children}
    </Toolbar>;
  const show_scope = has_scope && user.is_logged;
  return <Toolbar>
    {counted ? <Counts counts={counts} scope={scope} hide_ci={hide_ci} someone={someone}/> : <span className="qa-scope-counts"/>}
    {show_scope && <SegmentedControl
      aria-label="Whose commits"
      size="small"
      options={[
        ...(someone ? [{ value: 'someone', label: `${someone}'s`, icon: 'user' }] : []),
        { value: 'mine', label: 'Yours', icon: 'person' },
        { value: 'all', label: 'Everyone', icon: 'people' },
      ]}
      value={someone && scope === 'mine' ? 'someone' : scope}
      onValueChange={onScope}
    />}
    <Tooltip content="Leave out the batches sent by CI pipelines: see what people ran, from the web app or their terminal." placement="bottom" openOnTargetFocus={false}>
      <Switch
        label="Hide the CI"
        checked={hide_ci}
        onChange={event => onHideCi(event.target.checked)}
      />
    </Tooltip>
    {view && <SegmentedControl
      aria-label="List batches or commits"
      size="small"
      options={[{ value: 'batches', label: 'Batches', icon: 'layers' }, { value: 'commits', label: 'Commits', icon: 'git-commit' }]}
      value={view}
      onValueChange={onView}
    />}
    {children}
  </Toolbar>;
};

export default ListScopeToolbar;
