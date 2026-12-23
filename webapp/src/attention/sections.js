// Which sections of the runs are folded.
import { useState } from "react";

import { starts_folded } from "../selectors/groups";
import { usePrefsStore } from "../stores/prefs";

const no_choices = {};

// { is_folded(section), fold(section, folded), unfold_for(id) }. What people fold or unfold is remembered, per project.
// unfold_for: to show a run. Only this time, as it isn't what they chose
export const useSections = ({ project, sections }) => {
  const choices = usePrefsStore(state => state.sectionsFolded?.[project ?? '']) ?? no_choices;
  const setSectionFolded = usePrefsStore(state => state.setSectionFolded);
  const [opened, setOpened] = useState(no_choices);
  const is_folded = section => !opened[section.key] && (choices[section.key] ?? starts_folded(section, sections));
  return {
    is_folded,
    fold: (section, folded) => {
      if (opened[section.key]) setOpened({ ...opened, [section.key]: false });
      setSectionFolded(project, section.key, folded, starts_folded(section, sections));
    },
    unfold_for: id => {
      const section = sections?.find(({ ids }) => ids.some(other => String(other) === String(id)));
      if (section && is_folded(section)) setOpened({ ...opened, [section.key]: true });
    },
  };
};
