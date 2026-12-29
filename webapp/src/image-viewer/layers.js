// Layers: sets of regions that show together over the images, each with its color and line, e.g. ground truth, a detector's boxes
// and its reference's. Users check those they see. (Region sets, regions.js, are looked at one at a time: e.g. a search.)
//
// { id, label, owner?, description?, group?, section?, color?, line?, regions?, loading?, error?, empty?, focus? }
//
// A region's color: its own (`color`), else its layer's when several show, so that color says which layer it's from. When
// one shows, its `labelColor` first: a color per label.

// solid, or the strokes and gaps, in pixels. Color alone doesn't tell layers apart
export const LINES = { solid: undefined, dashed: '7 4', dotted: '3 2.5' };

// The regions of the layers shown, in the layers' order, as they're drawn: { ...region, color, line, layer,
// layer_index, corner }. layer_index: the region's place in its layer. corner: where its label goes, another one for each layer:
// boxes around the same thing overlap, their labels don't
export const layerRegions = (layers, shown) => {
  const visible = layers.filter(layer => shown.includes(layer.id) && layer.regions?.length > 0);
  const several = visible.length > 1;
  return visible.flatMap((layer, corner) => layer.regions.map((region, layer_index) => ({
    ...region,
    color: region.color ?? (several ? layer.color ?? region.labelColor : region.labelColor ?? layer.color),
    line: region.line ?? layer.line,
    layer,
    layer_index,
    corner: corner % 4,
  })));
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
