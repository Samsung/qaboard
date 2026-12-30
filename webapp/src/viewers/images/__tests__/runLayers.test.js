/**
 * The layers of a run's image: the annotations it used, the boxes it logged, the sets of annotations. Which show, and what people choose
 * (runLayers.js, regionProviders.js).
 * Run with: cd webapp && npm test -- runLayers
 */
import { side_color } from '../../../design/sideColors';
import { qaboardAnnotationsToRegions, set_color } from '../regionProviders';
import { annotation_layers, box_filters, filters_of, hidden_groups, is_layer_on, layers_words, logged_layers, missing_layers, shown_groups, with_choice, with_filters, without_hidden } from '../runLayers';

// how different two colors look (Oklab)
const channel = value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
const oklab = hex => {
  const [r, g, b] = [1, 3, 5].map(i => channel(parseInt(hex.slice(i, i + 2), 16) / 255));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b), s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
};
const distance = (a, b) => Math.hypot(...oklab(a).map((v, i) => v - oklab(b)[i]));

const box = (x, y = 0) => ({ type: 'bbox', x, y, w: 10, h: 10 });
const run = (...annotations) => ({ data: annotations.length ? { annotations } : {} });
const sky = { id: 'skyskyskyskyskys', set: 'noise/flat', labels: ['sky'], description: 'Banding?', color: '#e5484d', version: 1, region: { ...box(5), image_width: 100, image_height: 50 } };
const bob = { id: 2, user_name: 'bob', full_name: 'Bob B' };
// what the server has now
const found = (x = 5) => qaboardAnnotationsToRegions({
  sets: [{ id: 1, public_id: 'flatflatflatflat', name: 'noise/flat', color_index: 1, created_by: bob }, { id: 2, name: 'review', mine: true, color: 'tomato' }, { id: 3, name: 'noise/texture', created_by: bob }],
  annotations: [
    { id: 10, public_id: sky.id, set_id: 1, labels: ['sky'], region: box(x) }, { id: 11, public_id: 'roadroadroadroad', set_id: 1, labels: ['road'], region: box(60) },
    { id: 12, set_id: 2, labels: ['flare'], region: box(80), description: 'Look at the edge', color: 'red' }, { id: 13, set_id: 3, region: box(90) },
  ],
  image_width: 100, image_height: 50,
});
const layers_of = (output, { asked, choices, sets = found() } = {}) => annotation_layers(sets, output, asked, choices);
const shown = (output, options) => layers_of(output, options).filter(layer => is_layer_on(layer, options?.choices)).flatMap(layer => layer.regions.map(region => region.label));
const on = { on: true }, off = { on: false };
const FLAT = 'set:flatflatflatflat';

describe('annotations', () => {
  test('those the run used show, before the server answers; the sets are listed, off', () => {
    const [used] = layers_of(run(sky), { sets: null });
    expect(used).toMatchObject({ id: 'used', label: 'Used by this run', by_default: true, line: 'dotted' });
    expect(used.regions).toEqual([expect.objectContaining({ x: 5, w: 10, imageWidth: 100, imageHeight: 50, label: 'sky', description: 'Banding?', color: '#e5484d', detail: 'from noise/flat' })]);
    expect(shown(run(sky))).toEqual(['sky']);
    expect(shown(run())).toEqual([]);
    expect(layers_of(run()).map(({ id, label, owner, group, color, regions }) => [id, label, owner, group, color, regions.length])).toEqual([
      ['set:2', 'review', 'yours', null, 'tomato', 1],
      [FLAT, 'noise/flat', 'by Bob B', 'noise/', '#ee66ee', 2],
      ['set:3', 'noise/texture', 'by Bob B', 'noise/', expect.any(String), 1],
    ]);
    // a box's own color and description
    expect(layers_of(run())[0].regions[0]).toMatchObject({ color: 'red', description: 'Look at the edge' });
    expect(layers_of(run())[1].regions[0]).not.toHaveProperty('color');
  });

  test("the same box isn't drawn twice; redrawn since, both say it", () => {
    expect(shown(run(sky), { choices: { [FLAT]: on } })).toEqual(['sky', 'road']);
    const redrawn = { sets: found(30), choices: { [FLAT]: on } };
    expect(shown(run(sky), redrawn)).toEqual(['sky (redrawn since)', 'sky (now)', 'road']);
    expect(layers_of(run(sky), redrawn)[0].regions[0]).toMatchObject({ x: 5, detail: expect.stringContaining('someone redrew it since') });
    // without those the run used: the whole set
    expect(shown(run(sky), { choices: { used: off, [FLAT]: on } })).toEqual(['sky', 'road']);
  });

  test('`view.images.annotations` turns sets on, or everything off; people win', () => {
    expect(shown(run(sky), { asked: [{ set: 'review' }] })).toEqual(['sky', 'flare']);
    expect(shown(run(), { asked: [{ set: 'review' }] })).toEqual(['flare']);
    expect(shown(run(), { asked: [{ set: 'nope' }] })).toEqual([]);
    expect(shown(run(sky), { asked: false })).toEqual([]);
    expect(shown(run(sky), { asked: false, choices: { used: on } })).toEqual(['sky']);
    expect(shown(run(sky), { asked: [{ set: 'review' }], choices: { 'set:2': off } })).toEqual(['sky']);
  });

  test("regions of types this version doesn't know are skipped, one by one", () => {
    const later = { id: 'maskmaskmaskmask', labels: ['person'], region: { type: 'mask', path: 'mask.png' } };
    expect(shown(run(later, sky, null, { id: 'x' }), { sets: null })).toEqual(['sky']);
    expect(layers_of(run(later), { sets: null })).toEqual([]);
  });
});

describe('what people choose', () => {
  const layers = layers_of(run(sky));
  test('a layer, or a whole namespace, the sets it gets later too', () => {
    const one = with_choice(undefined, layers, { shown: true, layers: [FLAT] });
    expect(one).toEqual({ [FLAT]: { on: true, name: 'noise/flat' } });
    const all = with_choice(one, layers, { shown: true, layers: [FLAT, 'set:3'], group: 'noise/' });
    expect(all).toEqual({ 'ns:noise/': { on: true, name: 'noise/' } });
    expect(shown_groups(all)).toEqual(['noise/']);
    expect(is_layer_on({ id: 'set:new', group: 'noise/' }, all)).toBe(true);
    // all but one
    const but = with_choice(all, layers, { shown: false, layers: ['set:3'] });
    expect(shown(run(), { choices: but })).toEqual(['sky', 'road']);
    expect(shown(run(), { choices: with_choice(but, layers, { shown: false, layers: [], group: 'noise/' }) })).toEqual([]);
  });

  test('labels and scores hidden are remembered with the layers, and shown again without touching the sets', () => {
    const before = { 'logged-ref': { ...off, name: 'Boxes of main' }, [FLAT]: on, 'set:2': off };
    const choices = with_filters(before, { hiddenLabels: ['person', 'a:b'], minScore: 0.55 });
    expect(filters_of(choices)).toEqual({ hiddenLabels: ['person', 'a:b'], minScore: 0.55 });
    expect(box_filters(choices)).toEqual({ hidden: new Set(), hidden_ref: new Set(['']), hidden_labels: new Set(['person', 'a:b']), min_score: 0.55 });
    expect(with_filters(choices, { hiddenLabels: [], minScore: 0 })).toEqual(before);
    expect(without_hidden(choices)).toEqual({ [FLAT]: on, 'set:2': off });
    expect(filters_of(undefined)).toEqual({ hiddenLabels: [], minScore: 0 });
  });

  test('what an image has nothing of stays in the list, with 0', () => {
    const choices = { [FLAT]: { on: true, name: 'noise/flat' }, 'set:gone': { on: true, name: 'lens/dust' }, 'set:x': { on: false, name: 'x' }, 'ns:truth/': { on: true, name: 'truth/' }, used: on };
    expect(missing_layers(layers, choices).map(({ label, group, regions }) => [label, group, regions.length])).toEqual([['lens/dust', 'lens/', 0], ['truth/', undefined, 0]]);
  });

  test('so does a set the run asks for: nothing on the image, or a wrong name', () => {
    const [missing, ...others] = missing_layers(layers, {}, [{ set: 'review' }, { set: 'dana/truht' }]);
    expect(missing).toMatchObject({ label: 'dana/truht', group: 'dana/', regions: [], by_default: true, description: expect.stringContaining('The run asks to show it') });
    expect(others).toEqual([]);
    expect(missing_layers(layers, {}, false)).toEqual([]);
    expect(is_layer_on(missing, with_choice({}, [missing], { shown: false, layers: [missing.id] }))).toBe(false);
  });
});

describe('colors that hold', () => {
  const set = (id, fields) => ({ id, public_id: `set${id}`, name: `s${id}`, color_index: id % 10, created_by: bob, ...fields });
  const colors_of = (...sets) => Object.fromEntries(layers_of(run(), {
    sets: qaboardAnnotationsToRegions({ sets, annotations: sets.map(({ id }) => ({ id: id * 100, set_id: id, region: box(id) })), image_width: 100, image_height: 50 }),
  }).map(layer => [layer.label, layer.color]));

  test('a set has one color, whatever else the image has, the one of the Inputs page', () => {
    const [a, b, c] = [set(1), set(6), set(11)];
    const all = colors_of(a, b, c);
    for (const some of [[a], [b], [c], [b, a]]) expect(all).toMatchObject(colors_of(...some));
    expect(all).toEqual({ s1: set_color(a), s6: set_color(b), s11: set_color(c) });
    expect(colors_of(a, set(2, { color: set_color(a) })).s1).toBe(all.s1);
  });

  test('those of ten sets in a row are easy to tell apart, and from new and the reference', () => {
    const colors = Array.from({ length: 10 }, (_, i) => set_color(set(i)));
    const others = [...colors, side_color(0).hex, side_color(1).hex];
    const distances = colors.flatMap((color, i) => others.slice(i + 1).map(other => distance(color, other)));
    expect(Math.min(...distances)).toBeGreaterThan(0.12);
  });

  test('groups of boxes: by their name', () => {
    const boxes = groups => groups.map((group, x) => ({ x, y: 0, w: 5, h: 5, label: 'car', group }));
    const of = (groups, groups_ref = []) => Object.fromEntries(logged_layers({ boxes: boxes(groups), boxes_ref: boxes(groups_ref).map(b => ({ ...b, y: 9 })), colors: { new: 'blue', reference: 'purple' } }).map(layer => [layer.id, layer.color]));
    const all = of(['found', 'missed', 'false alarm'], ['found', 'missed']);
    expect(all).toMatchObject({ 'logged:found': 'blue', 'logged-ref:found': 'purple' });
    expect(all['logged:missed']).toBe(all['logged-ref:missed']);
    expect(all['logged:missed']).not.toBe(all['logged:false alarm']);
    // an image where nothing was found, or where that comes last
    expect(of(['missed'])['logged:missed']).toBe(all['logged:missed']);
    expect(of(['missed', 'found'])['logged:found']).toBe('blue');
    // the only group, whatever its name
    expect(of(['yolo'], ['yolo'])).toEqual({ 'logged:yolo': 'blue', 'logged-ref:yolo': 'purple' });
  });
});

describe('the boxes runs log', () => {
  const cat = { x: 1, y: 1, w: 5, h: 5, label: 'cat 0.9', group: 'prediction' }, dog = { ...cat, label: 'dog 0.5', x: 9 };
  const truth = { x: 1, y: 2, w: 5, h: 5, label: 'cat', group: 'ground truth' };
  const sides = { names: { new: 'my-branch', reference: 'main' }, colors: { new: 'blue', reference: 'purple' } };
  const words = layers => layers.map(({ id, label, owner, color, line }) => [id, label, owner, color, line]);

  test("the new run's and the reference's, in their colors and lines", () => {
    const { group: _, ...plain } = cat;
    expect(words(logged_layers({ ...sides, boxes: [plain] }))).toEqual([['logged', 'Boxes logged with the image', undefined, 'blue', 'solid']]);
    expect(words(logged_layers({ ...sides, boxes: [plain], boxes_ref: [{ ...plain, x: 2 }] }))).toEqual([
      ['logged', 'Boxes of my-branch', undefined, 'blue', 'solid'], ['logged-ref', 'Boxes of main', undefined, 'purple', 'dashed'],
    ]);
    expect(logged_layers({ boxes: undefined, boxes_ref: undefined })).toEqual([]);
  });

  test('a layer per group; the truth has its own color, once when both sides logged the same', () => {
    const layers = logged_layers({ ...sides, boxes: [truth, cat], boxes_ref: [truth, dog] });
    expect(words(layers)).toEqual([
      ['logged:ground truth', 'ground truth', 'my-branch and main, the same', expect.stringMatching(/^#/), 'solid'],
      ['logged:prediction', 'prediction · my-branch', undefined, 'blue', 'solid'],
      ['logged-ref:prediction', 'prediction · main', undefined, 'purple', 'dashed'],
    ]);
    expect(layers.every(layer => is_layer_on(layer, undefined))).toBe(true);
    // off: on both sides, in the thumbnails too
    const choices = with_choice({}, layers, { shown: false, layers: ['logged:ground truth'] });
    expect(hidden_groups(choices)).toEqual({ hidden: new Set(['ground truth']), hidden_ref: new Set(['ground truth']) });
    expect(hidden_groups({ logged: off, 'logged-ref:prediction': off, 'set:1': off })).toEqual({ hidden: new Set(['']), hidden_ref: new Set(['prediction']) });
  });
});

test("the viewer's button names what doesn't show, when it's sets of annotations", () => {
  const layer = (id, section, regions = [box(1)]) => ({ id, section, regions });
  const layers = [layer('logged', 'This run'), layer('a', 'Annotations'), layer('b', 'IQE'), layer('empty', 'Annotations', [])];
  expect(layers_words(layers, ['logged'])).toBe('2 sets of annotations');
  expect(layers_words(layers, ['logged', 'a'])).toBe('1 of 2 sets of annotations');
  expect(layers_words(layers.slice(0, 2), ['logged'])).toBe('1 set of annotations');
  // all of them show, or something of the run doesn't: how many
  expect(layers_words(layers, ['logged', 'a', 'b'])).toBeUndefined();
  expect(layers_words(layers, ['a'])).toBeUndefined();
  expect(layers_words([], [])).toBeUndefined();
});
