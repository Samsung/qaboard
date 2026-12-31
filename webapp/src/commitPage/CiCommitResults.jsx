import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import styled from "styled-components";

import {
  AnchorButton,
  Button,
  ButtonGroup,
  Classes,
  Card,
  Intent,
  SegmentedControl,
  Tooltip,
} from "@blueprintjs/core";

import { Container, Section, commit_header_height, shows_reference_bar, useLedgerStore } from "../components/layout";
import { SectionErrorBoundary } from "../components/ErrorFallback";
import { MetricsSummary, MetricSelect } from "../metrics/summary/MetricsSummary";
import { CommitWarningMessages, BatchStatusMessages } from "./messages";

import { TableCompare, TableKpi } from "../metrics/tables";
import { ArtifactsView } from "../artifacts/ArtifactsView";
import { OutputCardsList } from "../viewers/OutputCardsList";
import { preloadViewers } from "../viewers/OutputViewer";
import { useComparison } from "../comparison/useComparison";
import { useHasSiteConfig, useSiteConfig, useUser } from "../hooks/server";
import { useRefreshCommit } from "../hooks/commits";
import { useDynamicOptions } from "./useDynamicOptions";


import TuningBanner, { open_tuning_analysis, tuning_result } from "../components/tuning/TuningBanner";
import { UnrelatedReference } from "../matching/UnrelatedReference";
import { explorable } from "../components/tuning/explore";
import { usePrefillLink } from "../components/tuning/LinkPrefill";
import { useViewerControls, controls_changes, controls_defaults, config_visualizations } from "../viewers/controls";
import { with_added_views } from "../viewers/addedViews";
import { started_from_code } from "../viewers/runView";
import { ExportPlugin } from "../plugins/ExportPlugin";
import EmptyLoading from "../components/EmptyLoading";
import { KeepHeight } from "../components/KeepHeight";
import { LegacyExportPlugin } from "../plugins/LegacyExportPlugin";
import { ScriptPlugin } from "../plugins/ScriptPlugin";
import { humanFileSize, file_options as file_options_list, bit_accuracy_url_defaults } from "../viewers/bit_accuracy/utils";
import { useAgents } from "../batches/agents";
import { useBatchSituation } from "../batches/batchSituation";
import { BatchesUnavailable } from "../batches/BatchesUnavailable";
import { reference_branch_of, without_qaboard_yaml } from "../defaults";
import { blob_url, project_web_url } from "../git";
import { SHARED_BATCHES_FILE } from "../components/tuning/availableTests";

import PrivateContent from "../components/authentication/PrivateContent"
import ViewOptionsPanel from "./ViewOptionsPanel";
import { CardWidthButton } from "./CardWidthButton";
import { is_image } from "../viewers/images/utils";
import { RunPane } from "../components/runPane/RunPane";
import { useRunPane } from "../components/runPane/useRunPane";
import { OpensRunsContext, goToRun, openRun, useCurrentRunStore } from "../routing/currentRun";
import { usePageCommands } from "../palette/pageCommands";
import { commit_commands } from "../palette/commitCommands";
import { RunsLayoutContext, is_dense, offered_layouts, resolve_layout, useLayoutWanted } from "../layouts/layout";
import { LayoutSwitch, changeRunsLayout } from "../layouts/LayoutSwitch";
import { useRunKeys } from "../attention/runKeys";
import { SharedConfigurationContext } from "../configurations/ConfigurationsTags";
import { ConfigurationOverview } from "../configurations/ConfigurationOverview";
import { shared_configuration, reference_pairs, changes_in_all_runs } from "../configurations/tokens";
import { useCommitTab } from "../routing/pageTitle";
import { RunOriginsContext, useRunOriginsValue } from "../components/runNames";
import { LocalChangesLettersContext, LocalChangesSharedContext, code_letters, group_local_changes, local_changes_view } from "../components/LocalChanges/localChanges";
import { NoMetricsGuide, SetupGuideCallout } from "./SetupGuide";
import { batch_facts, has_result_metrics } from "../routing/defaultViews";
import { VIEWS, has_view_options, is_metrics_view, metrics_views, results_views } from "../routing/views";
import { default_sort_order } from "../selectors/sorting";
import { LastReferences } from "../comparison/LastReferences";
import { several_shown } from "../comparison/sides";
import { RunsToolbar } from "../attention/RunsToolbar";
import { usePointOfView } from "../pointOfView/PointOfView";
import { usePrefsStore } from "../stores/prefs";
import { CannotShow, ViewLoading, NonIdealState } from "../components/states";
import { HeadingLevel } from "../components/headings";
import { path_segment, url_for_selection, updateSelected } from "../routing/selection";
import { chosen_metrics } from "../metrics/keyMetrics";

// what the runs logged while they ran, all on the same plots: Plotly is only loaded for batches that have some
const SeriesComparison = lazy(() => import("../viewers/SeriesComparison"));
const LocalChangesView = lazy(() => import("../components/LocalChanges/LocalChangesView"));
// The views only some people open (editing batches, Run tests / tuning, Logs, Tuning analysis) load when they're shown:
// the default views don't download them (with yaml, the log viewer...)
const BatchesEditor = lazy(() => import("../components/tuning/BatchesEditor").then(module => ({ default: module.BatchesEditor })));
const TuningForm = lazy(() => import("../components/tuning/forms").then(module => ({ default: module.TuningForm })));
const BatchLogs = lazy(() => import("../components/BatchLogs").then(module => ({ default: module.BatchLogs })));
const TuningAnalysis = lazy(() => import("../components/tuning/TuningAnalysis"));
const SimulationView = lazy(() => import("../simulation/SimulationView").then(module => ({ default: module.SimulationView })));


// Every view of the commit: its title (and maybe a few muted details) on one row above its content
const ViewSectionBox = styled(Section)`
  margin-top: 0;
  margin-bottom: 32px;
`;
// a view that crashes doesn't take the others with it. Its headings are under its title (an h2, under the commit's h1);
// `level` for those of a view without a title
const ViewSection = ({ children, level = 3, ...props }) => <ViewSectionBox {...props}>
  <HeadingLevel level={level}><SectionErrorBoundary>{children}</SectionErrorBoundary></HeadingLevel>
</ViewSectionBox>;
const ViewHeader = styled.div`
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-bottom: 12px;
  h2 {
    font-size: 20px;
    line-height: 28px;
    margin: 0;
  }
  p {
    margin: 0;
  }
`;
// Actions on the view, e.g. Export, go to the right of its title
const ViewActions = styled.div`
  margin-left: auto;
  align-self: center;
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  min-width: 0;
`;
const ViewTitle = ({ title, actions, children }) => <ViewHeader>
  <h2 className={Classes.HEADING}>{title}</h2>
  {children}
  {actions && <ViewActions>{actions}</ViewActions>}
</ViewHeader>;

// The warnings and the batch's status: they take room only when they have something to say
const Messages = styled.div`
  display: flex;
  flex-direction: column;
  gap: 10px;
  /* e.g. the <span/> of messages that have nothing to say: they would add gaps */
  & > :empty {
    display: none;
  }
  &:has(> :not(:empty)) {
    margin-bottom: 24px;
  }
`;

// Below the commit's header
const header_gap = 16;

// When the page opens, its reference and the project's configuration are asked with the commit (earlyLoad.js) and most
// often come just after it. Showing the runs without them first would say they have no reference, then sort them again,
// add messages above them, rename metrics...: the page waits for them, not longer than this. Also for the server's
// configuration, on someone's first visit: it says which buttons there are.
const OPENING_WAIT_MS = 1000;
const useIsOpening = (new_commit, ref_commit, project_data) => {
  // once the page shows results, it doesn't hide them while other results load (components/KeepHeight.jsx)
  const [opened, setOpened] = useState(false);
  const has_site_config = useHasSiteConfig();
  const has_batches = Object.keys(new_commit?.batches ?? {}).length > 0;
  // before it's loaded: what lists of commits know of it already shows
  const has_all = has_site_config && !!project_data.has_config && (!ref_commit || !!ref_commit.is_loaded);
  const waits = !opened && has_batches && !!new_commit.is_loaded && !has_all;
  if (!opened && has_batches && !waits) setOpened(true);
  useEffect(() => {
    if (!waits) return undefined;
    const timer = setTimeout(() => setOpened(true), OPENING_WAIT_MS);
    return () => clearTimeout(timer);
  }, [waits]);
  return waits;
};

// While the commit loads: as high as the window, so that the footer isn't pushed away by the results
const CommitLoading = () => <div style={{ minHeight: '100vh' }}><ViewLoading label="Loading the commit's results"/></div>;

// The metrics views, switched from the title of the Metrics view
const metrics_view_options = metrics_views.map(view => ({ value: view, label: VIEWS[view].short ?? VIEWS[view].label, title: VIEWS[view].title }));


const CiCommitResults = () => {
  const comparison = useComparison();
  const {
    project, selected, project_data, git, config, metrics, selected_metrics: selected_metrics_keys,
    new_commit, ref_commit, new_batch, ref_batch, selected_views, selected_batch_new, selected_batch_ref,
  } = comparison;
  const { query, new_project, ref_project, new_commit_id, ref_commit_id, filter_batch_new, filter_batch_ref } = selected;
  const { available_metrics } = metrics;
  const { docs_root } = useSiteConfig();
  const { has_agents } = useAgents(project);
  // whether batches can start from here at all: said first, where the form isn't shown
  const batch_situation = useBatchSituation(project, { commit: new_commit });
  const user = useUser();
  const refreshCommit = useRefreshCommit();
  const setMetricsView = usePrefsStore(state => state.setMetricsView);

  // the tab's title and icon: what the page shows, and the status of its runs
  const page_title = useCommitTab();
  // ?prefill=: a link that fills Run tests / tuning (components/tuning/prefill_link.js)
  usePrefillLink(project, query.prefill);

  const [controls, setControls] = useViewerControls(config);
  // the project's visualizations and those people added from the View options (viewers/addedViews.js)
  const views_config = with_added_views(config, controls.added);
  // Registrations are reset when the commit or batch changes, or when the visualizations change.
  // Which visualizations have files is reset when the filter changes (but we keep registrations for performance).
  const visualizations_key = JSON.stringify(config_visualizations(views_config.outputs));
  const dynamic = useDynamicOptions({
    config: views_config,
    reset_key: `${new_commit?.id}|${selected_batch_new}|${visualizations_key}`,
    files_key: filter_batch_new,
  });
  // How Visualizations shows the runs: cards, a contact sheet, tiles or rows
  const runs_layouts = { has_images: config_visualizations(views_config.outputs).some(is_image), by_parameters: query.by_parameters === '1' };
  const runs_layout = resolve_layout(useLayoutWanted(query.layout), runs_layouts);
  // Docked on the right: the view options, open or collapsed, and the run opened from a table, a tile or a row
  const { opens: opens_runs, run: open_run, layout: run_pane_layout, options: view_options } = useRunPane({ comparison, runs_layout });
  const setViewOptionsExpanded = view_options.setExpanded;
  // j and k: the next and previous run
  const expanded_references = useLedgerStore(state => state.expanded);
  const header_height = commit_header_height({ selected_views, references: comparison.references, expanded: expanded_references });
  const shows_cards = selected_views.some(view => view === 'visualizations' || view === 'output-files');
  useRunKeys({ enabled: shows_cards || opens_runs !== null, cards: shows_cards && opens_runs === null, top: header_height });
  // a section of the view options to open and bring into view: { id }, a new object each time
  const [reveal_section, setRevealSection] = useState(null);

  // The output files' options, in the URL like their filter (see OutputCardsList)
  const file_options = Object.fromEntries(file_options_list.map(({ name }) => [name, query[name] === 'true']));
  const has_file_options = Object.values(file_options).some(Boolean);
  const saveFileOptions = changes => updateSelected(changes, { replace: true, defaults: bit_accuracy_url_defaults });
  const toggleFileOption = name => () => saveFileOptions({ [name]: !file_options[name] });
  const showFileOptions = () => {
    setViewOptionsExpanded(true);
    setRevealSection({ id: 'files' });
  };

  const toggle = name => () => setControls({ ...controls, [name]: !controls[name] });
  // e.g. how image viewers compare images, set from any of them
  const updateControls = changes => setControls(controls => ({ ...controls, ...changes }));
  // Visualizations are shown unless hidden by default
  const is_shown = name => controls.show?.[name] ?? !visualizations.find(v => v.name === name)?.default_hidden;
  const toggle_show = name => () => setControls({ ...controls, show: { ...controls.show, [name]: !is_shown(name) } });
  const updateDynamicOption = (name, value) => setControls({
    ...controls,
    dynamic_options: { ...controls.dynamic_options, [name]: [value] },
  });
  const resetDynamicOption = name => setControls({
    ...controls,
    dynamic_options: { ...controls.dynamic_options, [name]: undefined },
  });
  // What users changed, e.g. visualizations shown or dynamic options, can be reset to the project's defaults
  const has_controls_changes = Object.keys(controls_changes(controls, controls_defaults(config, ''))).length > 0 || has_file_options;
  const resetControls = () => {
    setControls(controls_defaults(config, ''));
    saveFileOptions(Object.fromEntries(file_options_list.map(({ name }) => [name, false])));
  };
  // Dynamic options are synced across output cards unless users unlink them
  const toggleDynamicOptionSync = name => {
    const sync = controls.dynamic_options_sync?.[name] === false;
    setControls({ ...controls, dynamic_options_sync: { ...controls.dynamic_options_sync, [name]: sync ? undefined : false } });
  };

  // The metrics shown in tables
  const metricTableSelect = <MetricSelect
    available_metrics={available_metrics}
    used_metrics={new_batch.used_metrics}
    selected={selected_metrics_keys}
    onChange={keys => updateSelected({ selected_metrics: keys }, { defaults: { selected_metrics: chosen_metrics(metrics) } })}
  />;

  const point_of_view = usePointOfView(comparison);
  const warning_messages = <CommitWarningMessages project={new_project} commit={new_commit} />;
  const config_outputs = views_config.outputs || {};
  const controls_extra = config_outputs.controls || []
  const visualizations = config_visualizations(config_outputs);
  // Runs started from code (qaboard.start_run()) show the series they logged without any visualization in qaboard.yaml
  const has_logged_runs = new_batch.filtered.outputs.some(id => started_from_code(new_batch.outputs[id]));
  const has_cards = visualizations.length > 0 || has_logged_runs;
  const show_ref_navbar = shows_reference_bar(selected_views)
  const is_opening = useIsOpening(new_commit, show_ref_navbar ? ref_commit : undefined, project_data);
  const shows_visualizations = selected_views.includes('visualizations');
  useEffect(() => {
    if (shows_visualizations) preloadViewers(JSON.parse(visualizations_key));
  }, [shows_visualizations, visualizations_key]);
  // TODO: migrate the availble-tests-files to DB
  const available_tests_files = { gr: SHARED_BATCHES_FILE, usr: user.user_name ?? null };
  // the batch files of the commit, on the git server
  const repo_file_url = (git?.web_url || git?.path_with_namespace) && new_commit?.id
    ? path => blob_url(project_data, new_commit.id, path)
    : undefined;
  const export_plugin = <ExportPlugin
    project={new_project}
    ref_project={ref_project}
    config={config}
    new_commit_id={new_commit?.id ?? new_commit_id}
    ref_commit_id={ref_commit?.id ?? ref_commit_id}
    selected_batch_new={selected_batch_new}
    selected_batch_ref={selected_batch_ref}
    filter_batch_new={filter_batch_new}
    filter_batch_ref={filter_batch_ref}
    batch_dir_url={new_batch.batch_dir_url}
    new_batch={new_batch}
    ref_batch={ref_batch}
    labels={comparison.labels}
    nb_references={comparison.references?.length ?? 1}
  />;
  // the previous export, while people move to the new one
  const legacy_export_plugin = <LegacyExportPlugin
    project={new_project}
    ref_project={ref_project}
    config={config}
    new_commit_id={new_commit?.id ?? new_commit_id}
    ref_commit_id={ref_commit?.id ?? ref_commit_id}
    selected_batch_new={selected_batch_new}
    selected_batch_ref={selected_batch_ref}
    filter_batch_new={filter_batch_new}
    filter_batch_ref={filter_batch_ref}
    batch_dir_url={new_batch.batch_dir_url}
  />;
  const output_cards_props = {
    project: new_project,
    config: views_config,
    metrics,
    new_commit,
    new_batch,
    ref_batch,
    controls,
    onControlsChange: updateControls,
    onRegisterOutputOptions: dynamic.register,
    onToggleDynamicOptionSync: toggleDynamicOptionSync,
    // what viewers call the new and reference results, e.g. their milestones' names
    labels: comparison.labels,
    sections: comparison.grouping?.sections,
    attention: comparison.attention,
  };
  // the tables' columns: [new, reference]
  const { new: label_new, reference: label_ref } = comparison.labels;
  const table_labels = useMemo(() => [label_new, label_ref], [label_new, label_ref]);
  // With several references shown, the Summary and the Table have them all: the Diff says it compares two
  const shown_metrics_views = useMemo(() => several_shown(comparison.sides)
    ? metrics_view_options.map(option => option.value === 'summary' ? { ...option, title: 'Each metric over all the runs, for every result shown' }
      : option.value === 'metrics-diff' ? { ...option, label: `Diff (${label_new} − ${label_ref})` }
      : { ...option, title: "Each run's metrics, for every result shown" })
    : metrics_view_options, [comparison.sides, label_new, label_ref]);
  // What the runs shown share is hidden in each run: it updates as users filter runs.
  // shared_configuration and changes_in_all_runs return the same objects when they don't change, so cards don't re-render
  const shared_settings = shared_configuration(new_batch.filtered.outputs.map(id => new_batch.outputs[id]));
  const all_runs_changes = changes_in_all_runs(reference_pairs(new_batch));
  const shared = useMemo(
    () => shared_settings && { ...shared_settings, changes_in_all_runs: all_runs_changes },
    [shared_settings, all_runs_changes],
  );
  // Runs' names start with their batch and database when the runs shown come from several
  const shown_outputs = new_batch.filtered.outputs.map(id => new_batch.outputs[id]);
  const run_origins = useRunOriginsValue(shown_outputs);
  // the local changes all the runs shown share, if any: the batch's callout says it, the runs' tags don't repeat it
  const local_changes = group_local_changes(shown_outputs);
  const code_versions = code_letters(local_changes);
  // ...only when the callout shows (BatchStatusMessages below): otherwise nothing would say it
  const shows_batch_messages = !!new_commit && !selected_views.includes('test-lists') && !selected_views.includes('simulation') && !selected_views.includes(local_changes_view) && new_batch?.batch_dir_url !== undefined;
  const docs_link = <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/visualizations`}>Read the docs</a>;

  // Until the commit loads, if it doesn't exist, or if it has no results yet, views of its results would look empty
  const has_batches = Object.keys(new_commit?.batches ?? {}).length > 0;
  let commit_state = null;
  let hidden_views = [];
  const ci_docs_link = <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/ci-integration`} style={{ whiteSpace: 'nowrap' }}>Set up your CI</a>;
  if (is_opening) {
    hidden_views = [...results_views, 'artifacts'];
    commit_state = <CommitLoading/>;
  } else if (!!new_commit && !has_batches) {
    // Without a commit id, we show the latest commit with results on the reference branch: there may be none yet
    const no_commit_with_results = !new_commit_id && !!new_commit.error?.startsWith('404');
    const reference_branch = reference_branch_of(project_data, null);
    if (no_commit_with_results) {
      hidden_views = [...results_views, 'artifacts'];
      commit_state = <NonIdealState
        icon="inbox"
        title={reference_branch ? <>No commit with results on <code>{reference_branch}</code> yet</> : "No commit with results yet"}
        description={without_qaboard_yaml(project_data)
          ? <p>Runs started from code (<code>qaboard.start_run()</code>) or sent with <code>qa upload</code> appear here. Open the
             project's commits to see those on other branches. <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/log-from-code`}>Log from your code</a></p>
          : <p>Results appear once <code>qa batch</code> runs in your CI. {ci_docs_link}</p>}
      />;
    } else if (new_commit.error) {
      hidden_views = [...results_views, 'artifacts'];
      // e.g. "404 Sorry, we could not find...": a 4xx won't change if we retry
      commit_state = <CannotShow
        error={new_commit.error}
        refetch={() => refreshCommit(new_project, new_commit.id ?? null)}
        kind="commit"
        name={(new_commit.id ?? new_commit_id) ? String(new_commit.id ?? new_commit_id).slice(0, 8) : undefined}
        hint="Check the commit id, or whether its runs belong to another project."
        ask="the project's owners"
        list={{ to: `/${path_segment(new_project)}/commits`, text: 'All commits' }}
      />;
    } else if (!new_commit.is_loaded) {
      hidden_views = [...results_views, 'artifacts'];
      commit_state = <CommitLoading/>;
    } else {
      hidden_views = results_views;
      // it had runs: people deleted its batches, often to run tests on it again
      const batches_deleted = !!new_commit.latest_output_datetime;
      commit_state = <NonIdealState
        icon="inbox"
        title={batches_deleted ? "This commit's batches were deleted" : "No results for this commit yet"}
        description={batches_deleted
          ? <p>Run tests on it again, or wait for <code>qa batch</code> to run on it in your CI.</p>
          : <p>
              Results appear once <code>qa batch</code> runs on this commit, usually in your CI.{" "}
              {ci_docs_link}
            </p>}
        action={<Button icon="play" text="Run tests on this commit" onClick={() => updateSelected({ selected_views: 'tuning' })}/>}
      />;
    }
  }
  // the views shown on the page
  const views = selected_views.filter(view => !hidden_views.includes(view));
  const shows_runs = ['visualizations', 'output-files', 'metrics-diff', 'metrics-table'].some(view => views.includes(view));
  const shows_state = selected_views.some(view => hidden_views.includes(view));
  const storage = new_batch.filtered.outputs
    .map(id => new_batch.outputs[id]?.data?.storage ?? 0)
    .reduce((running_total, storage) => running_total + storage, 0);
  const nb_runs = new_batch.filtered.outputs.length;
  // the runs shown, from a script: the same selection as the export
  const script_plugin = <ScriptPlugin
    project={new_project}
    commit_id={new_commit?.id ?? new_commit_id}
    batch={selected_batch_new}
    filter={filter_batch_new}
    ref_project={ref_project}
    ref_commit_id={ref_commit?.id ?? ref_commit_id}
    batch_ref={selected_batch_ref}
    filter_ref={filter_batch_ref}
  />;
  const runs_actions = <>{export_plugin}{legacy_export_plugin}{script_plugin}</>;
  // with a width in qaboard.yaml, cards are side by side: users can see them as wide as the page
  const configured_width = views_config.outputs?.style?.width;
  // The metrics view shown, if any: Summary, each run's values or their changes (one entry of the sidebar)
  const metrics_view = views.find(is_metrics_view);
  const showMetricsView = view => {
    setMetricsView(view);
    updateSelected({ selected_views: selected_views.map(v => is_metrics_view(v) ? view : v) }, { defaults: { selected_views: comparison.default_views } });
  };
  // What the runs say: whether they have metrics about their results, not only how long they took
  const facts = batch_facts({ config_outputs: views_config.outputs, outputs: new_batch.outputs });
  const has_result_metrics_ = has_result_metrics(new_batch.used_metrics);
  // the runs shown, for the script that adds metrics to them
  const runs_selection = {
    project: new_project, commit_id: new_commit?.id ?? new_commit_id, batch: selected_batch_new, filter: filter_batch_new,
    ref_project, ref_commit_id: ref_commit?.id ?? ref_commit_id, batch_ref: selected_batch_ref, filter_ref: filter_batch_ref,
  };
  const metrics_docs = <Tooltip content="How to return, declare and choose the metrics shown" placement="top" openOnTargetFocus={false}>
    <AnchorButton variant="minimal" icon="manual" text="Docs" href={`${docs_root}docs/user-guide/metrics`} target="_blank" rel="noopener noreferrer"/>
  </Tooltip>;
  const metrics_actions = <>{metrics_docs}{runs_actions}</>;
  // The tables sort runs like the other views, and keep their header under the page's fixed headers
  const sort_runs = ({ by, order }) => updateSelected({
    sort_by: by === comparison.sorting?.default_by ? undefined : by,
    sort_order: order === default_sort_order(by, available_metrics) ? undefined : order,
  }, { replace: true });
  // a tuning batch's runs: one card per run, or one per test with sliders for the parameters
  const by_parameters_switch = explorable(new_batch) && <SegmentedControl
    size="small"
    value={query.by_parameters === '1' ? 'parameters' : 'runs'}
    onValueChange={value => updateSelected({ by_parameters: value === 'parameters' ? '1' : undefined }, { replace: true })}
    options={[{ value: 'runs', label: 'Each run' }, { value: 'parameters', label: 'By parameters' }]}
    data-testid="by-parameters-switch"
  />;
  // Ctrl+K: what this page can do
  const shows_options = !!new_commit && has_batches && views.some(has_view_options);
  const default_views = { selected_views: comparison.default_views };
  usePageCommands(() => commit_commands({
    selected_views, new_batch, attention: comparison.attention, sections: comparison.grouping?.sections,
    has_results: has_batches,
    has_local_changes: local_changes.groups.length > 0,
    current_run: useCurrentRunStore.getState().run,
    filter: filter_batch_new,
    layouts: views.includes('visualizations') && has_cards ? offered_layouts(runs_layouts) : [],
    layout: runs_layout,
    view_url: view => {
      const { pathname, search } = url_for_selection({ selected_views: view }, window.location, default_views);
      return search ? `${pathname}?${search}` : pathname;
    },
    goToView: view => {
      if (is_metrics_view(view)) setMetricsView(view);
      updateSelected({ selected_views: view }, { defaults: default_views });
    },
    // By parameters has a card per test, not per run
    goToRun: opens_runs ? openRun : shows_cards && !(views.includes('visualizations') && query.by_parameters === '1') ? goToRun : null,
    setFilter: value => updateSelected({ filter_batch_new: value }),
    setLayout: value => changeRunsLayout(value, header_height),
    toggleOptions: shows_options ? () => setViewOptionsExpanded(!view_options.expanded) : undefined,
  }));
  const table_props = { sorting: comparison.sorting, onSort: sort_runs, stickyTop: header_height };
  // the results compared: when they change, the page keeps its height until they're loaded (components/KeepHeight.jsx)
  const results_shown = JSON.stringify([new_project, new_commit_id, selected_batch_new, ref_project, ref_commit_id, selected_batch_ref]);
  const results_loaded = !!new_commit?.is_loaded && (!ref_commit || !!ref_commit.is_loaded);

  return (
    <SharedConfigurationContext value={shared}>
    <RunOriginsContext value={run_origins}>
    <LocalChangesSharedContext value={shows_batch_messages ? local_changes.shared : null}>
    <LocalChangesLettersContext value={code_versions}>
    <OpensRunsContext value={opens_runs}>
    <RunsLayoutContext value={runs_layout}>
    {/* --qa-sticky-top: what stays at the top of run cards (e.g. the logged media's timeline) stays under the header */}
    <Container style={{ marginTop: 0, paddingTop: header_height + header_gap, '--qa-sticky-top': `${header_height}px` }}>
      {/* the page's h1, for screen readers: the header above shows the commit in rows of pickers */}
      <h1 className="qa-sr-only">{page_title}</h1>

      {(!new_commit || !ref_commit) && show_ref_navbar && <Messages>
        {warning_messages}
      </Messages>}

      {/* Showing other results (a milestone, another commit...) keeps people's place on the page while they load */}
      <KeepHeight id={results_shown} settled={results_loaded} anchors="[data-output-id]" top={header_height}>
      {(!!new_commit) && (
          <>
            {!is_opening && <Messages key="filters">
              {show_ref_navbar && <LastReferences/>}
              {warning_messages}
              {/* the selected batch's runs are unrelated to editing batch definitions, and would push the editor down */}
              {!selected_views.includes('test-lists') && !selected_views.includes('simulation') && <BatchStatusMessages project={new_project} commit={new_commit} batch={new_batch} ref_batch={ref_batch} filter={filter_batch_new} local_changes={local_changes} shows_code={!selected_views.includes(local_changes_view)} point_of_view={shows_runs || metrics_view ? point_of_view : null} />}
              {(shows_runs || metrics_view) && <UnrelatedReference/>}
              {shows_runs && <ConfigurationOverview new_batch={new_batch} />}
              {/* a batch that tried several parameters: the best, and the analysis compares them */}
              {(shows_runs || views.includes('summary')) && !views.includes('tuning-analysis') && <TuningBanner batch={new_batch} metrics={selected_metrics_keys} available_metrics={available_metrics}/>}
            </Messages>}

            {shows_state && <ViewSection level={2}>{commit_state}</ViewSection>}

            {/* One boundary for the views loaded on demand, that stays while users go from one to the other: the view
                they leave shows until the next one's code is there. A boundary per view would show its placeholder
                at each change, and React keeps a placeholder for 300 ms at least, even when the code takes 30. */}
            <Suspense fallback={<EmptyLoading/>}>
            {/* Summary, each run's values, their changes: one view, switched from its title */}
            {metrics_view && <ViewSection>
              <ViewTitle title="Metrics" actions={metrics_actions}>
                <SegmentedControl
                  size="small"
                  value={metrics_view}
                  onValueChange={showMetricsView}
                  options={shown_metrics_views}
                  aria-label="Metrics view"
                />
                {metrics_view !== 'summary' && <RunsToolbar/>}
              </ViewTitle>
              {!has_result_metrics_ && facts.ready && <Card style={{ marginBottom: 16 }}>
                <NoMetricsGuide runs={runs_selection} has_visualizations={has_cards} has_compute_time={new_batch.used_metrics?.has('compute_time')}/>
              </Card>}
              {metrics_view === 'summary' && (has_result_metrics_ || !facts.ready) && <Card>
                <MetricsSummary
                  project={new_project}
                  project_data={project_data}
                  metrics={metrics}
                  available_metrics={available_metrics}
                  new_batch={new_batch}
                  ref_batch={ref_batch}
                  labels={comparison.labels}
                  sides={comparison.sides}
                  counts_all={controls.summary_runs === 'all'}
                  onCountsAll={all => updateControls({ summary_runs: all ? 'all' : undefined })}
                  count_failed={controls.summary_failed}
                  onCountFailed={count => updateControls({ summary_failed: count === (metrics?.count_failed_runs === true) ? undefined : count })}
                  aggregation={controls.summary_aggregation}
                  onAggregation={aggregation => updateControls({ summary_aggregation: aggregation })}
                  unrelated_reference={comparison.unrelated_reference}
                  // (the message above the results has the same button)
                  onCompareSets={tuning_result(new_batch, selected_metrics_keys, available_metrics) ? undefined : open_tuning_analysis}
                />
              </Card>}
              {/* what the runs logged while they ran (qaboard.start_run()): all the runs on the same plots */}
              {metrics_view === 'summary' && has_logged_runs && <Suspense fallback={null}>
                <SeriesComparison project={new_project} new_batch={new_batch} ref_batch={ref_batch} controls={controls} onControlsChange={updateControls} labels={comparison.labels}/>
              </Suspense>}
              {metrics_view === 'metrics-table' && <Card>
                <TableKpi
                  new_batch={new_batch}
                  ref_batch={ref_batch}
                  metrics={selected_metrics_keys}
                  available_metrics={available_metrics}
                  input={metricTableSelect}
                  labels={table_labels}
                  hide_reference={!!controls.hide_reference}
                  {...table_props}
                />
              </Card>}
              {metrics_view === 'metrics-diff' && <Card>
                <TableCompare
                  new_batch={new_batch}
                  ref_batch={ref_batch}
                  metrics={selected_metrics_keys}
                  available_metrics={available_metrics}
                  input={metricTableSelect}
                  labels={table_labels}
                  {...table_props}
                />
              </Card>}
            </ViewSection>}

            {views.includes('artifacts') && <ViewSection>
              <ViewTitle title={VIEWS.artifacts.label}/>
              <Card>
                <ArtifactsView
                  project={new_project}
                  ref_project={ref_project}
                  config={config}
                  new_commit={new_commit}
                  ref_commit={ref_commit}
                />
              </Card>
             </ViewSection>}

            {views.includes(local_changes_view) && <ViewSection>
              <ViewTitle title={VIEWS[local_changes_view].label}/>
              <Card>
                  <LocalChangesView groups={local_changes} ref_batch={ref_batch}/>
              </Card>
            </ViewSection>}

            {views.includes('test-lists') && <ViewSection style={{ width: 'auto', minWidth: 0 }}>
              <ViewTitle title={VIEWS['test-lists'].label}/>
              <PrivateContent enabled={true}>
                  <BatchesEditor
                    project={project}
                    git={git}
                    web_url={(git?.web_url || git?.path_with_namespace) ? project_web_url(project_data) : undefined}
                    commit={new_commit}
                    config={config}
                    available_tests_files={available_tests_files}
                    docs_root={docs_root}
                  />
              </PrivateContent>
            </ViewSection>}

            {views.includes('tuning') && <ViewSection>
              <ViewTitle title={VIEWS.tuning.heading}/>
              {/* an agent of the project runs batches from its own copy of the repository: no artifacts needed */}
              {/* One reason at a time, the most fundamental first: when nothing can run batches (no runner, no agent),
                  artifacts wouldn't help, and an agent doesn't need them. The callout says they're needed for runs
                  the server starts. */}
              {Object.keys(config.artifacts || {}).length === 0 && !has_agents
                ? batch_situation?.blocked
                  ? <BatchesUnavailable situation={batch_situation} project={project} style={{ marginBottom: 16, maxWidth: 900 }} note={<>
                      Runs the server starts re-run the commit's saved build: declare which files to save
                      as <code>artifacts</code> in <em>qaboard.yaml</em>. An agent doesn't need them: it runs batches from its own checkout.{' '}
                      <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/storage/artifacts`}>Artifacts</a>
                    </>}/>
                  : <NonIdealState
                      icon="heatmap"
                      title="Running tests from the web app needs build artifacts"
                      description={<p>
                        QA-Board re-runs your code from the commit's saved build: declare which files to save as <code>artifacts</code> in <em>qaboard.yaml</em>.<br/>
                        <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/storage/artifacts`}>Learn how to declare artifacts</a> and <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/tuning-from-the-webapp`}>run tests from the web app</a>.
                      </p>}
                    />
                : <Card>
                  <PrivateContent enabled={true}>
                      <TuningForm
                      project={project}
                      git={git}
                      config={config}
                      metrics={metrics}
                      commit={new_commit}
                      available_tests_files={available_tests_files}
                      repo_file_url={repo_file_url}
                      web_url={(git?.web_url || git?.path_with_namespace) ? project_web_url(project_data) : undefined}
                      />
                  </PrivateContent>
                </Card>}
            </ViewSection>}

            {views.includes('simulation') && <ViewSection style={{ width: 'auto', minWidth: 0 }}>
              <PrivateContent>
                <SimulationView
                  project={new_project}
                  commit={new_commit}
                  config={views_config}
                  metrics={metrics}
                  controls={controls}
                  onControlsChange={updateControls}
                  header_height={header_height}
                />
              </PrivateContent>
            </ViewSection>}

            {/* as wide as the page, not as its widest log line or run configuration */}
            {views.includes('logs') && <ViewSection style={{ width: 'auto', minWidth: 0 }}>
                <ViewTitle title={VIEWS.logs.label}><RunsToolbar/></ViewTitle>
                  <BatchLogs
                    project={new_project}
                    commit={new_commit}
                    batch={new_batch}
                    ref_batch={ref_batch}
                    available_tests_files={available_tests_files}
                    repo_file_url={repo_file_url}
                    batch_label={new_batch.label}
                  />
             </ViewSection>}

            {views.includes('visualizations') && <ViewSection>
              <ViewTitle title={VIEWS.visualizations.label} actions={has_cards ? <>{by_parameters_switch}<LayoutSwitch layouts={offered_layouts(runs_layouts)} layout={runs_layout} top={header_height}/>{runs_actions}{configured_width && !is_dense(runs_layout) && <CardWidthButton project={new_project} width={configured_width} top={header_height}/>}</> : script_plugin}>
                {has_cards && <RunsToolbar groups={query.by_parameters !== '1'}/>}
              </ViewTitle>
              {!has_cards
                ? <NonIdealState
                    icon="heatmap"
                    title="No visualizations for these runs"
                    description={<p>
                      These runs have no files declared as visualizations and logged no series.
                      Add one from the runs' files, or declare them in <em>qaboard.yaml</em>. {docs_link}
                    </p>}
                    action={<ButtonGroup>
                      <Button icon="add" intent={Intent.PRIMARY} text="Add a visualization" onClick={() => { setViewOptionsExpanded(true); setRevealSection({ id: 'visualizations' }); }}/>
                      <Button icon="folder-open" text={VIEWS['output-files'].label} onClick={() => updateSelected({ selected_views: 'output-files' })}/>
                      <Button icon="console" text="Logs" onClick={() => updateSelected({ selected_views: 'logs' })}/>
                      <Button icon="th" text="Metrics" onClick={() => updateSelected({ selected_views: 'metrics-table' })}/>
                    </ButtonGroup>}
                  />
                : <OutputCardsList {...output_cards_props} top={header_height}/>}
            </ViewSection>}

            {views.includes('output-files') && <ViewSection>
                <ViewTitle title={VIEWS['output-files'].label} actions={runs_actions}>
                  <p className={Classes.TEXT_MUTED}>Storage used by the {nb_runs} run{nb_runs === 1 ? '' : 's'} shown: {humanFileSize(storage, true)}</p>
                  <RunsToolbar groups/>
                </ViewTitle>
                {!facts.has_visualizations && !has_result_metrics_ && facts.ready && <div style={{ marginBottom: 16 }}><SetupGuideCallout project={new_project}/></div>}
                <OutputCardsList type='bit_accuracy' {...output_cards_props} top={header_height} onShowFileOptions={showFileOptions}/>
             </ViewSection>}

            {views.includes('tuning-analysis') && <ViewSection>
              <ViewTitle title={VIEWS['tuning-analysis'].label}/>
              <Card>
                  <TuningAnalysis
                    project={new_project}
                    commit={new_commit}
                    commit_id={new_commit?.id}
                    available_metrics={available_metrics}
                    selected_metrics={selected_metrics_keys}
                    batch={new_batch}
                  />
              </Card>
             </ViewSection>}
            </Suspense>

          </>
        )}
      </KeepHeight>

      {open_run && <RunPane
        run={open_run}
        layout={run_pane_layout}
        top={header_height}
        reference={label_ref}
        selected_views={selected_views}
        {...output_cards_props}
      />}

      {/* Only the views of the runs' results have view options: elsewhere (editing batches, the tuning form...) they would
          only take room. Without results, there is nothing to change either. */}
      {shows_options && (
        <ViewOptionsPanel
          project={new_project}
          top={header_height}
          controls={controls}
          visualizations={visualizations}
          controls_extra={controls_extra}
          // the run opened from a table shows its visualizations
          selected_views={open_run ? [...selected_views, 'visualizations'] : selected_views}
          new_batch={new_batch}
          onToggle={toggle}
          onUpdateControls={updateControls}
          onToggleShow={toggle_show}
          dynamic_options={dynamic.dynamic_options}
          onUpdateDynamicOption={updateDynamicOption}
          onResetDynamicOption={resetDynamicOption}
          has_changes={has_controls_changes}
          onResetControls={resetControls}
          docs_root={docs_root}
          onToggleDynamicOptionSync={toggleDynamicOptionSync}
          visualizations_with_files={dynamic.visualizations_with_files}
          automatic_views={dynamic.automatic_views}
          {...view_options}
          revealSection={reveal_section}
          file_options={file_options}
          onToggleFileOption={toggleFileOption}
        />
      )}
    </Container>
    </RunsLayoutContext>
    </OpensRunsContext>
    </LocalChangesLettersContext>
    </LocalChangesSharedContext>
    </RunOriginsContext>
    </SharedConfigurationContext>
  );
}

export default CiCommitResults;
