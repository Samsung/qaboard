// The simulation of one run, opened by the Simulation button of its card: its blocks in order, the parameters of the one
// selected and its images. "Run chain" runs it again with the values changed, as a batch of the commit (request.js).
// ?simulation=<run> says which run, &simulated=<run> which of its simulations is open.
import { useEffect, useMemo, useState } from "react";
import { Button, Checkbox, Classes, Icon, Intent, Spinner, Tag } from "@blueprintjs/core";

import { http, errorMessage } from "../api/http";
import { useRefreshCommit } from "../hooks/commits";
import { useSelected, updateSelected } from "../routing/selection";
import { useUser } from "../hooks/server";
import { useBatchSituation } from "../batches/batchSituation";
import { track } from "../telemetry/analytics";
import { toaster } from "../toaster";
import { run_ref } from "../utils/runFilters";
import { run_status } from "../runs/runStatus";
import { BatchesUnavailable } from "../batches/BatchesUnavailable";
import { NonIdealState } from "../components/states";
import { batchSubmissions } from "../components/logs/submissions";
import { useProjectParams } from "../components/tuning/ProjectParams";
import { check_value } from "../components/tuning/values";
import { no_catalog } from "../components/tuning/params";
import { blocks_of_run, chain_from, change_label, run_images } from "./chain";
import { close_simulation, find_run, same_value, simulation_batches, simulation_label, simulation_request, simulation_selection, simulations_of, url_defaults } from "./request";
import { ListScroll } from "./ListScroll";
import { usePrefsStore } from "../stores/prefs";
import { BlockList } from "./BlockList";
import { BlockParams } from "./BlockParams";
import { CloseArrow, ClosedPanel, usePanels } from "./Panels";
import { PalettePicker, useLook, usePalette } from "./Palette";
import { Cell, PixelIcons } from "./PixelIcons";
import { RunHistory } from "./RunHistory";
import { MetricsSettings, RunMetrics, useMetricKeys } from "./RunMetrics";
import { ImagesPage, ImagesWindow, PanelImages, StreamsOf } from "./ImagesWindow";
import { has_files } from "./StreamImages";
import { useImagesWindow, window_param } from "./imagesWindow";
import { useFullScreen } from "./useFullScreen";
import "./simulation.css";
import "./chrome.css";
import "./clean.css";
import "./night.css";

const no_edits = {};
const no_files = {};
const no_parameters = {};

const show_simulation = output => updateSelected({ simulated: output ? String(run_ref(output)) : undefined }, { replace: true, defaults: url_defaults });

/** `height`: the room under the page's headers, for the panels to scroll on their own */
export const SimulationView = ({ project, commit, config, metrics, controls, onControlsChange, header_height }) => {
  const { query } = useSelected();
  // here: the page keeps its look between two runs, and without one
  const palette = usePalette();
  const look = useLook();
  if (query[window_param]) return <ImagesWindow id={String(query[window_param])} project={project} commit={commit} config={config} palette={palette} look={look}/>;
  const run = find_run(commit, query.simulation)?.run;
  if (!run) return <><PixelIcons palette={palette} look={look}/>{commit?.is_loaded ? <NonIdealState
    icon="search"
    title={query.simulation ? 'This run is not on this commit' : 'Choose a run'}
    description="Choose one in the bar at the top, or with the Simulation button of its card."
    action={<Button icon="media" text="Visualizations" onClick={() => updateSelected({ selected_views: 'visualizations' })}/>}
  /> : <Spinner/>}</>;
  // another run: nothing is kept from the previous one
  return <Simulation key={run.id} {...{ run, project, commit, config, metrics, controls, onControlsChange, header_height, palette, look }} opened_ref={query.simulated ?? null}/>;
};

const Simulation = ({ run, project, commit, config, metrics, controls, onControlsChange, header_height, palette, look, opened_ref }) => {
  const user = useUser();
  const refresh = useRefreshCommit();
  const [on_screen, showOnScreen] = useFullScreen();
  // the images go back to the simulation as it was: full screen, or in its page
  const [was_full_screen, setWasFullScreen] = useState(false);
  const images_full = on_screen === 'images';
  const full_screen = on_screen === 'simulation' || (images_full && was_full_screen);
  const openImagesFull = () => {
    setWasFullScreen(full_screen);
    showOnScreen('images');
  };
  const closeImagesFull = () => showOnScreen(was_full_screen ? 'simulation' : null);
  // the button and the key of the images' tools do the same
  const images_screen = { on: images_full, onChange: shows => { (shows ? openImagesFull : closeImagesFull)(); } };
  const situation = useBatchSituation(project, { commit });
  const simulations = useMemo(() => simulations_of(commit, run), [commit, run]);
  const opened = simulations.find(({ output }) => String(run_ref(output)) === opened_ref) ?? null;

  // The values changed from the run's. A link to a simulation starts with its values.
  const [edits, setEdits] = useState(opened?.changes ?? no_edits);
  // the first block until people choose; false: they chose none
  const [selected_id, setSelectedId] = useState(null);
  // the simulation just started, until its run is there: {parameters, finished_at (of the same run before), at}
  const [waiting, setWaiting] = useState(null);

  const own = run.extra_parameters ?? no_parameters;
  const sets = useMemo(() => [Object.entries({ ...own, ...edits }).map(([key, value]) => ({ key, values: [value] }))], [own, edits]);
  const batches_files = useMemo(() => simulation_batches(run), [run]);
  const { catalog: answered, loading, pending, error } = useProjectParams({
    project, selection: simulation_selection, commit_id: commit.id, available_tests_files: no_files, is_logged: !!user.is_logged, batches_files, sets,
  });
  // The blocks stay while the project describes them again, e.g. for another version of one
  const [catalog, setCatalog] = useState(no_catalog);
  // ...and structural values as the run had them: the answer for another version says that version
  const [structural, setStructural] = useState(no_parameters);
  // (`updating`: what it described before, until it answers)
  if (answered.available && answered !== catalog && !(answered.updating && catalog.available)) {
    setCatalog(answered);
    const found = [...answered.params.values()].filter(p => p.structural).map(p => [p.key, p.values[0]?.value]);
    setStructural(known => ({ ...Object.fromEntries(found), ...known }));
  }

  const chain = useMemo(() => chain_from(catalog.configurations[0]?.blocks, catalog.params.values()), [catalog]);
  const { flags, stop, has_streams } = chain;
  const { originals, values } = useMemo(() => {
    const originals = { ...Object.fromEntries([...catalog.params.values()].map(p => [p.key, p.values[0]?.value])), ...structural, ...own };
    return { originals, values: { ...originals, ...edits } };
  }, [catalog, structural, own, edits]);
  // which blocks run with the values on screen, and which did in the run shown
  const blocks = useMemo(() => blocks_of_run(chain, values), [chain, values]);
  const selected = selected_id === false ? -1 : Math.max(0, blocks.findIndex(block => block.id === selected_id));
  const block = blocks[selected];

  const reset = key => setEdits(edits => Object.fromEntries(Object.entries(edits).filter(([name]) => name !== key)));
  const edit = (key, value) => same_value(value, originals[key]) ? reset(key) : setEdits(edits => ({ ...edits, [key]: value }));

  // what another version of a block doesn't have anymore isn't sent, and comes back with that version
  const changed = Object.keys(edits).filter(key => catalog.params.has(key));
  const invalid = changed.filter(key => check_value(edits[key], catalog.params.get(key)));
  const edited_blocks = new Set(blocks.filter(b => b.sections.some(s => s.params.some(p => p.key in edits))).map(b => b.id));

  // The run we wait for: the simulation with the same parameters, once it's a new one or it finished again
  const parameters_of = output => output.extra_parameters ?? {};
  const awaited = waiting && simulations.find(({ output }) => same_value(parameters_of(output), waiting.parameters));
  const arrived = awaited && (awaited.output.is_pending || awaited.output.finished_at !== waiting.finished_at);
  const batch = commit.batches?.[simulation_label(run)];
  const submission = batchSubmissions(batch)[0];
  const failed_to_start = !!waiting && !arrived && submission && submission.id !== waiting.submission_id && submission.status === 'failed';
  const starting = !!waiting && !arrived && !failed_to_start;
  // it opens once, when it's there: people can then open another
  const arrived_ref = arrived ? run_ref(awaited.output) : null;
  useEffect(() => {
    if (arrived_ref) updateSelected({ simulated: String(arrived_ref) }, { replace: true });
  }, [waiting, arrived_ref]);
  // one run is quick: asked again more often than whole batches
  const polls = starting || !!opened?.output.is_pending;
  useEffect(() => {
    if (!polls) return;
    const timer = setInterval(() => refresh(project, commit.id), 3000);
    return () => clearInterval(timer);
  }, [polls, refresh, project, commit.id]);

  const start = () => {
    const parameters = { ...own, ...Object.fromEntries(changed.map(key => [key, edits[key]])) };
    const before = simulations.find(({ output }) => same_value(parameters_of(output), parameters));
    setWaiting({ parameters, finished_at: before?.output.finished_at, submission_id: submission?.id });
    http.post(`/api/v1/commit/${commit.id}/batch`, simulation_request({ project, output: run, parameters, user: user.user_name }), { params: { project } })
      .then(({ data }) => {
        track('batch_start', { kind: 'simulation', commit_id: commit.id, n_runs: 1 }, { project_id: project });
        if (data?.warning) toaster.show({ message: data.warning, intent: Intent.WARNING, timeout: 15000 });
        refresh(project, commit.id);
      })
      .catch(error => {
        setWaiting(null);
        toaster.show({ message: `Could not run it: ${errorMessage(error)}`, intent: Intent.DANGER, timeout: 10000 }, 'simulation');
      });
  };

  const open = simulation => {
    show_simulation(simulation?.output ?? null);
    setEdits(simulation?.changes ?? no_edits);
  };

  const shown = opened?.output ?? run;
  const ready = !shown.is_pending;
  const name = opened ? `Run ${opened.number}` : 'original';
  // (what a simulation doesn't say, it ran as the original did)
  const images_of = output => run_images(blocks_of_run(chain, { ...originals, ...output.extra_parameters }));
  const why_not = !user.is_logged ? 'Sign in to run it' : situation.blocked ? 'Nothing runs batches from here' : !catalog.available ? "The project's parameters aren't known yet"
    : loading ? 'Reading the parameters' : invalid.length ? `Not valid: ${invalid.join(', ')}` : undefined;
  const shown_metrics = useMetricKeys(project, metrics, shown.metrics ?? no_parameters);

  // What the images show, here or in their own window: the run's, whatever block is selected
  const view = { output: shown, original: opened ? run : null, label: name, images: images_of(shown), original_images: images_of(run), has_blocks: blocks.length > 0 };
  const { image_mode, image_diff, diff } = controls;
  // where the image selected puts its tools
  const [tools, setTools] = useState(null);
  const images_window = useImagesWindow({
    view: { ...view, controls: { image_mode, image_diff, diff } },
    onChange: ({ controls: changes }) => onControlsChange(changes),
  });
  // how wide the list of blocks would like to be, with its border and what's around it
  const [need, setNeed] = useState(0);
  const thin_rows = usePrefsStore(state => state.simulationThinRows);
  const setThinRows = usePrefsStore(state => state.setSimulationThinRows);
  const panels = usePanels(images_window.is_open, need && need + 6, !thin_rows);
  const { closed } = panels;
  const openImagesWindow = () => {
    if (!images_window.open()) toaster.show({ message: 'The browser blocked the window: allow pop-ups for this site, then try again', intent: Intent.WARNING, timeout: 10000 }, 'simulation-images');
  };

  return <>
    <PixelIcons palette={palette} look={look}/>
    {situation.blocked && <BatchesUnavailable situation={situation} project={project} style={{ marginBottom: 12 }}/>}
    <div className="qa-sim-desk" data-full-screen={full_screen || undefined} inert={images_full} style={{ '--sim-above': `${header_height}px` }} data-testid="simulation">
    <div className="qa-sim" data-fits={!situation.blocked || undefined}>
      <div className="qa-sim-bar">
        {/* the page's header says which run it is (RunHeader.jsx), but full screen hides it */}
        <div className="qa-sim-run">
          {full_screen ? <>
            <Button size="small" variant="minimal" icon="arrow-left" text="All runs" onClick={close_simulation}/>
            <h2>{run.test_input_path}</h2>
            <span className={Classes.TEXT_MUTED}>{catalog.configurations[0]?.label}</span>
          </> : <h2>Simulation</h2>}
        </div>
        <PalettePicker palette={palette} look={look}/>
        <Button
          className="qa-sim-full-screen"
          size="small"
          variant="minimal"
          icon={full_screen ? 'minimize' : 'maximize'}
          aria-label={full_screen ? 'Exit full screen' : 'Full screen'}
          title={full_screen ? 'Exit full screen (Esc)' : 'Full screen'}
          onClick={() => showOnScreen(full_screen ? null : 'simulation')}
        />
      </div>
      <div className="qa-sim-bar">
        <RunHistory simulations={simulations} opened={opened} onOpen={open} labelOf={(key, value) => change_label(chain, key, value)}/>
        {flags.length > 0 && <div className="qa-sim-flags" role="group" aria-label="What to run">
          {flags.map(flag => <Checkbox
            key={flag.key}
            label={flag.label ?? flag.key}
            title={flag.description}
            checked={values[flag.key] === true}
            disabled={flag.readonly}
            onChange={event => edit(flag.key, event.target.checked)}
          />)}
        </div>}
        <div className="qa-sim-end">
          {changed.length > 0 && <>
            <span className={Classes.TEXT_MUTED}>{changed.length} change{changed.length === 1 ? '' : 's'}</span>
            <Button size="small" variant="minimal" text="Reset" onClick={() => setEdits(no_edits)}/>
          </>}
          <Button
            size="small"
            intent={Intent.PRIMARY}
            icon="play"
            text="Run chain"
            loading={starting}
            disabled={!!why_not}
            title={why_not}
            onClick={start}
            data-testid="simulation-run"
          />
        </div>
      </div>
      <div className="qa-sim-panels" style={{ '--columns': panels.columns }}>
        {/* (closed, these two are only hidden: they keep the sub-chains people folded, how far they scrolled...) */}
        {closed.blocks && <ClosedPanel panels={panels} name="blocks" label="Blocks"/>}
        <div className="qa-sim-panel" hidden={!!closed.blocks}>
          <h3>Blocks
            {/* (its sign is what a click does, like the + and - of sub-chains) */}
            <button type="button" className="qa-sim-take-out qa-sim-close" aria-label={thin_rows ? 'Show everything' : 'Thin rows'} title={thin_rows ? 'Show all the streams, with whole names' : 'Thin rows: one line for each block'} onClick={() => setThinRows(!thin_rows)}><Cell name={thin_rows ? 'wrap' : 'clip'}/></button>
            <span className="qa-sim-take-outs"><CloseArrow panels={panels} name="blocks" label="Blocks" to="left"/></span>
          </h3>
          <ListScroll>
            {blocks.length > 0 ? <BlockList blocks={blocks} has_streams={has_streams} selected={selected} onSelect={index => setSelectedId(blocks[index]?.id ?? false)} edited_blocks={edited_blocks} onNeed={setNeed} is_thin={thin_rows}
              onStop={stop && (block => edit(stop, block?.id ?? ''))}
              onBypass={(skipped, on) => skipped.forEach(block => edit(block.bypass, on))}
            />
              : <Missing {...{ user, loading, pending, error: error ?? catalog.errors[0] ?? answered.warnings[0] }}/>}
          </ListScroll>
        </div>
        {closed.params && <ClosedPanel panels={panels} name="params" label="Parameters">{block && <small>{block.name}</small>}</ClosedPanel>}
        <div className="qa-sim-panel qa-sim-params" hidden={!!closed.params}>
          <h3>
            Parameters {block && <small>{block.name}</small>}
            <span className="qa-sim-take-outs">
              <CloseArrow panels={panels} name="params" label="Parameters" to="left"/>
              <CloseArrow panels={panels} name="params" label="Parameters" to="right"/>
            </span>
          </h3>
          <div className="qa-sim-scroll">
            {block && <BlockParams key={block.id} block={block} values={values} originals={originals} edits={edits} onEdit={edit} onReset={reset}/>}
            {!block && blocks.length > 0 && <p className="qa-sim-note">Select a block to see its parameters.</p>}
          </div>
        </div>
        {images_window.is_open ? <button type="button" className="qa-sim-panel qa-sim-images-out" title="Close the images' window and put them back here" onClick={images_window.close}>
          <Icon icon="import" size={14}/>
          <span>Bring the images back</span>
        </button> : closed.images ? <ClosedPanel panels={panels} name="images" label="Images"><small>{name}</small></ClosedPanel> : <div className="qa-sim-panel">
          <h3>
            Images <small>{name}</small>
            <span className="qa-sim-take-outs">
              <CloseArrow panels={panels} name="images" label="Images" to="right"/>
              <button type="button" className="qa-sim-take-out" aria-label="Open the images in their own window" title="Open the images in their own window, e.g. on another screen" onClick={openImagesWindow}><Icon icon="share" size={12}/></button>
              <button type="button" className="qa-sim-take-out" aria-label="Images full screen" title="The images full screen, here" onClick={openImagesFull}><Icon icon="maximize" size={12}/></button>
            </span>
          </h3>
          {/* one viewer at a time: the keys are for the one people see */}
          {images_full ? null : !view.output.is_pending && has_files(view) ? <PanelImages {...view} {...{ tools, project, commit, palette, controls, onControlsChange }} fullScreen={images_screen}/> : <div className="qa-sim-scroll">
            <StreamsOf {...{ view, project, commit, config, palette, controls, onControlsChange }}/>
          </div>}
        </div>}
      </div>
      <div className="qa-sim-status" aria-live="polite">
        {/* which run it is: the history's button says it */}
        {run_status(shown) === 'failed' && <Tag intent={Intent.DANGER} minimal>Failed</Tag>}
        {failed_to_start && <Tag intent={Intent.DANGER} minimal>It failed to start</Tag>}
        {(run_status(shown) === 'failed' || failed_to_start) && <Button size="small" variant="minimal" icon="console" text="Logs" onClick={() => updateSelected({ selected_views: 'logs', selected_batch_new: opened ? simulation_label(run) : undefined })}/>}
        {ready && shown_metrics.keys.length > 0 && <RunMetrics
          keys={shown_metrics.keys}
          available_metrics={metrics.available_metrics}
          metrics={shown.metrics ?? {}}
          original={opened ? run.metrics ?? {} : {}}
        />}
        {loading && blocks.length > 0 && <span><Spinner size={12} style={{ display: 'inline-flex' }}/> Reading the parameters…</span>}
        {error && blocks.length > 0 && <span style={{ color: 'var(--qa-text-danger)' }}>Could not read the parameters: {error}</span>}
        {ready && shown_metrics.choices.length > 0 && <MetricsSettings project={project} available_metrics={metrics.available_metrics} {...shown_metrics}/>}
      </div>
    </div>
    {/* a window of its own, as high as the simulation. Not when the images are in theirs, with their tools, or closed */}
    {!closed.images && <aside className="qa-sim qa-sim-side" aria-label="Tools of the images">
      <div className="qa-sim-panel">
        <h3>Tools</h3>
        <div className="qa-sim-tools" ref={setTools}/>
      </div>
    </aside>}
    </div>
    {images_full && <ImagesPage {...{ project, commit, config, palette, look, onControlsChange }} fullScreen={images_screen} view={{ ...view, controls }} testid="simulation-images-full">
      <Button size="small" variant="minimal" icon="minimize" aria-label="Back to the simulation" title="Back to the simulation (Esc)" onClick={closeImagesFull}/>
    </ImagesPage>}
  </>;
};

// No block to show: they're being read, or why there are none
const Missing = ({ user, loading, pending, error }) => {
  if (!user.is_logged) return <div className="qa-sim-note">Sign in to see the blocks: QA-Board asks the project's code for them.</div>;
  if (error) return <div className="qa-sim-note" style={{ color: 'var(--qa-text-danger)' }}>Could not read the project's blocks: {error}</div>;
  if (loading) return <div className="qa-sim-note"><Spinner size={16} style={{ display: 'inline-flex', marginRight: 8 }}/>
    {pending?.by === 'agent' ? "Waiting for an agent of the project to read the blocks…" : "Reading the project's blocks… The first time on a commit can take a few minutes."}
  </div>;
  return <p className="qa-sim-note">
    This project doesn't describe its blocks and parameters. Add <code>params(context)</code> to its entrypoint.
  </p>;
};
