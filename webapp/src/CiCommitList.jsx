import { useMemo, useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import styled from "styled-components";

import { DateTime } from 'luxon';


import {
  Button,
  Classes,
  Intent,
  Spinner,
  Card,
  Tag,
} from "@blueprintjs/core";

import CommitRow, { CompactCommitList, CompactListContainer, compact_columns_css } from "./components/CommitRow";
import { Container } from "./components/layout";
import { LoadMore } from "./components/LoadMore";
import CommitsEvolution from "./CommitsEvolution";
import { BranchTrends } from "./CommitsTrends";
import { ProjectShowcases } from "./explore/ThingsToTry";
import { groupBy } from "./utils";

import { useBranches, useCommitsList, useProjectData, useSelected, useSiteConfig, useUser, updateSelected } from './hooks'
import { batchesPagesQuery, branches_limit, commitsQuery } from './api/queries'
import { Link } from './router'
import { path_segment } from './selection'
import { useCommitListDensity, usePrefsStore } from './stores/prefs'
import { CommitListDensityControl } from './components/DensityControl'
import { RulesButton } from './storage/Rules'
import { ListScopeToolbar } from './components/ListScope'
import { BatchList } from './BatchList'
import { SubprojectsCard } from './explore/SubprojectsCard'
import { usePageTitle, list_title, list_heading } from "./pageTitle";
import { ViewError, ViewLoading, NonIdealState } from "./components/states";
import { Callout, Heading } from "./components/headings";
import { toRelativeCalendar } from './utils/dates';



const WrapperCommitRows = styled.ul`
  list-style: none;
  margin: 0;
  padding: 0;
`;

// In lists of my commits, rows show the batch I ran last, rather than the CI's
const my_batch = (commit, user_name) => Object.values(commit.batches ?? {})
  .filter(b => b.user_name === user_name && b.origin !== 'ci')
  .sort((a, b) => (b.latest_output_datetime ?? '').localeCompare(a.latest_output_datetime ?? ''))[0]?.label;

const CommitRows = ({ commits, project, project_data, density, mine_of }) => {
  const List = density === 'compact' ? CompactCommitList : WrapperCommitRows;
  return <List>
    {commits.map(commit => (
      <CommitRow
        commit={commit}
        project={project}
        project_data={project_data}
        density={density}
        default_batch={mine_of ? my_batch(commit, mine_of) ?? 'default' : undefined}
        key={commit.id}
      />
    ))}
  </List>;
};

// Lists of my commits, or without the CI's, still show where the reference branch is: whoever committed it
const ReferenceHead = ({ project, project_data, commit, density }) => {
  if (!commit) return null;
  const List = density === 'compact' ? CompactCommitList : WrapperCommitRows;
  // its compact row follows the list's width, like the days' (CompactListContainer)
  return <CompactListContainer><DayCard elevation={0} className={density === 'compact' ? 'compact' : undefined} style={{ borderLeft: '3px solid var(--qa-intent-primary)' }}>
    <Heading look={4}>Latest on {commit.branch || 'the reference branch'}</Heading>
    <List><CommitRow commit={commit} project={project} project_data={project_data} density={density}/></List>
  </DayCard></CompactListContainer>;
};


// Compact rows line up across days: the days' cards and lists share the columns of this grid
const CompactDays = styled.div`
  ${compact_columns_css}
  & > .${Classes.CARD} {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: subgrid;
  }
  & > .${Classes.CARD} > h2 {
    grid-column: 1 / -1;
  }
  & > .${Classes.CARD} > ul {
    grid-column: 1 / -1;
    grid-template-columns: subgrid;
  }
`;
const ComfortableDays = styled.div``;

// In compact lists, days take less room too
const DayCard = styled(Card)`
  margin-bottom: 15px;
  /* phones: the commits get the width */
  @media (max-width: 640px) {
    padding: 14px 12px;
  }
  &.compact {
    padding: 12px 16px;
    margin-bottom: 10px;
  }
  &.compact h2 {
    font-size: 14px;
    line-height: 20px;
    margin-bottom: 4px;
  }
`;

// "Today — 1 commit", "3 days ago — 2 commits"
const count_commits = n => `${n} commit${n === 1 ? '' : 's'}`
const capitalize = text => text ? text.charAt(0).toUpperCase() + text.slice(1) : text

// e.g. "No commits with results in the last 3 days"
const no_commits_title = ([from, to], now) => {
  const relative = date => toRelativeCalendar(DateTime.fromJSDate(date), { unit: "days" })
  if (to <= now)
    return `No commits with results from ${relative(from)} to ${relative(to)}`
  const days = Math.round(DateTime.fromJSDate(now).startOf('day').diff(DateTime.fromJSDate(from).startOf('day'), 'days').days)
  return days < 1 ? "No commits with results today" : `No commits with results in the last ${days} day${days === 1 ? '' : 's'}`
}

const search_help = <span>
  Words must all match the commit id, message, committer, branch or batches. <code>-word</code> excludes,
  {" "}<code>branch:</code>, <code>committer:</code>, <code>batch:</code>, <code>message:</code> and <code>id:</code> look at a single field.
</span>

const SearchHeader = ({ search, nb_commits, has_more, isFetching }) => (
  <Callout icon={isFetching ? <Spinner size={16}/> : "search"} intent={Intent.PRIMARY} style={{marginBottom: '15px'}} title={<>
    Searching all commits for <q>{search}</q>
    {!isFetching && <Tag minimal round style={{marginLeft: '10px'}}>{nb_commits}{has_more ? '+' : ''} {nb_commits === 1 ? 'match' : 'matches'}</Tag>}
  </>}>
    <span className={Classes.TEXT_MUTED}>{search_help}</span>
  </Callout>
);




const CiCommitList = () => {
  const selected = useSelected();
  const { project, branch, committer } = selected;
  const user = useUser();
  const project_data = useProjectData(project);
  const { docs_root } = useSiteConfig();
  const list = useCommitsList();
  const { commits, error, refetch, isPending, isPlaceholderData, isSuccess, date_range, search, hasNextPage, fetchNextPage, isFetchingNextPage, scope, has_scope, fell_back, hide_ci, latest_commit, filters, user: someone } = list;
  // The project's page lists batches or commits: the URL says, else what users last picked, else batches for those
  // who ran something in the project (deleted batches count), commits for the others. That doesn't depend on whose
  // or on hiding the CI: picking those never changes the view. Searches list commits.
  const remembered_view = usePrefsStore(state => state.listView);
  const default_view_needed = has_scope && !selected.list_view && !remembered_view && user.is_logged;
  // the same request as the fallback to everyone's (useCommitsListState)
  const { data: my_batches, isPending: finding_my_batches } = useInfiniteQuery({
    ...batchesPagesQuery({ project, scope: 'mine', viewer: user.user_id ?? null, page_size: 1, with_deleted: true }),
    enabled: default_view_needed && !!project,
  });
  const default_view = (my_batches?.pages[0]?.batches?.length ?? 0) > 0 ? 'batches' : 'commits';
  const view_known = !default_view_needed || !finding_my_batches;
  const view = has_scope ? (selected.list_view ?? remembered_view ?? (user.is_logged ? default_view : 'commits')) : null;
  const show_batches = view === 'batches' && !search;
  // the user's own, not everyone's nor someone else's
  const own_list = scope === 'mine' && !someone;
  // new results are on their way (background refreshes don't count)
  const loading = isPending || isPlaceholderData;
  const [now] = useState(() => new Date());
  const density = useCommitListDensity();
  const Days = density === 'compact' ? CompactDays : ComfortableDays;

  usePageTitle(list_title({ project, branch, committer }));

  const commits_by_day = useMemo(() => groupBy(commits, "authored_date"), [commits]);

  const is_branch = !!branch;
  const some_commits_loaded = commits.length > 0;
  const show_metrics_over_time = (isSuccess || some_commits_loaded) && !error && is_branch && !search;
  const loadMore = () => {
    if (hasNextPage && !isFetchingNextPage && !error) fetchNextPage();
  };
  // Older commits: 7 more days, or back to the next older commit when there's none in them. The server's range ends
  // where there are commits, if there are no recent ones: we ask for the commit after those listed, whatever its date.
  const all_listed = isSuccess && !hasNextPage && some_commits_loaded && !search && !loading && !error;
  const older_query = useQuery({
    ...commitsQuery({ ...filters, from: new Date(0).toISOString(), to: date_range[1].toISOString(), metrics: {}, limit: 1, offset: commits.length }),
    enabled: all_listed && !!project,
  });
  const older_commit = older_query.isPlaceholderData ? undefined : older_query.data?.[0];
  const no_older = older_query.isSuccess && !older_query.isPlaceholderData && !older_commit;
  const finding_older = older_query.isPending || older_query.isPlaceholderData;
  const show_older = () => {
    const week_before = DateTime.fromJSDate(date_range[0]).minus({ days: 7 });
    const older_day = older_commit?.authored_datetime ? DateTime.fromISO(older_commit.authored_datetime).startOf('day') : null;
    const from = older_day?.isValid && older_day < week_before ? older_day : week_before;
    updateSelected({ from: from.toJSDate() }, { replace: true });
  };
  // On branches, the metrics configuration comes from the latest commit
  const evolution_project_data = useMemo(() => {
    if (!is_branch || !some_commits_loaded) return project_data;
    return { ...commits[0], data: { ...commits[0].data, git: project_data.data?.git } };
  }, [is_branch, some_commits_loaded, commits, project_data]);

  const show_everyone = () => updateSelected({ scope: 'all', user: null });
  const show_commits = () => updateSelected({ list_view: 'commits' });
  const show_ci = () => updateSelected({ hide_ci: false }, { replace: true });

  // Nothing to show on a branch: does it have results at all? The branches whose name contains its name tell us,
  // unless there are too many to be sure
  const nothing_shown = isSuccess && !loading && !error && !some_commits_loaded && !search;
  const branch_name = (branch ?? '').replace(/^origin\//, '');
  const similar_branches = useBranches(project, branch_name, { enabled: is_branch && nothing_shown });
  const unknown_branch = is_branch && nothing_shown && similar_branches.isSuccess
    && similar_branches.data.length < branches_limit && !similar_branches.data.includes(branch_name);
  const other_branches = unknown_branch ? similar_branches.data.slice(0, 5) : [];
  return (
    <Container style={{paddingTop: '50px'}}>
      {/* the page's h1, for screen readers: the bar above says which branch or whose commits */}
      <h1 className="qa-sr-only">{list_heading({ project, branch, committer })}</h1>
      {!branch && !committer && <SubprojectsCard project={project}/>}
      {!branch && !committer && <ProjectShowcases project={project}/>}
      <ListScopeToolbar list={list} branch={branch} committer={committer} view={view_known ? view : null}>
        {some_commits_loaded && !error && !show_batches && <RulesButton project={project}/>}
        {(show_batches || (some_commits_loaded && !error)) && <CommitListDensityControl/>}
      </ListScopeToolbar>
      {fell_back && <Callout icon="info-sign" style={{marginBottom: '15px'}}>
        You have no commits or batches in this project yet: here is everyone's.
      </Callout>}
      {(scope === 'mine' || hide_ci) && !search && <ReferenceHead project={project} project_data={project_data} commit={latest_commit} density={density}/>}
      {!view_known && <ViewLoading label="Loading"/>}
      {view_known && <>
      {show_batches && !list.ready && <ViewLoading label="Loading the batches"/>}
      {show_batches && list.ready && <BatchList key={`${scope}|${someone}|${hide_ci}`} project={project} project_data={project_data} branch={branch} scope={scope} hide_ci={hide_ci} user={someone} density={density} onShowEveryone={show_everyone} onShowCi={show_ci}
        waiting={own_list && loading} onShowCommits={own_list && some_commits_loaded ? show_commits : undefined}/>}
      {!show_batches && <>
      {/* the branch's trends, in a card closed by default: tests and benchmarks' numbers, else a metric's chart */}
      {show_metrics_over_time && <BranchTrends
        project={project}
        branch={branch}
        commits={commits}
        date_range={date_range}
        complete={!hasNextPage}
        available_metrics={evolution_project_data.data?.qatools_metrics?.available_metrics}
        chart={<CommitsEvolution
          project={project}
          project_data={evolution_project_data}
          commits={commits}
          per_output_granularity={false}
        />}
      />}
      {!!search && <SearchHeader search={search} nb_commits={commits.length} has_more={hasNextPage} isFetching={loading}/>}
      {error && <ViewError error={error} refetch={refetch} what="the commits">
        {error.response?.status >= 500 && <p>If it persists, contact your QA-Board administrators.</p>}
      </ViewError>}
      {isPending && !error && <ViewLoading label="Loading the commits"/>}
      {isSuccess && !loading && !error && !some_commits_loaded && !!search &&
        <NonIdealState title="No commit matches your search" icon="search" />}
      {nothing_shown && unknown_branch &&
        <NonIdealState
          title={<>No results on <code>{branch}</code></>}
          icon="git-branch"
          description={<span>
            QA-Board has no commits of this branch: check its name.
            {other_branches.length > 0 && <><br/>Branches with a similar name:{' '}
              {other_branches.map((name, index) => <span key={name}>{index > 0 && ', '}
                <Link to={`/${path_segment(project)}/commits/${path_segment(name)}`}>{name}</Link>
              </span>)}
            </>}
          </span>}
          action={<Link to={`/${path_segment(project)}/commits`}>See the project's commits</Link>}
      />}
      {nothing_shown && !unknown_branch && !(is_branch && similar_branches.isPending) &&
        <NonIdealState
          title={(scope === 'mine' ? no_commits_title(date_range, now).replace('No commits', someone ? `None of ${someone}'s commits` : 'None of your commits') : no_commits_title(date_range, now)) + (hide_ci ? ' outside the CI' : '')}
          description={hide_ci
            ? <span>The CI's batches are hidden: only what people ran from QA-Board or their terminal is listed.</span>
            : <span>
              Results appear once <code>qa batch</code> runs in your CI.<br/>
              <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/ci-integration`}>Set up your CI</a>
            </span>}
          icon="search"
          action={<span style={{display: 'flex', gap: 8}}>
            <Button icon="history" text="Search 7 more days" onClick={show_older}/>
            {scope === 'mine' && <Button icon="people" text="Show everyone's" onClick={show_everyone}/>}
            {hide_ci && <Button icon="build" text="Show the CI's" onClick={show_ci}/>}
          </span>}
      />}
      <CompactListContainer><Days>{Object.keys(commits_by_day).map(day => (
        <DayCard key={day} elevation={0} className={density === 'compact' ? 'compact' : undefined}>
          <Heading look={4}>
            {(!!day && day !== "undefined")
              ? `${capitalize(toRelativeCalendar(DateTime.fromISO(day, { zone: 'utc' }), {unit: "days"}))} \u2014 ${count_commits(commits_by_day[day].length)}`
              : capitalize(count_commits(commits_by_day[day].length))}
          </Heading>
          <CommitRows project={project} project_data={project_data} commits={commits_by_day[day]} density={density} mine_of={scope === 'mine' ? someone ?? user.user_name : null}/>
        </DayCard>
      ))}</Days></CompactListContainer>
      {hasNextPage && some_commits_loaded && !error &&
        <LoadMore onLoadMore={loadMore} loading={isFetchingNextPage} loaded={commits.length} text="More commits"/>}
      {all_listed &&
        <div style={{display: 'flex', justifyContent: 'center', margin: '15px'}}>
          {no_older
            ? <span className={Classes.TEXT_MUTED}>No older commits</span>
            : <Button minimal icon="history" text="Older commits" title="Search 7 more days, or back to the next older commit" loading={finding_older} onClick={show_older}/>}
        </div>}
      </>}
      </>}
    </Container>
  );
}

export default CiCommitList;
