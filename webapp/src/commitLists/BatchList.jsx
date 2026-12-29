// The batches of a project, the latest first: what users ran (tuning from the web app, local runs, CI), with their
// status, live progress and the default metric. Two can be compared. Used by the project page (CiCommitList).
// Comfortable (two lines per batch) or compact (one), like the commits. Batches that had runs and were deleted stay
// where they were, marked deleted, with a link to run tests on their commit again (backend's models/DeletedBatch.py).
import { Fragment, useMemo, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import styled from "styled-components";
import { DateTime } from "luxon";
import {
  Button, Card, Checkbox, Classes, Icon, Intent, ProgressBar, Tag, Tooltip,
} from "@blueprintjs/core";

import { Link, history } from "../routing/router";
import { person_url } from "../people/api";
import { format_local_date } from "../utils/dateRange";
import { path_segment, updateSelected } from "../routing/selection";
import { batchesPagesQuery } from "../api/queries";
import { aggregation_metrics } from "./commitsList";
import { useUser } from "../hooks/server";
import { LoadMore } from "../components/LoadMore";
import { batch_name } from "../utils/batchName";
import { commit_branch, commit_message, is_placeholder_commit, placeholder_hint, shortId } from "../utils/commits";
import { format } from "../utils/numbers";
import { metric_info } from "../metrics/metricDefinitions";
import { ViewError, ViewLoading, NonIdealState } from "../components/states";
import { aggregateTarget, headlineAggregate } from "../metrics/metricGroups";
import { Callout } from "../components/headings";
import { toRelative, formatDateTime, time_ago } from '../utils/dates';
import { missed_text, nb_missed } from "../metrics/missed";
import { MissedCount } from "../components/MissedTags";
import { headline_metric_key } from "../metrics/keyMetrics";


export const origins = {
  webapp: { label: 'web app', icon: 'application', title: 'Started from QA-Board: tuning, Run Tests or redo' },
  local: { label: 'local', icon: 'console', title: "Run from someone's terminal" },
  ci: { label: 'CI', icon: 'build', title: 'Sent by a CI pipeline' },
};

export const OriginTag = ({ origin }) => {
  const info = origins[origin] ?? origins.ci;
  return <Tooltip content={info.title} hoverOpenDelay={300}>
    <Tag minimal icon={info.icon}>{info.label}</Tag>
  </Tooltip>;
};

// The link to a batch, compared with the same batch in the reference commit, or with another batch
export const batch_url = (project, batch, reference) => {
  const params = new URLSearchParams();
  if (batch.label !== 'default') params.set('batch', batch.label);
  if (reference) {
    params.set('reference', reference.commit.id);
    if (reference.label !== 'default') params.set('batch_ref', reference.label);
  } else if (batch.label !== 'default') params.set('batch_ref', batch.label);
  const search = params.toString();
  return `/${path_segment(project)}/commit/${path_segment(batch.commit.id)}${search ? `?${search}` : ''}`;
};

const total_runs = b => (b.valid_outputs ?? 0) + (b.failed_outputs ?? 0) + (b.pending_outputs ?? 0);

const Row = styled.li`
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 4px 12px;
  align-items: center;
  padding: 10px 0;
  border-bottom: 1px solid var(--qa-border);
  &:last-child { border-bottom: none; }
  .qa-batch-meta { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; font-size: 13px; }
  .qa-batch-message { font-weight: 600; font-size: 14px; overflow-wrap: anywhere; }
  .qa-batch-message:not(:hover) { color: var(--qa-text); }
  .qa-batch-results { display: flex; flex-wrap: wrap; gap: 4px; justify-content: flex-end; align-items: center; font-variant-numeric: tabular-nums; }
  @media (max-width: 640px) {
    grid-template-columns: auto minmax(0, 1fr);
    .qa-batch-results { grid-column: 2; justify-content: flex-start; }
  }
`;

// What a batch is called in a list that says where it comes from and who started it (utils/batchName.js)
export { batch_name };

// The name a list shows next to the commit's message: none for the CI's batch, `default`, or someone's local `default`
export const batch_own_name = batch => {
  const name = (batch.label ?? '').replace(/^@[^|]+\| /, '');
  return name === 'default' ? null : name;
};


// Its progress, while runs wait or run
const BatchProgress = ({ batch }) => {
  if (!(batch.pending_outputs > 0)) return null;
  const total = total_runs(batch);
  const done = (batch.valid_outputs ?? 0) + (batch.failed_outputs ?? 0);
  const waiting = batch.pending_outputs - (batch.running_outputs ?? 0);
  return <Tooltip content={`${batch.running_outputs ?? 0} running, ${waiting} waiting for a runner`}>
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <ProgressBar value={total ? done / total : 0} intent={Intent.PRIMARY} stripes={batch.running_outputs > 0} style={{ width: 80 }}/>
      <span className={Classes.TEXT_MUTED}>{done}/{total}</span>
    </span>
  </Tooltip>;
};

const deleted_files_title = batch => `The files of ${batch.deleted_outputs === total_runs(batch) ? 'all its runs' : `${batch.deleted_outputs} of its ${total_runs(batch)} runs`} were deleted: their metrics are kept`;

// The same as BatchStatus, as quiet text, for lists whose rows have an icon that says how the batch went (the home
// page): "2 failed, 1 missed of 47 runs", "47 runs". `children`: more to say, on the same line.
export const BatchRecap = ({ batch, children }) => {
  const total = total_runs(batch);
  const missed = nb_missed(batch);
  const problems = [
    batch.failed_outputs > 0 && <span key="failed">{batch.failed_outputs} failed</span>,
    missed > 0 && <span key="missed" title={missed_text(missed)}>{missed} missed</span>,
  ].filter(Boolean);
  const runs = `${total} run${total === 1 ? '' : 's'}`;
  return <>
    <BatchProgress batch={batch}/>
    <span className={`qa-batch-recap ${Classes.TEXT_MUTED}`}>
      {/* the progress says how many runs there are */}
      {(problems.length > 0 || !batch.pending_outputs) && <span>
        {problems.map((problem, index) => <Fragment key={problem.key}>{index > 0 && ', '}{problem}</Fragment>)}
        {!batch.pending_outputs && (problems.length > 0 ? ` of ${runs}` : total > 0 ? runs : 'No runs yet')}
      </span>}
      {batch.deleted_outputs > 0 && <span title={deleted_files_title(batch)}>{batch.deleted_outputs === total ? 'files deleted' : `${batch.deleted_outputs} deleted`}</span>}
      {children}
    </span>
  </>;
};

// Its progress while runs wait or run, then how many runs ended well and failed
export const BatchStatus = ({ batch }) => {
  const total = total_runs(batch);
  return <>
    <BatchProgress batch={batch}/>
    {!batch.pending_outputs && batch.valid_outputs > nb_missed(batch) && <Tag minimal intent={Intent.SUCCESS} icon="tick-circle">{batch.valid_outputs - nb_missed(batch)}</Tag>}
    <MissedCount count={nb_missed(batch)}/>
    {batch.failed_outputs > 0 && <Tag minimal intent={Intent.DANGER} icon="error">{batch.failed_outputs} failed</Tag>}
    {batch.deleted_outputs > 0 && <Tooltip content={deleted_files_title(batch)}>
      <Tag minimal icon="trash">{batch.deleted_outputs === total ? 'files deleted' : `${batch.deleted_outputs} deleted`}</Tag>
    </Tooltip>}
    {total === 0 && !batch.deleted && <Tag minimal>No runs yet</Tag>}
  </>;
};

// A batch that had runs and was deleted: how many, by whom, when
const deleted_title = ({ deleted }) => [
  `Deleted${deleted.by ? ` by ${deleted.by}` : ' by the cleanup of old results'}`,
  deleted.at ? time_ago(deleted.at) : null,
  deleted.runs ? `it had ${deleted.runs} run${deleted.runs === 1 ? '' : 's'}` : null,
].filter(Boolean).join(', ');

const run_tests_url = (project, batch) => `/${path_segment(project)}/commit/${path_segment(batch.commit.id)}?selected_views=tuning`;

const DeletedStatus = ({ project, batch, small }) => <Tooltip content={`${deleted_title(batch)}. Run tests on its commit again from Run tests / tuning.`}>
  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
    <Tag minimal icon="trash">Deleted</Tag>
    <Link to={run_tests_url(project, batch)} className={small ? Classes.TEXT_SMALL : undefined}>Run tests</Link>
  </span>
</Tooltip>;

// The project's first key metric over the batch's finished runs: their average, or the metric's `aggregation` (computed by
// the server, see useBatchesList). Red when it misses the metric's target. quiet: as text, without a tag
export const DefaultMetric = ({ batch, qatools_metrics, quiet = false }) => {
  const key = headline_metric_key(qatools_metrics, batch.aggregated_metrics);
  if (!key || !batch.valid_outputs) return null;
  const info = metric_info(qatools_metrics.available_metrics, key);
  const headline = headlineAggregate(info, batch.aggregated_metrics);
  if (!headline) return null;
  const target = aggregateTarget(info, headline.value);
  const title = `${info.label ?? info.key}: ${headline.sum ? 'total' : headline.aggregation} over the ${batch.valid_outputs} finished runs${target ? `, ${target.text}` : ''}`;
  const value = `${format(info.scale * headline.value, { precision: info.precision ?? 3 })}${info.suffix}`;
  const name = `${headline.prefix}${info.short_label}`;
  if (quiet) return <span title={title} className={target?.misses ? 'qa-misses-target' : undefined}>{value} {name}</span>;
  return <Tooltip content={title}>
    <Tag minimal intent={target?.misses ? Intent.DANGER : undefined}><strong>{value}</strong> {name}</Tag>
  </Tooltip>;
};

// Its commit's message first, the batch's name when it isn't the CI's `default`, then hash · branch · time muted
// Deleted batches open their commit: the batch isn't there anymore
const row_url = (project, batch) => batch.deleted ? `/${path_segment(project)}/commit/${path_segment(batch.commit.id)}` : batch_url(project, batch);

const CompareCheckbox = ({ batch, checked, onCheck }) => <Checkbox
  checked={checked}
  onChange={onCheck}
  disabled={!!batch.deleted}
  aria-label={batch.deleted ? `${batch_name(batch)} was deleted` : `Select ${batch_name(batch)} to compare it`}
  style={{ margin: 0 }}
/>;

const BatchRow = ({ project, batch, qatools_metrics, checked, onCheck, show_user }) => {
  const { commit } = batch;
  const message = commit_message(commit).split('\n')[0];
  const placeholder = is_placeholder_commit(commit.id);
  const branch = commit_branch(commit);
  const name = batch_own_name(batch);
  return <Row className={batch.deleted ? 'qa-batch-deleted' : undefined}>
    <CompareCheckbox batch={batch} checked={checked} onCheck={onCheck}/>
    <div style={{ minWidth: 0 }}>
      <div className="qa-batch-meta">
        <Link to={row_url(project, batch)} className="qa-batch-message" title={placeholder ? placeholder_hint : commit.message}>{message || shortId(project, commit.id)}</Link>
        {name && <Tag minimal round title={batch.label}>{name}</Tag>}
        <OriginTag origin={batch.origin}/>
        {show_user && batch.user_name && batch.origin !== 'ci' && <span className={Classes.TEXT_MUTED}><Icon icon="person" size={12}/> <Link to={person_url(batch.user_name)} className={Classes.TEXT_MUTED}>{batch.user_name}</Link></span>}
      </div>
      <div className={`qa-batch-meta ${Classes.TEXT_MUTED}`}>
        {!placeholder && <span><code>{shortId(project, commit.id)}</code>{branch && <> · <Icon icon="git-branch" size={12}/> {branch}</>}</span>}
        {batch.latest_output_datetime && <span title={formatDateTime(DateTime.fromISO(batch.latest_output_datetime, { zone: 'utc' }).toLocal(), DateTime.DATETIME_MED)}>
          {time_ago(batch.latest_output_datetime)}
        </span>}
        {commit.committer_name && <span>by {commit.committer_name}</span>}
      </div>
    </div>
    <div className="qa-batch-results">
      {batch.deleted
        ? <DeletedStatus project={project} batch={batch}/>
        : <>
          <BatchStatus batch={batch}/>
          <DefaultMetric batch={batch} qatools_metrics={qatools_metrics}/>
        </>}
    </div>
  </Row>;
};

// One line per batch, in columns: what ran, where it comes from, its commit and branch, who, when, its results.
// Hover for the commit's message in full.
const compact_columns = {
  wide: 'auto minmax(0, 1fr) auto minmax(0, 150px) minmax(0, 100px) auto auto',
  medium: 'auto minmax(0, 1fr) auto auto auto',
  narrow: 'auto minmax(0, 1fr) auto',
};
// The rows share the list's columns (subgrid): hashes, branches and results line up
const CompactList = styled.ul`
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: ${compact_columns.wide};
  column-gap: 10px;
  @container batch-list (max-width: 760px) {
    grid-template-columns: ${compact_columns.medium};
    .qa-batch-branch, .qa-batch-user { display: none; }
  }
  @container batch-list (max-width: 480px) {
    grid-template-columns: ${compact_columns.narrow};
    .qa-batch-hash, .qa-batch-time { display: none; }
  }
`;
const CompactRow = styled.li`
  grid-column: 1 / -1;
  display: grid;
  grid-template-columns: subgrid;
  align-items: center;
  min-height: 32px;
  padding: 2px 6px;
  margin: 0 -6px;
  border-top: 1px solid var(--qa-border);
  border-radius: 3px;
  font-size: 13px;
  &:first-child { border-top-color: transparent; }
  &:hover { background: var(--qa-hover); }
  .qa-batch-message { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .qa-batch-message:not(:hover) { color: var(--qa-text); }
  .qa-batch-what { display: flex; align-items: center; gap: 6px; min-width: 0; }
  .qa-batch-cell { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .qa-batch-results { display: flex; gap: 4px; justify-content: flex-end; align-items: center; font-variant-numeric: tabular-nums; }
`;

const CompactBatchRow = ({ project, batch, qatools_metrics, checked, onCheck, show_user }) => {
  const { commit } = batch;
  const message = commit_message(commit).split('\n')[0];
  const placeholder = is_placeholder_commit(commit.id);
  const branch = commit_branch(commit);
  const name = batch_own_name(batch);
  const origin = origins[batch.origin] ?? origins.ci;
  const who = batch.origin !== 'ci' ? batch.user_name : null;
  return <CompactRow className={batch.deleted ? 'qa-batch-deleted' : undefined}>
    <CompareCheckbox batch={batch} checked={checked} onCheck={onCheck}/>
    <span className="qa-batch-what">
      <Tooltip content={origin.title} hoverOpenDelay={300}><Icon icon={origin.icon} size={12} className={Classes.TEXT_MUTED} aria-label={origin.label}/></Tooltip>
      <Link to={row_url(project, batch)} className="qa-batch-message" title={placeholder ? placeholder_hint : commit.message}>{message || shortId(project, commit.id)}</Link>
      {name && <Tag minimal round title={batch.label} style={{ flexShrink: 1, minWidth: 0 }}>{name}</Tag>}
    </span>
    <code className={`qa-batch-cell qa-batch-hash ${Classes.TEXT_MUTED}`}>{placeholder ? '' : shortId(project, commit.id)}</code>
    <span className={`qa-batch-cell qa-batch-branch ${Classes.TEXT_MUTED}`} title={branch || undefined}>{branch && <><Icon icon="git-branch" size={12}/> {branch}</>}</span>
    <span className={`qa-batch-cell qa-batch-user ${Classes.TEXT_MUTED}`} title={who ?? undefined}>{show_user && who}</span>
    <span className={`qa-batch-cell qa-batch-time ${Classes.TEXT_MUTED}`} title={batch.latest_output_datetime ? formatDateTime(DateTime.fromISO(batch.latest_output_datetime, { zone: 'utc' }).toLocal(), DateTime.DATETIME_MED) : undefined}>
      {batch.latest_output_datetime && toRelative(DateTime.fromISO(batch.latest_output_datetime, { zone: 'utc' }), { style: 'short' })}
    </span>
    <span className="qa-batch-results">
      {batch.deleted
        ? <DeletedStatus project={project} batch={batch} small/>
        : <>
          <BatchStatus batch={batch}/>
          <DefaultMetric batch={batch} qatools_metrics={qatools_metrics}/>
        </>}
    </span>
  </CompactRow>;
};

// Deleted batches are muted, but readable
const BatchesCard = styled(Card)`
  container: batch-list / inline-size;
  .qa-batch-deleted .qa-batch-message { color: var(--qa-text-muted, inherit); font-weight: 400; }
`;

// The project's batches, shared by the list and the page that decides whether to show it
export const useBatchesList = ({ project, project_data, branch, scope, hide_ci, user, dates, with_deleted = true, enabled = true }) => {
  const viewer = useUser().user_id ?? null;
  const qatools_metrics = project_data?.data?.qatools_metrics;
  const metrics = useMemo(() => aggregation_metrics(qatools_metrics), [qatools_metrics]);
  const query = useInfiniteQuery({
    ...batchesPagesQuery({
      project,
      branch: branch ?? undefined,
      scope: scope === 'mine' ? 'mine' : undefined,
      origin: hide_ci ? 'webapp,local' : undefined,
      metrics,
      viewer: scope === 'mine' ? viewer : undefined,
      // someone else's (?user=)
      user: scope === 'mine' && user ? user : undefined,
      // only the dates people picked: by default, all the batches
      from: dates?.[0].toISOString(),
      to: dates?.[1].toISOString(),
      with_deleted,
    }),
    enabled: enabled && !!project,
  });
  // servers that don't know this endpoint answer with something else
  const batches = useMemo(() => query.data?.pages.flatMap(page => Array.isArray(page.batches) ? page.batches : []) ?? [], [query.data]);
  return { query, batches, qatools_metrics };
};

const PlainList = styled.ul`
  list-style: none;
  margin: 0;
  padding: 0;
`;

const BatchListRow = ({ density, ...props }) => density === 'compact' ? <CompactBatchRow {...props}/> : <BatchRow {...props}/>;

export const BatchList = ({ project, project_data, branch, scope, hide_ci, user, dates, density = 'comfortable', onShowEveryone, onShowCi, onShowCommits, waiting = false }) => {
  const { query, batches, qatools_metrics } = useBatchesList({ project, project_data, branch, scope, hide_ci, user, dates });
  // ids of the batches users picked to compare, in the order they picked them
  const [picked, setPicked] = useState([]);
  const toggle = id => setPicked(ids => ids.includes(id) ? ids.filter(i => i !== id) : [...ids, id].slice(-2));
  const List = density === 'compact' ? CompactList : PlainList;
  const picked_batches = picked.map(id => batches.find(b => b.id === id)).filter(Boolean);

  // waiting: we don't know yet whose batches this page is about
  if (query.isPending || (waiting && !query.error && batches.length === 0))
    return <ViewLoading label="Loading the batches"/>;
  if (query.error)
    return <ViewError error={query.error} refetch={query.refetch} what="the batches"/>;
  if (batches.length === 0 && dates)
    return <NonIdealState
      icon="search"
      title={`No batches with runs from ${format_local_date(dates[0])} to ${format_local_date(dates[1])}`}
      action={<Button icon="calendar" text="Show all dates" onClick={() => updateSelected({ from: undefined, to: undefined })}/>}
    />;
  if (batches.length === 0)
    return <NonIdealState
      icon="search"
      title={scope === 'mine'
        ? `${user ? `${user} hasn't` : "You haven't"} run anything here yet${hide_ci ? ' outside the CI' : ''}`
        : hide_ci ? 'Nobody ran anything here outside the CI' : 'No batches yet'}
      description={scope === 'mine' && !user ? 'Start a batch from a commit\'s "Run tests / tuning" page, or with qa batch.' : undefined}
      action={(scope === 'mine' && onShowEveryone) || (hide_ci && onShowCi) || onShowCommits ? <span style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 8 }}>
        {onShowCommits && <Button icon="git-commit" text="Show your commits" onClick={onShowCommits}/>}
        {scope === 'mine' && onShowEveryone && <Button icon="people" text="Show everyone's" onClick={onShowEveryone}/>}
        {hide_ci && onShowCi && !onShowCommits && <Button icon="build" text="Show the CI's" onClick={onShowCi}/>}
      </span> : undefined}
    />;

  // the first picked is compared with the second, the reference
  const [new_batch, ref_batch] = picked_batches;
  return <>
    {picked_batches.length > 0 && <Callout intent={Intent.PRIMARY} icon="comparison" style={{ marginBottom: 12, position: 'sticky', top: 60, zIndex: 2 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' }}>
        <span>{picked_batches.length === 1
          ? <>Pick another batch to compare <strong>{batch_name(new_batch)}</strong> with.</>
          : <>Compare <strong>{batch_name(new_batch)}</strong> with <strong>{batch_name(ref_batch)}</strong> (the reference).</>}</span>
        <span style={{ display: 'flex', gap: 8 }}>
          <Button text="Clear" variant="minimal" onClick={() => setPicked([])}/>
          <Button intent={Intent.PRIMARY} icon="comparison" text="Compare" disabled={picked_batches.length < 2}
            onClick={() => history.push(batch_url(project, new_batch, ref_batch))}/>
        </span>
      </div>
    </Callout>}
    {/* the previous list, while the new one loads */}
    <BatchesCard elevation={0} style={{ padding: density === 'compact' ? '4px 12px' : '4px 16px', opacity: query.isPlaceholderData ? 0.6 : 1, transition: 'opacity 150ms' }} aria-busy={query.isPlaceholderData}>
      <List aria-label="Batches">
        {batches.map(batch => <BatchListRow
          density={density}
          key={batch.id}
          project={project}
          batch={batch}
          qatools_metrics={qatools_metrics}
          checked={picked.includes(batch.id)}
          onCheck={() => toggle(batch.id)}
          show_user={scope !== 'mine'}
        />)}
      </List>
    </BatchesCard>
    {query.hasNextPage && <LoadMore onLoadMore={() => !query.isFetchingNextPage && query.fetchNextPage()} loading={query.isFetchingNextPage} loaded={batches.length} text="More batches"/>}
  </>;
};

export default BatchList;
