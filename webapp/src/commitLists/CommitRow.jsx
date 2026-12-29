import { Fragment, memo, useState } from "react";
import { Link, useLinkClickHandler } from "../routing/router";

import styled, { css } from "styled-components";
import { DateTime } from "luxon";

import {
  Alert,
  AnchorButton,
  Classes,
  Button,
  Colors,
  Icon,
  Intent,
  Tag,
  Menu,
  MenuDivider,
  MenuItem,
} from "@blueprintjs/core";

import { http, errorMessage } from "../api/http";
import { usePrefetchCommitPage, useRefreshCommit } from "../hooks/commits";
import { useUser } from "../hooks/server";
import { LoginMenuItem } from "../components/authentication/login";
import { CommitAvatar } from "../components/avatars";
import { DoneAtTag } from "../components/DoneAtTag";
import { LazyPopover, LazyTooltip } from "../components/LazyPopover";
import { format } from "../utils/numbers";
import { shortId, is_placeholder_commit, placeholder_hint, placeholder_title } from "../utils/commits";
import { pretty_label } from "../utils/batchName";
import { metric_info } from "../metrics/metricDefinitions";
import { commit_url as git_commit_url } from "../git"
import { milestones_of, milestone_name } from '../milestones/api'
import { useMilestones } from '../milestones/hooks'
import { CopyFolderMenuItems } from '../components/logs/DirectoryActions'
import { copyWithToast } from '../utils/clipboard'
import { toaster } from "../toaster";
import { aggregateTarget, headlineAggregate } from "../metrics/metricGroups";
import { toRelative, formatDateTime } from '../utils/dates';
import { missed_text, nb_missed } from "../metrics/missed";
import { headline_metric_key } from "../metrics/keyMetrics";

// The results go under the message when they don't fit next to it (phones)
const CommitDetails = styled.div`
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 6px 0;
  flex-grow: 1;
  min-width: 0;
  padding-left: 10px;
`;

const Message = styled.span`
  font-weight: 600;
  /* a milestone's star */
  .${Classes.ICON} {
    margin-right: 4px;
    vertical-align: -2px;
  }
`;

// The commit's message opens its page: it reads as text, a link when pointed at
const MessageLink = styled(Link)`
  && {
    color: inherit;
  }
  &&:hover {
    color: var(--qa-link);
  }
`;

// The commit message's body, after its first line
const MessageBody = styled.div`
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
`;

const CommitContent = styled.div`
  flex: 1 1 260px;
  min-width: 0;
  padding-right: 10px;
  max-width: 750px;
`;

const CommitRowWrapper = styled.li`
  display: flex;
  border-color: var(--qa-border);
  font-size: 14px;
  color: var(--qa-text);
  padding: 10px 0;
  margin: 0;
  /* phones: the avatar at the top, by the message; buttons big enough for fingers, apart from each other and from the
     tags */
  @media (max-width: 640px) {
    & > :first-child {
      align-self: flex-start;
      margin-top: 2px;
    }
    & > :first-child, & > :first-child img {
      width: 32px;
      height: 32px;
    }
    .${Classes.BUTTON} {
      min-width: 32px;
      min-height: 32px;
    }
  }
`;

// The hash, its copy button, the menu, the branch and when it ran: on phones, a row that wraps, with room between them
const CommitMeta = styled.div`
  @media (max-width: 640px) {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0 4px;
    margin-top: 2px;
  }
`;

const has_outputs_in_batch = label => commit => {
  if (commit.batches[label] === undefined || commit.batches[label] === null)
    return false;
  const { valid_outputs=0, pending_outputs=0, running_outputs=0, failed_outputs=0 } = commit.batches[label];
  let total_outputs = valid_outputs + pending_outputs + running_outputs + failed_outputs;
  return total_outputs > 0;
}




// A router link that looks like a button: a <Button> inside a <Link> would make two tab stops
const LinkButton = ({ to, ...props }) => {
  const handleClick = useLinkClickHandler(to)
  return <AnchorButton {...props} href={to} onClick={handleClick}/>
}


// A router link that looks like a minimal tag, e.g. "2 failed" next to the other tags
const LinkTag = ({ to, intent, style, children, ref }) => {
  const handleClick = useLinkClickHandler(to)
  return <a
    ref={ref}
    href={to}
    onClick={handleClick}
    style={style}
    className={[Classes.TAG, Classes.MINIMAL, Classes.INTERACTIVE, Classes.intentClass(intent)].filter(Boolean).join(' ')}
  >
    <span className={Classes.TEXT_OVERFLOW_ELLIPSIS}>{children}</span>
  </a>
}

// The batch we show for a commit: the default batch (usually the CI's), unless only other batches have runs
const ci_batch_of = (commit, default_batch = "default") => {
  const batches_with_results = Object.keys(commit.batches ?? {}).filter(label => has_outputs_in_batch(label)(commit));
  const label = (!has_outputs_in_batch(default_batch)(commit) && batches_with_results.length > 0) ? batches_with_results[0] : default_batch;
  return { label, batch: commit.batches?.[label] };
}

const runs = n => `${n} run${n === 1 ? '' : 's'}`
const status_icon_style = { marginLeft: '3px', verticalAlign: '-1px' }


// Links to the commit's other batches (tuning, local runs...), in the tooltip of "N other batches"
const OtherBatches = ({ project, commit, labels }) => <div>
  {labels.map(label => {
    const batch = commit.batches[label];
    const total = batch.valid_outputs + batch.pending_outputs + batch.failed_outputs;
    return <LinkButton
      key={label}
      to={commit_page(project, commit, label)}
      style={{margin: '5px'}}
    >
      {pretty_label(batch)} &nbsp;•&nbsp;
      <span title={`${batch.valid_outputs} of ${total} run${total === 1 ? '' : 's'} finished`}>
        {batch.valid_outputs}/{total}<Icon icon="tick-circle" size={12} intent={Intent.SUCCESS} style={status_icon_style}/>
      </span>
      {batch.failed_outputs > 0 && <span title={`${batch.failed_outputs} failed`} style={{marginLeft: '8px'}}>
        {batch.failed_outputs}<Icon icon="error" size={12} intent={Intent.DANGER} style={status_icon_style}/>
      </span>}
      {nb_missed(batch) > 0 && <span title={missed_text(nb_missed(batch))} style={{marginLeft: '8px'}}>
        {nb_missed(batch)}<Icon icon="warning-sign" size={12} intent={Intent.WARNING} style={status_icon_style}/>
      </span>}
    </LinkButton>
  })}
</div>

// We compare the batch with the same batch in the reference commit, else with the CI's (available_batch)
export const commit_page = (project, commit, label) => {
  const search = label && label !== 'default' ? `?${new URLSearchParams({ batch: label, batch_ref: label })}` : ''
  return `/${project}/commit/${commit.id}${search}`
}

// Its batches were all deleted, e.g. to run tests on it again: it had runs (latest_output_datetime is never cleared)
export const batches_deleted = commit => Object.keys(commit.batches ?? {}).length === 0 && !!commit.latest_output_datetime;
const run_tests_page = (project, commit) => `/${project}/commit/${commit.id}?selected_views=tuning`;
const batches_deleted_tooltip = "Its batches were deleted. Run tests on it again from Run tests / tuning.";


const CommitResults = ({ project, project_data = {}, commit, className, default_batch = "default" }) => {
    let incomplete_data = (commit.message === undefined || commit.message === null) && !is_placeholder_commit(commit.id);
    if (incomplete_data)
      return <span></span>

    const code_url = git_commit_url(project_data, commit.id);
    const { label: ci_batch_label, batch: ci_batch } = ci_batch_of(commit, default_batch);

    if (
      ci_batch === undefined ||
      (ci_batch.failed_outputs === 0 &&
        ci_batch.valid_outputs === 0 &&
        ci_batch.pending_outputs === 0)
    )
      return (
        <div className={className}>
        {code_url && <AnchorButton variant="minimal" href={code_url} text="View the commit" endIcon="share" />}
        {commit.is_recent
          ? <LazyTooltip content={<span>The CI may still be running: results appear once <code>qa batch</code> uploads them.</span>}>
              <Tag minimal icon="time" style={{ marginLeft: "10px" }}>Waiting for results</Tag>
            </LazyTooltip>
          : batches_deleted(commit)
          ? <LazyTooltip content={batches_deleted_tooltip}>
              <LinkButton style={{ marginLeft: "10px" }} to={run_tests_page(project, commit)} variant="minimal" icon="play" text="Batches deleted: run tests"/>
            </LazyTooltip>
          : <LazyTooltip content="No run was uploaded for this commit. Check its CI pipeline.">
              <LinkButton
                style={{ marginLeft: "10px" }}
                to={commit_page(project, commit, ci_batch_label)}
                className={Classes.TEXT_MUTED}
                variant="minimal"
                text="No results"
              />
            </LazyTooltip>}
        </div>
      );

    let tuning_batches_labels = Object.keys(commit.batches).filter(label => label !== ci_batch_label);

    const { available_metrics={} } = project_data.data?.qatools_metrics || {};
    const headline_metric = headline_metric_key(project_data.data?.qatools_metrics, ci_batch.aggregated_metrics);
    const default_metric_info = headline_metric ? metric_info(available_metrics, headline_metric) : {};
    const formatter = v => format(v, { precision: default_metric_info.precision ?? 3 });
    // metrics that add up (e.g. test counts) show the batch's total, not a median and an average per run
    const headline = headlineAggregate(default_metric_info, ci_batch.aggregated_metrics);
    const sum_headline = headline?.sum ? headline : null;
    // the median and the average, or the one the metric's definition asks for
    const only = ['median', 'average'].includes(default_metric_info.aggregation) ? default_metric_info.aggregation : null;
    const targets = {
      median: aggregateTarget(default_metric_info, ci_batch.aggregated_metrics[`${default_metric_info.key}_median`]),
      average: aggregateTarget(default_metric_info, ci_batch.aggregated_metrics[`${default_metric_info.key}_average`]),
    };
    const aggregate_intent = aggregate => targets[aggregate]?.misses ? Intent.DANGER : undefined;
    const aggregate_tooltip = aggregate => `${default_metric_info.label ?? default_metric_info.key}: ${aggregate} over the ${ci_batch.valid_outputs} runs of ${pretty_label(ci_batch)}${targets[aggregate] ? `, ${targets[aggregate].text}` : ''}`
    // const default_metric_info = available_metrics['WB_Err_HSV'] || {};
    
    let status_messages = (
      <Fragment>
        {ci_batch.pending_outputs - ci_batch.running_outputs > 0 && (
          <LazyTooltip content="Waiting for a runner">
            <Tag minimal style={{ marginRight: "4px" }}>
              {ci_batch.pending_outputs - ci_batch.running_outputs} pending
            </Tag>
          </LazyTooltip>
        )}
        {ci_batch.running_outputs > 0 && (
          <LazyTooltip content="Running now">
            <Tag
              minimal
              style={{ marginRight: "4px" }}
              intent={Intent.PRIMARY}
            >
              {ci_batch.running_outputs} running
            </Tag>
          </LazyTooltip>
        )}
        {ci_batch.failed_outputs > 0 && (
          <LazyTooltip content="Failed: open the logs to see why">
            <LinkTag
              to={commit_page(project, commit, ci_batch_label)}
              intent={Intent.DANGER}
              style={{ marginRight: "4px" }}
            >
              {ci_batch.failed_outputs} failed
            </LinkTag>
          </LazyTooltip>
        )}
        {nb_missed(ci_batch) > 0 && (
          <LazyTooltip content="They ran, and their results aren't good enough: the commit's page says why">
            <LinkTag
              to={commit_page(project, commit, ci_batch_label)}
              intent={Intent.WARNING}
              style={{ marginRight: "4px" }}
            >
              {missed_text(nb_missed(ci_batch))}
            </LinkTag>
          </LazyTooltip>
        )}
        {tuning_batches_labels.length > 0 && (
          <LazyTooltip inheritDarkTheme={false} hoverCloseDelay={2000} content={<OtherBatches project={project} commit={commit} labels={tuning_batches_labels}/>}>
            <Tag
              intent={Intent.SUCCESS}
              minimal
              style={{ marginRight: "4px" }}
            >
              {tuning_batches_labels.length} other batch{tuning_batches_labels.length > 1 ? "es" : ""}
            </Tag>
          </LazyTooltip>
        )}
        {ci_batch.valid_outputs === 0 && <LinkButton
          style={{ marginLeft: "10px" }}
          to={commit_page(project, commit, ci_batch_label)}
          className={Classes.TEXT_MUTED}
          variant="minimal"
          text="No results"
        />}
        {ci_batch.valid_outputs > 0 && sum_headline && <LazyTooltip content={aggregate_tooltip('total')}><Tag style={{ marginRight: "4px" }} minimal>
          <strong>{formatter(default_metric_info.scale * sum_headline.value)}{default_metric_info.suffix}</strong> {default_metric_info.short_label}
        </Tag></LazyTooltip>}
        {ci_batch.valid_outputs > 0 && !sum_headline &&
            <Fragment>
              {only !== 'average' && (only === 'median' ? headline : ci_batch.aggregated_metrics[`${default_metric_info.key}_median`] !== ci_batch.aggregated_metrics[`${default_metric_info.key}_average`]) && <LazyTooltip content={aggregate_tooltip('median')}><Tag minimal intent={aggregate_intent('median')} style={{ marginRight: "4px" }}>
                <strong>
                  {formatter(
                    default_metric_info.scale *
                      ci_batch.aggregated_metrics[
                        `${default_metric_info.key}_median`
                      ]
                  )}
                  {default_metric_info.suffix}
                </strong>{" "}
                median{" "}{only && default_metric_info.short_label}
              </Tag></LazyTooltip>}
              {only !== 'median' && ci_batch.aggregated_metrics[`${default_metric_info.key}_median`] !== undefined && <LazyTooltip content={aggregate_tooltip('average')}><Tag style={{ marginRight: "4px" }} minimal intent={aggregate_intent('average')}>
                <strong>
                  {formatter(
                    default_metric_info.scale *
                      ci_batch.aggregated_metrics[
                        `${default_metric_info.key}_average`
                      ]
                  )}
                  {default_metric_info.suffix}
                </strong>{" "}
                avg {default_metric_info.short_label}
              </Tag></LazyTooltip>}
              {/* more than the main metric's median, average, sum and geometric mean */}
              {Object.keys(ci_batch.aggregated_metrics).length > 4 && <LazyTooltip content={<>
                <strong>All aggregated metrics</strong>
                <ul className={Classes.LIST}>
                  {Object.entries(ci_batch.aggregated_metrics || {}).map(([k, v]) => (
                    <li key={k}>
                      <strong>{k}:</strong> {format(v, { precision: 3 })}
                    </li>
                  ))}
                </ul>
              </>}
              >
                <Tag minimal round aria-label="All aggregated metrics">…</Tag>
              </LazyTooltip>}
            </Fragment>}
      </Fragment>
    );
    return (
      <div className={className}>
        {status_messages}
        {ci_batch.valid_outputs > 0 && (
          <LazyTooltip content={`Open the ${runs(ci_batch.valid_outputs)} of the ${pretty_label(ci_batch)} batch`}>
            <LinkButton
              className="commit-runs"
              to={commit_page(project, commit, ci_batch_label)}
              variant="outlined"
              size="small"
              text={runs(ci_batch.valid_outputs)}
            />
          </LazyTooltip>
        )}
      </div>
    );
}
const CommitResultsStyled = styled(CommitResults)`
  margin-left: auto;
  .commit-runs {
    margin-left: 6px;
  }
  /* phones: under the message, the tags and the runs' button on rows that wrap together */
  @media (max-width: 640px) {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 0;
    .commit-runs {
      margin-left: 0;
    }
  }
`;

const CommitShortId = styled.a`
  font-family: "Menlo", "Liberation Mono", "Consolas", "DejaVu Sans Mono",
    "Ubuntu Mono", "Courier New", "andale mono", "lucida console", monospace;
  font-weight: 500;
  color: var(--qa-link);
`;


// The ☰ menu of a commit: copy its directory, browse its files, delete its runs.
// Lists have one per commit: the menu and the confirmation are only created when needed.
const CommitMenu = ({ commit, project, project_data = {}, style }) => {
  const [waiting, setWaiting] = useState(false);
  const is_logged = useUser().is_logged;
  // the runs users asked to delete, until they confirm: {url, all_projects, open}.
  // The alert is only rendered from then until it has closed.
  const [confirm_delete, setConfirmDelete] = useState(null);
  const closeConfirmation = () => setConfirmDelete({ ...confirm_delete, open: false });
  const refreshCommit = useRefreshCommit();
  const refresh = () => refreshCommit(project, commit.id);

  const git = project_data.data?.git ?? {};
  const is_subproject = git.path_with_namespace !== project;
  const commit_milestones = milestones_of(useMilestones(project), {project, commit: commit.id})
  const short_id = shortId(project, commit.id)
  // "of abcdef12", or for runs outside git "from alice's machine"
  const of_commit = is_placeholder_commit(commit.id) ? placeholder_title(commit.id).replace(/^Runs /, '') : `of ${short_id}`
  const deleteRuns = ({ url, all_projects }) => {
    closeConfirmation()
    setWaiting(true)
    const what = `all the runs ${of_commit}${all_projects ? ' in all projects' : ''}`
    toaster.show({message: `Deleting ${what}…`, icon: 'time'}, 'delete-commit');
    http.delete(url)
      .then(({ data }) => {
        setWaiting(false)
        const kept = data?.kept?.length ? ` (kept the milestone batch${data.kept.length > 1 ? 'es' : ''}: ${data.kept.map(label => pretty_label({label})).join(', ')})` : ''
        toaster.show({message: `Deleted ${what}${kept}`, intent: Intent.SUCCESS}, 'delete-commit');
        refresh()
      })
      .catch(error => {
        setWaiting(false)
        toaster.show({message: `Could not delete ${what}: ${errorMessage(error)}`, intent: Intent.DANGER}, 'delete-commit');
        refresh()
      });
  }
  const milestones_title = commit_milestones.length > 0 ? `The batches that are milestones are kept: ${[...new Set(commit_milestones.map(m => pretty_label({label: m.batch || 'default'})))].join(', ')}` : undefined

  return <>
    <LazyPopover
      placement="bottom"
      content={<Menu>
        <CopyFolderMenuItems url={commit.artifacts_url} what="the commit's artifacts" text="Copy directory" className={Classes.TEXT_MUTED} minimal/>
        <MenuItem text="View in browser" rel="noopener noreferrer" target="_blank" href={commit.artifacts_url} className={Classes.TEXT_MUTED} minimal icon="folder-shared-open"/>
        <MenuDivider title="Manage"/>
        {!is_logged && <LoginMenuItem text="Sign in to delete runs"/>}
        <MenuItem
          text={commit_milestones.length > 0 ? "Delete all runs, except milestones…" : "Delete all runs…"}
          icon="trash"
          intent={Intent.DANGER}
          disabled={waiting || !is_logged}
          htmlTitle={milestones_title}
          className={Classes.TEXT_MUTED}
          minimal
          onClick={() => setConfirmDelete({url: `/api/v1/commit/${project}/${commit.id}/batches/`, open: true})}
        />
        {is_subproject && <MenuItem
          text="Delete all runs, in all the projects with this commit…"
          icon="trash"
          intent={Intent.DANGER}
          disabled={waiting || !is_logged}
          htmlTitle={milestones_title}
          className={Classes.TEXT_MUTED}
          minimal
          onClick={() => setConfirmDelete({url: `/api/v1/commit/${commit.id}/batches/`, all_projects: true, open: true})}
        />}
      </Menu>}
    >
      <Button
        style={style}
        variant="minimal"
        size="small"
        icon="menu"
        className={Classes.TEXT_MUTED}
        aria-label="Commit actions"
      />
    </LazyPopover>
    {confirm_delete && <Alert
      isOpen={confirm_delete.open}
      icon="trash"
      intent={Intent.DANGER}
      cancelButtonText="Cancel"
      confirmButtonText="Delete runs"
      canEscapeKeyCancel
      onCancel={closeConfirmation}
      onConfirm={() => deleteRuns(confirm_delete)}
      onClosed={() => setConfirmDelete(null)}
    >
      <p><strong>Delete all the runs {of_commit}{confirm_delete.all_projects ? ', in all projects' : ''}?</strong></p>
      <p>Their output files and metrics will be deleted. This can't be undone.</p>
      {!!milestones_title && <p>{milestones_title}.</p>}
    </Alert>}
  </>
}

const CopyHashButton = ({ commit, className, style }) => <LazyTooltip content="Copy the commit hash">
  <Button
    style={style}
    variant="minimal"
    size="small"
    className={[Classes.TEXT_MUTED, className].filter(Boolean).join(' ')}
    icon="duplicate"
    aria-label="Copy the commit hash"
    onClick={() => copyWithToast(commit.id, { what: 'the commit hash' })}
  />
</LazyTooltip>

const MilestoneStar = ({ milestones }) => <LazyTooltip content={<span>Milestone{milestones.length > 1 ? 's' : ''}: {milestones.map(milestone_name).join(', ')}</span>}>
  <Icon icon="star" style={{color: Colors.GOLD5}} role="img" aria-hidden={false} aria-label={`Milestone${milestones.length > 1 ? 's' : ''}: ${milestones.map(milestone_name).join(', ')}`} />
</LazyTooltip>


// A few lines per commit: its message (the link to its page), its body's first line, hash, branch, date and committer,
// then the results of its batch: the CI's `default`
const ComfortableCommitRow = ({ commit, project, project_data = {}, className, tag, default_batch }) => {
  const commit_url = git_commit_url(project_data, commit.id)
  const has_data = !!commit?.authored_datetime
  let maybe_skeletton = has_data ? null : Classes.SKELETON;
  const commit_milestones = milestones_of(useMilestones(project), {project, commit: commit.id})
  const [message_title, ...message_body_lines] = (commit.message ?? '').split(/\r?\n/)
  const message_body = message_body_lines.join('\n').trim()
  const short_id = shortId(project, commit.id)
  const placeholder = is_placeholder_commit(commit.id)
  const prefetch = usePrefetchCommitPage(project, has_data ? commit.id : null)

  return (
    <CommitRowWrapper className={className} {...prefetch}>
      <CommitAvatar
        commit={commit}
        project={project}
      />

      <CommitDetails>
        <CommitContent style={{ maxWidth: "600px" }}>
          {tag}
          <Message className={maybe_skeletton}>{commit_milestones.length > 0 && <MilestoneStar milestones={commit_milestones}/>}{has_data
            ? <MessageLink to={commit_page(project, commit, ci_batch_of(commit, default_batch).label)}>{message_title || short_id}</MessageLink>
            : 'xxxxxxxxxx xxxxxx xxxxxxxxx xxxxxxxxxxx'}</Message>
          {has_data && !!message_body && <MessageBody className={Classes.TEXT_MUTED} title={message_body}>{message_body}</MessageBody>}
          <CommitMeta>
            {/* runs outside git: no commit id or branch to show (normalize_commit) */}
            {!placeholder && <>
              <LazyTooltip content="View the commit's diff">
                <CommitShortId href={commit_url}>
                  {short_id}
                </CommitShortId>
              </LazyTooltip>
              <CopyHashButton commit={commit} style={{marginLeft: '2px'}}/>
            </>}
            <CommitMenu commit={commit} project={project} project_data={project_data} style={{marginRight: '6px'}}/>

            {/* the icon and the branch's name wrap together, to the next line when the name doesn't fit (phones) */}
            {!!commit.branch && <span style={{ display: 'inline-block', maxWidth: '100%' }}>
              <Icon icon="git-branch" style={{ marginRight: '4px' }} />
              <Link
                style={{
                  color: "var(--qa-text-secondary)",
                  marginRight: '5px',
                  marginTop: !!commit.message && '4px',
                  overflowWrap: 'anywhere',
                }}
                to={`/${project}/commits/${commit.branch}`}
              >
                {commit.branch}
              </Link>
            </span>}
            <DoneAtTag project={project} commit={commit} />
          </CommitMeta>
        </CommitContent>

        <CommitResultsStyled project={project} project_data={project_data} commit={commit} default_batch={default_batch}/>
      </CommitDetails>
    </CommitRowWrapper>
  );
}


// Compact rows: one line per commit, in columns shared by all the rows of a list (see CompactCommitList).
// Set on the list, so that every row's columns line up, like a table's.
// The message keeps some room: on smaller screens, the branch shrinks first, then less important details go away.
const compact_columns = {
  // status, hash, message, branch, committer, date, results, actions
  wide: 'max-content max-content minmax(10rem, 1fr) minmax(0, 10rem) minmax(0, 9rem) max-content minmax(13rem, max-content) max-content',
  // the committer's avatar without their name, the main metric without its name
  medium: 'max-content max-content minmax(10rem, 1fr) minmax(0, 8rem) max-content max-content max-content max-content',
  // no date, no main metric
  narrow: 'max-content max-content minmax(8rem, 1fr) minmax(0, 6rem) max-content max-content max-content',
}
// By the list's width, not the window's: compact lists must be in a <CompactListContainer>
const compact_medium = 'commit-list (max-width: 860px)'
const compact_narrow = 'commit-list (max-width: 560px)'
// Phones: two lines per row, in a row's own grid (see CompactRowWrapper)
const compact_phone = 'commit-list (max-width: 480px)'
export const CompactListContainer = styled.div`
  container: commit-list / inline-size;
`;

// The columns of compact rows. A parent can share them with several lists, with: ul { grid-template-columns: subgrid }
export const compact_columns_css = css`
  display: grid;
  grid-template-columns: ${compact_columns.wide};
  column-gap: 12px;
  @container ${compact_medium} {
    grid-template-columns: ${compact_columns.medium};
  }
  @container ${compact_narrow} {
    grid-template-columns: ${compact_columns.narrow};
  }
  @container ${compact_phone} {
    grid-template-columns: minmax(0, 1fr);
  }
`;

export const CompactCommitList = styled.ul`
  list-style: none;
  margin: 0;
  padding: 0;
  ${compact_columns_css}
`;

const CompactRowWrapper = styled.li`
  display: grid;
  grid-column: 1 / -1;
  /* without subgrid, each row has its own columns */
  grid-template-columns: ${compact_columns.wide};
  grid-template-columns: subgrid;
  align-items: center;
  min-height: 32px;
  padding: 2px 6px;
  margin: 0 -6px;
  border-top: 1px solid var(--qa-border);
  border-radius: 3px;
  font-size: 13px;
  color: var(--qa-text);
  &:first-child {
    border-top-color: transparent;
  }
  &:hover {
    background: var(--qa-hover);
  }
  @container ${compact_medium} {
    grid-template-columns: ${compact_columns.medium};
    grid-template-columns: subgrid;
    .compact-metric-name {
      display: none;
    }
  }
  @container ${compact_narrow} {
    grid-template-columns: ${compact_columns.narrow};
    grid-template-columns: subgrid;
    .compact-date, .compact-metric {
      display: none;
    }
  }
  /* the message on its own line, the hash, branch, committer and results under it (their tags wrap); the menu on the
     right, big enough for fingers. The hash's link opens the commit, its copy button is left to wider screens */
  @container ${compact_phone} {
    grid-template-columns: max-content max-content minmax(0, 1fr) max-content minmax(0, max-content) max-content;
    grid-template-areas:
      "status message message message message actions"
      ". hash branch committer results actions";
    gap: 2px 8px;
    padding: 6px;
    .compact-status { grid-area: status; align-self: start; margin-top: 2px; }
    .compact-hash { grid-area: hash; }
    .compact-message { grid-area: message; }
    .compact-branch { grid-area: branch; }
    .compact-committer { grid-area: committer; }
    .compact-results { grid-area: results; }
    .compact-actions { grid-area: actions; }
    .compact-actions .${Classes.BUTTON} {
      min-width: 32px;
      min-height: 32px;
    }
    .compact-actions .copy-hash {
      display: none;
    }
  }
`;

// Cells that cut what doesn't fit with an ellipsis
const Ellipsis = styled.span`
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
`;

const CompactMessage = styled(Ellipsis)`
  font-weight: 600;
  .${Classes.ICON} {
    margin-right: 4px;
    vertical-align: -2px;
  }
`;

const CompactLink = styled(Link)`
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  /* more specific than Blueprint's dark links */
  && {
    color: var(--qa-text-secondary);
  }
`;

const CommitterName = styled(Ellipsis)`
  @container ${compact_medium} {
    display: none;
  }
`;

const CompactCell = styled.span`
  display: flex;
  align-items: center;
  min-width: 0;
`;

// With many tags (pending, running, failed, other batches...), they wrap in their column instead of covering the date
const CompactResultsCell = styled.span`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 2px 4px;
  min-width: 0;
  white-space: nowrap;
`;

// Copying the hash is only offered on the row users point at, or move to with the keyboard
const RowActions = styled.span`
  display: flex;
  align-items: center;
  .copy-hash {
    opacity: 0;
  }
  li:hover & .copy-hash, & .copy-hash:focus-visible {
    opacity: 1;
  }
  @media (hover: none) {
    .copy-hash {
      opacity: 1;
    }
  }
`;


// The status of the commit's batch (the CI's `default`), as an icon: finished, failed, running, waiting...
export const commit_status = (commit, default_batch) => {
  const { batch } = ci_batch_of(commit, default_batch);
  const { valid_outputs = 0, pending_outputs = 0, running_outputs = 0, failed_outputs = 0 } = batch ?? {};
  const waiting_outputs = pending_outputs - running_outputs;
  if (failed_outputs > 0)
    return { icon: 'error', intent: Intent.DANGER, label: `${failed_outputs} failed${nb_missed(batch) > 0 ? `, ${missed_text(nb_missed(batch))}` : ''}${valid_outputs > 0 ? `, ${valid_outputs} finished` : ''}` };
  if (pending_outputs > 0)
    return { icon: 'time', intent: Intent.PRIMARY, label: [running_outputs > 0 && `${running_outputs} running`, waiting_outputs > 0 && `${waiting_outputs} waiting for a runner`, valid_outputs > 0 && `${valid_outputs} finished`].filter(Boolean).join(', ') };
  if (nb_missed(batch) > 0)
    return { icon: 'warning-sign', intent: Intent.WARNING, label: `${missed_text(nb_missed(batch))}, ${valid_outputs} finished` };
  if (valid_outputs > 0)
    return { icon: 'tick-circle', intent: Intent.SUCCESS, label: `${runs(valid_outputs)} finished` };
  if (commit.is_recent)
    return { icon: 'time', label: 'Waiting for results' };
  if (batches_deleted(commit))
    return { icon: 'circle', label: 'Its batches were deleted' };
  return { icon: 'circle', label: 'No results' };
}

const CommitStatusIcon = ({ commit, default_batch }) => {
  if (!commit?.authored_datetime)
    return <span className={Classes.SKELETON} style={{ display: 'inline-block', width: 16, height: 16 }}/>;
  const { icon, intent, label } = commit_status(commit, default_batch);
  return <LazyTooltip content={label}>
    <Icon icon={icon} intent={intent} title={label} className={intent ? undefined : Classes.TEXT_MUTED} style={{ display: 'flex' }}/>
  </LazyTooltip>;
}

// The results of the commit's batch (the CI's `default`), on one line: what's still running or failed, the main metric, and a link to the runs.
// What doesn't fit (the median, all the aggregated metrics, other batches) is in tooltips.
const CompactCommitResults = ({ project, project_data = {}, commit, default_batch = "default" }) => {
  if (commit.message === undefined || commit.message === null)
    return null;
  const { label: ci_batch_label, batch: ci_batch } = ci_batch_of(commit, default_batch);
  const page = commit_page(project, commit, ci_batch_label);
  if (ci_batch === undefined || (ci_batch.failed_outputs === 0 && ci_batch.valid_outputs === 0 && ci_batch.pending_outputs === 0))
    return commit.is_recent
      ? <LazyTooltip content={<span>The CI may still be running: results appear once <code>qa batch</code> uploads them.</span>}>
          <Tag minimal icon="time">Waiting for results</Tag>
        </LazyTooltip>
      : batches_deleted(commit)
      ? <LazyTooltip content={batches_deleted_tooltip}>
          <LinkButton to={run_tests_page(project, commit)} variant="minimal" size="small" icon="play" text="Batches deleted: run tests"/>
        </LazyTooltip>
      : <LazyTooltip content="No run was uploaded for this commit. Check its CI pipeline.">
          <LinkButton to={page} className={Classes.TEXT_MUTED} variant="minimal" size="small" text="No results"/>
        </LazyTooltip>;

  const waiting_outputs = ci_batch.pending_outputs - ci_batch.running_outputs;
  const other_batches = Object.keys(commit.batches).filter(label => label !== ci_batch_label);
  const { available_metrics={} } = project_data.data?.qatools_metrics || {};
  const headline_metric = headline_metric_key(project_data.data?.qatools_metrics, ci_batch.aggregated_metrics);
  const metric = headline_metric ? metric_info(available_metrics, headline_metric) : {};
  const formatter = v => format(v, { precision: metric.precision ?? 3 });
  const aggregated_metrics = ci_batch.aggregated_metrics ?? {};
  const median = aggregated_metrics[`${metric.key}_median`];
  const average = aggregated_metrics[`${metric.key}_average`];
  const headline = headlineAggregate(metric, aggregated_metrics);
  const value = v => <>{formatter(metric.scale * v)}{metric.suffix}</>;
  const median_target = aggregateTarget(metric, median);
  const average_target = aggregateTarget(metric, average);
  const headline_target = aggregateTarget(metric, headline?.value);
  const nb_aggregated_metrics = Object.keys(aggregated_metrics).length;
  const metrics_tooltip = <>
    {median !== undefined && <>
      <strong>{metric.label ?? metric.key}</strong> over the {runs(ci_batch.valid_outputs)} of {pretty_label(ci_batch)}
      <ul className={Classes.LIST}>
        <li>median: {value(median)}{median_target && `, ${median_target.text}`}</li>
        <li>average: {value(average)}{average_target && `, ${average_target.text}`}</li>
      </ul>
    </>}
    {nb_aggregated_metrics > 4 && <>
      <strong>All aggregated metrics</strong>
      <ul className={Classes.LIST}>
        {Object.entries(aggregated_metrics).map(([k, v]) => <li key={k}><strong>{k}:</strong> {format(v, { precision: 3 })}</li>)}
      </ul>
    </>}
  </>;

  return <>
    {waiting_outputs > 0 && <LazyTooltip content="Waiting for a runner">
      <Tag minimal>{waiting_outputs} pending</Tag>
    </LazyTooltip>}
    {ci_batch.running_outputs > 0 && <LazyTooltip content="Running now">
      <Tag minimal intent={Intent.PRIMARY}>{ci_batch.running_outputs} running</Tag>
    </LazyTooltip>}
    {ci_batch.failed_outputs > 0 && <LazyTooltip content="Failed: open the logs to see why">
      <LinkTag to={page} intent={Intent.DANGER}>{ci_batch.failed_outputs} failed</LinkTag>
    </LazyTooltip>}
    {nb_missed(ci_batch) > 0 && <LazyTooltip content={`${missed_text(nb_missed(ci_batch))}: the commit's page says why`}>
      <LinkTag to={page} intent={Intent.WARNING}>{nb_missed(ci_batch)} missed</LinkTag>
    </LazyTooltip>}
    {other_batches.length > 0 && <LazyTooltip inheritDarkTheme={false} hoverCloseDelay={2000} content={<OtherBatches project={project} commit={commit} labels={other_batches}/>}>
      <Tag minimal intent={Intent.SUCCESS}>+{other_batches.length} batch{other_batches.length > 1 ? "es" : ""}</Tag>
    </LazyTooltip>}
    {ci_batch.valid_outputs > 0 && headline?.sum && <LazyTooltip content={`${metric.label ?? metric.key}: total over the ${runs(ci_batch.valid_outputs)} of ${pretty_label(ci_batch)}`} className="compact-metric">
      <Tag minimal><strong>{value(headline.value)}</strong><span className="compact-metric-name"> {metric.short_label}</span></Tag>
    </LazyTooltip>}
    {ci_batch.valid_outputs > 0 && headline && !headline.sum && <LazyTooltip content={metrics_tooltip} className="compact-metric">
      <Tag minimal intent={headline_target?.misses ? Intent.DANGER : undefined}><strong>{value(headline.value)}</strong><span className="compact-metric-name"> {headline.prefix}{metric.short_label}</span></Tag>
    </LazyTooltip>}
    {ci_batch.valid_outputs > 0 && median === undefined && nb_aggregated_metrics > 2 && <LazyTooltip content={metrics_tooltip} className="compact-metric">
      <Tag minimal round aria-label="All aggregated metrics">…</Tag>
    </LazyTooltip>}
    {ci_batch.valid_outputs > 0
      ? <LazyTooltip content={`Open the ${runs(ci_batch.valid_outputs)} of the ${pretty_label(ci_batch)} batch`}>
          <LinkButton to={page} variant="outlined" size="small" text={runs(ci_batch.valid_outputs)}/>
        </LazyTooltip>
      : <LinkButton to={page} className={Classes.TEXT_MUTED} variant="minimal" size="small" text="No results"/>}
  </>;
}

const skeleton_text = text => <span className={Classes.SKELETON}>{text}</span>

// One line per commit: status, hash, message, branch, committer, date, results, actions
const CompactCommitRow = ({ commit, project, project_data = {}, className, tag, default_batch }) => {
  const has_data = !!commit?.authored_datetime
  const commit_milestones = milestones_of(useMilestones(project), {project, commit: has_data ? commit.id : null})
  const message = commit.message ?? ''
  const [message_title] = message.split(/\r?\n/)
  const short_id = shortId(project, commit.id)
  const placeholder = is_placeholder_commit(commit.id)
  const date = DateTime.fromISO(commit.authored_datetime ?? '', { zone: 'utc' })
  const committer = commit.committer_name
  const prefetch = usePrefetchCommitPage(project, has_data ? commit.id : null)

  return (
    <CompactRowWrapper className={className} {...prefetch}>
      <CompactCell className="compact-status"><CommitStatusIcon commit={commit} default_batch={default_batch}/></CompactCell>
      <CompactCell className="compact-hash">
        {placeholder
          // runs outside git: no commit id (the row keeps its column)
          ? <Icon icon="desktop" size={12} className={Classes.TEXT_MUTED} title={placeholder_hint}/>
          : <LazyTooltip content="View the commit's diff">
            <CommitShortId href={git_commit_url(project_data, commit.id)} className={has_data ? undefined : Classes.SKELETON}>
              {short_id}
            </CommitShortId>
          </LazyTooltip>}
      </CompactCell>
      <CompactMessage className="compact-message">
        {tag}
        {commit_milestones.length > 0 && <MilestoneStar milestones={commit_milestones}/>}
        {has_data
          ? <MessageLink to={commit_page(project, commit, ci_batch_of(commit, default_batch).label)} title={message.trim()}>{message_title || short_id}</MessageLink>
          : skeleton_text('xxxxxxxxxx xxxxxx xxxxxxxxx xxxxxxxxxxx')}
      </CompactMessage>
      <CompactCell className="compact-branch">
        {!has_data ? skeleton_text('xxxxxxxx')
          : commit.branch
          ? <CompactLink to={`/${project}/commits/${commit.branch}`} title={commit.branch}>
              <Icon icon="git-branch" size={12}/>
              <Ellipsis>{commit.branch}</Ellipsis>
            </CompactLink>
          : null}
      </CompactCell>
      <CompactCell className="compact-committer">
        {has_data
          ? <CompactLink to={`/${project}/committer/${committer}`} title={committer} aria-label={committer}>
              {/* the name says who it is: the picture is decoration */}
              <span aria-hidden="true"><CommitAvatar commit={commit} size="20px"/></span>
              <CommitterName>{committer}</CommitterName>
            </CompactLink>
          : skeleton_text('xxxxxxxxx')}
      </CompactCell>
      <span className={`${Classes.TEXT_MUTED} compact-date`} style={{ whiteSpace: 'nowrap' }} title={date.isValid ? formatDateTime(date.toLocal(), DateTime.DATETIME_MED) : undefined}>
        {has_data ? toRelative(date, { style: 'short' }) : skeleton_text('xx hours ago')}
      </span>
      <CompactResultsCell className="compact-results">
        {has_data && <CompactCommitResults project={project} project_data={project_data} commit={commit} default_batch={default_batch}/>}
      </CompactResultsCell>
      <RowActions className="compact-actions">
        {!placeholder && <CopyHashButton commit={commit} className="copy-hash"/>}
        <CommitMenu commit={commit} project={project} project_data={project_data}/>
      </RowActions>
    </CompactRowWrapper>
  );
}


// density: "comfortable" (default) or "compact". Compact rows must be in a <CompactCommitList>.
const CommitRow = ({ density = "comfortable", ...props }) => density === "compact"
  ? <CompactCommitRow {...props}/>
  : <ComfortableCommitRow {...props}/>;

// Lists render all their rows again when a page of commits loads: those already there don't change
export default memo(CommitRow);
