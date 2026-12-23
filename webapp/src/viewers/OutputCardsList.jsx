import { lazy, useEffect, useMemo, useState } from "react";
import { useInView } from "react-intersection-observer";
import { Button, Intent } from "@blueprintjs/core";

import { useSelected, useUrlText, updateSelected } from "../hooks";
import { BitAccuracyForm, bit_accuracy_url_defaults } from "./bit_accuracy/utils";
import { OutputCard } from "./OutputCard";
import { useRunCard } from "./useRunCard";
import { explore } from "../components/tuning/explore";
import { Callout } from "../components/headings";
import { NonIdealState } from "../components/states";
import { RunsSection } from "../attention/RunsSection";
import { useSections } from "../attention/sections";
import "../attention/attention.css";

// ?by_parameters=1 only: loaded when it's shown
const ParameterCards = lazy(() => import("../components/tuning/ParameterCards").then(module => ({ default: module.ParameterCards })));


// Cards are light until they scroll into view: they only then fetch their files and render viewers.
// We render all the cards of usual batches, so that the browser's search (Ctrl+F) finds them.
// Batches with thousands of outputs are rendered incrementally, as users scroll down.
const all_at_once = 300;
const page_size = 100;
const no_attention = {};

// sections: the runs' sections (useComparison().grouping), or null for one list. attention: { [id]: attention_of }
function OutputCardsList({ type, project, config, metrics, new_commit, new_batch, ref_batch, controls, onControlsChange, onRegisterOutputOptions, onToggleDynamicOptionSync, labels, onShowFileOptions, sections = null, attention = no_attention }) {
  // bit-accuracy controls, saved in the URL. They don't add browser history entries.
  // onShowFileOptions: opens where users change them (the View options), else they're in a popover
  const { query, filter_batch_new } = useSelected();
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

  useRunCard(outputs);
  const [nb_shown, setNbShown] = useState(all_at_once);
  // the runs of folded sections aren't rendered: they don't count
  const { is_folded, fold } = useSections({ project, sections, onReveal: id => {
    if (outputs.findIndex(([output_id]) => String(output_id) === id) >= nb_shown) setNbShown(outputs.length);
  } });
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
  if (explored)
    // loaded on demand: the commit page's boundary (CiCommitResults.jsx) keeps the cards shown until its code is there
    return <ParameterCards
      explored={explored}
      ref_batch={ref_batch}
      metrics={metrics}
      card_props={{ project, config, metrics, commit: new_commit, controls, onControlsChange, type, onRegisterOutputOptions, onToggleDynamicOptionSync, labels }}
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
  const card = ([id, output]) => <OutputCard
    key={id}
    output_type={output.output_type}
    output_new={output}
    output_ref={ref_batch?.outputs?.[output.reference_id]}
    attention={attention[id]}
    project={project}
    config={config}
    metrics={metrics}
    commit={new_commit}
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
  const by_id = new Map(outputs.map(entry => [entry[0], entry]));
  // where each unfolded section starts among the cards rendered
  const starts = unfolded.map((_, index) => unfolded.slice(0, index).reduce((total, { ids }) => total + ids.length, 0));
  return (
    <>
      {incomplete && <Callout intent={Intent.PRIMARY} icon="info-sign" style={{ marginBottom: '10px' }}>
        <p>
          Cards load as you scroll: the browser's search (Ctrl+F) only finds those loaded.{" "}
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
      {!sections && <div className="qa-runs-cards">{outputs.slice(0, nb_shown).map(card)}</div>}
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
        >
          {start < nb_shown && section.ids.slice(0, nb_shown - start).map(id => by_id.get(id)).filter(Boolean).map(card)}
        </RunsSection>;
      })}
      {incomplete && <div ref={more_ref} style={{ height: '1px' }} />}
    </>
  );
}


export { OutputCardsList }
