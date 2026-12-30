// The layers of a run's image (src/image-viewer/layers.js): what it can show over the image, and what shows.
//
// - What's about the run shows by default: the annotations it used, the boxes it logged and its reference's. When it has none, the
//   regions its settings give (`roi`). The other sets of annotations are listed, off, unless the run asks for them (`view.images.annotations`).
// - What people choose is for every run of the project's pages, at once and later (the preference `imageLayers`, that follows them to their
//   other browsers). It's kept by what the layer is, never by run or image: { [key]: { on, name } }, for a layer or a namespace.
//   It wins over the defaults and over what runs ask.
// - So are the labels they hide (`label:person`) and the lowest score they want to see (`score`), in all the layers.
import { group_owner } from '../../inputs/annotations';
import { USED_GROUP, automatic_color, run_annotations } from './regionProviders';

const THIS_RUN = 'This run';
const ANNOTATIONS = 'Annotations';

// "noise/" for noise/flat-areas: its first part, null for a name without parts
export const namespace_of = name => typeof name === 'string' && name.indexOf('/') > 0 ? name.slice(0, name.indexOf('/') + 1) : null;
export const namespace_key = namespace => `ns:${namespace}`;
export const set_key = set => `set:${set.public_id ?? set.id}`;
export const logged_key = (group, reference = false) => `logged${reference ? '-ref' : ''}${group ? `:${group}` : ''}`;

// What people chose for a layer: itself, else its namespace. undefined: nothing
const chosen = (layer, choices) => choices?.[layer.id]?.on ?? (layer.group ? choices?.[namespace_key(layer.group)]?.on : undefined);
export const is_layer_on = (layer, choices) => chosen(layer, choices) ?? !!layer.by_default;

// The choices once people turned a layer or a whole namespace on or off. A namespace's replaces those of its sets
export const with_choice = (choices, layers, { shown, layers: ids, group }) => {
  if (group !== undefined) {
    const others = Object.entries(choices ?? {}).filter(([key, { name }]) => !(key.startsWith('set:') && namespace_of(name) === group));
    return { ...Object.fromEntries(others), [namespace_key(group)]: { on: shown, name: group } };
  }
  return { ...choices, ...Object.fromEntries(ids.flatMap(id => {
    const layer = layers.find(l => l.id === id);
    // `also`: one layer for the boxes of both sides
    return [id, ...(layer?.also ?? [])].map(key => [key, { on: shown, name: layer?.label ?? id }]);
  })) };
};

const same_boxes = (a, b) => a.length === b.length && a.every((box, i) => ['x', 'y', 'w', 'h', 'label'].every(key => box[key] === b[i][key]));
const is_truth = group => /truth|^gt$|target|expected/i.test(group);
// What the run found, as people name it. Else the only group, unless its name says it's about errors: an image where nothing else was logged
// doesn't change the colors
const is_found = group => group === '' || /^(pred|detect|infer|found|output|result)/i.test(group);
const is_error = group => /miss|false|error|wrong|^f[np]$/i.test(group);
const main_group = groups => groups.find(is_found) ?? (groups.filter(group => !is_truth(group)).length === 1 ? groups.find(group => !is_truth(group) && !is_error(group)) : undefined);

// The boxes the run and its reference logged with the image, a layer per group (prediction, ground truth...). The new run's are in its
// color, solid; the reference's in its own, dashed. Those that are the same on both sides are one layer
// (`merge`: false for the thumbnails, that have their own on each side)
export const logged_layers = ({ boxes = [], boxes_ref = [], names = {}, colors = {}, merge = true }) => {
  const by_group = list => Map.groupBy ? Map.groupBy(list, box => box.group ?? '') : list.reduce((groups, box) => groups.set(box.group ?? '', [...(groups.get(box.group ?? '') ?? []), box]), new Map());
  const sides = [by_group(boxes ?? []), by_group(boxes_ref ?? [])];
  const groups = [...new Set(sides.flatMap(side => [...side.keys()]))];
  const [name_new, name_ref] = [names.new ?? 'new', names.reference ?? 'reference'];
  // the side's color is for what the run found. The truth, and other groups, have the color of their name: the same on all the images
  const main = main_group(groups);
  const color_of = (group, side) => group === main && colors[side] ? colors[side] : automatic_color(group);
  const compared = sides[1].size > 0;
  const layer = (group, side, regions, fields) => ({
    id: logged_key(group, side === 'reference'), section: THIS_RUN, by_default: true, regions, color: color_of(group, side), line: side === 'reference' ? 'dashed' : 'solid',
    description: `The boxes ${side === 'reference' ? name_ref : name_new} logged with this image`, ...fields,
  });
  return groups.flatMap(group => {
    const [of_new, of_ref] = sides.map(side => side.get(group));
    if (merge && of_new && of_ref && same_boxes(of_new, of_ref)) return [layer(group, 'new', of_new, { also: [logged_key(group, true)], label: group || 'Boxes', owner: `${name_new} and ${name_ref}, the same` })];
    const label = name => group ? `${group} · ${name}` : `Boxes of ${name}`;
    return [
      ...(of_new ? [layer(group, 'new', of_new, { label: compared ? label(name_new) : group || 'Boxes logged with the image' })] : []),
      ...(of_ref ? [layer(group, 'reference', of_ref, { label: label(name_ref) })] : []),
    ];
  });
};

// Those of an app's source, or QA-Board's sets: { groups, regions } as layers
const group_layers = ({ groups = [], regions = [] }, layer_of) => {
  const by_group = new Map(groups.map(group => [group.id, []]));
  for (const { color, ...region } of regions) by_group.get(region.group)?.push(color ? { ...region, color } : region);
  return groups.map(group => ({ line: 'dotted', by_default: false, regions: by_group.get(group.id), ...layer_of(group) }));
};

// `found`: the sets' annotations of the input, undefined while the server is asked. `asked`: the run's `view.images.annotations`
export const annotation_layers = (found, output, asked, choices) => {
  const used_layer = { id: USED_GROUP, by_default: asked !== false };
  const names = new Set((asked || []).map(({ set }) => set));
  return group_layers(run_annotations(found, output, is_layer_on(used_layer, choices)), group => group.id === USED_GROUP
    ? { ...used_layer, section: THIS_RUN, label: 'Used by this run', color: group.color, description: 'The annotations this run used, as they were then' }
    : {
      id: set_key(group), section: ANNOTATIONS, label: group.label, group: namespace_of(group.label), color: group.color, by_default: names.has(group.label),
      owner: group.mine ? 'yours' : `by ${group_owner(group)}`, description: group.description || undefined,
    });
};

// provider: a site's source (annotationProvider)
export const source_layers = (provider, found) => group_layers(found ?? {}, group => ({
  id: `${provider.source}:${group.id}`, section: provider.label, label: group.label, owner: group.mine ? 'yours' : group.detail, color: group.color,
}));

// The labels hidden and the lowest score, for the image viewer (`layerFilters`)
const LABEL = 'label:';
export const filters_of = choices => ({
  hiddenLabels: Object.entries(choices ?? {}).filter(([key, { on }]) => key.startsWith(LABEL) && !on).map(([key]) => key.slice(LABEL.length)),
  minScore: Number.isFinite(choices?.score?.min) ? choices.score.min : 0,
});
export const with_filters = (choices, { hiddenLabels, minScore }) => ({
  ...Object.fromEntries(Object.entries(choices ?? {}).filter(([key]) => key !== 'score' && !key.startsWith(LABEL))),
  ...Object.fromEntries(hiddenLabels.map(label => [`${LABEL}${label}`, { on: false, name: label }])),
  ...(minScore > 0 ? { score: { on: true, name: 'score', min: minScore } } : {}),
});

// The sets of annotations that have something on this image, and how people read their number: "3 sets of annotations", "1 of 3 sets of annotations"
export const annotation_sets = layers => layers.filter(layer => layer.section !== THIS_RUN && layer.regions?.length > 0);
export const sets_words = (nb_on, nb_sets) => `${nb_on > 0 ? `${nb_on} of ` : ''}${nb_sets} ${nb_sets === 1 ? 'set' : 'sets'} of annotations`;
// For the viewer's button, when what doesn't show are sets of annotations: "Layers 0/3" doesn't tell people that others marked something.
// undefined: the viewer's own words
export const layers_words = (layers, shown) => {
  const is_on = layer => shown.includes(layer.id);
  const off = layers.filter(layer => layer.regions?.length > 0 && !is_on(layer));
  const sets = annotation_sets(layers);
  return off.length > 0 && off.every(layer => sets.includes(layer)) ? sets_words(sets.filter(is_on).length, sets.length) : undefined;
};

// What people hid of what runs show, shown again. The sets of annotations stay as they are
export const without_hidden = choices => Object.fromEntries(Object.entries(with_filters(choices, { hiddenLabels: [], minScore: 0 }))
  .filter(([key, { on }]) => on || key.startsWith('set:') || key.startsWith('ns:')));

// What the thumbnails show of the boxes logged (media.js filterBoxes)
export const box_filters = choices => {
  const { hiddenLabels, minScore } = filters_of(choices);
  return { ...hidden_groups(choices), hidden_labels: new Set(hiddenLabels), min_score: minScore };
};

// The groups of logged boxes people turned off, on both sides: { hidden, hidden_ref }, sets of groups (media.js filterBoxes)
export const hidden_groups = choices => {
  const off = reference => new Set(Object.entries(choices ?? {})
    .filter(([key, { on }]) => !on && (key === logged_key('', reference) || key.startsWith(logged_key(':', reference).slice(0, -1))))
    .map(([key]) => key.slice(logged_key('', reference).length + 1)));
  return { hidden: off(false), hidden_ref: off(true) };
};

// What people turned on, and the sets the run asks for, that this image has nothing of: still in the list, with 0. Else a set that has nothing here,
// or a wrong name in `view`, would look like a set that doesn't show
export const missing_layers = (layers, choices, asked = []) => {
  const chosen_ones = Object.entries(choices ?? {})
    .filter(([key, { on }]) => on && (key.startsWith('set:') || key.startsWith('ns:')))
    .filter(([key, { name }]) => !layers.some(layer => layer.id === key || (key.startsWith('ns:') && layer.group === name)))
    .map(([key, { name }]) => ({ id: key, label: name, group: key.startsWith('set:') ? namespace_of(name) : undefined, by_default: false }));
  const listed = new Set([...layers, ...chosen_ones].map(layer => layer.label));
  const asked_ones = (asked || []).filter(({ set }) => !listed.has(set))
    .map(({ set }) => ({ id: `asked:${set}`, label: set, group: namespace_of(set), by_default: true, description: 'The run asks to show it. It has nothing on this image, or no set has this name' }));
  return [...chosen_ones, ...asked_ones].map(layer => ({ ...layer, section: ANNOTATIONS, line: 'dotted', regions: [] }));
};

// The namespaces turned on
export const shown_groups = choices => Object.entries(choices ?? {}).filter(([key, { on }]) => on && key.startsWith('ns:')).map(([, { name }]) => name);
