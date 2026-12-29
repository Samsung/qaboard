// @ts-check
// Edits of the references a page compares with: adding, moving, naming, coloring them, showing several together.
// Each takes the selection (src/routing/selection.js) and returns the changes to give updateSelected()
import { side_color_count } from "../design/sideColors";

/** @import { Comparison, Selection, SelectionChanges, SideColor } from "../api/types" */
/**
 * A side of the selection, or of useComparison().references: its color is the whole color, `ticked` says if people ticked it.
 * What is missing is the default.
 * @typedef {{
 *   project?: string | null, commit_id?: string | null, batch?: string, filter?: string, label?: string,
 *   color?: number | SideColor, together?: boolean, ticked?: boolean,
 * }} AnySide
 */
/** @typedef {Omit<AnySide, "color"> & { color?: number }} ColoredSide */
/** What the functions below take: useSelected(), or resolved_selection() @typedef {Omit<Selection, "references"> & { references: AnySide[] }} AnySelection */

// The same results: we don't add them twice (users can duplicate a reference to change its batch or filter)
/** @type {(a: AnySide | null | undefined, b: AnySide | null | undefined) => boolean} */
export const same_side = (a, b) => !!a && !!b
  && (a.commit_id ?? null) === (b.commit_id ?? null)
  && a.project === b.project
  && (a.batch || 'default') === (b.batch || 'default')
  && (a.filter ?? '') === (b.filter ?? '');

/** @param {AnySelection} selected */
const new_side = selected => ({
  project: selected.new_project,
  commit_id: selected.new_commit_id,
  batch: selected.selected_batch_new,
  filter: selected.filter_batch_new,
  label: selected.label_new,
  color: selected.color_new,
});

// Only what goes in the URL: references from useComparison() have more
// References from useComparison() have their color, from side_color (src/design/sideColors.js), with its number
/** @type {(color: number | SideColor | undefined) => number | undefined} */
const color_number = color => typeof color === 'object' ? color?.slot : color;
// ...and say in `ticked` if users ticked them: their `together` is if they are shown together, e.g. not one at a time
/** @param {AnySide} side */
const is_ticked = side => (side.ticked ?? side.together) !== false;
/** @type {(side: AnySide) => ColoredSide} */
const as_side = ({ project, commit_id, batch, filter, label, color, ...side }) => ({ project, commit_id, batch, filter, label, color: color_number(color), together: is_ticked(side) });

// What we call the references: what users called them, else "ref", "ref 2", "ref 3"...
// The name is given when a reference is added and kept in the URL: moving or removing references doesn't rename the others.
// Without one (the first reference, links from before), the first is "ref", the others the next free "ref N".
/** @param {number} number */
export const ref_name = number => number === 1 ? 'ref' : `ref ${number}`;
// names we give, they stay with their place when the new and reference results are swapped
/** @type {(label: string | null | undefined) => boolean} */
export const is_default_name = label => !label || /^ref( \d+)?$/.test(label);

/** @type {(references: AnySide[]) => string[]} */
export const reference_names = references => {
  const used = new Set(references.map(r => r.label).filter(Boolean));
  let next = 2;
  const free = () => {
    while (used.has(ref_name(next))) next += 1;
    used.add(ref_name(next));
    return ref_name(next);
  };
  let first = !used.has('ref');
  return references.map(r => {
    if (r.label) return r.label;
    if (first) {
      first = false;
      used.add('ref');
      return 'ref';
    }
    return free();
  });
};

// The references with the names we gave them written down, so that they keep them wherever they go.
// The one called "ref" doesn't need it: it's the first without a name.
/** @type {<S extends AnySide>(references: S[]) => (S & { label: string })[]} */
const with_names = references => {
  const names = reference_names(references);
  return references.map((r, i) => ({ ...r, label: r.label || (names[i] === 'ref' ? '' : names[i]) }));
};

// The colors of what we compare: each keeps its own wherever it goes, so that users can tell which is which, e.g.
// when they drag a reference elsewhere, or swap it with the top results (the top results are then in its color).
// Changing the commit of a bar keeps its color. Those without one (by default, those we add, links from before) take the
// first free color, in order: the new results blue, the first reference purple... A color freed when a reference is
// removed is the next one we use. Past 5, they are gray (undefined).
// `color_new` is the new results' color, `references` sides with theirs. Returns their colors' numbers, for side_color
// (src/design/sideColors.js): [new, ...references].
/** @type {(color_new: number | undefined, references: AnySide[]) => (number | undefined)[]} */
export const side_colors = (color_new, references) => {
  const used = new Set();
  const colors = [color_new, ...references.map(r => r.color)].map(color => {
    color = color_number(color);
    if (color === undefined || used.has(color)) return undefined;
    used.add(color);
    return color;
  });
  let next = 0;
  return colors.map(color => {
    if (color !== undefined) return color;
    while (used.has(next)) next += 1;
    if (next >= side_color_count) return undefined;
    used.add(next);
    return next;
  });
};
// ...of the references only
/** @type {(references: AnySide[], color_new: number | undefined) => (number | undefined)[]} */
export const reference_colors = (references, color_new) => side_colors(color_new, references).slice(1);

// The references with their colors written down, so that they keep them wherever they go
/** @type {(references: AnySide[], color_new: number | undefined) => ColoredSide[]} */
const with_colors = (references, color_new) => {
  const colors = reference_colors(references, color_new);
  return references.map((r, i) => ({ ...r, color: colors[i] }));
};

// The colors only where they're needed to get them back, so that URLs stay short: new is blue anyway, the first
// reference purple... Returns the color of the new results, and the references.
/** @type {(color_new: number | undefined, references: AnySide[]) => { color_new?: number, references: ColoredSide[] }} */
const needed_colors = (color_new, references) => {
  const colors = side_colors(color_new, references);
  /** @type {ColoredSide[]} */
  let sides = [{ color: colors[0] }, ...references.map((r, i) => ({ ...r, color: colors[i + 1] }))];
  for (let i = 0; i < sides.length; i++) {
    const without = sides.map((r, j) => j === i ? { ...r, color: undefined } : r);
    if (side_colors(without[0].color, without.slice(1)).every((color, j) => color === colors[j])) sides = without;
  }
  return { color_new: sides[0].color, references: sides.slice(1) };
};

// The name of a reference we add: the next "ref N" (never "ref": it's the one users start with)
/** @type {(references: AnySide[], names?: string[]) => string} */
const next_ref_name = (references, names = reference_names(references)) => {
  let number = 2;
  while (names.includes(ref_name(number))) number += 1;
  return ref_name(number);
};

// The name of a copy: "ref 3" for one of our names, else "ISP v2 copy", "ISP v2 copy 2"...
/** @type {(references: AnySide[], index: number) => string} */
const copy_name = (references, index) => {
  const names = reference_names(references);
  const name = names[index];
  if (is_default_name(name)) return next_ref_name(references, names);
  const base = `${name} copy`;
  let copy = base, number = 2;
  while (names.includes(copy)) copy = `${base} ${number++}`;
  return copy;
};

// Swapping the new results with a reference: names users gave follow their results, "new" and "ref N" stay in place.
// Returns the labels of the new results and of the reference's place.
/** @type {(label_new: string, references: AnySide[], index: number) => { label_new: string, label_ref: string }} */
const swapped_labels = (label_new, references, index) => {
  const label_ref = references[index].label ?? '';
  const new_label = is_default_name(label_ref) ? '' : label_ref;
  if (label_new) return { label_new: new_label, label_ref: label_new };
  if (is_default_name(label_ref)) return { label_new: new_label, label_ref };
  return { label_new: new_label, label_ref: next_ref_name(references.filter((_, i) => i !== index)) };
};

// The selection changes to show `references` (a list of sides), with the one at `index` compared with the new commit.
// Those without a color get one: give them theirs with with_colors before moving or removing references.
// `color_new`: the color of the new results, from the selection
/** @type {(references: AnySide[], index: number, color_new: number | undefined) => SelectionChanges} */
export const references_changes = (references, index, color_new) => {
  const needed = needed_colors(color_new, references);
  references = needed.references;
  const shown = /** @type {ColoredSide} */ (references[index]);
  return {
    color_new: needed.color_new,
    ref_project: shown.project,
    ref_commit_id: shown.commit_id ?? undefined,
    selected_batch_ref: shown.batch || 'default',
    filter_batch_ref: shown.filter ?? '',
    label_ref: shown.label ?? '',
    color_ref: shown.color,
    other_refs: references.filter((_, i) => i !== index).map(as_side),
    ref_index: index,
  };
};

// What to change in the selection to... (pure: they take the selection, and return the changes for updateSelected)
// ...compare the new commit with another of the references. As many stay shown together: the one it replaces takes its
// tick (shown if it was), so that cycling through the references (r) doesn't end up showing, and loading, them all.
// `keep_shown`: the one it replaces stays as it was shown, e.g. when users pick a hidden reference as the baseline
/** @type {(selected: AnySelection, index: number, options?: { keep_shown?: boolean }) => SelectionChanges} */
export const show_reference = (selected, index, { keep_shown = false } = {}) => {
  const { references, ref_index, color_new } = selected;
  if (!references[index]) return {};
  const swapped = references.map((r, i) => i === ref_index ? { ...as_side(r), together: keep_shown || is_ticked(references[index]) } : r);
  return references_changes(swapped, index, color_new);
};

// ...show a reference together with the primary, or not anymore. The primary is always shown while it's the base.
// When the new results are the base, unticking the primary hides it: the next reference shown (else the one before)
// becomes the one compared. The last reference shown stays: there's always one.
/** @type {(selected: AnySelection, index: number) => SelectionChanges} */
export const toggle_together = (selected, index) => {
  const { references, ref_index, color_new } = selected;
  if (!references[index]) return {};
  if (index === ref_index) {
    const next = handover_of(selected);
    if (next === null) return {};
    return references_changes(references.map((r, i) => i === ref_index ? { ...as_side(r), together: false } : r), next, color_new);
  }
  return references_changes(references.map((r, i) => i === index ? { ...as_side(r), together: !is_ticked(r) } : r), ref_index, color_new);
};

// The reference that becomes the one compared if the primary is hidden, or null when it can't be: it's the base, or
// no other reference is shown
/** @type {(selected: AnySelection) => number | null} */
export const handover_of = ({ references, ref_index, base }) => {
  if (base !== 'new') return null;
  const ticked = references.map((r, i) => i !== ref_index && is_ticked(r) ? i : null).filter(i => i !== null);
  return ticked.find(i => i > ref_index) ?? ticked.at(-1) ?? null;
};

// ...make the new results ('new') or a reference (its index) the base: what the image viewers compare the other images
// with, and what the metrics' changes are relative to. A reference that is the base is the one compared; `r` moves
// both. The base is always shown (the reference compared is, see toggle_together): picking a hidden reference shows
// it, and what was the base stays shown. The UI calls it the baseline.
/** @type {(selected: AnySelection, index: number | "new") => SelectionChanges} */
export const set_base = (selected, index) => index === 'new'
  ? { base: 'new' }
  : { ...show_reference(selected, index, { keep_shown: true }), base: 'reference' };

// The selection the functions above need, with what the page knows: the references with the commits' ids found
// (e.g. the default reference's), and the new commit's (useComparison())
/** @param {Pick<Comparison, "selected" | "references" | "new_commit">} comparison */
export const resolved_selection = ({ selected, references, new_commit }) => ({
  ...selected,
  references,
  new_commit_id: selected.new_commit_id || new_commit?.id || null,
});

// ...show the references together ('all'), or one at a time ('one'): the link says it, whatever its readers last chose.
// Together with every other reference unticked would show nothing more: they are ticked again.
/** @type {(selected: AnySelection, mode: "all" | "one") => SelectionChanges} */
export const set_together_mode = (selected, mode) => {
  const { references, ref_index, color_new } = selected;
  const none_ticked = references.length > 1 && !references.some((r, i) => i !== ref_index && is_ticked(r));
  return {
    ...(mode === 'all' && none_ticked ? references_changes(references.map(r => ({ ...as_side(r), together: true })), ref_index, color_new) : {}),
    together_mode: mode,
  };
};

// ...add a reference, and show it. If we have it already, we show it. It's named "ref 2", "ref 3"... unless given a label,
// and gets the first free color. It's ticked, like the others by default: shown with them when they are together.
// `copy`: added even if it's a reference already
// `keep`: it's shown next to the others, and the one compared (the baseline) stays: when the page shows them together.
// Without a reference (users removed it), it takes its place.
/** @type {(selected: AnySelection, side: AnySide, options?: { copy?: boolean, keep?: boolean }) => SelectionChanges} */
export const add_reference = (selected, side, { copy = false, keep = false } = {}) => {
  const { color_new, ref_index } = selected;
  if (selected.references.length === 1 && selected.references[0].commit_id === '')
    return update_reference(selected, 0, { project: selected.project, batch: 'default', filter: '', ...side });
  const references = with_colors(selected.references, color_new);
  const side_ = { project: selected.project, batch: 'default', filter: '', ...side, color: undefined };
  const existing = references.findIndex(r => same_side(r, side_));
  if (existing >= 0 && !copy) return keep
    ? references_changes(references.map((r, i) => i === existing && i !== ref_index ? { ...as_side(r), together: true } : r), ref_index, color_new)
    : references_changes(references, existing, color_new);
  if (!side_.label) side_.label = next_ref_name(references);
  return references_changes([...references, side_], keep ? ref_index : references.length, color_new);
};

// ...remove a reference. Removing the one shown shows the next one. The last one can't be removed.
// The others keep their names: we write those we gave, e.g. the first "ref" when it's not first anymore.
// They keep their colors too: the one freed goes to the first gray reference, else to the next one added.
/** @type {(selected: AnySelection, index: number) => SelectionChanges} */
export const remove_reference = (selected, index) => {
  const { references, ref_index, color_new } = selected;
  if (references.length <= 1) return {};
  const remaining = with_colors(with_names(references), color_new).filter((_, i) => i !== index);
  const shown = index === ref_index ? Math.min(index, remaining.length - 1) : ref_index - (index < ref_index ? 1 : 0);
  return references_changes(remaining, shown, color_new);
};

// ...swap a reference with the top results: it goes in the top bar, and the top results take its place in the
// references, shown in the bottom bar. Both bars change, nothing else: the same comparison, reversed.
// Colors follow their results: the top bar takes the reference's color, and the reference's place the top's.
// `keep`: the reference compared (the baseline) stays the one compared, when it's not the one swapped
/** @type {(selected: AnySelection, index: number, options?: { keep?: boolean }) => SelectionChanges} */
export const swap_with_top = (selected, index, { keep = false } = {}) => {
  const { references, ref_index } = selected;
  const side = references[index];
  if (!side?.commit_id || !selected.new_commit_id) return {};
  const [color_new, ...colors] = side_colors(selected.color_new, references);
  const named = with_names(references).map((r, i) => ({ ...r, color: colors[i] }));
  const labels = swapped_labels(selected.label_new, named, index);
  const swapped = named.map((r, i) => i === index ? { ...new_side(selected), label: labels.label_ref, color: color_new, together: is_ticked(r) } : r);
  return {
    ...references_changes(swapped, keep ? ref_index : index, colors[index]),
    new_project: side.project,
    new_commit_id: side.commit_id,
    selected_batch_new: side.batch || 'default',
    filter_batch_new: side.filter ?? '',
    label_new: labels.label_new,
  };
};

// ...move a reference elsewhere in the list, e.g. by dragging it. The one shown stays shown, they all keep their names
// and colors.
/** @type {(selected: AnySelection, from: number, to: number) => SelectionChanges} */
export const move_reference = (selected, from, to) => {
  const { references, ref_index, color_new } = selected;
  if (to < 0 || to >= references.length || from === to) return {};
  const named = with_colors(with_names(references), color_new);
  const moved = named.filter((_, i) => i !== from);
  moved.splice(to, 0, named[from]);
  return references_changes(moved, moved.indexOf(named[ref_index]), color_new);
};

// ...add a copy of a reference next to it, and show it: to change its batch or filter, and compare both.
// A name people gave makes "<name> copy". The names we give aren't written in links (comparison/names.js)
// `keep`: like for add_reference
/** @type {(selected: AnySelection, index: number, options?: { keep?: boolean }) => SelectionChanges} */
export const duplicate_reference = (selected, index, { keep = false } = {}) => {
  const { references, ref_index, color_new } = selected;
  const named = with_colors(with_names(references.map(as_side)), color_new);
  const copy = { ...named[index], label: copy_name(references, index), color: undefined, together: true };
  const shown = !keep ? index + 1 : ref_index > index ? ref_index + 1 : ref_index;
  return references_changes([...named.slice(0, index + 1), copy, ...named.slice(index + 1)], shown, color_new);
};

// ...change a reference's batch or filter (`changes`: {batch, filter}), wherever it is: it stays where it is
/** @type {(selected: AnySelection, index: number, changes: AnySide) => SelectionChanges} */
export const update_reference = (selected, index, changes) => {
  const { references, ref_index, color_new } = selected;
  const named = with_colors(with_names(references.map(as_side)), color_new);
  return references_changes(named.map((r, i) => i === index ? { ...r, ...changes } : r), ref_index, color_new);
};

// ...call a reference something else, '' for its default name
/** @type {(selected: AnySelection, index: number, label: string) => SelectionChanges} */
export const rename_reference = (selected, index, label) => {
  const { references, ref_index, color_new } = selected;
  return references_changes(references.map((r, i) => i === index ? { ...r, label } : r), ref_index, color_new);
};

// ...swap the new results and the reference shown
// Their colors follow them too.
/** @type {(selected: AnySelection) => SelectionChanges} */
export const switch_new_and_reference = selected => {
  const { references, ref_index } = selected;
  const labels = swapped_labels(selected.label_new, with_names(references), ref_index);
  const [color_new, ...colors] = side_colors(selected.color_new, references);
  const swapped = references.map((r, i) => i === ref_index
    ? { ...new_side(selected), label: labels.label_ref, color: color_new }
    : { ...r, color: colors[i] });
  return {
    ...references_changes(swapped, ref_index, colors[ref_index]),
    new_project: selected.ref_project,
    ref_project: selected.new_project,
    new_commit_id: selected.ref_commit_id,
    ref_commit_id: selected.new_commit_id,
    selected_batch_new: selected.selected_batch_ref,
    selected_batch_ref: selected.selected_batch_new,
    filter_batch_new: selected.filter_batch_ref,
    filter_batch_ref: selected.filter_batch_new,
    ...labels,
  };
};
