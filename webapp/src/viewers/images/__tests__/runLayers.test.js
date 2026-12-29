/**
 * The layers of a run's image: the annotations it used, the boxes it logged, the sets of annotations. Which show, and what people choose
 * (runLayers.js, regionProviders.js).
 * Run with: cd webapp && npm test -- runLayers
 */
import { qaboardAnnotationsToRegions } from '../regionProviders';
import { annotation_layers, box_filters, filters_of, hidden_groups, is_layer_on, logged_layers, missing_layers, shown_groups, with_choice, with_distinct_colors, with_filters, without_hidden } from '../runLayers';

const box = (x, y = 0) => ({ type: 'bbox', x, y, w: 10, h: 10 });
const run = (...annotations) => ({ data: annotations.length ? { annotations } : {} });
const sky = { id: 'skyskyskyskyskys', set: 'noise/flat', labels: ['sky'], description: 'Banding?', color: '#e5484d', version: 1, region: { ...box(5), image_width: 100, image_height: 50 } };
const bob = { id: 2, user_name: 'bob', full_name: 'Bob B' };
// what the server has now
const found = (x = 5) => qaboardAnnotationsToRegions({
  sets: [{ id: 1, public_id: 'flatflatflatflat', name: 'noise/flat', color_index: 1, created_by: bob }, { id: 2, name: 'review', mine: true, color: 'tomato' }, { id: 3, name: 'noise/texture', created_by: bob }],
  facts: [
    { id: 10, public_id: sky.id, set_id: 1, key: 'sky', region: box(x) }, { id: 11, public_id: 'roadroadroadroad', set_id: 1, key: 'road', region: box(60) },
    { id: 12, set_id: 2, key: 'flare', region: box(80), value: { description: 'Look at the edge', color: 'red' } }, { id: 13, set_id: 3, region: box(90) },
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
      [FLAT, 'noise/flat', 'by Bob B', 'noise/', '#fbb360', 2],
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
  const set = (id, color_index, fields) => ({ id, public_id: `set${id}`, name: `s${id}`, color_index, created_by: bob, ...fields });
  const colors_of = (...sets) => Object.fromEntries(with_distinct_colors(layers_of(run(), {
    sets: qaboardAnnotationsToRegions({ sets, facts: sets.map(({ id }) => ({ id: id * 100, set_id: id, region: box(id) })), image_width: 100, image_height: 50 }),
  })).map(layer => [layer.label, layer.color]));

  test('sets on the same image have different colors: the newer one takes another', () => {
    // the same automatic color, then orange and amber, that look the same as thin lines
    const [first, second] = [set(1, 3), set(12, 13)];
    const colors = colors_of(second, first);
    expect(colors.s1).toBe('#f5498b');
    expect(colors.s12).not.toBe('#f5498b');
    const near = colors_of(set(1, 1), set(2, 6));
    expect([near.s1, near.s2]).toEqual(['#fbb360', expect.not.stringMatching(/#fbb360|#fbd065|#ff9980/)]);
    // a color people chose doesn't change, the others go around it
    expect(colors_of(set(1, 3), set(2, 0, { color: '#f5498b' }))).toEqual({ s1: expect.not.stringMatching('#f5498b'), s2: '#f5498b' });
    expect(new Set(Object.values(colors_of(...[1, 2, 3, 4, 5, 6].map(id => set(id, 0))))).size).toBe(6);
  });

  test('groups of boxes: by their name, apart from the colors of new and the reference', () => {
    const boxes = groups => groups.map((group, x) => ({ x, y: 0, w: 5, h: 5, label: 'car', group }));
    const colors = { new: '#2d72d2', reference: '#9752fe' };
    const of = (groups, groups_ref = []) => Object.fromEntries(with_distinct_colors(logged_layers({ boxes: boxes(groups), boxes_ref: boxes(groups_ref).map(b => ({ ...b, y: 9 })), colors }), Object.values(colors)).map(layer => [layer.id, layer.color]));
    const all = of(['found', 'missed', 'false alarm'], ['found', 'missed']);
    expect(all).toMatchObject({ 'logged:found': '#2d72d2', 'logged-ref:found': '#9752fe' });
    expect(all['logged:missed']).toBe(all['logged-ref:missed']);
    expect(new Set(Object.values(all)).size).toBe(4);
    // an image where nothing was found, or where that comes last
    expect(of(['missed'])['logged:missed']).toBe(all['logged:missed']);
    expect(of(['missed', 'found'])['logged:found']).toBe('#2d72d2');
    // the only group, whatever its name
    expect(of(['yolo'], ['yolo'])).toEqual({ 'logged:yolo': '#2d72d2', 'logged-ref:yolo': '#9752fe' });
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
