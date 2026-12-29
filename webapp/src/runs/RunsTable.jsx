// The runs of an experiment, across commits, the running first then the latest. A row is a run: its status, a name
// with what tells it apart, its experiment under the level shown, who ran it, when, how long, its commit, the
// parameters that vary and the metrics people chose. The table drives the plots under it:
// - the eye hides a run from the plots, and grays it out;
// - ticking rows plots only them, and the best values are those of the selected rows;
// - the row under the pointer comes forward in the plots.
// Clicking a row opens the run in a panel, with its visualizations (RunPanel.jsx).
// It scrolls by itself, in both directions: its header and the runs' names stay, and the plots are never far.
// Grouped, each group has a row with its mean and spread.
import { Fragment, useEffect, useRef, useState } from "react";
import styled from "styled-components";
import { Button, Checkbox, Classes, HTMLTable, Icon, Intent, Tag, Tooltip } from "@blueprintjs/core";

import { RunNamesHelp } from "./help";

import { Link } from "../routing/router";
import { path_segment } from "../routing/selection";
import { RunMenuButton } from "../components/tags";
import { StatusTag } from "../components/StatusTag";
import { why_failed } from "./runStatus";
import { commit_message, is_placeholder_commit, placeholder_hint, placeholder_title } from "../utils/commits";
import { format } from "../utils/numbers";
import { metric_info } from "../metrics/metricDefinitions";
import { run_params } from "../viewers/series/comparison";
import { started_from_code } from "../viewers/runView";
import { relative_experiment } from "./tree";
import { format_metric } from "../metrics/metricFormat";
import { best_groups, code_hint, code_text, code_texts, commit_page_url, run_code, diverged_at, duration_seconds, format_duration, group_metric, group_title, ids_between, metric_direction, started } from "./table";
import { absolute, relative, value_text } from "./format";


const Table = styled(HTMLTable)`
  width: 100%;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  /* over the pinned names, that are over the other cells */
  th { white-space: nowrap; position: sticky; top: 0; background: var(--qa-surface); z-index: 3; box-shadow: inset 0 -1px 0 var(--qa-border) !important; }
  .qa-pinned { position: sticky; left: 0; z-index: 2; background: var(--qa-surface); }
  th.qa-pinned { z-index: 4; }
  /* phones: the names would take all the room */
  @media (max-width: 640px) {
    .qa-pinned { position: static; }
    th.qa-pinned { position: sticky; left: auto; z-index: 3; }
  }
  th button.qa-sort { all: unset; cursor: pointer; display: inline-flex; align-items: center; gap: 2px; }
  th button.qa-sort:focus-visible { outline: 2px solid var(--qa-intent-primary); outline-offset: 2px; }
  td { vertical-align: middle !important; }
  tbody tr.qa-run { cursor: pointer; }
  /* over the surface: the other cells scroll under the pinned ones */
  tbody tr.qa-run:hover td { background: linear-gradient(var(--qa-hover), var(--qa-hover)), var(--qa-surface); }
  tbody tr.qa-run.qa-open td { background: linear-gradient(var(--qa-selected, rgba(45, 114, 210, 0.12)), var(--qa-selected, rgba(45, 114, 210, 0.12))), var(--qa-surface); }
  tbody tr.qa-run.qa-hidden td:not(.qa-keep):not(.qa-pinned), tbody tr.qa-run.qa-hidden td.qa-pinned > * { opacity: 0.45; }
  tbody tr.qa-run:focus-visible { outline: 2px solid var(--qa-intent-primary); outline-offset: -2px; }
  .qa-name { max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
  .qa-experiment, .qa-commit-message, .qa-code { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  td.qa-number, th.qa-number { text-align: right; }
  .qa-why { max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; color: var(--qa-text-danger); }
  .qa-diverged { color: var(--qa-text-danger); font-size: 12px; }
  td.qa-tick { user-select: none; }
  .qa-best { font-weight: 700; color: var(--qa-intent-success); }
  tr.qa-group td, tr.qa-group td.qa-pinned { background: var(--qa-surface-alt); font-weight: 600; }
  tr.qa-group td.qa-number { font-weight: normal; }
  tr.qa-group .qa-group-name { max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .qa-spread { font-weight: normal; color: var(--qa-text-muted); font-size: 12px; }
`;

const swatch = (style, shown) => ({
  display: 'inline-block', width: 16, height: 0, verticalAlign: 'middle',
  borderTop: `3px ${style?.dash && style.dash !== 'solid' ? 'dotted' : 'solid'} ${style?.color ?? 'transparent'}`,
  opacity: shown ? 1 : 0.3,
});


// diverged: since which step it is NaN or infinite
const MetricValue = ({ value, info, best, diverged }) => {
  if (diverged !== undefined) return <span className="qa-diverged" title={`NaN or infinite since step ${diverged}${typeof value === 'number' ? `. The last value before was ${value * (info.scale ?? 1)}${info.suffix ?? ''}` : ''}`}>diverged</span>;
  if (value === undefined || value === null) return <span className={Classes.TEXT_MUTED}>—</span>;
  if (typeof value !== 'number') return <span>{String(value)}</span>;
  // rounded like on commit pages, in full on hover. Whole numbers of metrics that don't say how: as they are (12345 steps)
  const text = Number.isInteger(value) && (info.precision ?? null) === null ? `${format(value * (info.scale ?? 1))}${info.suffix ?? ''}` : format_metric(value, info);
  return <span className={best ? 'qa-best' : undefined} title={`${value * (info.scale ?? 1)}${info.suffix ?? ''}`}>{text}</span>;
};

// `help`: next to the sort button, not in it (a button can't hold another)
const SortHeader = ({ column, sort, onSort, children, className, title, help }) => {
  const active = sort?.key === column;
  return <th className={className} aria-sort={active ? (sort.desc ? 'descending' : 'ascending') : 'none'} title={title}>
    <button type="button" className="qa-sort" onClick={() => onSort(column)}>
      {children}
      <Icon icon={active ? (sort.desc ? 'caret-down' : 'caret-up') : 'double-caret-vertical'} size={12} className={active ? undefined : Classes.TEXT_MUTED} style={{ opacity: active ? 1 : 0.4 }}/>
    </button>
    {help}
  </th>;
};

const MetricHeader = ({ metric, available_metrics }) => {
  const info = metric_info(available_metrics, metric);
  const { smaller, guessed } = metric_direction(metric, available_metrics?.[metric]);
  const direction = smaller === null ? "We don't know if lower is better: declare the metric to highlight the best runs."
    : `${smaller ? 'Lower' : 'Higher'} is better${guessed ? ' (guessed from its name: declare the metric to be sure)' : ''}. The best value is in bold, runs that diverged aside.`;
  return <Tooltip content={<span><strong>{info.label ?? metric}</strong>{info.description ? <> {info.description}</> : null}<br/>{direction}</span>} hoverOpenDelay={400}>
    <span>{info.short_label ?? info.label ?? metric}{info.suffix ? <span className={Classes.TEXT_MUTED}> [{info.suffix}]</span> : null}</span>
  </Tooltip>;
};

// How long a run ran, going on while it runs: only its own cell renders every second
const Duration = ({ run }) => {
  const now = useNow(run.is_running ? 1000 : null);
  return <>
    {run.is_running && <Tag minimal intent={Intent.PRIMARY} style={{ marginRight: 4 }}>live</Tag>}
    {format_duration(duration_seconds(run, now))}
  </>;
};

const Row = ({ run, project, label, node, style, plotted, hidden, selected, open, best, contenders, metrics, params, shows_code, code, available_metrics, onOpen, onToggleHidden, onToggleSelected, onTick, onHover, onUser }) => {
  const run_param_values = run_params(run);
  const experiment = relative_experiment(run.batch?.experiment, node);
  const when = started(run);
  return <tr
    className={`qa-run${hidden ? ' qa-hidden' : ''}${open ? ' qa-open' : ''}`}
    tabIndex={0}
    aria-label={`${label}: open the run`}
    // links, buttons and checkboxes in the row do their own thing
    onClick={event => !event.target.closest('a, button, input, label, .qa-keep') && onOpen(run.id)}
    onKeyDown={event => {
      if (event.target !== event.currentTarget) return;
      if (event.key === 'Enter') onOpen(run.id);
      else if (event.key === ' ') { event.preventDefault(); onToggleSelected(run.id); }
      else if (event.key === 'h') onToggleHidden(run.id);
    }}
    onMouseEnter={() => plotted && !hidden && onHover(run.id)}
    onMouseLeave={() => onHover(null)}
    onFocus={() => plotted && !hidden && onHover(run.id)}
    onBlur={() => onHover(null)}
  >
    {/* oxlint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions -- the checkbox inside is the control */}
    <td className="qa-keep qa-tick" style={{ width: 28 }} onClick={event => {
      // Firefox doesn't tick a checkbox when its label is clicked with shift: we do, in every browser
      if (!event.shiftKey || event.target.tagName === 'INPUT' || !event.target.closest('label')) return;
      event.preventDefault();
      onTick(run.id, !selected, true);
    }}>
      <Checkbox checked={selected} onChange={event => onTick(run.id, event.target.checked, event.nativeEvent.shiftKey)} aria-label={`Select ${label}`} style={{ margin: 0 }}/>
    </td>
    <td className="qa-keep" style={{ width: 52, whiteSpace: 'nowrap' }}>
      <Tooltip content={!plotted ? (started_from_code(run) ? 'Not plotted: only the first runs are' : 'Logged no series: started by qa run') : hidden ? 'Show in the plots (h)' : 'Hide from the plots (h)'} hoverOpenDelay={400}>
        <Button
          size="small" variant="minimal" disabled={!plotted}
          icon={hidden ? 'eye-off' : 'eye-open'}
          aria-label={`${hidden ? 'Show' : 'Hide'} ${label} in the plots`}
          aria-pressed={!hidden}
          onClick={() => onToggleHidden(run.id)}
          style={{ minWidth: 22, minHeight: 22, padding: 2 }}
        />
      </Tooltip>
      <span style={swatch(style, plotted && !hidden)}/>
    </td>
    <td style={{ width: 24 }}><StatusTag output={run} available_metrics={available_metrics}/></td>
    <td className="qa-pinned">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}>
        <div className="qa-name" title={label}>{label}</div>
        <span className="qa-keep"><RunMenuButton output={run} project={project} commit={run.commit} type="output" style={{ minWidth: 22, minHeight: 22, padding: 2 }}/></span>
      </div>
      {!!why_failed(run) && <div className="qa-why" title={why_failed(run)}>{why_failed(run).split('\n')[0]}</div>}
      {run.deleted && <Tag minimal icon="trash" title="Its metrics are still there">files deleted</Tag>}
    </td>
    <td style={{ whiteSpace: 'nowrap' }} title={absolute(when)}>{relative(when)}</td>
    {metrics.map(metric => <td key={metric} className="qa-number">
      <MetricValue value={run.metrics?.[metric]} info={metric_info(available_metrics, metric)} diverged={diverged_at(run, metric)} best={contenders.has(run.id) && best[metric] !== undefined && run.metrics?.[metric] === best[metric]}/>
    </td>)}
    {shows_code && <td><CodeCell run={run} text={code}/></td>}
    {node !== null && <td><div className="qa-experiment" title={run.batch?.label}>{experiment || <span className={Classes.TEXT_MUTED}>—</span>}</div></td>}
    {params.map(param => <td key={param} style={{ whiteSpace: 'nowrap' }}>
      {param in run_param_values ? value_text(run_param_values[param]) : <span className={Classes.TEXT_MUTED}>—</span>}
    </td>)}
    <td style={{ whiteSpace: 'nowrap' }}>
      {run.batch?.user_name
        ? <Tooltip content={`Only ${run.batch.user_name}'s runs`} hoverOpenDelay={500}>
            <Button size="small" variant="minimal" text={run.batch.user_name} onClick={() => onUser(run.batch.user_name)} style={{ minHeight: 20, padding: '0 4px' }}/>
          </Tooltip>
        : <span className={Classes.TEXT_MUTED}>—</span>}
      {run.batch?.origin === 'ci' && <Tag minimal style={{ marginLeft: 4 }}>CI</Tag>}
    </td>
    <td className="qa-number" style={{ whiteSpace: 'nowrap' }}>
      <Duration run={run}/>
    </td>
    <td style={{ whiteSpace: 'nowrap' }}>
      {is_placeholder_commit(run.commit?.id)
        // runs outside git: no commit to show, the page of their runs
        ? <Tooltip content={placeholder_hint} hoverOpenDelay={300}>
            <Link to={commit_page_url(project, run)} aria-label={`${placeholder_title(run.commit.id)}: the run on their page`}>
              <Icon icon="desktop" size={12}/> outside git
            </Link>
          </Tooltip>
        : <Tooltip content={<span>
        <strong>{run.commit?.branch || 'commit'}</strong> {run.commit?.id?.slice(0, 8)}<br/>{commit_message(run.commit).split('\n')[0]}<br/>
        {run.commit?.committer_name}
        <br/><span className={Classes.TEXT_MUTED}>Open the run on its commit's page</span>
      </span>} hoverOpenDelay={300}>
        <Link to={commit_page_url(project, run)} className={Classes.MONOSPACE_TEXT} aria-label={`Commit ${run.commit?.id?.slice(0, 7)}: the run on its commit's page`}>
          {run.commit?.id?.slice(0, 7)}
        </Link>
      </Tooltip>}
    </td>
  </tr>;
};

// What the run changed since its commit. The row opens the run, that shows it
const CodeCell = ({ run, text }) => {
  const { dirty } = run_code(run);
  if (dirty === true) return <div className="qa-code" title={code_hint(run)}>{text}</div>;
  return <span className={Classes.TEXT_MUTED} title={dirty === false ? 'It ran its commit as it is' : "It didn't record whether its code had changes"}>{dirty === false ? '—' : '?'}</span>;
};

// The time, every `interval` ms (null: once)
const useNow = interval => {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!interval) return;
    const timer = setInterval(() => setNow(Date.now()), interval);
    return () => clearInterval(timer);
  }, [interval]);
  return now;
};

// A group's row: what its runs share, and each metric's mean and spread over those that ended well, in the metric's column
const GroupRow = ({ group, group_by, project, metrics, params, shows_code, node, available_metrics, best, folded, onFold, selected, onSelect, onSelectOnly }) => {
  const { value, runs, style } = group;
  const [first] = runs;
  const ids = runs.map(run => run.id);
  const nb_selected = ids.filter(id => selected.has(id)).length;
  const title = group_title(group_by, value, first);
  const failed = runs.filter(run => run.is_failed && !run.is_pending).length;
  const running = runs.filter(run => run.is_pending).length;
  const latest = runs.map(started).filter(Boolean).sort().at(-1);
  const users = [...new Set(runs.map(run => run.batch?.user_name).filter(Boolean))];
  const has_commit = group_by === '@commit' && value !== '—' && !is_placeholder_commit(value);
  return <tr className="qa-group" aria-label={`Group: ${title}`}>
    <td className="qa-tick"><Checkbox checked={nb_selected === ids.length} indeterminate={nb_selected > 0 && nb_selected < ids.length} style={{ margin: 0 }}
      aria-label={`Select the runs of ${title}`} onChange={() => onSelect(ids, nb_selected < ids.length)}/></td>
    <td colSpan={2} aria-label="Its color in the plots"><span style={swatch(style, true)}/></td>
    <td className="qa-pinned">
      <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
        <Button size="small" variant="minimal" icon={folded ? 'chevron-right' : 'chevron-down'} aria-expanded={!folded} aria-label={`${folded ? 'Unfold' : 'Fold'} ${title}`}
          onClick={onFold} style={{ minWidth: 20, minHeight: 20, padding: 0 }}/>
        <div className="qa-group-name" title={title}>
          {has_commit ? <Link to={`/${path_segment(project)}/commit/${path_segment(value)}`}>{title}</Link> : title}
        </div>
        <Button size="small" variant="minimal" text="Only these" title="Plot only these runs" onClick={() => onSelectOnly(ids)} style={{ flex: 'none' }}/>
      </div>
      <div className="qa-spread" style={{ paddingLeft: 24 }}>
        {runs.length} run{runs.length === 1 ? '' : 's'}{failed > 0 && `, ${failed} failed`}{running > 0 && `, ${running} not finished`}
      </div>
    </td>
    <td style={{ whiteSpace: 'nowrap', fontWeight: 'normal' }} title={latest && `The latest: ${absolute(latest)}`}>{latest && relative(latest)}</td>
    {metrics.map(metric => <td key={metric} className="qa-number"><GroupMetric runs={runs} metric={metric} info={metric_info(available_metrics, metric)} best={best[metric]}/></td>)}
    {shows_code && <td style={{ whiteSpace: 'nowrap' }}><Shared values={runs.map(run => run_code(run).key ?? '?')} show={() => code_text(first) || '—'} many="versions"/></td>}
    {node !== null && <td><div className="qa-experiment"><Shared values={runs.map(run => relative_experiment(run.batch?.experiment, node))} many="experiments"/></div></td>}
    {params.map(param => <td key={param} style={{ whiteSpace: 'nowrap' }}><Shared values={runs.map(run => param in run_params(run) ? value_text(run_params(run)[param]) : '')} many="values"/></td>)}
    <td style={{ whiteSpace: 'nowrap', fontWeight: 'normal' }}>{users.slice(0, 2).join(', ')}{users.length > 2 && ` +${users.length - 2}`}</td>
    <td className="qa-number" style={{ whiteSpace: 'nowrap', fontWeight: 'normal' }} title="How long its runs ran, added up">{format_duration(runs.reduce((total, run) => total + (duration_seconds(run, NaN) ?? 0), 0))}</td>
    <td style={{ whiteSpace: 'nowrap' }}><Shared values={runs.map(run => is_placeholder_commit(run.commit?.id) ? 'outside git' : run.commit?.id?.slice(0, 7) ?? '')} many="commits"/></td>
  </tr>;
};

// What every run of a group has, else how many different ones: "3 values"
// show: how the value they share is written, when it isn't text to read
const Shared = ({ values, many, show = value => value }) => {
  const [first, ...others] = new Set(values);
  if (others.length > 0) return <span className="qa-spread">{others.length + 1} {many}</span>;
  return first ? <span style={{ fontWeight: 'normal' }}>{show(first)}</span> : <span className={Classes.TEXT_MUTED}>—</span>;
};

const GroupMetric = ({ runs, metric, info, best }) => {
  const { mean, spread, count, diverged } = group_metric(runs, metric);
  if (mean === null) return diverged > 0 ? <span className="qa-diverged">{diverged} diverged</span> : <span className={Classes.TEXT_MUTED}>—</span>;
  const title = `Mean of ${count} run${count === 1 ? '' : 's'}: ${mean * (info.scale ?? 1)}${info.suffix ?? ''}${spread === null ? '' : ` ± ${spread * (info.scale ?? 1)} (standard deviation)`}. `
    + `Without those that failed or didn't finish${diverged > 0 ? `, nor the ${diverged} that diverged` : ''}.`;
  return <span title={title} style={{ whiteSpace: 'nowrap' }}>
    <span className={best !== undefined && mean === best ? 'qa-best' : undefined}>{format_metric(mean, info)}</span>
    {spread !== null && <span className="qa-spread"> ± {format((info.scale ?? 1) * spread, { precision: 2 })}</span>}
    {diverged > 0 && <span className="qa-diverged"> · {diverged} diverged</span>}
  </span>;
};

// groups: [{ value, runs, style }] when grouped, else null. is_partial: there are more runs, no group is the best yet. max_height: of the table, that scrolls. footer: at its end
export const RunsTable = props => {
  const { runs, groups, is_partial, group_by, project, labels, styles, plotted, hidden, selected, open_id, metrics, params, node, sort, onSort, onSetHidden, onSelect, onClearSelection, onSelectOnly, max_height, footer, available_metrics } = props;
  // the groups people folded, by their value
  const [folded, setFolded] = useState(() => new Set());
  const toggle_group = value => setFolded(folded => {
    const next = new Set(folded);
    if (!next.delete(value)) next.add(value);
    return next;
  });
  const best_means = groups && !is_partial ? best_groups(groups, metrics, available_metrics) : {};
  // shift-click ticks (or unticks) from the last row ticked
  const last_ticked = useRef(null);
  const onTick = (id, ticked, range) => {
    const shown = groups ? groups.filter(group => !folded.has(group.value)).flatMap(group => group.runs.map(run => run.id)) : runs.map(run => run.id);
    onSelect(range && last_ticked.current !== null ? ids_between(shown, last_ticked.current, id) : [id], ticked);
    last_ticked.current = id;
  };
  // quiet when every run ran its commit
  const shows_code = runs.some(run => run_code(run).dirty === true);
  const codes = shows_code ? code_texts(runs) : {};
  const all_selected = runs.length > 0 && runs.every(run => selected.has(run.id));
  const some_selected = selected.size > 0 && !all_selected;
  const row = run => <Row
    {...props}
    key={run.id}
    shows_code={shows_code}
    code={codes[run.id]}
    run={run}
    onTick={onTick}
    label={labels[run.id]}
    style={styles[run.id]}
    plotted={plotted.has(run.id)}
    hidden={hidden.has(run.id)}
    selected={selected.has(run.id)}
    open={open_id === run.id}
  />;
  return <div style={{ overflow: 'auto', maxHeight: max_height }} data-testid="runs-scroll">
    <Table compact interactive aria-label="Runs">
      <thead>
        <tr>
          <th style={{ width: 28 }}>
            <Checkbox
              checked={all_selected} indeterminate={some_selected} style={{ margin: 0 }}
              aria-label={all_selected ? 'Unselect all the runs' : 'Select all the runs'}
              onChange={() => all_selected || some_selected ? onClearSelection() : onSelect(runs.map(run => run.id), true)}
            />
          </th>
          <th style={{ width: 52 }}>
            <Tooltip content={hidden.size > 0 ? 'Show every run in the plots' : 'Hide every run from the plots'} hoverOpenDelay={400}>
              <Button size="small" variant="minimal" icon={hidden.size > 0 ? 'eye-off' : 'eye-open'} aria-label={hidden.size > 0 ? 'Show every run in the plots' : 'Hide every run from the plots'}
                onClick={() => onSetHidden(hidden.size > 0 ? [] : [...plotted])} style={{ minWidth: 22, minHeight: 22, padding: 2 }}/>
            </Tooltip>
          </th>
          <SortHeader column="status" sort={sort} onSort={onSort} title="Status"><span className={Classes.TEXT_MUTED} aria-label="Status"/></SortHeader>
          <SortHeader column="name" sort={sort} onSort={onSort} className="qa-pinned" title="Named by what tells the runs apart: input, configurations, parameters" help={<RunNamesHelp/>}>Run</SortHeader>
          <SortHeader column="started" sort={sort} onSort={onSort}>Started</SortHeader>
          {metrics.map(metric => <SortHeader key={metric} column={`metrics.${metric}`} sort={sort} onSort={onSort} className="qa-number">
            <MetricHeader metric={metric} available_metrics={props.available_metrics}/>
          </SortHeader>)}
          {shows_code && <SortHeader column="code" sort={sort} onSort={onSort} title="What was changed since the commit when the run started">Changes</SortHeader>}
          {node !== null && <SortHeader column="experiment" sort={sort} onSort={onSort}>Experiment</SortHeader>}
          {params.map(param => <SortHeader key={param} column={`params.${param}`} sort={sort} onSort={onSort} title="A parameter that differs between the runs">{param}</SortHeader>)}
          <SortHeader column="user" sort={sort} onSort={onSort}>Who</SortHeader>
          <SortHeader column="duration" sort={sort} onSort={onSort} className="qa-number">Duration</SortHeader>
          <SortHeader column="commit" sort={sort} onSort={onSort} title="The commit the run's code came from">Commit</SortHeader>
        </tr>
      </thead>
      <tbody>
        {groups
          ? groups.map(group => <Fragment key={group.value}>
              <GroupRow group={group} group_by={group_by} best={best_means} folded={folded.has(group.value)} onFold={() => toggle_group(group.value)}
                {...{ project, metrics, params, shows_code, node, available_metrics, selected, onSelect, onSelectOnly }}/>
              {!folded.has(group.value) && group.runs.map(row)}
            </Fragment>)
          : runs.map(row)}
      </tbody>
    </Table>
    {footer}
  </div>;
};

export default RunsTable;
