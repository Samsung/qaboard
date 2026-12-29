import { lazy, useContext, useEffect, useMemo, useState } from "react";
import { useInView } from "react-intersection-observer";
import { Button, Intent } from "@blueprintjs/core";

import { useSelected, updateSelected } from "../routing/selection";
import { useSides } from "../comparison/useComparison";
import { useUrlText } from "../hooks/useUrlText";
import { several_shown } from "../comparison/sides";
import { BitAccuracyForm, bit_accuracy_url_defaults } from "./bit_accuracy/utils";
import { OutputCard } from "./OutputCard";
import { useRunCards } from "./runCards";
import { explore } from "../components/tuning/explore";
import { Callout } from "../components/headings";
import { NonIdealState } from "../components/states";
import { RunsSection } from "../attention/RunsSection";
import { SectionPosition } from "../attention/SectionPosition";
import { OpensRunsContext, useShownRuns } from "../routing/currentRun";
import { ref } from "../publicIds";
import { useSections } from "../attention/sections";
import { RunsLayoutContext, is_dense } from "../layouts/layout";
import { RunsLayout, RunsList } from "../layouts/RunsLayout";
import "../attention/attention.css";

// ?by_parameters=1 only: loaded when it's shown
const ParameterCards = lazy(() => import("../components/tuning/ParameterCards").then(module => ({ default: module.ParameterCards })));


// Cards are light until they scroll into view: they only then fetch their files and render viewers.
// We render all the cards of usual batches, so that the browser's search (Ctrl+F) finds them.
// Batches with thousands of outputs are rendered incrementally, as users scroll down.
const all_at_once = 300;
const page_size = 100;
const nb_at_top = 2;
const no_attention = {};

// top: where the page's fixed headers end, in pixels.
// sections: the runs' sections (useComparison().grouping), or null for one list. attention: { [id]: attention_of }
function OutputCardsList({ type, project, config, metrics, new_commit, new_batch, ref_batch, controls, onControlsChange, onRegisterOutputOptions, onToggleDynamicOptionSync, labels, onShowFileOptions, sections = null, attention = no_attention, top = 0 }) {
  // bit-accuracy controls, saved in the URL. They don't add browser history entries.
  // onShowFileOptions: opens where users change them (the View options), else they're in a popover
  const { query, filter_batch_new } = useSelected();
  const versus = several_shown(useSides()) ? `${labels?.new} vs ${labels?.reference}` : undefined;
  const flag = name => query[name] === 'true';
  const [show_all_files, hide_runs_without_files, expand_all, collapse_runs, color_blind_friendly] = ['show_all_files', 'hide_runs_without_files', 'expand_all', 'collapse_runs', 'color_blind_friendly'].map(flag);
  const save = (name, value) => updateSelected({ [name]: value }, { replace: true, defaults: bit_accuracy_url_defaults });
  const [files_filter, onFilesFilterChange] = useUrlText(query.files_filter || '', value => save('files_filter', value));
  const update = name => name === 'files_filter' ? onFilesFilterChange : e => save(name, e?.target?.value ?? e);
  const toggle = name => () => save(name, !flag(name));

  const outputs = useMemo(() => (new_batch?.filtered?.outputs ?? [])
    .map(id => [id, new_batch.outputs[id]])
    .filter(([, output]) => output && output.output_type !== "optim_iteration"),
  [new_batch]);

  // What cards say of the commit. Not its batches: they change with each run that finishes, and all the cards would render
  const { id: commit_id, branch, authored_datetime } = new_commit ?? {};
  const commit = useMemo(() => commit_id && { id: commit_id, branch, authored_datetime }, [commit_id, branch, authored_datetime]);

  const [nb_shown, setNbShown] = useState(all_at_once);
  // the runs of folded sections aren't rendered: they don't count
  const { is_folded, fold, unfold_for } = useSections({ project, sections });
  const unfolded = sections ? sections.filter(section => !is_folded(section)) : [];
  const nb_unfolded = sections ? unfolded.reduce((total, section) => total + section.ids.length, 0) : outputs.length;
  const { ref: more_ref, inView: want_more } = useInView({ rootMargin: '2000px 0px', fallbackInView: true });
  useEffect(() => {
    // oxlint-disable-next-line react/set-state-in-effect
    if (want_more && nb_shown < nb_unfolded) setNbShown(nb_shown => nb_shown + page_size);
  }, [want_more, nb_shown, nb_unfolded]);

  const incomplete = nb_shown < nb_unfolded;
  // a tuning batch, one card per test with sliders for its parameters (?by_parameters=1). When the runs shown have no
  // parameters to choose (another batch, a filter), the usual cards: the setting waits for a batch where it helps
  const by_parameters = type !== 'bit_accuracy' && query.by_parameters === '1' && outputs.length > 0;
  const explored = useMemo(() => by_parameters ? explore(outputs.map(([, output]) => output)) : null, [by_parameters, outputs]);
  // j and k go through the runs people see, links and the buttons of the sections to any of them
  const by_id = new Map(outputs);
  // (with a metrics table on the same page, the run pane does)
  const in_pane = useContext(OpensRunsContext) !== null;
  const has_cards = !by_parameters && !in_pane;
  // tiles or rows (src/layouts/): their runs open in the run pane
  const layout = useContext(RunsLayoutContext);
  const dense = in_pane && type !== 'bit_accuracy' && !by_parameters && is_dense(layout);
  const shown = (sections ? unfolded.flatMap(section => section.ids) : outputs.map(([id]) => id)).filter(id => by_id.has(id)).map(id => [id, by_id.get(id)]);
  useShownRuns(has_cards ? shown.map(([, output]) => ref(output)) : null);
  const reveal = id => {
    unfold_for(id);
    if (outputs.findIndex(([output_id]) => output_id === id) >= nb_shown) setNbShown(outputs.length);
  };
  useRunCards({ outputs, onReveal: reveal, enabled: has_cards });
  if (explored)
    // loaded on demand: the commit page's boundary (commitPage/CiCommitResults.jsx) keeps the cards shown until its code is there
    return <ParameterCards
      explored={explored}
      ref_batch={ref_batch}
      metrics={metrics}
      card_props={{ project, config, metrics, commit, controls, onControlsChange, type, onRegisterOutputOptions, onToggleDynamicOptionSync, labels }}
    />;
  if (outputs.length === 0) {
    const is_filtered = !!filter_batch_new && Object.keys(new_batch?.outputs ?? {}).length > 0;
    return is_filtered
      ? <NonIdealState
          icon="filter"
          title={`No run matches “${filter_batch_new}”`}
          action={<Button icon="cross" text="Clear the filter" onClick={() => updateSelected({ filter_batch_new: '' }, { replace: true })}/>}
        />
      : <NonIdealState icon="inbox" title="No runs in this batch yet" description="Runs appear here once they are uploaded."/>;
  }
  const reference = labels?.reference;
  // Those at the top are on screen when the page opens: they don't wait to know it, small, then push the others down
  const at_top = new Set(shown.slice(0, nb_at_top).map(([id]) => id));
  // kind: what its section says changed. A run that finished stays in its section until people reorder them
  const card = ([id, output], kind) => <OutputCard
    key={id}
    viewable={at_top.has(id) || undefined}
    output_type={output.output_type}
    output_new={output}
    output_ref={ref_batch?.outputs?.[output.reference_id]}
    attention={attention[id]}
    in_kind={!!kind && kind === attention[id]?.kind}
    project={project}
    config={config}
    metrics={metrics}
    commit={commit}
    controls={controls}
    onControlsChange={onControlsChange}
    type={type}
    show_all_files={show_all_files}
    hide_runs_without_files={hide_runs_without_files}
    files_filter={files_filter}
    expand_all={expand_all}
    collapse_runs={collapse_runs}
    color_blind_friendly={color_blind_friendly}
    onRegisterOutputOptions={onRegisterOutputOptions}
    onToggleDynamicOptionSync={onToggleDynamicOptionSync}
    labels={labels}
  />;
  // where each unfolded section starts among the cards rendered
  const starts = unfolded.map((_, index) => unfolded.slice(0, index).reduce((total, { ids }) => total + ids.length, 0));
  const runs_of = (entries, section) => dense ? <RunsList runs={entries} in_kind={!!section?.kind} label={section?.label ?? 'Runs'}/> : entries.map(entry => card(entry, section?.kind));
  const runs = <>
    {!sections && <div className="qa-runs-cards">{runs_of(outputs.slice(0, nb_shown))}</div>}
    {sections?.map(section => {
      const start = starts[unfolded.indexOf(section)];
      return <RunsSection
        key={section.key}
        section={section}
        folded={is_folded(section)}
        onFold={folded => fold(section, folded)}
        attention={attention}
        available_metrics={metrics?.available_metrics}
        reference={reference}
        versus={versus}
        position={has_cards && <SectionPosition runs={section.ids.map(id => by_id.get(id)).filter(Boolean).map(ref)} top={top}/>}
      >
        {start < nb_shown && runs_of(section.ids.slice(0, nb_shown - start).filter(id => by_id.has(id)).map(id => [id, by_id.get(id)]), section)}
      </RunsSection>;
    })}
  </>;
  return (
    <>
      {incomplete && <Callout intent={Intent.PRIMARY} icon="info-sign" style={{ marginBottom: '10px' }}>
        <p>
          Runs load as you scroll: the browser's search (Ctrl+F) only finds those loaded.{" "}
          <Button size="small" onClick={() => setNbShown(nb_unfolded)}>Show all {nb_unfolded} runs</Button>
        </p>
      </Callout>}
      {type === 'bit_accuracy' && <BitAccuracyForm
                                   show_all_files={show_all_files}
                                   hide_runs_without_files={hide_runs_without_files}
                                   expand_all={expand_all}
                                   collapse_runs={collapse_runs}
                                   files_filter={files_filter}
                                   color_blind_friendly={color_blind_friendly}
                                   toggle={toggle}
                                   update={update}
                                   onShowOptions={onShowFileOptions}
                                  />
      }
      {dense
        ? <RunsLayout
            {...{ layout, project, attention, metrics, config, controls, onRegisterOutputOptions, labels, ref_batch, top }}
            batch_id={new_batch?.id}
            runs={shown}
            all_runs={outputs}
            onReveal={reveal}
          >{runs}</RunsLayout>
        : runs}
      {incomplete && <div ref={more_ref} style={{ height: '1px' }} />}
    </>
  );
}


export { OutputCardsList }
