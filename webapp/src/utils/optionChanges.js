// Which values of a visualization's option (the stages of a pipeline, the frames of a sequence...) have the same files as
// the reference, from the hashes in both manifests: the control of the option marks them (components/DynamicOptionControl)
import { compare_data } from "./sameData";
import { generateViewPaths } from "./dynamicOptions";

// { [value]: 'same' | 'different' }, without the values we can't tell: files without a hash, or that the reference lacks.
// A value is different when a file it shows is, in any of the `views` that use the option. `selected`: the values of the
// options, like generateViewPaths takes them: a path can have several.
export const option_changes = (option, name, { views, selected, manifests }) => {
  const changes = {};
  if (!manifests?.new || !manifests.reference) return changes;
  const using = views.filter(view => option.views?.includes(view.name) && (view.display ?? 'single') === 'single');
  for (const value of option.values ?? []) {
    const states = using.flatMap(view => generateViewPaths(view, { ...selected, [name]: [value] }, manifests))
      .filter(path => manifests.new[path] && manifests.reference[path])
      .map(path => compare_data(path, manifests.new[path], manifests.reference[path]));
    if (states.includes('different')) changes[value] = 'different';
    else if (states.length > 0 && states.every(state => state === 'same')) changes[value] = 'same';
  }
  return changes;
};

// What a slider marks: [{ state, from, to }], from and to: numbers. Each value, or when there are too many for a dot each,
// those in a row that are in the same state
const MAX_DOTS = 30;
export const runs_of_changes = (option, changes) => {
  const runs = [];
  const merge = option.max - option.min >= MAX_DOTS;
  for (let number = option.min; number <= option.max; number++) {
    const state = changes[option.toRaw[number]];
    if (!state) continue;
    const last = runs.at(-1);
    if (merge && last?.state === state && last.to === number - 1) last.to = number;
    else runs.push({ state, from: number, to: number });
  }
  return runs;
};
