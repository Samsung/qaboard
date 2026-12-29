// Layers: sets of regions that show together over the images, each with its color and line, e.g. ground truth, a detector's boxes
// and its reference's. Users check those they see. (Region sets, regions.js, are looked at one at a time: e.g. a search.)
//
// { id, label, owner?, description?, group?, section?, color?, line?, regions?, expected?, loading?, error?, empty?, focus? }
// expected: people look for its regions, e.g. what a run found. When it's hidden the viewer says it: an image without boxes would
// read as "nothing found".
//
// Filters, over all the layers: { hiddenLabels, minScore }, on the regions' `labels` and `score`. What they hide is said too.
//
// A region's color: its own (`color`), else its layer's, so that color says which layer it's from. For an image that has regions in one layer
// only, its `labelColor` first: a color per label. It depends on what the image has, not on what shows: layers keep their color.

// solid, or the strokes and gaps, in pixels. Color alone doesn't tell layers apart
export const LINES = { solid: undefined, dashed: '7 4', dotted: '3 2.5' };

// The color all the regions say, undefined when they don't say the same
export const sameColor = (regions, key) => regions.every(region => region[key] && region[key] === regions[0][key]) ? regions[0]?.[key] : undefined;
// The layers with the `color` of their regions, for their swatch: undefined when the regions have several
export const coloredLayers = layers => {
  const by_label = layers.filter(layer => layer.regions?.length > 0).length === 1;
  return layers.map(layer => {
    const { regions } = layer;
    if (!regions?.length) return layer;
    const same = sameColor(regions, 'color');
    if (same) return { ...layer, color: same };
    if (!by_label || !regions.some(region => region.labelColor)) return layer;
    return { ...layer, color: sameColor(regions, 'labelColor'), by_label: true, own_color: layer.color };
  });
};

export const NO_FILTERS = Object.freeze({ hiddenLabels: Object.freeze([]), minScore: 0 });
// Which filter hides a region: one of its labels, SCORE, or null. Regions without a label or a score pass
const SCORE = Symbol('score');
const hiddenBy = (region, { hiddenLabels = [], minScore = 0 }) => {
  const label = hiddenLabels.length ? region.labels?.find(name => hiddenLabels.includes(name)) : undefined;
  if (label !== undefined) return label;
  return Number.isFinite(region.score) && region.score < minScore ? SCORE : null;
};

// The regions of the layers shown, in the layers' order, as they're drawn: { ...region, color, line, layer, layer_shown,
// layer_index, corner }. layer_shown: how many of its layer the filters leave. layer_index: the region's place in its layer. corner: where its label goes, another one for each layer:
// boxes around the same thing overlap, their labels don't
export const layerRegions = (layers, shown, filters = NO_FILTERS) => {
  const visible = layers.filter(layer => shown.includes(layer.id) && layer.regions?.length > 0);
  const left = layer => layer.regions.map((region, layer_index) => ({ region, layer_index })).filter(({ region }) => hiddenBy(region, filters) === null);
  return visible.flatMap((layer, corner) => left(layer).map(({ region, layer_index }, _, { length }) => ({
    ...region,
    color: region.color ?? (layer.by_label ? region.labelColor ?? layer.own_color : layer.color ?? region.labelColor),
    line: region.line ?? layer.line,
    layer,
    layer_shown: length,
    layer_index,
    corner: corner % 4,
  })));
};

// What isn't drawn, though people would look for it: [{ layer, label, count } | { hiddenLabel, count } | { minScore, count }], each region
// once. The expected layers that are off, then what the filters hide of those that are on
export const hiddenRegions = (layers, shown, filters = NO_FILTERS) => {
  const off = layers.filter(layer => layer.expected && !shown.includes(layer.id) && layer.regions?.length > 0)
    .map(layer => ({ layer: layer.id, label: layer.label, count: layer.regions.length }));
  const by = new Map();
  for (const layer of layers) if (shown.includes(layer.id)) for (const region of layer.regions ?? []) {
    const reason = hiddenBy(region, filters);
    if (reason !== null) by.set(reason, (by.get(reason) ?? 0) + 1);
  }
  const scored = by.get(SCORE);
  by.delete(SCORE);
  return [
    ...off,
    ...[...by].map(([hiddenLabel, count]) => ({ hiddenLabel, count })),
    ...(scored ? [{ minScore: filters.minScore, count: scored }] : []),
  ];
};
// "Boxes of main (12)", "person (3)", "score under 0.55 (6)"
export const hiddenText = ({ label, hiddenLabel, minScore, count }) => `${label ?? hiddenLabel ?? `score under ${minScore.toFixed(2)}`} (${count})`;

// What the filters can be set on, for the layers shown: { labels: [{ label, count }], scored }. A label that's hidden is always there
export const filterChoices = (layers, shown, { hiddenLabels = [], minScore = 0 } = NO_FILTERS) => {
  const regions = layers.filter(layer => shown.includes(layer.id)).flatMap(layer => layer.regions ?? []);
  const counts = new Map(hiddenLabels.map(label => [label, 0]));
  for (const { labels } of regions) for (const label of labels ?? []) counts.set(label, (counts.get(label) ?? 0) + 1);
  return {
    labels: [...counts].map(([label, count]) => ({ label, count })).sort((a, b) => a.label < b.label ? -1 : 1),
    scored: minScore > 0 || regions.some(region => Number.isFinite(region.score)),
  };
};

// The layers as the menu lists them: [{ section, items: [{ layer }, { group, layers }] }]. Those of a group (e.g. a namespace) are
// together, where its first one is. A group of one shows like a layer, unless `groups_kept` has it (it's turned on or off as a group)
export const layerSections = (layers, groups_kept = []) => {
  const sections = [];
  for (const layer of layers) {
    const section = layer.section ?? 'Layers';
    let entry = sections.find(s => s.section === section);
    if (!entry) sections.push(entry = { section, items: [] });
    const group = layer.group && entry.items.find(item => item.group === layer.group);
    if (group) group.layers.push(layer);
    else entry.items.push(layer.group ? { group: layer.group, layers: [layer] } : { layer });
  }
  return sections.map(({ section, items }) => ({
    section,
    items: items.map(item => item.group && item.layers.length === 1 && !groups_kept.includes(item.group) ? { layer: item.layers[0] } : item),
  }));
};

// 'all', 'some' or 'none' of the layers show
export const shownState = (layers, shown) => {
  const count = layers.filter(layer => shown.includes(layer.id)).length;
  return count === 0 ? 'none' : count === layers.length ? 'all' : 'some';
};

// Whether a color needs a light line around it to read on dark images: the default one is dark
const dark = new Map();
export const isDark = color => {
  if (!color || color.startsWith('var(')) return false;
  if (!dark.has(color)) {
    let value = false;
    try {
      const context = new OffscreenCanvas(1, 1).getContext('2d');
      context.fillStyle = color;
      context.fillRect(0, 0, 1, 1);
      const [r, g, b] = context.getImageData(0, 0, 1, 1).data;
      value = 0.299 * r + 0.587 * g + 0.114 * b < 70;
    } catch {
      // no canvas: the default line
    }
    dark.set(color, value);
  }
  return dark.get(color);
};
