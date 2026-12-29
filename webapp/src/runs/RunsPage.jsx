// The Runs page: a project's runs across commits, by experiment. For people who train models, whose first questions
// are "where are my runs from this week?", "which of these is the best, and what did it use?" and "how does today's
// run compare with Tuesday's?", whatever the commit. Design: docs/rfcs/python-sdk-runs-follow-ups.md, part A.
//
// /<project>/runs/<experiment>: on the left the experiments as a tree, on the right the runs of the level selected
// and of everything under it: a table, and under it their logged series on the same plots, that it drives. A run opens in
// a panel, with the card of its commit's page. Everything is in the address (state.js): links restore the view.
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import styled from "styled-components";
import { DateTime } from "luxon";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import {
  Button, Card, Checkbox, Classes, Dialog, DialogBody, DialogFooter, HTMLSelect, Icon, InputGroup,
  Intent, PopoverNext, SegmentedControl, Spinner, Switch, Tag, Tooltip,
} from "@blueprintjs/core";

import { Breadcrumbs } from "../components/Breadcrumbs";
import { history, useRouter } from "../routing/router";
import { useProjectData } from "../hooks/projects";
import { useSiteConfig, useUser } from "../hooks/server";
import { useUrlText } from "../hooks/useUrlText";
import { errorMessage } from "../api/http";
import { usePageTitle, join_title, project_name } from "../routing/pageTitle";
import { CopyLinkButton } from "../components/CopyLinkButton";
import { ProjectViews, useProjectView } from "../components/ProjectViews";
import { usePrefsStore } from "../stores/prefs";
import { format_local_date, parse_local_date } from "../utils/dateRange";
import { useSelected } from "../routing/selection";
import { LoadMore } from "../components/LoadMore";
import { SectionErrorBoundary } from "../components/ErrorFallback";
import { copyWithToast } from "../utils/clipboard";
import { useSeriesOptions } from "../viewers/series/SeriesOptions";
import { run_styles, varying_params } from "../viewers/series/comparison";
import { useHighlight } from "../viewers/series/plots";
import { MAX_RUNS } from "../viewers/SeriesComparison";
import { started_from_code } from "../viewers/runView";
import { experiment_params, experimentsQuery, filter_params, is_sorted_by_server, runsByIdQuery, runsPagesQuery, runs_of } from "./api";
import { build_tree, find_node, path_parts, with_opened } from "./tree";
import { DEFAULT_DAYS, MAX_DAYS, MAX_DAYS_WITH_CI, WINDOWS, current_runs_state, has_runs_page, level_search, remembered_query, runs_path, runs_state, updateRuns } from "./state";
import { window_label } from "./format";
import { GROUPINGS, MAX_PARAM_COLUMNS, best_values, display_labels, first_sort, group_runs, group_title, group_value, metric_columns, metric_keys, param_columns, python_snippet, sort_runs, start_snippet } from "./table";
import { ExperimentTree, describe } from "./ExperimentTree";
import { RunsTable } from "./RunsTable";
import { DeleteRunsDialog, runs_text } from "./DeleteRuns";
import { FilterHelp } from "./help";
import { LinkNotice, MetricFilterHint } from "./notices";
import { RunDeletionContext } from "../components/tags";
import { Callout } from "../components/headings";
import { NonIdealState } from "../components/states";

// Plotly and the run's card load when there is something to show
const RunsPlots = lazy(() => import("./RunsPlots"));
const RunPanel = lazy(() => import("./RunPanel"));


const Page = styled.div`
  box-sizing: border-box;
  /* below the navbar */
  padding: 66px clamp(16px, 2%, 40px) 40px;
  .qa-runs-layout {
    display: grid;
    grid-template-columns: minmax(220px, 280px) minmax(0, 1fr);
    gap: 20px;
    align-items: start;
  }
  .qa-runs-tree {
    position: sticky;
    top: 66px;
    max-height: calc(100vh - 86px);
    overflow-y: auto;
  }
  @media (max-width: 900px) {
    .qa-runs-layout { grid-template-columns: minmax(0, 1fr); }
    .qa-runs-tree { position: static; max-height: 320px; }
  }
  .qa-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px 12px;
    margin-bottom: 12px;
  }
  .qa-toolbar .${Classes.CONTROL} { margin-bottom: 0; }
  .qa-table-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 8px;
    min-height: 46px;
    padding: 6px 12px;
    border-bottom: 1px solid var(--qa-border);
  }
  /* what to do with the rows ticked, also far down the table: under the navbar */
  .qa-table-bar.qa-selection { position: sticky; top: 50px; z-index: 5; background: var(--qa-surface-alt); }
  pre.qa-snippet {
    margin: 0;
    padding: 10px 12px;
    font-size: 12px;
    border-radius: 3px;
    background: var(--qa-surface-alt);
    border: 1px solid var(--qa-border);
    overflow-x: auto;
  }
`;

// Grouped, the page loads its runs without waiting for people to scroll, up to this many
const MAX_GROUPED = 1000;

// The quick filters on status: most of what people hide
const STATUS_CHIPS = [
  { key: 'running', label: 'Only running', icon: 'refresh', status: ['running', 'pending'], title: 'Runs that wait or run now' },
  { key: 'failed', label: 'Only failed', icon: 'error', status: ['failed'], title: 'Runs that failed: why did they crash?' },
  { key: 'missed', label: 'Only missed', icon: 'warning-sign', status: ['missed'], title: "Runs that worked and miss their targets: which, and by how much?" },
  { key: 'hide-failed', label: 'Hide failed', icon: 'eye-off', status: ['running', 'pending', 'finished'], title: 'Leave out the runs that failed' },
];
const same_list = (a, b) => a.length === b.length && a.every(item => b.includes(item));

const Snippet = ({ code, what }) => <div style={{ position: 'relative' }}>
  <pre className="qa-snippet"><code>{code}</code></pre>
  <Button size="small" variant="minimal" icon="duplicate" aria-label={`Copy ${what}`} title="Copy" onClick={() => copyWithToast(code, { what })}
    style={{ position: 'absolute', top: 4, right: 4 }}/>
</div>;

// How to read the runs shown from Python: the call, or the page's address
const PythonDialog = ({ project, experiment, state, onClose }) => <Dialog isOpen onClose={onClose} title="Read these runs from Python" icon="code" style={{ width: 620 }}>
  <DialogBody>
    <p>The same runs, in a notebook or a script, as <code>Run</code> objects with their parameters, metrics, folder and logged series:</p>
    <Snippet code={python_snippet({ project, experiment, state })} what="the code"/>
    {state.not_in_link.selected > 0
      ? <p style={{ marginTop: 12 }}>This page's address doesn't work in <code>qb.runs(url)</code> now: it can't name the {state.not_in_link.selected.toLocaleString('en-US')} rows selected, they are too many. Clear the selection, and it gives every run the page lists.</p>
      : <p style={{ marginTop: 12 }}>Or give this page's address: <code>qb.runs(url)</code> reads what it shows, down to the selected rows. From a shell: <code>qa runs "&lt;url&gt;" --json</code>.</p>}
  </DialogBody>
  <DialogFooter actions={<Button text="Close" onClick={onClose}/>}/>
</Dialog>;

// Which metrics are columns
const ColumnsMenu = ({ keys, shown, onChange }) => {
  const [search, setSearch] = useState('');
  const needle = search.trim().toLowerCase();
  const matching = keys.filter(key => key.toLowerCase().includes(needle));
  const toggle = key => onChange(shown.includes(key) ? shown.filter(k => k !== key) : [...shown, key]);
  return <PopoverNext placement="bottom-end" content={<div style={{ padding: 8, width: 280, maxHeight: 420, overflowY: 'auto' }}>
    <InputGroup size="small" leftIcon="search" placeholder="Find a metric" value={search} onChange={e => setSearch(e.target.value)} autoFocus style={{ marginBottom: 6 }}/>
    {matching.map(key => <Checkbox key={key} checked={shown.includes(key)} label={key} onChange={() => toggle(key)} style={{ marginBottom: 4 }}/>)}
    {matching.length === 0 && <span className={Classes.TEXT_MUTED}>No metric matches.</span>}
    <Button size="small" variant="minimal" icon="reset" text="Back to the defaults" onClick={() => onChange(undefined)} style={{ marginTop: 6 }}/>
  </div>}>
    <Button icon="th-list" text={`Metrics (${shown.length})`} endIcon="caret-down" disabled={keys.length === 0} title="The metrics shown as columns"/>
  </PopoverNext>;
};

const DateRangeInput = lazy(() => import("../components/DateRangeInput"));
const DATE_INPUTS = ['First day', 'Last day'].map(label => ({ 'aria-label': label, placeholder: label, style: { width: 120 } }));
// between the address (2026-12-05) and the date picker
const from_day = day => day ? DateTime.fromISO(day).toJSDate() : null;
const to_day = date => date ? DateTime.fromJSDate(date).toISODate() : '';
const default_dates = () => ({ from: DateTime.now().minus({ days: 6 }).toISODate(), to: DateTime.now().toISODate() });
// Projects have many more runs from their CI: the server gives those of the last 90 days. What to change to see them
const first_ci_day = () => DateTime.now().minus({ days: MAX_DAYS_WITH_CI - 1 }).toISODate();
const with_ci = state => {
  if (!state.from && !state.to) return { ci: true, ...(state.has_days ? { days: Math.min(state.days, MAX_DAYS_WITH_CI) } : {}) };
  const first = first_ci_day();
  // dates that are all too old: the last days
  if (state.to && state.to < first) return { ci: true, days: MAX_DAYS_WITH_CI };
  return { ci: true, from: state.from > first ? state.from : first, to: state.to };
};

// How many runs the time window hides: the server counts them up to 1000
const older_text = older => older > 1000 ? 'more than 1,000' : older.toLocaleString('en-US');

// When the page has nothing to show: say why, and how to get runs here
const Empty = ({ state, experiment, docs_root, user, has_runs, older, metric_keys }) => {
  const when = state.from || state.to ? 'in these dates' : state.days >= MAX_DAYS ? 'yet' : state.days === 1 ? 'in the last 24 hours' : state.days === 365 ? 'in the last year' : `in the last ${state.days} days`;
  const filtered = state.status.length > 0 || !!state.q || !!state.user;
  if (filtered)
    return <NonIdealState icon="filter" title="No run matches the filters"
      description={<>
        <MetricFilterHint q={state.q} metric_keys={metric_keys}/>
        {older > 0 && <p>It looked at the runs {when}: {older_text(older)} are older.</p>}
      </>}
      action={<span style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 8 }}>
        <Button icon="cross" text="Clear the filters" onClick={() => updateRuns({ status: [], q: '', user: '' })}/>
        {older > 0 && <Button icon="history" text="Look at older runs too" onClick={() => updateRuns({ days: MAX_DAYS }, { replace: false })}/>}
      </span>}/>;
  const wider = older > 0 ? MAX_DAYS : WINDOWS.find(days => days > state.days && (!state.ci || days <= MAX_DAYS_WITH_CI));
  return <NonIdealState
    icon="lab-test"
    title={`No runs${state.scope === 'mine' ? ' of yours' : ''}${experiment ? ` in ${experiment}` : ''}${state.ci ? '' : ' outside the CI'} ${when}`}
    description={<div style={{ textAlign: 'left', maxWidth: 560 }}>
      {!has_runs && <p>Runs show here when your code creates them, e.g. a training loop. Each <code>run.log()</code> becomes a curve, next to the other runs of the experiment:</p>}
      {!has_runs && <Snippet code={start_snippet(experiment)} what="the code"/>}
      {!has_runs && <p style={{ marginTop: 8 }}>
        Name experiments with slashes, like <code>backbone/lr-sweep</code>: this page shows them as a tree.{" "}
        <a href={`${docs_root}docs/log-from-code`} target="_blank" rel="noopener noreferrer">Log from your code</a>
      </p>}
    </div>}
    action={<span style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 8 }}>
      {wider && <Button icon="history" text={older > 0 ? `Show ${older_text(older)} older` : window_label(wider)} onClick={() => updateRuns({ days: wider })}/>}
      {state.scope === 'mine' && user.is_logged && <Button icon="people" text="Everyone's" onClick={() => updateRuns({ scope: 'all' })}/>}
      {!state.ci && <Button icon="build" intent={has_runs ? Intent.PRIMARY : undefined} text="With the CI's runs" onClick={() => updateRuns(with_ci(state))}/>}
    </span>}
  />;
};

const RunsPage = () => {
  const { project } = useSelected();
  const { match, location } = useRouter();
  const experiment = path_parts(match?.params?.name ? (() => { try { return decodeURIComponent(match.params.name); } catch { return match.params.name; } })() : '').join('/');
  const state = useMemo(() => runs_state(location.search, experiment, location.state), [location.search, location.state, experiment]);
  const project_data = useProjectData(project);
  const user = useUser();
  const { docs_root } = useSiteConfig();
  const plots_folded = usePrefsStore(prefs => !!prefs.runsPlotsFolded);
  const setPlotsFolded = usePrefsStore(prefs => prefs.setRunsPlotsFolded);
  const rememberRunsView = usePrefsStore(prefs => prefs.rememberRunsView);
  const onView = useProjectView({ project, value: 'runs', has_runs: true });
  // what people find again when they come back
  const choose = (changes, options = { replace: false }) => {
    updateRuns(changes, options);
    rememberRunsView(project, remembered_query(changes, experiment));
  };
  usePageTitle(join_title(experiment || 'Runs', project_name(project)));
  const [python, setPython] = useState(null);

  // An experiment shows all its runs. The tree keeps the project's latest: it would fill with old experiments, and move
  // under the pointer, when people open one
  const shows_all = !!experiment && !state.has_days && !state.from && !state.to;
  const tree_state = useMemo(() => shows_all ? { ...state, days: DEFAULT_DAYS } : state, [state, shows_all]);
  const experiments = useQuery(experimentsQuery({ project, state: tree_state }));
  const opened = useQuery(experimentsQuery({ project, state, experiment, enabled: shows_all }));
  const tree = useMemo(
    () => build_tree(with_opened(experiments.data?.experiments, shows_all ? opened.data?.experiments : null, experiment)),
    [experiments.data, opened.data, shows_all, experiment],
  );
  const node = find_node(tree, experiment);
  const runs_query = useInfiniteQuery(runsPagesQuery({ project, experiment, state }));
  const loaded = useMemo(() => runs_of(runs_query.data), [runs_query.data]);
  // Groups' means are over the runs loaded: all of them, not the first page of the order people sort by
  const { hasNextPage, isFetchingNextPage, isError: page_failed, fetchNextPage } = runs_query;
  const loads_all = !!state.group_by && hasNextPage && !page_failed && loaded.length < MAX_GROUPED;
  useEffect(() => {
    if (loads_all && !isFetchingNextPage) fetchNextPage();
  }, [loads_all, isFetchingNextPage, fetchNextPage]);
  const scanned = runs_query.data?.pages?.at(-1)?.scanned;
  const older = runs_query.data?.pages?.[0]?.older ?? 0;

  // Runs of the address that aren't among those loaded: a link to an older run, rows ticked before the filters changed.
  // They open, compare and plot like the others, without a row in the table.
  const loaded_ids = new Set(loaded.map(run => run.id));
  const elsewhere = [...new Set([state.run, state.compare, ...state.selected])].filter(id => id !== null && !loaded_ids.has(id));
  const elsewhere_query = useQuery(runsByIdQuery({ project, ids: runs_query.isSuccess && !runs_query.isPlaceholderData ? elsewhere : [] }));
  const others = useMemo(() => elsewhere_query.data ?? [], [elsewhere_query.data]);
  const by_id = useMemo(() => new Map([...others, ...loaded].map(run => [run.id, run])), [others, loaded]);
  const known = useMemo(() => [...by_id.values()], [by_id]);
  const find_run = id => by_id.get(id) ?? null;

  // what tells the runs apart: their names, the parameters' columns, the groups
  const labels = useMemo(() => display_labels(known, { q: state.q }), [known, state.q]);
  const varying = useMemo(() => varying_params(loaded), [loaded]);
  const params = param_columns(varying, loaded).slice(0, MAX_PARAM_COLUMNS);
  const group_by = varying.includes(state.group_by) || GROUPINGS.some(({ key }) => key === state.group_by) ? state.group_by : '';
  const runs = useMemo(() => sort_runs(loaded, state.sort, labels), [loaded, state.sort, labels]);

  // The plots: the runs started from code (only they log series), the selected ones if any, at most MAX_RUNS
  const selected = state.selected.filter(id => find_run(id));
  const is_selected = new Set(selected);
  const not_shown = selected.filter(id => !loaded_ids.has(id));
  const candidates = [...runs, ...others.filter(run => is_selected.has(run.id) && !loaded_ids.has(run.id))].filter(run => started_from_code(run) && !run.deleted && run.output_dir_url);
  const pool = selected.length > 0 ? candidates.filter(run => is_selected.has(run.id)) : candidates;
  const plottable = pool.slice(0, MAX_RUNS);
  const plotted = new Set(plottable.map(run => run.id));
  const { styles, groups: color_groups } = run_styles(plottable, group_by && (run => group_value(run, group_by)));
  const visible = plottable.filter(run => !state.hidden.has(run.id));
  const plot_runs = visible.map(run => ({ id: run.id, label: labels[run.id], style: styles[run.id], output: run }));
  const plot_groups = color_groups.map(group => ({ ...group, label: group_title(group_by, group.value, find_run(group.ids[0])) }));
  const group_of = new Map(color_groups.flatMap(group => group.ids.map(id => [id, group.value])));
  const table_groups = group_by ? group_runs(runs, group_by).map(group => ({ ...group, style: color_groups.find(c => c.value === group.value)?.style })) : null;

  const [highlight, register] = useHighlight();
  const as_bands = !!group_by && state.lines === 'mean';
  const onHover = id => highlight(id === null ? null : as_bands ? `group:${group_of.get(id)}` : id);

  // metrics: the columns, the best values among the runs looked at
  const metrics_config = project_data.data?.qatools_metrics ?? {};
  const available_metrics = metrics_config.available_metrics ?? {};
  const all_metric_keys = metric_keys(loaded, metrics_config);
  const metrics = metric_columns(loaded, { chosen: state.metrics, metrics: metrics_config, params: varying });
  const looked_at = selected.length > 0 ? runs.filter(run => is_selected.has(run.id)) : runs.filter(run => !state.hidden.has(run.id));
  const best = best_values(looked_at, metrics, available_metrics);
  // only the runs looked at are in bold, not others with the same value
  const contenders = new Set(looked_at.map(run => run.id));

  const [options, setOptions, preview] = useSeriesOptions(state.series, ({ series }) => updateRuns({ series: { ...state.series, ...series } }));
  const [q, onQ] = useUrlText(state.q, value => updateRuns({ q: value }));

  const toggle_in = (key, id) => {
    const values = new Set(current_runs_state()[key]);
    if (!values.delete(id)) values.add(id);
    updateRuns({ [key]: [...values] });
  };
  const set_selected = (ids, ticked) => {
    const values = new Set(current_runs_state().selected);
    for (const id of ids) values[ticked ? 'add' : 'delete'](id);
    updateRuns({ selected: [...values] });
  };
  const open_run = find_run(state.run);
  const compare_run = find_run(state.compare);
  // two selected runs: compare them, the first ticked with the second
  const selected_runs = selected.map(find_run).filter(Boolean);
  // a link to a run that isn't there anymore, or that we couldn't ask for
  const missing_run = state.run !== null && runs_query.isSuccess && !open_run && (elsewhere_query.isError || (elsewhere_query.isSuccess && !elsewhere_query.isPlaceholderData));

  // The deletion people confirm: { target, title, soft, hidden_count, experiment }
  const [deleting, setDeleting] = useState(null);
  const delete_selected = () => setDeleting({ target: { project, ids: selected }, hidden_count: not_shown.length });
  const delete_matching = () => setDeleting({ target: filter_params({ project, experiment, state }), title: 'every run that matches the filters' });
  const delete_experiment = path => setDeleting({ target: experiment_params({ project, experiment: path }), title: <>the experiment <code>{path}</code></>, experiment: path });
  const delete_run = (run, { soft }) => setDeleting({ target: { project, ids: [run.id] }, soft });

  const has_dates = !!state.from || !!state.to;
  const [today] = useState(() => new Date());
  const live = loaded.some(run => run.is_running);
  const node_totals = node?.totals ?? tree.totals;
  const crumbs = experiment && [
    { text: 'All runs', href: runs_path(project), onClick: event => { event.preventDefault(); go_to(''); } },
    ...path_parts(experiment).map((part, index, parts) => ({
      text: part,
      href: runs_path(project, parts.slice(0, index + 1).join('/')),
      onClick: event => { event.preventDefault(); go_to(parts.slice(0, index + 1).join('/')); },
    })),
  ];
  // another level keeps the filters, not what was opened or selected in this one
  const tree_search = level_search(location);
  function go_to(path) {
    history.push({ pathname: runs_path(project, path), search: tree_search });
  }
  const active_chip = STATUS_CHIPS.find(chip => same_list(chip.status, state.status));
  // projects whose code never created runs get how to start, the others only what to widen
  const has_runs = has_runs_page(project_data) || (experiments.data?.experiments ?? []).length > 0;

  // The run's panel: opening it is a new entry in the history, closing it goes back (Back after closing would show
  // the same page). Esc closes it wherever the focus is: the panel has no backdrop, people click the table behind it.
  const opened_here = useRef(false);
  const open = id => {
    opened_here.current = state.run === null || opened_here.current;
    updateRuns({ run: id, compare: null }, { replace: state.run !== null });
  };
  const close = () => {
    if (opened_here.current) {
      opened_here.current = false;
      history.back();
    } else updateRuns({ run: null, compare: null });
  };
  const compare_selected = () => {
    opened_here.current = true;
    const [run, compare] = selected_runs;
    updateRuns({ run: run?.id, compare: compare?.id }, { replace: false });
  };
  const onDeleted = ({ ids, soft }) => {
    if (soft) return;
    const now = current_runs_state();
    const left = values => [...values].filter(id => !ids.includes(id));
    updateRuns({
      selected: left(now.selected), hidden: left(now.hidden),
      ...(ids.includes(now.run) ? { run: null, compare: null } : ids.includes(now.compare) ? { compare: null } : {}),
    });
    if (ids.includes(now.run)) opened_here.current = false;
    // the experiment is empty, but for the runs kept: the level above
    const gone = deleting?.experiment;
    if (gone && (experiment === gone || experiment.startsWith(`${gone}/`))) go_to(path_parts(gone).slice(0, -1).join('/'));
  };
  const close_ref = useRef(close);
  useEffect(() => { close_ref.current = close; });
  const has_open_run = state.run !== null;
  useEffect(() => {
    if (!has_open_run) return;
    const onKeyDown = event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      // dialogs and menus on top close first (not tooltips: they show on hover)
      if (document.querySelector('.bp6-overlay-open .bp6-dialog, .bp6-popover:not(.bp6-tooltip) .bp6-popover-content')) return;
      close_ref.current();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [has_open_run]);

  return <RunDeletionContext value={user.is_logged ? delete_run : null}><Page>
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 6 }}>
      <h1 className={`${Classes.HEADING} qa-h2`} style={{ margin: 0, fontSize: 22 }}>Runs</h1>
      <ProjectViews value="runs" has_runs onView={onView}/>
      {crumbs && <Breadcrumbs items={crumbs} minVisibleItems={2}/>}
      {live && <Tooltip content="Some runs run now: the page follows them">
        <Tag minimal intent={Intent.PRIMARY} icon={<Spinner size={10}/>}>Live</Tag>
      </Tooltip>}
      <span style={{ marginLeft: 'auto', display: 'flex', gap: 4, alignItems: 'center' }}>
        <Button variant="minimal" icon="code" text="Python" title="Read these runs from a notebook or a script" onClick={() => setPython(experiment)}/>
        <CopyLinkButton text={join_title(experiment || 'Runs', project_name(project))}/>
      </span>
    </div>
    <div className={Classes.TEXT_MUTED} style={{ marginBottom: 14, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      {experiment
        ? <>Runs of <strong>{experiment}</strong> and of the experiments under it, whatever their commit{node ? <>: {describe(node_totals)}</> : null}.</>
        : <>Every run of the project, whatever its commit, grouped by experiment. Open an experiment to see its runs and those under it.</>}
    </div>

    <div className="qa-toolbar">
      <InputGroup leftIcon="filter" placeholder="Filter: resnet lr>0.001 -warmup…" value={q} onChange={onQ} style={{ width: 290 }} aria-label="Filter the runs"
        rightElement={<span style={{ display: 'inline-flex', alignItems: 'center', gap: 2, paddingRight: 4, height: 30 }}>
          {q && <Button size="small" variant="minimal" icon="cross" aria-label="Clear the filter" onClick={() => onQ('')}/>}
          <FilterHelp/>
        </span>}/>
      {user.is_logged && <SegmentedControl
        aria-label="Whose runs"
        size="small"
        options={[{ value: 'mine', label: 'Yours', icon: 'person' }, { value: 'all', label: 'Everyone', icon: 'people' }]}
        value={state.scope}
        onValueChange={scope => choose({ scope })}
      />}
      {state.user && <Tag large minimal icon="person" onRemove={() => updateRuns({ user: '' }, { replace: false })} title="Only this person's runs">Runs of {state.user}</Tag>}
      <HTMLSelect
        aria-label="Time window"
        value={has_dates ? 'dates' : WINDOWS.includes(state.days) ? state.days : ''}
        onChange={e => e.target.value === 'dates' ? updateRuns(default_dates(), { replace: false }) : choose({ days: Number(e.target.value) })}
        options={[
          ...(WINDOWS.includes(state.days) ? [] : [{ value: '', label: window_label(state.days) }]),
          ...WINDOWS.map(days => ({ value: days, label: window_label(days), disabled: state.ci && days > MAX_DAYS_WITH_CI })),
          { value: 'dates', label: 'Between two dates' },
        ]}
      />
      {has_dates && <Suspense fallback={<Spinner size={16}/>}>
        <DateRangeInput
          startInputProps={DATE_INPUTS[0]}
          endInputProps={DATE_INPUTS[1]}
          value={[from_day(state.from), from_day(state.to)]}
          minDate={state.ci ? from_day(first_ci_day()) : undefined}
          maxDate={today}
          allowSingleDayRange
          closeOnSelection
          shortcuts={false}
          formatDate={date => format_local_date(date)}
          parseDate={str => parse_local_date(str)}
          onChange={([from, to]) => (from || to) && updateRuns({ from: to_day(from), to: to_day(to) }, { replace: false })}
        />
      </Suspense>}
      <span style={{ display: 'flex', gap: 4 }} role="group" aria-label="Quick filters">
        {STATUS_CHIPS.map(chip => <Button
          key={chip.key} size="small" icon={chip.icon} text={chip.label} title={chip.title}
          active={active_chip?.key === chip.key} aria-pressed={active_chip?.key === chip.key}
          intent={active_chip?.key === chip.key ? Intent.PRIMARY : undefined} variant={active_chip?.key === chip.key ? undefined : 'outlined'}
          onClick={() => updateRuns({ status: active_chip?.key === chip.key ? [] : chip.status }, { replace: false })}
        />)}
      </span>
      <Tooltip content="Leave out the runs sent by CI pipelines: experiments are what people run, from their terminal, a notebook or the web app." placement="bottom" openOnTargetFocus={false}>
        <Switch label="Hide the CI" checked={!state.ci} onChange={e => choose(e.target.checked ? { ci: false } : with_ci(state))}/>
      </Tooltip>
    </div>

    <div className="qa-runs-layout">
      <Card compact className="qa-runs-tree">
        <ExperimentTree
          key={project}
          project={project}
          tree={tree}
          selected={experiment}
          loading={experiments.isFetching && !experiments.data}
          has_more={experiments.data?.has_more}
          onPython={path => setPython(path)}
          onDelete={user.is_logged ? delete_experiment : null}
          search_params={tree_search}
        />
      </Card>
      <div style={{ minWidth: 0 }}>
        {[[experiments, 'the experiments'], [runs_query, 'the runs']].filter(([query]) => query.error).map(([query, what]) => <Callout key={what} intent={Intent.DANGER} icon="error" title={`Could not load ${what}`} style={{ marginBottom: 12 }}>
          <p><code>{errorMessage(query.error)}</code></p>
          {query.error.response?.status === 404 && <p>The server may be older than the web app: ask your admins to update it.</p>}
          <Button icon="refresh" text="Retry" onClick={() => query.refetch()}/>
        </Callout>)}
        {missing_run && <Callout icon="search" style={{ marginBottom: 12 }} title={elsewhere_query.isError ? `Could not load the run ${state.run}` : `Run ${state.run} isn't in this project`}>
          <p>{elsewhere_query.error ? errorMessage(elsewhere_query.error) : 'It may have been deleted since you got its link.'}</p>
          <Button text="Close" onClick={() => updateRuns({ run: null, compare: null })}/>
        </Callout>}
        <LinkNotice state={state}/>
        <div aria-busy={runs_query.isPlaceholderData} style={{ opacity: runs_query.isPlaceholderData ? 0.6 : 1, transition: 'opacity 150ms' }}>
        <Card compact style={{ padding: 0 }}>
          {(runs.length > 0 || selected.length > 0) && <div className={`qa-table-bar${selected.length > 0 ? ' qa-selection' : ''}`} {...(selected.length > 0 ? { role: 'group', 'aria-label': 'Selected runs' } : {})}>
            {selected.length > 0
              ? <>
                <strong>{selected.length} selected</strong>
                {not_shown.length > 0 && <span className={Classes.TEXT_MUTED}>{not_shown.length} not shown in the table</span>}
                <Button size="small" variant="minimal" icon="cross" text="Clear" title="Untick them all" onClick={() => updateRuns({ selected: [] })}/>
              </>
              : <span className={Classes.TEXT_MUTED}>{runs.length}{runs_query.hasNextPage ? '+' : ''} run{runs.length === 1 ? '' : 's'}</span>}
            {older > 0 && selected.length === 0 && <Button size="small" variant="minimal" icon="history" title="Show the runs of any date" onClick={() => updateRuns({ days: MAX_DAYS }, { replace: false })}
              text={`${older_text(older)} older ${older === 1 ? "isn't" : "aren't"} shown`}/>}
            <span style={{ marginLeft: 'auto', display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {selected_runs.length === 2 && <Tooltip content={<span>Open <strong>{labels[selected_runs[0].id]}</strong> with <strong>{labels[selected_runs[1].id]}</strong>, ticked second, as its reference</span>}>
                <Button icon="comparison" intent={Intent.PRIMARY} text="Compare the 2 selected" onClick={compare_selected}/>
              </Tooltip>}
              {selected.length > 0 && user.is_logged && <Button icon="trash" intent={Intent.DANGER} variant="outlined" text={`Delete ${selected.length}…`} title="Asks you to confirm, with what goes and whose runs they are" onClick={delete_selected}/>}
              <HTMLSelect
                aria-label="Group the runs by"
                value={group_by}
                onChange={e => updateRuns({ group_by: e.target.value })}
                options={[
                  { value: '', label: 'No groups' },
                  ...GROUPINGS.map(({ key, label }) => ({ value: key, label: `Group by ${label}` })),
                  ...varying.map(param => ({ value: param, label: `Group by ${param}` })),
                ]}
              />
              <ColumnsMenu keys={all_metric_keys} shown={metrics} onChange={chosen => choose({ metrics: chosen }, { replace: true })}/>
            </span>
          </div>}
          {/* every row is ticked, and there are more: their ids don't fit in an address */}
          {runs.length > 0 && runs_query.hasNextPage && user.is_logged && runs.every(run => is_selected.has(run.id)) && <div className={Classes.TEXT_MUTED} style={{ padding: '6px 12px', borderBottom: '1px solid var(--qa-border)' }}>
            The {runs_text(runs.length)} loaded are selected, and there are more.
            <Button size="small" variant="minimal" intent={Intent.DANGER} icon="trash" text="Delete every run that matches the filters…" onClick={delete_matching} style={{ marginLeft: 6 }}/>
          </div>}
          {runs.length > 0 && group_by && hasNextPage && <div role="note" style={{ padding: '6px 12px', borderBottom: '1px solid var(--qa-border)' }}>
            <Icon icon="warning-sign" size={12} intent={Intent.WARNING}/> {loads_all
              ? <>Loading every run: the groups' means are over the first {runs.length} for now.</>
              : <><strong>The groups' means are over the {runs.length} runs loaded</strong>, and there are more: they depend on the order. Filter the runs, or scroll to the end of the table.</>}
          </div>}
          {runs_query.isPending && <NonIdealState icon={<Spinner/>} title="Loading the runs…"/>}
          {runs_query.isSuccess && runs.length === 0 && <Empty state={state} experiment={experiment} docs_root={docs_root} user={user} has_runs={has_runs} older={older} metric_keys={Object.keys(available_metrics)}/>}
          {runs.length > 0 && <RunsTable
            runs={runs}
            groups={table_groups}
            is_partial={hasNextPage}
            group_by={group_by}
            labels={labels}
            styles={styles}
            plotted={plotted}
            hidden={state.hidden}
            selected={is_selected}
            open_id={state.run}
            metrics={metrics}
            params={params}
            best={best}
            contenders={contenders}
            available_metrics={available_metrics}
            node={path_parts(experiment).length > 0 && node && node.children.length === 0 ? null : experiment}
            project={project}
            sort={state.sort}
            onSort={key => updateRuns({ sort: state.sort?.key === key ? (state.sort.desc === first_sort(key, available_metrics).desc ? { key, desc: !state.sort.desc } : null) : first_sort(key, available_metrics) })}
            onOpen={open}
            onUser={name => updateRuns({ user: name }, { replace: false })}
            onToggleHidden={id => toggle_in('hidden', id)}
            onToggleSelected={id => toggle_in('selected', id)}
            onSetHidden={ids => updateRuns({ hidden: ids })}
            onSelect={set_selected}
            onClearSelection={() => updateRuns({ selected: [] })}
            onSelectOnly={ids => updateRuns({ selected: ids })}
            onHover={onHover}
            max_height={plottable.length > 0 && !plots_folded ? 'max(340px, 52vh)' : 'max(340px, calc(100vh - 130px))'}
            footer={runs_query.hasNextPage && !runs_query.error && <LoadMore
              onLoadMore={() => !runs_query.isFetchingNextPage && runs_query.fetchNextPage()}
              loading={runs_query.isFetchingNextPage}
              loaded={loaded.length}
              text="More runs"
            />}
          />}
        </Card>
        {plottable.length > 0 && <SectionErrorBoundary title="The plots failed">
          <Suspense fallback={<Card compact style={{ marginTop: 12, height: 80 }}><Spinner size={16}/></Card>}>
            <RunsPlots
              runs={plot_runs}
              plotted={plottable.length}
              total={pool.length}
              groups={plot_groups}
              group_by={group_by}
              folded={plots_folded}
              onFold={setPlotsFolded}
              lines={state.lines}
              onState={changes => updateRuns(changes)}
              options={options}
              setOptions={setOptions}
              preview={preview}
              register={register}
              metrics={metrics_config}
              selected_count={selected.length}
              onClearSelection={() => updateRuns({ selected: [] })}
              onShowAll={() => updateRuns({ hidden: [] })}
            />
          </Suspense>
        </SectionErrorBoundary>}
        </div>
        {scanned && <p className={Classes.TEXT_MUTED} style={{ marginTop: 8, fontSize: 12 }}>
          <Icon icon="info-sign" size={12}/> The filter looked at the {scanned} latest runs. Open an experiment or shorten the time window to search older ones.
        </p>}
        {runs.length > 0 && <p className={Classes.TEXT_MUTED} style={{ marginTop: 8, fontSize: 12 }}>
          Click a run to open it. On the focused row, <kbd className={Classes.KEY}>Space</kbd> selects it and <kbd className={Classes.KEY}>h</kbd> hides it from the plots. <kbd className={Classes.KEY}>Shift</kbd>-click ticks every row since the last one.
          {state.sort && runs_query.hasNextPage && !is_sorted_by_server(state.sort) && <> <strong>This column only orders the {runs.length} runs loaded</strong>: metrics, dates and durations order them all.</>}
        </p>}
      </div>
    </div>

    {open_run && <Suspense fallback={null}>
      <RunPanel
        project={project}
        project_data={project_data}
        run={open_run}
        compare={compare_run}
        runs={runs}
        labels={labels}
        onClose={close}
        onCompare={id => updateRuns({ compare: id })}
      />
    </Suspense>}
    {python !== null && <PythonDialog project={project} experiment={python} state={state} onClose={() => setPython(null)}/>}
    {deleting && <DeleteRunsDialog {...deleting} labels={labels} onDeleted={onDeleted} onClose={() => setDeleting(null)}/>}
  </Page></RunDeletionContext>;
};

export default RunsPage;
