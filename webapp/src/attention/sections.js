// Which sections of the runs are folded, and going to a run that may be in one.
import { useEffect, useState } from "react";
import { create } from "zustand";

import { starts_folded } from "../selectors/groups";
import { usePrefsStore } from "../stores/prefs";

const no_choices = {};
// the run to go to: { id }, a new object each time
const useRevealed = create(() => ({ run: null }));
// Brings a run's card into view, unfolding its section
export const reveal_run = id => useRevealed.setState({ run: { id: String(id) } });

// { is_folded(section), fold(section, folded) }. What people fold or unfold is remembered, per project.
// onReveal(id): before we go to a run, e.g. to render it
export const useSections = ({ project, sections, onReveal }) => {
  const choices = usePrefsStore(state => state.sectionsFolded?.[project ?? '']) ?? no_choices;
  const setSectionFolded = usePrefsStore(state => state.setSectionFolded);
  // unfolded to show a run: only this time
  const [opened, setOpened] = useState(no_choices);
  const run = useRevealed(state => state.run);
  const [seen, setSeen] = useState(run);
  if (run !== seen) {
    setSeen(run);
    const section = run && sections?.find(({ ids }) => ids.some(id => String(id) === run.id));
    if (section) setOpened({ ...opened, [section.key]: true });
    if (run) onReveal?.(run.id);
  }
  useEffect(() => {
    if (!run) return;
    document.querySelector(`.output-card[data-output-id="${CSS.escape(run.id)}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    // once: not again when the cards come back, e.g. from another view
    useRevealed.setState({ run: null });
  }, [run]);
  return {
    is_folded: section => !opened[section.key] && (choices[section.key] ?? starts_folded(section, sections)),
    fold: (section, folded) => {
      if (opened[section.key]) setOpened({ ...opened, [section.key]: false });
      setSectionFolded(project, section.key, folded, starts_folded(section, sections));
    },
  };
};
