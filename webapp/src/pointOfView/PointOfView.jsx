// What to say of the results at a glance: a sentence or two, and the run to open first. Not a list: the page has the runs. Rules
// write it (rules.js) from what the page has already (facts.js): it follows the filter.
//
// When runs failed, it goes in the box that lists them (FailedRunsCallout in commitPage/messages.jsx), else in its own.
import { useMemo, useState } from "react";
import { Button, Icon } from "@blueprintjs/core";

import { goToRun, run_element } from "../routing/currentRun";
import { is_default_name } from "../comparison/references";
import { updateSelected } from "../routing/selection";
import { facts_of } from "./facts";
import { view_of } from "./rules";
import styles from "./PointOfView.module.css";

// The colors of the page's sections (App.css --qa-kind-*). Never a tick: it isn't a verdict
const tones = {
  look: { icon: 'eye-open', color: 'var(--qa-kind-regressed)' },
  mixed: { icon: 'comparison', color: 'var(--qa-kind-missed)' },
  fine: { icon: 'info-sign', color: 'var(--qa-kind-unmatched)' },
};

// What to say of the results shown (useComparison()), or null: not loaded, or nothing to say. `about`: how many runs, with a filter
export const usePointOfView = ({ new_commit, ref_commit, new_batch, ref_batch, attention, metrics, labels, selected, selected_batch_new, selected_batch_ref }) => {
  const { new_project, ref_project, filter_batch_new, filter_batch_ref } = selected;
  const same_label = selected_batch_new === selected_batch_ref;
  // a batch compared with itself, e.g. of a project's first commit, says nothing
  const is_itself = new_commit?.id === ref_commit?.id && same_label;
  const is_loaded = !!new_commit?.is_loaded && !!ref_commit?.is_loaded;
  const nb_shown = new_batch?.filtered?.outputs.length ?? 0;
  // the runs are of one project. Of a single run among others, its card says as much
  const enabled = is_loaded && new_project === ref_project && !is_itself && nb_shown > (filter_batch_new ? 1 : 0);
  const reference = is_default_name(labels?.reference) ? 'the reference' : labels.reference;
  const versus = `${labels?.new || 'new'} vs ${labels?.reference || 'the reference'}`;
  return useMemo(() => {
    if (!enabled) return null;
    const view = view_of(facts_of({ new_batch, ref_batch, attention, metrics, reference, same_label, filtered: !!filter_batch_new || !!filter_batch_ref }));
    return view.text || view.failures ? { ...view, versus, about: filter_batch_new ? nb_shown : null } : null;
  }, [enabled, versus, new_batch, ref_batch, attention, metrics, reference, same_label, filter_batch_new, filter_batch_ref, nb_shown]);
};

// To the run's card, tile or row when the page has it, else to its card in Visualizations
const open_run = run => {
  goToRun(run);
  const element = run_element(run);
  if (element) element.scrollIntoView?.({ block: 'center' });
  else updateSelected({ selected_views: 'visualizations', current_run: run });
};

// Names come from runs: always text, never HTML. children: before the button of the details, under the text
const Text = ({ view, className, children }) => {
  const [open, setOpen] = useState(false);
  const toggle = view.details.length > 0 && <Button size="small" variant="minimal" icon={open ? 'chevron-up' : 'chevron-down'} aria-expanded={open} onClick={() => setOpen(!open)}>
    {open ? 'Less' : 'Details'}
  </Button>;
  return <div className={className} data-testid="point-of-view">
    <p>{!!view.versus && <span className={styles.about}>{view.versus}: </span>}{!!view.about && <span className={styles.about}>Of the {view.about} runs shown: </span>}{[view.failures, view.text].filter(Boolean).join(' ')}{!children && <> {toggle}</>}</p>
    {children && <div className={styles.row}>{children}{toggle}</div>}
    {open && <ul className={styles.details}>{view.details.map(text => <li key={text}>{text}</li>)}</ul>}
  </div>;
};

// In the box of the runs that failed, above them
export const PointOfViewText = ({ view }) => <Text view={view} className={styles.with_failures}/>;

export const PointOfView = ({ view }) => {
  // without a failed run, there is nothing to say of failures
  if (!view.text) return null;
  const { icon, color } = tones[view.tone] ?? tones.fine;
  return <section className={styles.view} aria-label="At a glance" style={{ '--tone': color }}>
    <Icon icon={icon} size={18} className={styles.icon}/>
    <Text view={{ ...view, failures: '' }} className={styles.body}>
      {view.start && <>Start with <Button size="small" variant="outlined" title={view.start.what} onClick={() => open_run(view.start.run_id)}>{view.start.name}</Button></>}
    </Text>
  </section>;
};
