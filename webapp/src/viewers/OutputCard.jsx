import { Fragment, memo, useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { is_running } from "../runStatus";
import { useInView } from 'react-intersection-observer'
import { keepPreviousData, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { FullScreen, useFullScreenHandle } from "react-full-screen";

import styled from "styled-components";
import {
  Classes,
  Intent,
  Card,
  Tag,
  Slider,
  HTMLSelect,
  Tooltip,
  Button,
} from "@blueprintjs/core";

import { OutputViewer } from "./OutputViewer";
import { config_visualizations } from "./controls";
import { is_visualization_shown, run_shown, with_run_files } from "./runView";
import { added_view, suggest_views } from "./addedViews";
import { MetricsTags, card_metric_keys } from "../components/metrics";
import { is_junit } from "./fileTypes";
import { ConfigurationsTags, OutputTags, PlatformTag, StatusTag, RunBadges, style_skeleton } from '../components/tags'
import { runTime } from '../components/RunInfoMenu'
import { RunName } from '../components/runNames'
import { LazyHoverPopover } from '../components/LazyPopover'
import { ReferenceMatchTag } from '../matching/ReferenceMatchTag'
import { configurationSummary } from '../configurations/tokens'
import { useOutputCardDensity, usePrefsStore } from '../stores/prefs'

import { updateSelected, useReferencesTogether, useSides } from "../hooks";
import { several_shown } from "../comparison/sides";
import { RunComparison } from "../comparison/RunComparison";
import { track } from "../analytics";
import { errorMessage } from "../api/http";
import { invalidateOutputFiles, manifestQuery, manifest_url } from "../api/queries";
import { at_most, is_same_data } from '../utils'
import { is_image } from "./images/utils"
import {
  parseVisualizationOptions,
  calculateOptionValues,
  configureOption,
  generateViewPaths,
  optionLabel,
  resolveOptionValue,
} from "../utils/dynamicOptions"
import { Heading, HeadingLevel } from "../components/headings";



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


// The options in the visualizations' paths (e.g. :frame/output.jpg), and their values in the manifest
const compute_options = (outputs, manifest) => {
  if (!manifest) return { options: {}, parse_errors: [], should_register: false };
  const views = config_visualizations(outputs);
  const manifest_paths = Object.keys(manifest);
  // We expect files for the visualizations but the manifest is empty: maybe the output is still running.
  // We register empty options for now, and again when the manifest is updated.
  if (manifest_paths.length === 0)
    return { options: {}, parse_errors: [], should_register: views.some(view => view.path) };

  const { options, parseErrors } = parseVisualizationOptions(views);
  const configured = {};
  for (const [name, option] of Object.entries(options)) {
    try {
      const values = calculateOptionValues(option, manifest_paths);
      if (values.length > 0)
        configured[name] = configureOption(option, values);
    } catch (error) {
      console.warn(`Failed to configure option ${name}:`, error);
    }
  }
  return { options: configured, parse_errors: parseErrors, should_register: true };
}


const SlimCard = styled(Card)`
  overflow: "auto";
`;

// The button is in the full screen element, to exit too. No tooltips in there: they show outside of it.
const FullScreenable = ({ updateFullscreen, children }) => {
  const handle = useFullScreenHandle();
  return <FullScreen handle={handle} onChange={state => updateFullscreen(state)}>
    <div style={{position: "relative"}}>
      <div style={{position: "absolute", right: "0px", top: "0px", zIndex: 1}}>
        <Button
          size="small"
          variant="minimal"
          icon={handle.active ? "minimize" : "fullscreen"}
          aria-label={handle.active ? "Exit full screen" : "Full screen"}
          title={handle.active ? "Exit full screen (Esc)" : "Full screen: this run's visualizations. Images have their own, in their toolbar"}
          onClick={handle.active ? handle.exit : handle.enter}
        />
      </div>
    </div>
    {children}
  </FullScreen>;
};

// Cards out of view show nothing yet, so nothing in full screen either: there can be hundreds of them, and the button
// was most of what they cost
const FullScreenableSlimCard = ({ updateFullscreen, viewable, className, style, children }) =>
  <SlimCard compact className={className} style={style}>
    {viewable ? <FullScreenable updateFullscreen={updateFullscreen}>{children}</FullScreenable> : children}
  </SlimCard>;


// Long paths are cut, the tags after them stay on the line
const run_path_style = {
  display: 'inline-block',
  maxWidth: '100%',
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  verticalAlign: 'bottom',
};

// Compact cards: the header is one line, like the runs in the logs. The configuration is text, its tags on hover.
const CompactHeader = styled.div`
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  min-height: 30px;
  /* the full screen button is at the top right */
  padding-right: 28px;
  margin-bottom: 4px;
  font-size: 13px;
  & > * {
    flex: none;
  }
  .run-name-target {
    flex: 0 1 auto;
    min-width: 0;
    max-width: ${props => props.$summary ? '65%' : 'none'};
    font-weight: 600;
  }
  .summary {
    flex: 1 1 0;
    min-width: 0;
    font-size: 12px;
  }
  .runtime {
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }
  .run-name-target, .summary, .runtime {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
`;

const configuration_popover_style = { padding: 8, maxWidth: 600 };
// like the batch Summary's "Logged series" (SeriesComparison.jsx)
const automatic_heading_style = { margin: "14px 0 4px", fontSize: 14 };

// The metrics junit_metrics() gives a report (qaboard/junit.py): in the group "Tests", or "Tests/<report>"
const is_tests_metric = info => !!info?.group && (info.group === 'Tests' || info.group.startsWith('Tests/'));

const OutputHeader = ({ project, commit, output, output_ref, type, manifests, style, prefix, viewable, compact }) => {
  const tags = <OutputTags
    output={output}
    project={project}
    output_ref={output_ref}
    mismatch={output.reference_mismatch}
    manifests={manifests}
    commit={commit}
    type={type}
    configuration={!compact}
    style={compact ? undefined : {marginLeft: '5px', marginRight: '5px'}}
  />
  const name = <RunName
    output={output}
    project={project}
    commit={commit}
    type={type}
    style={compact ? undefined : run_path_style}
  />
  if (compact) {
    const summary = configurationSummary(output);
    const runtime = runTime(output);
    return <CompactHeader $summary={!!summary}>
      {prefix}
      {name}
      {viewable && <ReferenceMatchTag output={output}/>}
      <RunBadges output={output}/>
      {summary
        ? <LazyHoverPopover className="summary" placement="bottom-start" content={<div style={configuration_popover_style}>
            <PlatformTag platform={output.platform}/>
            <ConfigurationsTags configurations={output.configurations ?? []} tuning={output.extra_parameters} mismatch={output.reference_mismatch} collapse={false}/>
          </div>}>
            <span className={Classes.TEXT_MUTED}>{summary}</span>
          </LazyHoverPopover>
        : <span className="summary"/>}
      {!!runtime && <span className={`runtime ${Classes.TEXT_MUTED}`} title="Compute time">{runtime}</span>}
      {viewable && tags}
    </CompactHeader>
  }
  const has_badges = (output.params?.badges ?? []).length > 0
  return <>
    <Heading look={5} style={style}>
      {prefix}
      {name}
      {viewable && <ReferenceMatchTag output={output}/>}
      {viewable && tags}
    </Heading>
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

const option_style = {
  marginBottom: '8px',
  padding: '8px',
  backgroundColor: 'var(--qa-surface-alt)',
  borderRadius: '3px',
  border: '1px solid var(--qa-border)'
};

const fallback_style = {
  marginBottom: '4px',
  whiteSpace: 'normal',
};

const sync_button_style = {
  minHeight: '16px',
  minWidth: '16px',
  padding: '2px',
  opacity: 0.6,
  transition: 'opacity 0.2s ease-out'
};
// PathHeader sets its opacity, higher on hover
const unlink_button_style = {
  minHeight: '16px',
  minWidth: '16px',
  padding: '2px',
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
  display: flex;
  align-items: center;
  justify-content: space-between;
  transition: background-color 0.2s ease-out;
  &:hover {
    background-color: var(--qa-hover);
  }
  .${Classes.BUTTON} {
    opacity: 0.6;
    transition: opacity 0.2s ease-out;
  }
  .${Classes.BUTTON}:hover, .${Classes.BUTTON}:focus-visible {
    opacity: 1;
  }
`;


// At most this many visualizations get their own button in an empty card's hint: the others are in the View options
const MAX_SHOW_BUTTONS = 3;
const files_or_logs = <>
  <Button size="small" variant="minimal" icon="folder-open" text="Its files" onClick={() => updateSelected({ selected_views: 'bit-accuracy' })}/>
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
        Nothing to show here: the project declares no visualizations, and this run logged no series.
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


const OutputCard = memo(function OutputCard(props) {
  const {
    project, commit, config, metrics, type, output_new, output_ref, files_filter, no_header,
    show_all_files, hide_runs_without_files, expand_all, collapse_runs, color_blind_friendly,
    onRegisterOutputOptions, onToggleDynamicOptionSync, onControlsChange, labels, keep_files,
  } = props;
  const controls = props.controls ?? {};
  // compact cards take less room around the visualizations, see the user's preferences
  const compact = useOutputCardDensity() === 'compact';
  const contact_sheet = usePrefsStore(state => state.imageContactSheet);
  const sync_prefs = controls.dynamic_options_sync ?? no_options;
  const synced_values = controls.dynamic_options ?? no_options;

  // We wait until the card comes into view to fetch the output manifest and render the viewers
  const { ref: in_view_ref, inView } = useInView({ triggerOnce: true, rootMargin: '100%', skip: !!props.viewable, fallbackInView: true });
  const viewable = !!props.viewable || inView;
  const [fullscreen, setFullscreen] = useState(false);
  // Usage analytics: an output someone opened, i.e. took full screen (the cards of a list are all shown: showing
  // them says nothing about what people looked at). Once per card.
  const opened = useRef(false);
  const updateFullscreen = state => {
    setFullscreen(state);
    if (state && !opened.current) {
      opened.current = true;
      track('output_open', { viewer: type ?? 'files' }, { project_id: project });
    }
  };
  // values selected in this card for the options that are not synced across outputs
  const [local_selected, setLocalSelected] = useState({});
  const [registration_error, setRegistrationError] = useState();

  // When a run that was redone finishes, its files changed
  const queryClient = useQueryClient();
  const was_pending = useRef(output_new?.is_pending);
  useEffect(() => {
    if (was_pending.current && !output_new?.is_pending && output_new?.output_dir_url)
      invalidateOutputFiles(queryClient, output_new.output_dir_url);
    was_pending.current = output_new?.is_pending;
  }, [queryClient, output_new?.is_pending, output_new?.output_dir_url]);

  const has_output_dir = !!output_new?.output_dir_url;
  // keep_files: the card shows another run in place (By parameters' sliders): until the run's files are listed, we keep
  // the previous run's list, so that its viewers stay, with their zoom, instead of disappearing for a moment
  const placeholder = keep_files ? { placeholderData: keepPreviousData } : {};
  const query_new = useQuery({ ...manifestQuery(output_new), enabled: viewable && has_output_dir, ...placeholder });
  const query_ref = useQuery({ ...manifestQuery(output_ref), enabled: viewable && has_output_dir && !!output_ref?.output_dir_url, ...placeholder });
  const manifest_new = manifest_of(query_new);
  const manifest_ref = manifest_of(query_ref);
  const manifests = useMemo(() => ({ new: manifest_new, reference: manifest_ref }), [manifest_new, manifest_ref]);

  // The references shown together with the one compared, for the viewers that show them (the image viewer): their run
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
      enabled: viewable && has_output_dir,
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

  // Without onRegisterOutputOptions (e.g. on the Trends page), we don't show options
  const outputs_config = config?.outputs;
  const with_options = !!onRegisterOutputOptions;
  const { options, parse_errors, should_register } = useMemo(
    () => compute_options(outputs_config, with_options ? manifest_new : undefined),
    [outputs_config, manifest_new, with_options],
  );

  // What the app adds by itself to the run (runs created from code: "Logged series"...): the view options list them, so
  // that people can hide them
  const automatic_names = useMemo(
    () => with_run_files(config_visualizations(outputs_config), manifest_new, output_new).filter(view => view.automatic).map(view => view.name).join('\n'),
    [outputs_config, manifest_new, output_new],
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

  const setSelectedOption = name => e => {
    let selected = e?.target ? e.target.value : e;
    if (shown_options[name]?.type === 'slider')
      selected = shown_options[name].toRaw[selected];
    setLocalSelected(local_selected => ({ ...local_selected, [name]: selected }));
  }


  if (!output_new || (output_new.is_pending && !is_running(output_new)))
    return <span key="loading" />

  const style = {
    ...config?.outputs?.style,
    ...props.style,
  }
  const error = { new: query_new.error, reference: query_ref.error, parse: parse_errors.length > 0 ? parse_errors : undefined, registration: registration_error };

  const configured_views = config_visualizations(config?.outputs);
  // Runs created from code show the series they logged and their test reports, benchmarks and profiles without
  // anything in qaboard.yaml, before the project's visualizations
  const views = with_run_files(configured_views, manifest_new, output_new);
  // what users chose in the view options, else what the run asks to show (its `view`), else the project's defaults
  const shown_by_run = run_shown(output_new, views);
  // those aren't the project's visualizations: what runs ask to show doesn't hide them, people do in the view options.
  // Hidden, they ask for no file: a batch of runs started from code doesn't poll each one's series.
  const is_shown = view => view.automatic ? controls.show?.[view.name] !== false : is_visualization_shown(view, controls, shown_by_run);

  // whether the run has the file: projects that switched from PNG to TIFF images still show it
  const in_new_run = path => path === undefined || !!manifest_new?.[path] || (!!path?.endsWith('.png') && !!manifest_new?.[path.replace(/\.png$/i, '.tiff')]);
  const has_files = view => generateViewPaths(view, selected_options, manifests).some(in_new_run);

  // the card says why it shows nothing: it doesn't need a viewer's room
  const shows_nothing = type !== 'bit_accuracy' && query_new.isSuccess && !output_new.is_pending && !output_new.is_failed
    && !views.some(view => is_shown(view) && has_files(view));

  // we display the input for each option before the first visualization that uses it
  const already_shown_options = new Set();
  const render_view = (view, idx) => {
    if (!is_shown(view))
      return null;

    const view_options = Object.entries(shown_options).filter(([, option]) => option.views?.includes(view.name));
    // inputs for unsynced options, and why we don't show the selected value, come before the first visualization that uses the option
    const new_options = view_options.filter(([name]) => !already_shown_options.has(name));
    new_options.forEach(([name]) => already_shown_options.add(name));

    const options_inputs = new_options.map(([name, option]) => {
      const option_key = `option-${name}`;
      const option_label = isNaN(name) ? optionLabel(name) : option.pattern;
      const not_found = !option.exact && option.value !== undefined && <Tag minimal intent={Intent.WARNING} icon="info-sign" style={fallback_style}>
        {option_label} <strong>{option.wanted}</strong> isn't in this run, showing <strong>{option.value}</strong>
      </Tag>;
      if (option.synced || option.values.length === 0)
        return not_found ? <div key={option_key}>{not_found}</div> : <Fragment key={option_key} />;

      return (
        <div key={option_key} style={option_style}>
          <div style={{ display: 'flex', alignItems: 'center', marginBottom: '4px' }}>
            <span style={{ fontSize: '12px', fontWeight: '500', flex: 1 }}>{option_label}</span>
            {onToggleDynamicOptionSync && (
              <Tooltip content={`Use the ${option_label} chosen in the view options for all runs`}>
                <Button icon="link" variant="minimal" size="small" onClick={() => onToggleDynamicOptionSync(name)} style={sync_button_style}>
                  Same for all runs
                </Button>
              </Tooltip>
            )}
          </div>
          {not_found}
          {option.type === 'slider' ? (
            <Slider
              value={parseFloat(option.value)}
              min={option.min}
              max={option.max}
              onChange={setSelectedOption(name)}
              labelStepSize={Math.max(1, Math.pow(10, Math.floor(Math.log10(option.max - option.min))))}
              showTrackFill
            />
          ) : (
            <HTMLSelect
              disabled={option.values.length === 1}
              options={option.values}
              value={option.value}
              onChange={setSelectedOption(name)}
              fill
            />
          )}
        </div>
      );
    });

    const paths = generateViewPaths(view, selected_options, manifests);
    const relevant_synced = view_options.filter(([, option]) => option.synced).map(([name]) => name);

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
      const has_same_data = !is_image(view) && output_ref?.id !== output_new.id && is_same_data(path, manifest_new?.[path], manifest_ref?.[path_ref])
      return <div key={key} id={key}>
        {(paths.length > 1 || relevant_synced.length > 0) && (
          <PathHeader className="path-header">
            <span style={{ flex: 1, marginRight: '8px' }}>{path}</span>
            {relevant_synced.length > 0 && (
              <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                {relevant_synced.map(option_name => (
                  <Tooltip
                    key={option_name}
                    content={`${optionLabel(option_name)}: the same for all runs, set in the View options. Click to choose it per run.`}
                    position="top"
                  >
                    <Button
                      icon="unlink"
                      variant="minimal"
                      size="small"
                      aria-label={`Choose ${optionLabel(option_name)} per run`}
                      onClick={() => onToggleDynamicOptionSync?.(option_name)}
                      style={unlink_button_style}
                    />
                  </Tooltip>
                ))}
              </div>
            )}
          </PathHeader>
        )}
        {has_same_data && <div><Tooltip content="The new and reference files have the same hash">
          <Tag style={{marginTop: "5px"}} minimal icon="duplicate">Identical to the reference</Tag>
        </Tooltip></div>}
        <OutputViewer
          key={key}
          id={key}
          output_new={output_new}
          output_ref={(ref_available && show_ref_if_available) ? output_ref : undefined}
          manifests={manifests}
          {...view}
          {...controls}
          onControlsChange={onControlsChange}
          project={project}
          path={path}
          path_ref={path_ref}
          style={{ ...style, ...view.style }}
          fullscreen={fullscreen}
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

  let content;
  if (!viewable) {
    content = <span key="none-viewable"/>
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
    const { main_metrics, available_metrics } = metrics ?? {};
    // a JUnit report shows its tests' counts and time in tiles: the card's tags don't say them again
    const shows_junit = views.some(view => is_shown(view) && is_junit(view.path));
    const card_keys = card_metric_keys(main_metrics, available_metrics ?? {}, output_new.metrics ?? {});
    const tag_keys = shows_junit ? card_keys.filter(key => !is_tests_metric(available_metrics?.[key])) : card_keys;
    content = <>
      {/* with one reference shown, the metrics' tags and their change; with more, a line per run and its matrices */}
      {several_shown(sides)
        ? <RunComparison key="content-comparison" sides={sides} output_new={output_new} output_ref={output_ref} metrics={metrics}/>
        : tag_keys.length > 0 && <MetricsTags
            key="content-metrics-tags"
            selected_metrics={tag_keys}
            available_metrics={available_metrics}
            metrics_new={output_new.metrics ?? {}}
            added_metrics={output_new.added_metrics}
            metrics_ref={output_ref?.metrics && output_ref.id !== output_new.id ? output_ref.metrics : {}}
          />}
      {/* one visualization under the other, with room between them */}
      <div className="output-card-views">{views.map(render_view)}</div>
      {/* the run's files are loaded, and there is nothing to show: say why and where its results are, rather than an empty card */}
      {query_new.isSuccess && !output_new.is_pending && !output_new.is_failed && <EmptyCardHint
        views={views}
        is_shown={is_shown}
        has_files={has_files}
        onShow={onControlsChange && (names => onControlsChange({ show: { ...controls.show, ...Object.fromEntries(names.map(name => [name, true])) } }))}
        manifest={manifest_new}
        onAdd={onControlsChange && (view => {
          onControlsChange({ added: [...(Array.isArray(controls.added) ? controls.added : []), view] });
          track('visualization_added', { source: 'card' }, { project_id: project });
        })}
      />}
    </>
  }

  const container_style = {
    flex: "0 0 auto",
    // the whole row: one card under the other. With outputs.style.width in qaboard.yaml, at most that wide: narrow
    // cards then sit side by side, as many as fit
    width: at_most(style.width) ?? '100%',
    // wider when a viewer needs it, e.g. a plot wider than outputs.style.width: it would spill out of the card
    minWidth: 'min-content',
    marginBottom: "250px !important",
  }
  const maybe_style_skeleton = is_running(output_new) ? style_skeleton : {};

  return <div style={container_style} className="output-card" data-output-id={output_new.id} ref={in_view_ref}>
    <FullScreenableSlimCard
      updateFullscreen={updateFullscreen}
      viewable={viewable}
      className={compact ? "output-card compact" : "output-card"}
      style={{
        ...maybe_style_skeleton,
        paddingBottom: !viewable ? (compact ? "40px" : "100px") : undefined,
        // a contact sheet's rows are as high as their images
        minHeight: type !== 'bit_accuracy' && !contact_sheet && !shows_nothing ? (compact ? "200px" : "400px") : undefined,
      }}
    >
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

      {!no_header && <OutputHeader
        key="header"
        project={project}
        commit={commit}
        output={output_new}
        output_ref={output_ref}
        viewable={viewable}
        manifests={manifests}
        type={type}
        style={condensed_header_style}
        compact={compact}
        prefix={is_running(output_new) && <StatusTag output={output_new} style={compact ? undefined : { marginRight: '5px' }}/>}
      />}
      {/* History shows cards as hover previews, without a logs view */}
      {output_new.is_failed && (no_header
        ? <Tag key="new-failed" intent={Intent.DANGER}>Failed</Tag>
        : <Button key="new-failed" size="small" variant="minimal" intent={Intent.DANGER} icon="error" text="Failed: see the logs" onClick={() => updateSelected({ selected_views: 'logs' })}/>
      )}
      {output_ref?.is_failed && <Tag key="ref-failed" intent={Intent.WARNING}>Reference failed</Tag>}
      {output_new.deleted && <Tag key="new-deleted" intent={Intent.DANGER}>Deleted</Tag>}
      {output_ref?.deleted && <Tag key="ref-deleted" intent={Intent.WARNING}>Reference deleted</Tag>}
      {/* the viewers' headings are under the run's name */}
      <HeadingLevel>{content}</HeadingLevel>
    </FullScreenableSlimCard>
  </div>
})


export { OutputCard };
