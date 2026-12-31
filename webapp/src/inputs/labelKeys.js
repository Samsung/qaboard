// The labels people have at hand when they mark regions in a set: on the keys 1-9, and those they used last.
// - The keys: the set's most used labels at first, then what people choose. Kept with their account, so that 2 is "truck" tomorrow
//   too. A label they use goes on the next free key; none moves by itself.
// - The last used: forgotten when the page is reloaded.
import { create } from "zustand";
import { useQuery } from "@tanstack/react-query";

import { usePrefsStore } from "../stores/prefs";
import { ref } from "../publicIds";
import { clean_labels, groupLabelsQuery } from "./annotations";

export const max_keys = 9;
const max_recent = 20;

const useRecentStore = create()(() => ({}));

export const useLabelKeys = (project, group) => {
  const id = group ? String(ref(group)) : '';
  const chosen = usePrefsStore(state => state.annotationLabels?.[id]);
  const save = usePrefsStore(state => state.setAnnotationLabels);
  const recent = useRecentStore(state => state[id]) ?? none;
  const { data: known = none } = useQuery(groupLabelsQuery(group?.id, '', project));
  const keys = Array.isArray(chosen) ? chosen.slice(0, max_keys) : known.slice(0, max_keys).map(({ label }) => label);
  return {
    // the label of the key 1 first
    keys,
    // the last used first
    recent,
    setKeys: labels => save(id, clean_labels(labels).slice(0, max_keys)),
    used: labels => {
      const next = clean_labels([...keys, ...labels]).slice(0, max_keys);
      if (!Array.isArray(chosen) || next.length !== keys.length) save(id, next);
      useRecentStore.setState(state => ({ [id]: clean_labels([...labels, ...(state[id] ?? none)]).slice(0, max_recent) }));
    },
    // the set that the first region made has what was said before it had an id
    move: made => {
      const to = String(ref(made));
      if (to === id) return;
      // as they are now: it's called once the region is saved, and people used other labels meanwhile
      const now = usePrefsStore.getState().annotationLabels?.[id];
      save(to, Array.isArray(now) ? now.slice(0, max_keys) : keys);
      useRecentStore.setState(state => ({ [to]: state[id] ?? none }));
    },
  };
};
const none = [];

// What the field suggests for what's typed: [{label, key?, count?, is_new?}], the first being what Enter saves.
// Nothing typed: the last used first. Else what's typed, as it is, new or not: "car" isn't "car-truck". Then the labels that start with it,
// and those that have it: Tab takes the first of these (`completes`: its index), the arrows any.
export const suggest = (typed, { keys = [], recent = [], known = [], taken = [], max = 8 }) => {
  const text = typed.trim().toLowerCase();
  const counts = new Map(known.map(({ label, count }) => [label, count]));
  const all = clean_labels([...recent, ...keys, ...counts.keys()]).filter(label => !taken.includes(label));
  const option = label => ({ label, key: keys.indexOf(label) + 1 || undefined, count: counts.get(label) });
  if (!text) return { options: all.slice(0, max).map(option), completes: null };
  // the case they gave it before
  const exact = all.find(label => label === typed.trim()) ?? all.find(label => label.toLowerCase() === text);
  const longer = all.filter(label => label.toLowerCase() !== text);
  const found = [...longer.filter(label => label.toLowerCase().startsWith(text)), ...longer.filter(label => !label.toLowerCase().startsWith(text) && label.toLowerCase().includes(text))].slice(0, max - 1);
  return {
    options: [exact ? option(exact) : { label: typed.trim(), is_new: true }, ...found.map(option)],
    completes: !exact && found[0]?.toLowerCase().startsWith(text) ? 1 : null,
  };
};
