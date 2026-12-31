// Above the project's commits: whose (yours or everyone's), with or without the CI's batches, as batches or commits,
// and how many commits there are in these dates. Everyone's is always one click away: the toggle.
// The three choices are independent: picking one never changes another. The project page remembers them (prefs).
// With ?user=alice (links from /~alice), whose is alice's: a third choice, until users pick another.
// Searches look at all the commits: the choices are hidden meanwhile.
import { useIsFetching, useQuery } from "@tanstack/react-query";
import { Classes, SegmentedControl, Spinner, Switch, Tooltip } from "@blueprintjs/core";
import styled, { keyframes } from "styled-components";

import { commitCountsQuery } from "../api/queries";
import { updateSelected } from "../routing/selection";
import { useProjectData } from "../hooks/projects";
import { useUser } from "../hooks/server";
import { has_runs_page } from "../runs/state";
import { ProjectViews, useProjectView } from "../components/ProjectViews";
import { usePageCommands } from "../palette/pageCommands";
import { useCommitListDensity, usePrefsStore } from "../stores/prefs";
import { plural } from "../utils/plural";


const appear = keyframes`from { opacity: 0; } to { opacity: 1; }`;
const Toolbar = styled.div`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  margin-bottom: 12px;
  .qa-scope-counts { margin-right: auto; position: relative; }
  /* in the gap after the counts: it takes no room, nothing moves. Quick refreshes don't show it. */
  .qa-scope-refreshing {
    position: absolute;
    left: calc(100% + 2px);
    top: 50%;
    margin-top: -6px;
    animation: ${appear} 150ms 400ms both;
  }
  .${Classes.CONTROL} { margin-bottom: 0; }
`;


// The list shows what we had from an earlier visit, or for other dates, while the server answers. The refreshes every
// minute don't count: what they replace is recent.
const old_after = 2 * 60 * 1000;
const Refreshing = ({ project, is_placeholder }) => {
  const nb_old = useIsFetching({
    predicate: ({ queryKey: [resource, of_project], state }) => (resource === 'commits' || resource === 'batches') && of_project === project
      && state.data !== undefined && Date.now() - state.dataUpdatedAt > old_after,
  });
  if (nb_old === 0 && !is_placeholder) return null;
  return <Spinner className="qa-scope-refreshing" size={12} aria-label="Refreshing the list"/>;
};

// How many commits the list has in the dates picked. Switching to the other scope is the Yours / Everyone toggle's job.
const Counts = ({ counts, scope, hide_ci, someone, children }) => {
  if (typeof counts?.all !== 'number') return <span className={`qa-scope-counts ${Classes.TEXT_MUTED}`}>&nbsp;{children}</span>;
  const everyone = hide_ci ? counts.without_ci : counts.all;
  // servers from before mine_without_ci
  const mine = hide_ci ? counts.mine_without_ci ?? counts.mine : counts.mine;
  return <span className="qa-scope-counts">
    {scope === 'mine' ? `${someone ? `${someone}'s` : 'Your'} ${plural(mine ?? 0, 'commit')}` : plural(everyone, 'commit')}
    {hide_ci && ' with batches outside the CI'}
    <span className={Classes.TEXT_MUTED}> in these dates</span>
    {children}
  </span>;
};

export const ListScopeToolbar = ({ list, branch, committer, view, children }) => {
  const user = useUser();
  const setListScope = usePrefsStore(state => state.setListScope);
  const setListHideCi = usePrefsStore(state => state.setListHideCi);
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
  const has_runs = has_runs_page(useProjectData(project));
  const onView = useProjectView({ project, value: view, has_runs });
  const show_scope = has_scope && user.is_logged;
  const density = useCommitListDensity();
  const setDensity = usePrefsStore(state => state.setCommitListDensity);
  // in the command palette: what the controls below do
  usePageCommands(() => [
    !search && show_scope && (scope !== 'mine' || !!someone) && { key: 'scope-mine', title: 'Show only yours', icon: 'person', keywords: 'my commits batches mine', suggested: true, run: () => onScope('mine') },
    !search && show_scope && scope !== 'all' && { key: 'scope-all', title: "Show everyone's", icon: 'people', keywords: 'all commits batches team', suggested: true, run: () => onScope('all') },
    !search && (hide_ci
      ? { key: 'ci', title: "Show the CI's batches", icon: 'build', keywords: 'pipelines jobs', run: () => onHideCi(false) }
      : { key: 'ci', title: 'Hide the CI', icon: 'build', keywords: 'pipelines jobs batches', run: () => onHideCi(true) }),
    !search && view && has_runs && { key: 'list-runs', title: 'List the runs, across commits', icon: 'lab-test', keywords: 'view experiments', run: () => onView('runs') },
    !search && view === 'commits' && { key: 'list-batches', title: 'List the batches', icon: 'layers', keywords: 'view', run: () => onView('batches') },
    !search && view === 'batches' && { key: 'list-commits', title: 'List the commits', icon: 'git-commit', keywords: 'view', run: () => onView('commits') },
    density === 'compact'
      ? { key: 'density', title: 'Comfortable list', icon: 'list', keywords: 'density lines details', run: () => setDensity('comfortable') }
      : { key: 'density', title: 'Compact list', icon: 'list-columns', keywords: 'density one line dense', run: () => setDensity('compact') },
  ]);
  if (search)
    return <Toolbar>
      <span className="qa-scope-counts"/>
      {children}
    </Toolbar>;
  const refreshing = <Refreshing project={project} is_placeholder={list.isPlaceholderData && list.commits.length > 0}/>;
  return <Toolbar>
    {view && <ProjectViews value={view} has_runs={has_runs} onView={onView}/>}
    {counted ? <Counts counts={counts} scope={scope} hide_ci={hide_ci} someone={someone}>{refreshing}</Counts> : <span className="qa-scope-counts">{refreshing}</span>}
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
    {children}
  </Toolbar>;
};

export default ListScopeToolbar;
