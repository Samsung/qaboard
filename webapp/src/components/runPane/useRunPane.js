// The run pane of the commit page: the run it shows, what changed in it, and its room next to the View options.
import { useCallback, useEffect, useMemo } from "react";

import { openRun, closeRun, useCurrentRunStore, useShownRuns } from "../../routing/currentRun";
import { is_named, ref } from "../../publicIds";
import { is_running } from "../../runs/runStatus";
import { usePrefsStore } from "../../stores/prefs";
import { is_metrics_view } from "../../routing/views";
import { is_dense } from "../../layouts/layout";
import { matching_output } from "../../matching/match";
import { attention_metrics, attention_of } from "../../selectors/attention";
import { useIsPhone } from "../../sider/siderState";
import { useContentWidth, useSidePanelExpanded, useSidePanelWidth } from "../SidePanel";
import { pane_layout } from "./layout";

// The views whose runs open in the pane: the cards have their outputs already, the Summary shows no run
const opens_runs = (views, layout) => views.some(view => (is_metrics_view(view) && view !== 'summary') || (view === 'visualizations' && is_dense(layout)));

const no_outputs = {};

/**
 * comparison: useComparison(). runs_layout: how Visualizations shows the runs (src/layouts/layout.js).
 * => {
 *   opens: (output) => boolean, for OpensRunsContext, or null where runs don't open,
 *   run: { output, output_ref, attention }, or null when the pane is closed,
 *   layout: pane_layout(...),
 *   options: { expanded, setExpanded, size }: the View options, that fold while the pane needs their room
 * }
 */
export const useRunPane = ({ comparison, runs_layout }) => {
  const { new_batch, ref_batch, ref_lookup, metrics, selected, selected_views, attention: attentions } = comparison;
  const outputs = new_batch?.outputs ?? no_outputs;
  const filtered = new_batch?.filtered?.outputs;
  const enabled = opens_runs(selected_views, runs_layout);

  // for the views that don't say which runs they show
  const batch_runs = useMemo(() => (filtered ?? [])
    .map(id => outputs[id])
    .filter(output => output && !output.is_pending && output.output_type !== 'optim_iteration')
    .map(ref), [filtered, outputs]);
  useShownRuns(batch_runs, { batch: true });

  // links can have a run's integer id, the key of `outputs`: its public id replaces it
  const public_id = useCurrentRunStore(state => outputs[state.run]?.public_id ?? null);
  useEffect(() => {
    if (public_id !== null) openRun(public_id);
  }, [public_id]);

  // where runs don't open, the page doesn't render at each step
  const current = useCurrentRunStore(state => enabled ? state.run : null);
  // a run of another commit, or deleted since: no pane
  const output = useMemo(() => current === null ? undefined : Object.values(outputs).find(output => is_named(output, current)), [outputs, current]);

  const used_metrics = new_batch?.used_metrics;
  const rules = selected?.reference_rules;
  const run = useMemo(() => {
    if (!output) return null;
    // only the runs the filter keeps are matched and compared with their reference run
    let shown = output, output_ref = ref_batch?.outputs?.[output.reference_id];
    if (!('reference_match' in output) && ref_batch) {
      const { output_ref: found, mismatch, match } = matching_output({ output, batch: ref_batch, index: ref_lookup, rules });
      output_ref = found.id === undefined ? undefined : found;
      shown = { ...output, reference_id: found.id, reference_mismatch: mismatch, reference_match: match };
    }
    const attention = attentions?.[output.id] ?? attention_of(shown, output_ref, attention_metrics(metrics, used_metrics), metrics.available_metrics);
    return { output: shown, output_ref, attention };
  }, [output, ref_batch, ref_lookup, rules, metrics, used_metrics, attentions]);

  // the View options and the pane: when both don't fit, opening one closes the other
  const [options_expanded, setOptionsExpanded] = useSidePanelExpanded();
  const options_size = useSidePanelWidth();
  const layout = pane_layout({
    content_width: useContentWidth(),
    phone: useIsPhone(),
    options: { shown: true, expanded: options_expanded, width: options_size[0] },
    wanted: usePrefsStore(state => state.runPaneWidth),
  });
  const options_fold = run !== null && !layout.options_fit;
  // what people chose isn't changed by the pane: the options are back once it's closed
  const setExpanded = useCallback(expanded => {
    if (expanded && options_fold) closeRun({ focus: false });
    setOptionsExpanded(expanded);
  }, [options_fold, setOptionsExpanded]);

  const opens = useMemo(
    () => enabled ? output => outputs[output?.id] !== undefined && (!output.is_pending || is_running(output)) : null,
    [enabled, outputs],
  );
  return { opens, run, layout, options: { expanded: options_expanded && !options_fold, setExpanded, size: options_size } };
};
