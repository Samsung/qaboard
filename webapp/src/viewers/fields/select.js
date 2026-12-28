// Which plane of the reference's file goes with the one shown of the new run's.
import { format_step, same_step } from './grid';

const step_at = ({ unit, calendar, values }, index) => ({ unit, calendar, index, value: values?.[index] });

// variable: the new file's, at: the indices of its steps. => { variable: the index of the reference's, at }, or { missing }: why
// there's none, for people. The same name, and the same places along the other dimensions: by their coordinates when both
// files have them (the reference can have more time steps), else by their index.
export const matching_plane = (variable, at, reference) => {
  const index = reference.findIndex(({ name }) => name === variable.name);
  if (index < 0) return { missing: `has no ${variable.name || 'such variable'}` };
  const other = reference[index];
  if (other.steps.length !== variable.steps.length || other.steps.some(({ name }, i) => name !== variable.steps[i].name))
    return { missing: `has other dimensions for ${variable.name || 'this array'}` };
  const matched = [];
  for (const [i, step] of variable.steps.entries()) {
    const wanted = step_at(step, at[i]);
    const theirs = other.steps[i];
    let found = at[i];
    if (step.values && theirs.values) {
      // most often at the same index
      const is_same = k => k < theirs.size && same_step(wanted, step_at(theirs, k));
      if (!is_same(found)) found = theirs.values.findIndex((_, k) => is_same(k));
    }
    if (found < 0 || found >= theirs.size) return { missing: `has nothing at ${step.name} ${format_step(wanted)}` };
    matched.push(found);
  }
  return { variable: index, at: matched };
};
