import classNames from "classnames";
import { shallow } from "zustand/shallow";
import { Fragment, memo, useContext, useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { is_running, why_failed } from "../runs/runStatus";
import { useInView } from 'react-intersection-observer'
import { keepPreviousData, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";

import styled from "styled-components";
import {
  Classes,
  Intent,
  Card,
  Tag,
  Tooltip,
  Button,
} from "@blueprintjs/core";

import { PutAwayContext } from "./putAway";
import { OutputViewer } from "./OutputViewer";
import { LoadingRoom } from "./loadingRoom";
import DynamicOptionControl from "../components/DynamicOptionControl";
import { KeepHeight } from "../components/KeepHeight";
import { config_visualizations } from "./controls";
import { is_visualization_shown, run_shown, with_run_files } from "./runView";
import { useEventFiles } from "./useEventFiles";
import { view_options_of } from "./viewOptions";
import { order_views } from "./viewOrder";
import { added_view, suggest_views } from "./addedViews";
import { MetricsTags } from "../metrics/MetricTag";
import { card_metric_keys } from "../metrics/metricFormat";
import { metric_info } from "../metrics/metricDefinitions";
import { is_number } from "../utils/types";
import { is_test_report } from "./fileTypes";
import { OutputActions, OutputTags, RunBadges, style_skeleton } from '../components/tags'
import { StatusTag } from '../components/StatusTag'
import { RunName } from '../components/runNames'
import { is_pipeline, runName } from '../utils/runName'
import { PipelineSteps } from '../components/PipelineSteps'
import { ReferenceMatchTag } from '../matching/ReferenceMatchTag'
import { useCardsFullWidth, useVisualizationsOrder } from '../stores/prefs'
import { InStripContext, RunsLayoutContext, sheet_height_css, useContactSheet } from '../layouts/layout'
import { run_metrics } from '../layouts/metrics'
import { RunMetrics } from '../layouts/parts'
import strip from '../layouts/layouts.module.css'

import { updateSelected } from "../routing/selection";
import { useReferencesTogether, useSides } from "../comparison/useComparison";
import { several_shown } from "../comparison/sides";
import { RunComparison } from "../comparison/RunComparison";
import { track } from "../telemetry/analytics";
import { errorMessage } from "../api/http";
import { invalidateOutputFiles, manifestQuery, manifest_url } from "../api/queries";
import { at_most } from "../utils/atMost";
import { is_same_data } from "../utils/sameData";
import { is_image } from "./images/utils"
import {
  compute_options,
  generateViewPaths,
  optionLabel,
  resolveOptionValue,
} from "../utils/dynamicOptions"
import { option_changes } from "../utils/optionChanges";
import { Heading, HeadingLevel } from "../components/headings";
import { Reason } from "../attention/Reason";
import { useIsCurrentRun } from "../routing/currentRun";
import { ref as run_ref } from "../publicIds";
import { compared_run } from "../utils/annotationsChange";



const empty_manifest = {};
const no_options = {};
// The references shown together with the one compared: none with one reference, or one at a time (useComparison().together)
const no_others = [];
// like before, outputs whose manifest can't be fetched are shown without files
const manifest_of = query => query.data ?? (query.isError ? empty_manifest : undefined);
// TanStack Query keeps the same array while the manifests are the same
const manifests_of = queries => queries.map(manifest_of);
// The runs of the references shown together that match a run, and where their manifests are. References can share
// runs, e.g. a reference and its copy with another filter: we ask for each manifest once.
const matching_runs = (together, output_new) => {
  const runs = together.map(reference => reference.match(output_new));
  const urls = [...new Set(runs.filter(run => !!run?.output_dir_url).map(run => manifest_url(run)))];
  return { runs, urls };
};


const SlimCard = styled(Card)`
  overflow: "auto";
`;

// Long paths are cut, the tags after them stay on the line
const run_path_style = {
  display: 'inline-block',
  maxWidth: '100%',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  verticalAlign: 'bottom',
};

// The run's name and tags, its actions at the right; under them, a line of facts
const CardHeader = styled.div`
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 6px;
  .output-card-title {
    flex: 1 1 auto;
    min-width: 0;
    margin-bottom: 0;
  }
  .output-actions {
    flex: none;
    display: flex;
    align-items: center;
  }
`;

// like the batch Summary's "Logged series" (SeriesComparison.jsx)
const automatic_heading_style = { margin: "14px 0 4px", fontSize: 14 };

// The metrics junit_metrics() gives a report (qaboard/junit.py): in the group "Tests", or "Tests/<report>"
const is_tests_metric = info => !!info?.group && (info.group === 'Tests' || info.group.startsWith('Tests/'));

// How long the run took, its storage, its memory... are in its menu (…), not here: which one matters depends on who looks
const OutputHeader = ({ project, commit, output, output_ref, type, manifests, style, prefix, viewable, in_pane }) => {
  const has_badges = (output.params?.badges ?? []).length > 0
  // the sheet's names are in a narrow column
  const keep_end = useContext(RunsLayoutContext) === 'sheet';
  // without the name, its tags aren't a heading
  const [Title, title_props] = in_pane ? ['div', {}] : [Heading, { look: 5 }];
  return <>
    <CardHeader>
      <Title {...title_props} className="output-card-title" style={style}>
        {prefix}
        {!in_pane && <RunName output={output} project={project} commit={commit} type={type} style={run_path_style} keep_end={keep_end}/>}
        {viewable && <ReferenceMatchTag output={output}/>}
        {viewable && <OutputTags output={output} output_ref={output_ref} mismatch={output.reference_mismatch} style={in_pane ? undefined : {marginLeft: '5px'}}/>}
      </Title>
      {viewable && <OutputActions output={output} output_ref={output_ref} manifests={manifests} project={project} commit={commit} type={type}/>}
    </CardHeader>
    {has_badges && <p style={{maxWidth: '600px'}}>
      <RunBadges output={output}></RunBadges>
    </p>}
  </>
}



const condensed_header_style = {
  fontSize: 13,
  fontWeight: 600,
  lineHeight: 1.6,
};

// The option's input, that marks which values' files differ from the reference's, and which one is the first
const ComparedOptionControl = ({ name, option, views, selected, manifests, ...props }) => {
  const changes = useMemo(() => option_changes(option, name, { views, selected, manifests }), [option, name, views, selected, manifests]);
  return <>
    <div className="qa-option-input">
      <DynamicOptionControl name={name} option={option} changes={changes} {...props}/>
    </div>
    <OptionChangesNote option={option} changes={changes} onChange={props.onChange}/>
  </>;
};
const note_style = { flex: 'none', fontSize: 12 };
const OptionChangesNote = ({ option, changes, onChange }) => {
  // names aren't in the pipeline's order: only numbers have a first one
  if (option.type !== 'slider' || Object.keys(changes).length === 0) return null;
  const first = option.values.find(value => changes[value] === 'different');
  if (first === undefined) return <span className={Classes.TEXT_MUTED} style={note_style}>No difference</span>;
  return <Button size="small" variant="minimal" title="The first whose file differs from the reference's" onClick={() => onChange(first)}>First difference: {first}</Button>;
};

// one line: the option's name, its input, and whether it's the same for all runs
const OptionRow = styled.div`
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  padding: 4px 8px;
  background-color: var(--qa-surface-alt);
  border-radius: 3px;
  border: 1px solid var(--qa-border);
  .qa-option-name {
    flex: none;
    font-size: 12px;
    font-weight: 500;
  }
  .qa-option-input {
    flex: 1 1 auto;
    min-width: 80px;
  }
`;

const fallback_style = {
  marginBottom: '4px',
  whiteSpace: 'normal',
};

const PathHeader = styled.div`
  font-size: 12px;
  color: var(--qa-text-muted);
  margin-bottom: 8px;
  border-bottom: 1px solid var(--qa-border);
  font-family: monospace;
  background-color: var(--qa-surface-alt);
  padding: 4px 8px;
  border-radius: 3px;
`;


// At most this many visualizations get their own button in an empty card's hint: the others are in the View options
const MAX_SHOW_BUTTONS = 3;
const files_or_logs = <>
  <Button size="small" variant="minimal" icon="folder-open" text="Its files" onClick={() => updateSelected({ selected_views: 'output-files' })}/>
  <Button size="small" variant="minimal" icon="console" text="Its logs" onClick={() => updateSelected({ selected_views: 'logs' })}/>
</>;

// Why a run's card shows no visualization, once its files are listed: nothing is declared, every visualization with
// files in this run is hidden (e.g. projects that hide them all by default), or none matches the run's files.
// Nothing when one is shown. onShow(names) shows visualizations; without it (e.g. previews) we only say why.
// When none matches, onAdd(view) adds one suggested from the run's files (viewers/addedViews.js).
export const EmptyCardHint = ({ views, is_shown, has_files, onShow, manifest, onAdd }) => {
  if (views.some(view => is_shown(view) && has_files(view)))
    return null;
  const style = { margin: '8px 0 0' };
  const suggestions = onAdd && manifest ? suggest_views([manifest], views, { max: MAX_SHOW_BUTTONS }) : [];
  const suggested = suggestions.length > 0 && <p className={Classes.TEXT_MUTED} style={{ margin: '4px 0 0' }} data-testid="empty-card-suggestions">
    Show its files:{' '}
    {suggestions.map(suggestion => <Tooltip key={suggestion.path} content={<span>Adds <code>{suggestion.path}</code> to the View options, for all runs</span>}>
      <Button size="small" variant="minimal" icon="add" text={suggestion.path} onClick={() => onAdd(added_view(suggestion.path, suggestion.name, views))}/>
    </Tooltip>)}
  </p>;
  if (views.length === 0)
    return <>
      <p className={Classes.TEXT_MUTED} style={style}>
        Nothing to show: the project has no visualizations set up, and this run logged no series.
        {' '}{files_or_logs}
      </p>
      {suggested}
    </>;
  const hidden = views.filter(view => !is_shown(view) && has_files(view));
  if (hidden.length > 0) {
    const label = view => view.label || view.name || view.path;
    return <p className={Classes.TEXT_MUTED} style={style} data-testid="empty-card-hidden">
      {hidden.length === 1 ? 'Its visualization is hidden' : `Its ${hidden.length} visualizations are hidden`}: show them from the View options, or here.
      {onShow && <>
        {' '}{hidden.slice(0, MAX_SHOW_BUTTONS).map(view => <Button key={view.name ?? view.path} size="small" variant="minimal" icon="eye-open" text={label(view)} onClick={() => onShow([view.name])}/>)}
        {hidden.length > 1 && <Button size="small" variant="minimal" icon="eye-open" text={`Show all ${hidden.length}`} onClick={() => onShow(hidden.map(view => view.name))}/>}
      </>}
    </p>;
  }
  const paths = views.map(view => view.path).filter(Boolean);
  return <>
    <p className={Classes.TEXT_MUTED} style={style} data-testid="empty-card-no-files">
      None of the project's {views.length === 1 ? 'visualization' : `${views.length} visualizations`} has files in this run
      {paths.length > 0 && <>{' '}(<code>{paths.slice(0, MAX_SHOW_BUTTONS).join(', ')}{paths.length > MAX_SHOW_BUTTONS ? ', …' : ''}</code>)</>}.
      {' '}{files_or_logs}
    </p>
    {suggested}
  </>;
};


// Why the run has no results, or fewer: the same before its files are listed and after
const RunProblems = ({ output_new, output_ref, no_header, onOpenLogs }) => {
  const failed_because = why_failed(output_new);
  return <>
    {/* History shows cards as hover previews, without a logs view */}
    {output_new.is_failed && (no_header
      ? <Tag intent={Intent.DANGER} title={failed_because}>Failed</Tag>
      : <Button size="small" variant="minimal" intent={Intent.DANGER} icon="error" text={`Failed: ${failed_because ?? 'see the logs'}`} title={failed_because && 'See the logs'} style={{ textAlign: 'left' }} onClick={() => onOpenLogs ? onOpenLogs() : updateSelected({ selected_views: 'logs' })}/>
    )}
    {output_ref?.is_failed && <Tag intent={Intent.WARNING}>Reference failed</Tag>}
    {output_new.deleted && <Tag intent={Intent.DANGER}>Deleted</Tag>}
    {output_ref?.deleted && <Tag intent={Intent.WARNING}>Reference deleted</Tag>}
  </>;
};

// Its name and its problems, before the visualizations
const RunHeader = ({ project, commit, type, output_new, output_ref, in_pane, viewable, manifests }) => <OutputHeader
  project={project}
  commit={commit}
  output={output_new}
  output_ref={output_ref}
  viewable={viewable}
  manifests={manifests}
  type={type}
  in_pane={in_pane}
  style={condensed_header_style}
  prefix={is_running(output_new) && <StatusTag output={output_new} style={{ marginRight: '5px' }}/>}
/>;

// Why it's where it is among the runs, when the page knows
const RunReason = ({ attention, in_kind, metrics, labels, sides, shown_metrics }) => <Reason
  attention={attention}
  in_kind={in_kind}
  available_metrics={metrics?.available_metrics}
  reference={labels?.reference}
  versus={several_shown(sides) ? `${labels?.new} vs ${labels?.reference}` : undefined}
  shown_metrics={shown_metrics}
/>;

// Whether the card is a strip of the sheet: its facts at the left, its images at the right
const useIsStrip = ({ type, in_pane, no_header }) => useContext(RunsLayoutContext) === 'sheet' && type !== 'bit_accuracy' && !in_pane && !no_header;

const no_manifests = {};
// a visualization's usual height: the page barely moves when cards open
const min_height = 400;

// A card people haven't scrolled to: what Ctrl+F looks for, and its room. There are hundreds: no query, no effect, no listener
const UnseenCard = props => {
  const { type, no_header, output_new } = props;
  const contact_sheet = useContactSheet();
  const is_strip = useIsStrip(props);
  const sides = useSides();
  const shows_nothing = output_new.is_failed && !output_new.is_pending;
  return <SlimCard
    compact
    className="output-card"
    style={{
      ...is_running(output_new) ? style_skeleton : {},
      paddingBottom: is_strip ? undefined : 100,
      minHeight: is_strip && !shows_nothing ? sheet_height_css : type !== 'bit_accuracy' && !contact_sheet && !shows_nothing ? min_height : undefined,
    }}
  >
    {!no_header && <RunHeader {...props} viewable={false} manifests={no_manifests}/>}
    <RunReason {...props} sides={sides}/>
    {is_pipeline(output_new) && <PipelineSteps output={output_new} viewable={false}/>}
    <RunProblems {...props}/>
  </SlimCard>;
};

const card_style = ({ config, style, full_width }) => {
  const { width: configured_width, ...config_style } = config?.outputs?.style ?? {};
  const result = {
    ...config_style,
    ...(full_width ? {} : { width: configured_width }),
    ...style,
  }
  if (result.width === undefined) delete result.width;
  return result;
};

// put_away: its run isn't shown now (its section is folded, a filter leaves it out). If people saw the card it stays, hidden
const OutputCard = memo(function OutputCard({ put_away = false, ...props }) {
  const { project, config, output_new, in_pane } = props;
  // users can see the cards as wide as the page, whatever width qaboard.yaml gives them (the button above the cards)
  const cards_full_width = useCardsFullWidth(project);
  // the sheet's strips are as wide as the page: more of each image
  const is_strip = useIsStrip(props);
  const run = run_ref(output_new);
  const is_current = useIsCurrentRun(run);

  // We wait until the card comes into view to fetch the output manifest and render the viewers
  const { ref: in_view_ref, inView } = useInView({ triggerOnce: true, rootMargin: '100%', skip: !!props.viewable || put_away, fallbackInView: true });
  // Once seen it stays, on the screen or not, also when it's no longer among the first: people zoomed, scrolled, picked options in it
  const [seen, setSeen] = useState(false);
  if (!seen && (props.viewable || inView)) setSeen(true);

  // values selected in this card for the options that are not synced across outputs. Here: people keep them when the run is redone
  const [local_selected, setLocalSelected] = useState({});

  // When a run that was redone finishes, its files changed
  const queryClient = useQueryClient();
  const was_pending = useRef(output_new?.is_pending);
  useEffect(() => {
    if (was_pending.current && !output_new?.is_pending && output_new?.output_dir_url)
      invalidateOutputFiles(queryClient, output_new.output_dir_url);
    was_pending.current = output_new?.is_pending;
  }, [queryClient, output_new?.is_pending, output_new?.output_dir_url]);

  if (!output_new || (output_new.is_pending && !is_running(output_new)))
    return <span key="loading" />

  if (put_away && !seen)
    return null;

  // the run pane has its own width, and shows the run's name above the card
  const style = card_style({ config, style: props.style, full_width: cards_full_width || in_pane || is_strip });
  const container_style = {
    // the whole row: one card under the other. With outputs.style.width in qaboard.yaml, at most that wide: narrow
    // cards then sit side by side, as many as fit.
    // `min-width: auto`: wider when a viewer needs it, e.g. a plot wider than outputs.style.width, that would spill out
    // of the card. But never wider than the page (max-width wins over it, not over `min-content`): the whole page would
    // scroll sideways, and plots, as wide as their card, would never let it get narrower again
    flex: `0 0 ${at_most(style.width) ?? '100%'}`,
    minWidth: 'auto',
    maxWidth: '100%',
  }
  // among the others, people go to it with j and k (runCards.js). In the run pane, the run is the table's row
  const run_props = in_pane ? undefined : { 'data-run': run, 'aria-current': is_current || undefined, role: 'group', 'aria-label': runName(output_new), tabIndex: -1 };
  // put away, nobody finds it: neither the keyboard, nor what looks for the run on the page
  const shown_props = put_away ? { inert: true } : { 'data-output-id': output_new.id, ...run_props };
  return <div style={container_style} className={classNames('output-card', { 'qa-unseen': !seen, 'qa-put-away': put_away })} {...shown_props} ref={in_view_ref}>
    {seen
      ? <PutAwayContext value={put_away}><SeenCard {...props} put_away={put_away} style={style} local_selected={local_selected} setLocalSelected={setLocalSelected}/></PutAwayContext>
      : <UnseenCard {...props}/>}
  </div>
});

// Put away, a card doesn't render: nobody sees it, and measuring what's hidden is slow. Shown again, for what changed since
const SeenCard = memo(function SeenCard(props) {
  const {
    project, config, metrics, type, output_new, output_ref, files_filter, no_header,
    show_all_files, hide_runs_without_files, expand_all, collapse_runs, color_blind_friendly,
    onRegisterOutputOptions, onToggleDynamicOptionSync, onControlsChange, labels, keep_files, style, local_selected, setLocalSelected,
  } = props;
  const controls = props.controls ?? {};
  const contact_sheet = useContactSheet();
  const is_strip = useIsStrip(props);
  // a strip has the run's images: its other visualizations wait for people to want them
  const [shows_rest, setShowsRest] = useState(false);
  const views_order = useVisualizationsOrder(project);
  const sync_prefs = controls.dynamic_options_sync ?? no_options;
  const synced_values = controls.dynamic_options ?? no_options;

  // Usage analytics: an output someone opened, i.e. took full screen (the cards of a list are all shown: showing
  // them says nothing about what people looked at). Viewers have their own full screen (images, videos, logged
  // media): once per card, when one of its viewers takes the screen.
  const card_ref = useRef(null);
  const opened = useRef(false);
  const onOpen = useEffectEvent(() => track('output_open', { viewer: type ?? 'files' }, { project_id: project }));
  useEffect(() => {
    const onChange = () => {
      const element = document.fullscreenElement;
      if (!element || opened.current || !card_ref.current?.contains(element)) return;
      opened.current = true;
      onOpen();
    };
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);
  const [registration_error, setRegistrationError] = useState();

  const has_output_dir = !!output_new?.output_dir_url;
  // keep_files: the card shows another run in place (By parameters' sliders): until the run's files are listed, we keep
  // the previous run's list, so that its viewers stay, with their zoom, instead of disappearing for a moment
  const placeholder = keep_files ? { placeholderData: keepPreviousData } : {};
  const query_new = useQuery({ ...manifestQuery(output_new), enabled: has_output_dir, ...placeholder });
  const query_ref = useQuery({ ...manifestQuery(output_ref), enabled: has_output_dir && !!output_ref?.output_dir_url, ...placeholder });
  const manifest_new = manifest_of(query_new);
  const manifest_ref = manifest_of(query_ref);
  const manifests = useMemo(() => ({ new: manifest_new, reference: manifest_ref }), [manifest_new, manifest_ref]);
  // The card opens once the run's files and the reference's are listed: images would show alone, then side by side. Not
  // when another reference is picked later: the viewers stay, with their zoom
  const lists_files = manifest_new === undefined && query_new.isFetching;
  const lists_reference = manifest_ref === undefined && query_ref.isFetching;
  const [opened_files, setOpenedFiles] = useState(false);
  if (!opened_files && manifest_new !== undefined && !lists_reference) setOpenedFiles(true);
  // projects' own files can be named like the events' too: we show those that are events, once we read them
  const { not_events, reads_events } = useEventFiles({ outputs: config?.outputs, manifest: manifest_new, output: output_new, show: controls.show });
  const is_opening = lists_files || (!opened_files && lists_reference) || reads_events;

  // The references shown together with the one compared, for the viewers that show them (images and plots): their run
  // that matches this one, and its files. They are there before their runs and files, so that viewers keep their place.
  // Cards can be shown without a comparison, e.g. the Trends page's previews: then there are none.
  const together = useReferencesTogether();
  // ...and the results the metrics show: the new ones and the references checked (src/comparison/sides.js)
  const sides = useSides();
  const runs_others = matching_runs(together, output_new);
  const manifests_others = useQueries({
    combine: manifests_of,
    queries: runs_others.urls.map(url => ({
      ...manifestQuery(runs_others.runs.find(run => !!run?.output_dir_url && manifest_url(run) === url)),
      enabled: has_output_dir,
    })),
  });
  const others = useMemo(() => {
    if (together.length === 0) return no_others;
    const { runs, urls } = matching_runs(together, output_new);
    return together.map((reference, index) => {
      const output = runs[index];
      const manifest = output?.output_dir_url ? manifests_others[urls.indexOf(manifest_url(output))] : undefined;
      return {
        // theirs wherever their tab goes, see useReferences
        id: reference.id,
        key: reference.key,
        label: reference.label,
        color: reference.color,
        number: reference.number,
        output,
        manifest,
        loading: reference.loading || (has_output_dir && !!output?.output_dir_url && manifest === undefined),
        // why the reference's runs couldn't be loaded
        error: reference.error,
      };
    });
  }, [together, output_new, manifests_others, has_output_dir]);

  // the references compared with the run, and whether their files are listed
  const references_shown = [output_ref?.id, ...together.map(reference => reference.key)].join('|');
  const references_loaded = !query_ref.isFetching && !others.some(other => other.loading);

  // Without onRegisterOutputOptions (e.g. on the Trends page), we don't show options
  const outputs_config = config?.outputs;
  const with_options = !!onRegisterOutputOptions;
  // Runs created from code show the series they logged, their test reports, benchmarks and profiles, and without
  // visualizations of the project their images..., without anything in qaboard.yaml, before the project's visualizations
  const views = useMemo(
    () => with_run_files(config_visualizations(outputs_config), manifest_new, output_new, not_events),
    [outputs_config, manifest_new, output_new, not_events],
  );
  const { options, parse_errors, should_register } = useMemo(
    () => compute_options(views, with_options ? manifest_new : undefined),
    [views, manifest_new, with_options],
  );

  // What the app adds by itself to the run (runs created from code: "Logged series"...): the view options list them, so
  // that people can hide them
  const automatic_names = useMemo(
    () => views.filter(view => view.automatic).map(view => view.name).join('\n'),
    [views],
  );
  // The parent shows controls for the options shared by the outputs
  const register = useEffectEvent((output_id, options, manifest) => {
    if (!onRegisterOutputOptions) return;
    try {
      onRegisterOutputOptions(output_id, options, manifest, automatic_names ? automatic_names.split('\n') : []);
    } catch (error) {
      console.error('Failed to register options for output:', output_id, error);
      setRegistrationError(`Option registration failed: ${error.message}`);
    }
  });
  const output_id = output_new?.id;
  useEffect(() => {
    // it only sets state when the parent fails to register the options
    // oxlint-disable-next-line react/set-state-in-effect
    if (should_register) register(output_id, options, manifest_new);
  }, [should_register, output_id, options, manifest_new, automatic_names]);

  // For each option, the value we show. Options are synced across outputs unless users unlink them,
  // then each card starts from the synced value. Runs may not have the value: we show the closest.
  const shown_options = useMemo(() => {
    const shown = {};
    for (const [name, option] of Object.entries(registration_error ? {} : options)) {
      const synced = sync_prefs[name] !== false;
      const synced_value = [].concat(synced_values[name] ?? [])[0];
      const wanted = synced ? synced_value : (local_selected[name] ?? synced_value);
      shown[name] = { ...option, synced, wanted, ...resolveOptionValue(option, wanted) };
    }
    return shown;
  }, [options, registration_error, sync_prefs, synced_values, local_selected]);
  const selected_options = useMemo(() => Object.fromEntries(
    Object.entries(shown_options).filter(([, option]) => option.value !== undefined).map(([name, option]) => [name, [option.value]])
  ), [shown_options]);

  // a synced option changes for all runs, else for this card only
  const setOption = (name, value) => shown_options[name]?.synced
    ? onControlsChange?.({ dynamic_options: { ...synced_values, [name]: [value] } })
    : setLocalSelected(local_selected => ({ ...local_selected, [name]: value }));


  const error = { new: query_new.error, reference: query_ref.error, parse: parse_errors.length > 0 ? parse_errors : undefined, registration: registration_error };

  // what users chose in the view options, else what the run asks to show (its `view`), else the project's defaults
  const shown_by_run = run_shown(output_new, views);
  // those aren't the project's visualizations: what runs ask to show doesn't hide them, people do in the view options.
  // Hidden, they ask for no file: a batch of runs started from code doesn't poll each one's series.
  const is_shown = view => view.automatic ? controls.show?.[view.name] !== false : is_visualization_shown(view, controls, shown_by_run);

  // whether the run has the file: projects that switched from PNG to TIFF images still show it
  const in_new_run = path => path === undefined || !!manifest_new?.[path] || (!!path?.endsWith('.png') && !!manifest_new?.[path.replace(/\.png$/i, '.tiff')]);
  const has_files = view => generateViewPaths(view, selected_options, manifests).some(in_new_run);

  // the card says why it shows nothing: it doesn't need a viewer's room
  const shows_nothing = type !== 'bit_accuracy' && !is_opening && (query_new.isSuccess || output_new.is_failed) && !output_new.is_pending
    && !views.some(view => is_shown(view) && has_files(view));

  // in people's order. Views are keyed by their place in the default one: moved, their viewers keep their zoom, their moment...
  const ordered_views = order_views(views, views_order);
  // we display the input for each option before the first visualization that uses it
  const already_shown_options = new Set();
  const render_view = view => {
    const idx = views.indexOf(view);
    if (!is_shown(view))
      return null;

    // the view's room, else the card would open little by little
    if (is_opening)
      return <LoadingRoom key={idx} {...view} output_ref={output_ref} image_mode={controls.image_mode} style={{ ...style, ...view.style }}/>;

    const view_options = Object.entries(shown_options).filter(([, option]) => option.views?.includes(view.name));
    // options' inputs, and why we don't show the selected value, come before the first visualization that uses the option
    const new_options = view_options.filter(([name]) => !already_shown_options.has(name));
    new_options.forEach(([name]) => already_shown_options.add(name));

    const options_inputs = new_options.map(([name, option]) => {
      const option_key = `option-${name}`;
      const option_label = isNaN(name) ? optionLabel(name) : option.pattern;
      const not_found = !option.exact && option.value !== undefined && <Tag minimal intent={Intent.WARNING} icon="info-sign" style={fallback_style}>
        {option_label} <strong>{option.wanted}</strong> isn't in this run, showing <strong>{option.value}</strong>
      </Tag>;
      const can_change = option.synced ? option.values.length > 1 && !!onControlsChange : option.values.length > 0;
      if (!can_change)
        return not_found ? <div key={option_key}>{not_found}</div> : <Fragment key={option_key} />;

      return <Fragment key={option_key}>
        <OptionRow>
          <span className="qa-option-name" aria-hidden="true">{option_label}</span>
          <ComparedOptionControl
            name={name} label={option_label} option={option} selectedValue={option.value} onChange={value => setOption(name, value)}
            views={views} selected={selected_options} manifests={output_ref && output_ref.id !== output_new.id ? manifests : undefined}
          />
          {onToggleDynamicOptionSync && (
            <Tooltip content={<span style={{ display: 'block', maxWidth: 300 }}>{option.synced
              ? `Changing ${option_label} here changes it for all runs. Click to choose it for each run instead.`
              : `Each run has its own ${option_label}. Click to use the one chosen for all runs, also in the View options.`}</span>}>
              <Button icon={option.synced ? 'link' : 'unlink'} active={option.synced} aria-pressed={option.synced} variant="minimal" size="small" onClick={() => onToggleDynamicOptionSync(name)}>
                Same for all runs
              </Button>
            </Tooltip>
          )}
        </OptionRow>
        {not_found}
      </Fragment>;
    });

    const paths = generateViewPaths(view, selected_options, manifests);

    const show_ref_if_available = controls.show_reference === undefined || controls.show_reference || is_image(view);
    const viewers = paths.map((path, path_idx) => {
      const key = `${idx}-${path_idx}`;
      if (!in_new_run(path))
        return null;

      // For the reference: only fallback if the exact file doesn't exist
      let path_ref = path;
      let ref_available = path === undefined || !!manifest_ref?.[path];
      // Fallback for ref: if file doesn't exist, try TIFF then BMP (old behavior for PNG)
      // so that projects that switched their images from BMP to PNG can still compare with older references.
      if (path?.endsWith('.png') && !ref_available) {
        const tiff_path = path.replace(/\.png$/i, '.tiff');
        const bmp_path = path.replace(/\.png$/, '.bmp');
        if (manifest_ref?.[tiff_path]) {
          path_ref = tiff_path;
          ref_available = true;
        } else if (manifest_ref?.[bmp_path]) {
          path_ref = bmp_path;
          ref_available = true;
        }
      }
      // Image viewers say it themselves. When a run is compared with itself it's obvious.
      // A volume's label map counts: runs often segment the same scan.
      const same_labels = !view.path_labels || is_same_data(view.path_labels, manifest_new?.[view.path_labels], manifest_ref?.[view.path_labels]);
      const has_same_data = !is_image(view) && output_ref?.id !== output_new.id && is_same_data(path, manifest_new?.[path], manifest_ref?.[path_ref]) && same_labels;
      return <div key={key} id={key} data-viewer>
        {(paths.length > 1 || view_options.length > 0) && <PathHeader className="path-header">{path}</PathHeader>}
        {has_same_data && <div><Tooltip content="The new and reference files have the same hash">
          <Tag style={{marginTop: "5px"}} minimal icon="duplicate">Identical to the reference</Tag>
        </Tooltip></div>}
        <OutputViewer
          key={key}
          id={key}
          output_new={output_new}
          output_ref={(ref_available && show_ref_if_available) ? output_ref : undefined}
          manifests={manifests}
          {...view_options_of(view)}
          {...controls}
          onControlsChange={onControlsChange}
          project={project}
          path={path}
          path_ref={path_ref}
          style={{ ...style, ...view.style }}
          config={config}
          labels={labels}
          others={others}
        />
      </div>
    })
    // what the app adds by itself (runs created from code) says what it is: "Logged series", "Logged media"...
    const heading = view.automatic && view.name && viewers.some(Boolean)
      ? <Heading look={4} className="qa-automatic-view-heading" style={automatic_heading_style}>{view.name}</Heading>
      : null;
    return <Fragment key={idx}>
      {options_inputs}
      {heading}
      {viewers}
    </Fragment>
  }

  // the run's files are loaded, and there is nothing to show: say why and where its results are, rather than an empty card
  const empty_hint = query_new.isSuccess && !is_opening && !output_new.is_pending && !output_new.is_failed && <EmptyCardHint
    views={views}
    is_shown={is_shown}
    has_files={has_files}
    onShow={onControlsChange && (names => onControlsChange({ show: { ...controls.show, ...Object.fromEntries(names.map(name => [name, true])) } }))}
    manifest={manifest_new}
    onAdd={onControlsChange && (view => {
      onControlsChange({ added: [...(Array.isArray(controls.added) ? controls.added : []), view] });
      track('visualization_added', { source: 'card' }, { project_id: project });
    })}
  />;

  // what went wrong with its files, or with the run
  const problems = <>
    {is_pipeline(output_new) && <PipelineSteps output={output_new} viewable/>}
    {error.new && <span key="error-new">
      <Tooltip content={<span>{errorMessage(error.new)}</span>}>
        <Tag style={{ margin: '5px' }} intent={Intent.DANGER}>Could not list the run's files</Tag>
      </Tooltip>
      <Button size="small" variant="minimal" icon="refresh" text="Retry" onClick={() => query_new.refetch()}/>
    </span>}
    {error.reference && <span key="error-ref">
      <Tooltip content={<span>{errorMessage(error.reference)}</span>}>
        <Tag style={{ margin: '5px' }} intent={Intent.DANGER}>Could not list the reference's files</Tag>
      </Tooltip>
      <Button size="small" variant="minimal" icon="refresh" text="Retry" onClick={() => query_ref.refetch()}/>
    </span>}
    {error.parse && <Tooltip key="error-parse" content={<>
      <ul>{error.parse.map(e => <li key={e.path}><strong>{e.path}:</strong> {e.message}</li>)}</ul>
      Check <code>outputs.visualizations</code> in qaboard.yaml
    </>}>
      <Tag style={{ margin: '5px' }} intent={Intent.DANGER}>Invalid visualization path</Tag>
    </Tooltip>}
    {error.registration && <Tooltip key="error-registration" content={<span>{error.registration}</span>}>
      <Tag style={{ margin: '5px' }} intent={Intent.WARNING}>Could not read the visualization options</Tag>
    </Tooltip>}
    <RunProblems {...props}/>
  </>;

  // with the metrics' tags, when the card has them
  const reason = shown_metrics => <RunReason key="reason" {...props} sides={sides} shown_metrics={shown_metrics}/>;
  let reason_with_tags = false;

  const { available_metrics } = metrics ?? {};
  let content;
  if (is_strip) {
    const has_rest = view => !is_image(view) && !is_opening && is_shown(view) && has_files(view);
    const rest = ordered_views.filter(has_rest);
    const has_images = is_opening || ordered_views.some(view => is_image(view) && is_shown(view) && has_files(view));
    const several = several_shown(sides);
    const card_metrics = card_metric_keys(metrics, output_new.metrics ?? {});
    // the metrics that aren't numbers (strings, badges...) have only their tags
    const is_line = key => is_number(output_new.metrics?.[key]);
    const lines = run_metrics({
      metrics: card_metrics.filter(is_line).map(key => metric_info(available_metrics, key)), max: card_metrics.length,
      output: output_new, output_ref, attention: props.attention, reference: labels?.reference, available_metrics,
    });
    // its images first: the inputs of the options they share with other visualizations are above them
    const images = ordered_views.filter(is_image).map(render_view);
    content = <div className={strip.stripRows}>
      <div className={strip.stripFacts} data-wide={several || undefined}>
        <RunHeader {...props} viewable manifests={manifests}/>
        <RunReason {...props} sides={sides} shown_metrics={new Set(lines.cells.map(([{ key }]) => key))}/>
        {several ? <RunComparison sides={sides} output_new={output_new} output_ref={output_ref} metrics={metrics}/> : <RunMetrics {...lines}/>}
        {!several && <MetricsTags
          selected_metrics={card_metrics.filter(key => !is_line(key))} available_metrics={available_metrics}
          metrics_new={output_new.metrics ?? {}} metrics_ref={output_ref?.metrics ?? {}} added_metrics={output_new.added_metrics}
        />}
        {problems}
        {has_images && rest.length > 0 && <Button
          size="small" variant="minimal" icon={shows_rest ? 'chevron-down' : 'chevron-right'} aria-expanded={shows_rest}
          text={rest.map(view => view.label || view.name || view.path).join(', ')} title="Its other visualizations" ellipsizeText style={{ display: 'flex', maxWidth: '100%', marginTop: 4, fontSize: 12 }}
          onClick={() => setShowsRest(!shows_rest)} data-testid="strip-rest"
        />}
      </div>
      <HeadingLevel>
        <div className={strip.stripImages}>{images}{empty_hint}</div>
        {(shows_rest || !has_images) && rest.length > 0 && <div className={`output-card-views ${strip.stripRest}`}>{rest.map(render_view)}</div>}
      </HeadingLevel>
    </div>;
  } else if (type === 'bit_accuracy') {
    content = <OutputViewer
      key="bit-accuracy"
      type="files/bit-accuracy"
      {...controls}
      controls={controls}
      output_new={output_new}
      output_ref={output_ref}
      manifests={manifests}
      files_loading={query_new.isLoading}
      visualizations={views}
      config={config}
      style={style}
      show_all_files={show_all_files}
      hide_runs_without_files={hide_runs_without_files}
      expand_all={expand_all}
      collapse_runs={collapse_runs}
      color_blind_friendly={color_blind_friendly}
      files_filter={files_filter}
      labels={labels}
      others={others}
    />
  } else {
    // a JUnit report shows its tests' counts and time in tiles: the card's tags don't say them again
    const shows_junit = views.some(view => is_shown(view) && is_test_report(view.path));
    const card_keys = card_metric_keys(metrics, output_new.metrics ?? {});
    const tag_keys = shows_junit ? card_keys.filter(key => !is_tests_metric(available_metrics?.[key])) : card_keys;
    reason_with_tags = !several_shown(sides) && tag_keys.length > 0;
    content = <>
      {reason_with_tags && reason(new Set(tag_keys))}
      {/* with one reference shown, the metrics' tags and their change; with more, a line per run and its matrices */}
      {several_shown(sides)
        ? <RunComparison key="content-comparison" sides={sides} output_new={output_new} output_ref={output_ref} metrics={metrics}/>
        : tag_keys.length > 0 && <MetricsTags
            key="content-metrics-tags"
            selected_metrics={tag_keys}
            available_metrics={available_metrics}
            metrics_new={output_new.metrics ?? {}}
            added_metrics={output_new.added_metrics}
            metrics_ref={compared_run(output_new, output_ref)?.metrics && output_ref.id !== output_new.id ? output_ref.metrics : {}}
          />}
      {/* one visualization under the other, with room between them */}
      <div className="output-card-views">{ordered_views.map(render_view)}</div>
      {empty_hint}
    </>
  }

  if (is_strip) return <SlimCard compact ref={card_ref} className={`output-card ${strip.strip}`} style={is_running(output_new) ? style_skeleton : undefined}>
    <InStripContext value><KeepHeight id={references_shown} settled={references_loaded}>{content}</KeepHeight></InStripContext>
  </SlimCard>;

  return <SlimCard
    compact
    ref={card_ref}
    className="output-card"
    style={{
      ...is_running(output_new) ? style_skeleton : {},
      // a contact sheet's rows are as high as their images
      minHeight: type !== 'bit_accuracy' && !contact_sheet && !shows_nothing ? min_height : undefined,
    }}
  >
    {/* the run's name first, then what went wrong with its files */}
    {!no_header && <RunHeader {...props} viewable manifests={manifests}/>}
    {!reason_with_tags && reason()}
    {problems}
    {/* the viewers' headings are under the run's name */}
    {/* other references (a milestone picked in the header...): the card keeps its size while their files load,
        so that the cards above don't move people on the page */}
    <HeadingLevel><KeepHeight id={references_shown} settled={references_loaded}>{content}</KeepHeight></HeadingLevel>
  </SlimCard>;
}, (previous, next) => next.put_away || shallow(previous, next));


export { OutputCard };
