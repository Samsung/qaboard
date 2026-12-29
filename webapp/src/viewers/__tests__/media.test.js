/**
 * The logged media's model (viewers/media/media.js): what runs logged at their steps besides numbers, from media.jsonl.
 * The fixtures are shared with the Python package's tests (qaboard/media.py read_media()): both must give
 * expected.json. Run with: cd webapp && npm test -- media
 */
import fs from 'node:fs';
import path from 'node:path';

import { boxInPixels, boxLabel, boxRegions, cleanFocus, evolution, filterBoxes, formatStep, groupKeys, itemAt, labelColor, matchItem, mediaStepFor, mediaSteps, nextStep, orderedItems, parseMedia, previewAt, sampleKey, sampleKeys, snap, stepRange, summary, unionSteps } from '../media/media';
import { boxes_logged_on } from '../media/loggedBoxes';
import { distribution, histogramRange, quantiles, resample } from '../media/histogram';
import { BY_ROW, columnHistogram, diffTables, keyColumn, numericColumns, parseTable, tableRows } from '../media/table';
import { columnsX } from '../media/HistogramView';
import { mergeRows } from '../media/Timeline';
import { axisTicks } from '../media/axis';

const FIXTURES = path.join(import.meta.dirname, '../../../../tests/fixtures/media');
const read = name => fs.readFileSync(path.join(FIXTURES, name), 'utf-8');

describe('the boxes logged on one of the run\'s own images', () => {
  const box = { x: 1, y: 1, w: 2, h: 2, label: 'cat' };
  const at = (step, path, fields) => JSON.stringify({ _step: step, key: 'detections', kind: 'image', index: 0, path, width: 9, height: 9, ...fields });
  const model = parseMedia([at(0, 'media/detections/0_0.png', { boxes: [{ ...box, label: 'early' }] }), at(5, 'media/detections/5_0.png', { boxes: [box] })].join('\n'));
  const manifest = { 'media/detections/0_0.png': { md5: 'a', st_size: 5 }, 'media/detections/5_0.png': { md5: 'b', st_size: 5 }, 'output.png': { md5: 'b', st_size: 5 }, 'flipped.png': { md5: 'c', st_size: 5 }, 'unknown.png': { st_size: 5 } };
  const labels = path => boxes_logged_on(model, path, manifest)?.map(region => region.label);
  it('the same file, or one with the same content: at the last step', () => {
    expect(labels('media/detections/5_0.png')).toEqual(['cat']);
    expect(labels('output.png')).toEqual(['cat']);
  });
  it("never on an image that only has the same size, or whose content isn't known", () => {
    expect(labels('flipped.png')).toBeUndefined();
    expect(labels('unknown.png')).toBeUndefined();
    expect(boxes_logged_on(null, 'output.png', manifest)).toBeUndefined();
  });
});

describe('parseMedia', () => {
  const model = parseMedia(read('run/media.jsonl'));

  it('reads a media.jsonl like Python does', () => {
    expect(model.items).toEqual(JSON.parse(read('expected.json')));
  });

  it('gives each key its kind, steps and items by step, by index', () => {
    expect(Object.keys(model.keys)).toEqual(['answers', 'float step', 'predictions', 'report', 'tts/sample', 'val/samples', 'weights/fc1', 'without a time']);
    expect(model.keys['val/samples'].kind).toBe('image');
    expect(model.keys['val/samples'].steps).toEqual([0, 10, 20]);
    expect(model.keys['val/samples'].by_step.get(10).map(item => item.index)).toEqual([0, 1]);
    // the last line wins
    expect(model.keys.answers.by_step.get(20)[0]._time).toBe(1731500021);
    // 40.0 is 40, in JSON as in Python
    expect(model.steps).toEqual([0, 10, 20, 30, 40]);
  });

  it('skips what it cannot read', () => {
    const text = [
      '{"_step": 1, "key": "a", "kind": "image", "path": "a.png"}',
      'not json',
      '{"_step": "2", "key": "a", "kind": "image"}',
      '{"_step": 3, "key": 4, "kind": "image"}',
      '{"_step": 4, "key": "a", "kind": "image", "index": "x"}',
      '[1, 2]',
      '{"_step": 5, "key": "a", "kind": "mesh"}',
      '{"_step": 6, "key": "a", "ki',
    ].join('\n');
    expect(parseMedia(text).items).toEqual([{ _step: 1, key: 'a', kind: 'image', path: 'a.png' }]);
    expect(parseMedia('').items).toEqual([]);
    expect(parseMedia(undefined).steps).toEqual([]);
  });
});

describe('steps', () => {
  const model = parseMedia(read('run/media.jsonl'));

  it('snaps to the greatest step <= the one asked', () => {
    expect(snap([0, 10, 20], 15)).toBe(10);
    expect(snap([0, 10, 20], 20)).toBe(20);
    expect(snap([0, 10, 20], 1000)).toBe(20);
    expect(snap([5, 10], 4)).toBe(null);
    expect(snap([], 4)).toBe(null);
  });

  it('gives the items of a key at a step', () => {
    expect(itemAt(model, 'val/samples', 15)).toMatchObject({ step: 10 });
    expect(itemAt(model, 'val/samples', 15).items.map(item => item.path)).toEqual(['media/val/samples/10_0.png', 'media/val/samples/10_1.png']);
    // before its first step: not logged yet
    expect(itemAt(model, 'tts/sample', 5)).toEqual({ step: null, items: [] });
    expect(itemAt(model, 'unknown', 5)).toEqual({ step: null, items: [] });
    // no step: the last
    expect(itemAt(model, 'tts/sample', undefined).step).toBe(10);
  });

  it('unites the steps of runs, and moves between them', () => {
    expect(unionSteps(parseMedia('{"_step": 3, "key": "a", "kind": "text"}'), model, null)).toEqual([0, 3, 10, 20, 30, 40]);
    const steps = [0, 10, 20];
    expect(nextStep(steps, 10, 1)).toBe(20);
    expect(nextStep(steps, 15, 1)).toBe(20);
    expect(nextStep(steps, 20, 1)).toBe(20);
    expect(nextStep(steps, 10, -1)).toBe(0);
    expect(nextStep(steps, 15, -1)).toBe(10);
    expect(nextStep(steps, 0, -1)).toBe(0);
    expect(nextStep([], 7, 1)).toBe(7);
  });

  it('have a range, also when there are too many to spread them', () => {
    const many = Array.from({ length: 300000 }, (_, i) => i * 2);
    expect(stepRange(many, [-5, 7])).toEqual({ min: -5, max: 599998 });
  });

  it('are the same for the section and the series cursor: either run\'s, by default the new run\'s last', () => {
    const new_ = parseMedia('{"_step": 0, "key": "a", "kind": "text"}\n{"_step": 10, "key": "a", "kind": "text"}');
    const ref = parseMedia('{"_step": 0, "key": "a", "kind": "text"}\n{"_step": 15, "key": "a", "kind": "text"}');
    expect(mediaSteps(new_, ref)).toEqual([0, 10, 15]);
    expect(mediaSteps(new_, null)).toEqual([0, 10]);
    expect(mediaStepFor(new_, ref, undefined)).toBe(10);
    expect(mediaStepFor(new_, ref, 17)).toBe(15);
    expect(mediaStepFor(new_, null, 17)).toBe(10);
    expect(mediaStepFor(new_, ref, -3)).toBe(0);
    expect(mediaStepFor(null, null, 5)).toBe(null);
    expect(formatStep(24000)).toBe('24000');
  });

  it('keep samples where they were first seen, whatever the order they were logged in', () => {
    const at = (step, index, id) => JSON.stringify({ _step: step, key: 'k', kind: 'image', index, id });
    const entry = parseMedia([at(0, 0, 'a'), at(0, 1, 'b'), at(10, 0, 'c'), at(10, 1, 'b'), at(10, 2, 'a')].join('\n')).keys.k;
    expect(orderedItems(entry, 10).map(item => item.id)).toEqual(['a', 'b', 'c']);
    expect(orderedItems(entry, 0).map(item => item.id)).toEqual(['a', 'b']);
    // the same array: sample keys are cached by it
    expect(orderedItems(entry, 10)).toBe(orderedItems(entry, 10));
    expect(orderedItems(entry, null)).toEqual([]);
  });

  it('groups the keys by their prefix', () => {
    expect(groupKeys(['val/samples', 'loss_curve', 'train/x', 'val/masks'])).toEqual([
      { group: '', keys: ['loss_curve'] },
      { group: 'train', keys: ['train/x'] },
      { group: 'val', keys: ['val/masks', 'val/samples'] },
    ]);
  });

  it('puts what people look at first first: images, then sounds, tables... texts last', () => {
    const kinds = { 'report': 'html', 'val/answer': 'text', 'val/samples': 'image', 'tts/a': 'audio', 'weights/fc1': 'histogram' };
    expect(groupKeys(Object.keys(kinds), key => kinds[key])).toEqual([
      { group: 'val', keys: ['val/samples', 'val/answer'] },
      { group: 'tts', keys: ['tts/a'] },
      { group: 'weights', keys: ['weights/fc1'] },
      { group: '', keys: ['report'] },
    ]);
  });
});

describe('boxes', () => {
  it('are in pixels, or in fractions of the image', () => {
    expect(boxInPixels({ x: 0.5, y: 0.25, w: 0.1, h: 0.5, units: 'fraction' }, 200, 100)).toEqual({ x: 100, y: 25, w: 20, h: 50, units: undefined });
    expect(boxInPixels({ x: 1, y: 2, w: 3, h: 4 }, 200, 100)).toEqual({ x: 1, y: 2, w: 3, h: 4 });
    expect(boxLabel({ label: 'cat', score: 0.912 })).toBe('cat 0.91');
    expect(boxLabel({})).toBe('');
  });

  it("are the image viewer's regions, scaled by the viewer", () => {
    const regions = boxRegions({
      width: 64, height: 48,
      boxes: [{ x: 1, y: 2, w: 3, h: 4, label: 'cat', score: 0.5, group: 'predictions' }, { x: 0.1, y: 0.1, w: 0.5, h: 0.5, units: 'fraction', group: 'ground_truth' }, { x: 'bad' }],
    });
    expect(regions).toHaveLength(2);
    expect(regions[0]).toMatchObject({ x: 1, y: 2, w: 3, h: 4, label: 'cat 0.50', imageWidth: 64, imageHeight: 48, group: 'predictions' });
    expect(regions[1]).toMatchObject({ imageWidth: 1, imageHeight: 1 });
    expect(regions[0].labelColor).not.toBe(regions[1].labelColor);
    expect(regions[0]).not.toHaveProperty('color');
    // what the run says of a box. A color that isn't one is ignored
    const said = boxRegions({ boxes: [{ x: 1, y: 2, w: 3, h: 4, description: 'Its tail', color: '#e5484d' }, { x: 1, y: 2, w: 3, h: 4, color: 'url(http://x)', description: 4 }] });
    expect(said[0]).toMatchObject({ description: 'Its tail', color: '#e5484d' });
    expect(said[1]).not.toHaveProperty('color');
    expect(said[1]).not.toHaveProperty('description');
  });
});

describe('histograms', () => {
  it('are resampled on a common grid, keeping their counts', () => {
    const range = { min: 0, max: 4 };
    expect([...resample({ bins: [0, 2, 4], counts: [4, 8] }, range, 4)]).toEqual([2, 2, 4, 4]);
    // other bins, partly outside of the grid's rows
    expect([...resample({ bins: [1, 3], counts: [10] }, range, 2)]).toEqual([5, 5]);
    const values = resample({ bins: [0.3, 1.7, 3.9], counts: [7, 11] }, range, 5);
    expect(values.reduce((a, b) => a + b, 0)).toBeCloseTo(18);
  });

  it('give the distribution over the steps', () => {
    const items = [[0, { bins: [-1, 0, 1], counts: [1, 3] }], [10, { bins: [0, 2, 4], counts: [2, 2] }]];
    expect(histogramRange(items.map(([, item]) => item))).toEqual({ min: -1, max: 4 });
    const heat = distribution(items, 5);
    expect(heat.columns.map(c => c.step)).toEqual([0, 10]);
    expect(heat.columns[0].values.reduce((a, b) => a + b, 0)).toBeCloseTo(4);
    expect(heat.max).toBeCloseTo(3);
    expect(distribution([[0, { bins: [1], counts: [] }]])).toBe(null);
    expect(histogramRange([{ bins: [2, 2], counts: [5] }])).toEqual({ min: 1.5, max: 2.5 });
  });

  it('put each step in its column, by step', () => {
    // the last one as wide as the average
    expect(columnsX([0, 10, 20], 120)).toEqual([{ x0: 0, x1: 40 }, { x0: 40, x1: 80 }, { x0: 80, x1: 120 }]);
    expect(columnsX([5], 100)).toEqual([{ x0: 0, x1: 100 }]);
  });
});

describe('tables', () => {
  const table = parseTable(read('run/media/predictions/20_0.table.json'));

  it('reads the .table.json', () => {
    expect(table.columns).toEqual(['image', 'label', 'score']);
    expect(table.rows).toHaveLength(2);
    expect(numericColumns(table)).toEqual([false, false, true]);
    expect(() => parseTable('{"columns": 1}')).toThrow(/not a table/);
  });

  it('sorts and filters rows', () => {
    const t = { columns: ['name', 'value'], rows: [['b', 2], ['a', null], ['c', 10], ['A2', 1]] };
    expect(tableRows(t)).toEqual([0, 1, 2, 3]);
    expect(tableRows(t, { sort: { column: 1, order: 1 } })).toEqual([3, 0, 2, 1]);
    // empty cells last, whatever the order
    expect(tableRows(t, { sort: { column: 1, order: -1 } })).toEqual([2, 0, 3, 1]);
    expect(tableRows(t, { sort: { column: 0, order: 1 } })).toEqual([1, 3, 0, 2]);
    expect(tableRows(t, { filter: 'a' })).toEqual([1, 3]);
    expect(tableRows(t, { filter: ' 10 ' })).toEqual([2]);
    // media cells are filtered by their path
    expect(tableRows(table, { filter: '0_0.png' })).toEqual([0]);
  });
});

describe('samples', () => {
  const model = parseMedia(read('run/media.jsonl'));

  it('match by id, else caption, else position', () => {
    const at_10 = itemAt(model, 'val/samples', 10).items;
    // the loader shuffled: img_0 is second at step 10
    const img_0 = itemAt(model, 'val/samples', 0).items[0];
    expect(sampleKey(img_0)).toBe('id:img_0');
    expect(matchItem(img_0, at_10)).toEqual({ item: at_10[1], by: 'id' });
    expect(matchItem('id:img_1', at_10).item).toBe(at_10[0]);
    expect(matchItem('id:nope', at_10).item).toBe(null);
    const captioned = [{ caption: 'b', index: 0 }, { caption: 'a', index: 1 }];
    expect(matchItem({ caption: 'a', index: 0 }, captioned)).toEqual({ item: captioned[1], by: 'caption' });
    expect(matchItem({ index: 1 }, [{ index: 0 }, { index: 1 }]).item).toEqual({ index: 1 });
    expect(sampleKey({ index: 2 })).toBe('index:2');
  });

  it('logged twice with the same caption match in order, with keys of their own', () => {
    const items_new = [{ index: 0, caption: 'cat', path: 'n0' }, { index: 1, caption: 'cat', path: 'n1' }, { index: 2, caption: 'dog', path: 'n2' }];
    const items_ref = [{ index: 0, caption: 'dog', path: 'r0' }, { index: 1, caption: 'cat', path: 'r1' }, { index: 2, caption: 'cat', path: 'r2' }];
    expect(sampleKeys(items_new)).toEqual(['caption:cat', 'caption:cat#1', 'caption:dog']);
    expect(sampleKey(items_new[1], items_new)).toBe('caption:cat#1');
    expect(items_new.map(item => matchItem(item, items_ref, items_new).item.path)).toEqual(['r1', 'r2', 'r0']);
    // the second "cat" across the steps, by its key
    expect(matchItem('caption:cat#1', items_ref).item.path).toBe('r2');
    expect(matchItem('caption:cat#1', [{ caption: 'cat' }]).item).toBe(null);
    // only one "cat" in the reference: the second has none
    expect(matchItem(items_new[1], [{ caption: 'cat', path: 'r' }], items_new).item).toBe(null);
    // ids first, also when logged twice
    const ids = [{ id: 'a', caption: 'cat' }, { id: 'a', caption: 'cat' }];
    expect(sampleKeys(ids)).toEqual(['id:a', 'id:a#1']);
    expect(matchItem(ids[1], [{ id: 'a', path: 'x' }, { id: 'a', path: 'y' }], ids).item.path).toBe('y');
  });

  it('users are on come from the address: what isn\'t of the expected type is dropped', () => {
    expect(cleanFocus({ run: 1, key: 'val/samples', sample: 'id:cat', open: true, evolution: false })).toEqual({ run: 1, key: 'val/samples', sample: 'id:cat', open: true, evolution: false });
    expect(cleanFocus({ run: 1, key: ['a'], sample: { id: 'cat' }, open: 'yes', evolution: 1 })).toEqual({ run: 1 });
    expect(cleanFocus('id:cat')).toEqual({});
    expect(cleanFocus(null)).toEqual({});
  });

  it('follow a sample across the steps', () => {
    expect(evolution(model, 'val/samples', 'id:img_0').map(({ step, item }) => [step, item.index])).toEqual([[0, 0], [10, 1], [20, 0]]);
    expect(evolution(model, 'nothing', 'id:img_0')).toEqual([]);
  });

  it('are summed up', () => {
    expect(summary(model)).toBe('8 keys · steps 0–40 · images, audio, tables, histograms, texts, HTML');
    expect(summary(parseMedia('{"_step": 24000, "key": "a", "kind": "text"}'))).toBe('1 key · step 24000 · texts');
  });

  it('have boxes users filter, a color per label', () => {
    const boxes = [{ label: 'cat', score: 0.9, group: 'predictions' }, { label: 'cat', score: 0.1, group: 'predictions' }, { label: 'dog', group: 'ground_truth' }];
    expect(filterBoxes(boxes, { min_score: 0.5 })).toEqual([boxes[0], boxes[2]]);
    expect(filterBoxes(boxes, { hidden: new Set(['ground_truth']) })).toEqual([boxes[0], boxes[1]]);
    expect(labelColor('cat')).toBe(labelColor('cat'));
    expect(labelColor('cat')).not.toBe(labelColor('dog'));
  });
});

describe('quantiles and table diffs', () => {
  it('give the median and the 5-95% band of a histogram', () => {
    expect(quantiles({ bins: [0, 1, 2], counts: [1, 1] }, [0.05, 0.5, 0.95])).toEqual([0.1, 1, 1.9]);
    expect(quantiles({ bins: [0, 1], counts: [0] }, [0.5])).toBe(null);
  });

  it('join rows by a key column, and mark what changed', () => {
    const table = { columns: ['score', 'name'], rows: [[1, 'a'], [2, 'b'], [3, 'c']] };
    const ref = { columns: ['name', 'score'], rows: [['b', 2], ['a', 5], ['d', 1]] };
    expect(keyColumn(table)).toBe(1);
    expect(keyColumn({ columns: ['x', 'ID'], rows: [] })).toBe(1);
    // no column of unique texts: rows are joined by their position
    expect(keyColumn({ columns: ['x', 'y'], rows: [[1, 2]] })).toBe(BY_ROW);
    const diff = diffTables(table, ref, 1);
    expect(diff.map(d => d.status)).toEqual(['changed', 'same', 'added', 'removed']);
    expect([...diff[0].changed]).toEqual([0]);
    expect(diff[3].row).toEqual([1, 'd']);
    expect(columnHistogram([[0], [1], [1], ['x']], 0, 2)).toEqual({ min: 0, max: 1, counts: [1, 2] });
  });

  it('join rows with the same key in order, and prefer a column of unique values', () => {
    // two "cat" rows: the first with the first, the second with the second
    const table = { columns: ['class', 'score'], rows: [['cat', 1], ['cat', 2], ['dog', 3]] };
    expect(diffTables(table, table, 0).map(d => d.status)).toEqual(['same', 'same', 'same']);
    const changed = diffTables(table, { ...table, rows: [['cat', 1], ['cat', 5], ['dog', 3]] }, 0);
    expect(changed.map(d => d.status)).toEqual(['same', 'changed', 'same']);
    // "class" isn't unique: the first column of unique texts, else by row
    expect(keyColumn(table)).toBe(BY_ROW);
    expect(keyColumn({ columns: ['class', 'file'], rows: [['cat', 'a.png'], ['cat', 'b.png']] })).toBe(1);
    expect(keyColumn({ columns: ['name', 'id'], rows: [['cat', 1], ['cat', 2]] })).toBe(1);
    // numbers aren't keys unless named so: the epochs of two runs are joined by row, and compared
    const epochs = { columns: ['epoch', 'loss'], rows: [[1, 0.5], [2, 0.4]] };
    expect(keyColumn(epochs)).toBe(BY_ROW);
    expect(diffTables(epochs, { ...epochs, rows: [[1, 0.5], [2, 0.41]] }, BY_ROW).map(d => d.status)).toEqual(['same', 'changed']);
    expect(diffTables(epochs, { ...epochs, rows: [[1, 0.5]] }, BY_ROW).map(d => d.status)).toEqual(['same', 'added']);
  });

  it('compare the images of cells by their hashes, and don\'t claim anything without', () => {
    const cell = (path, extra) => ({ kind: 'image', path, width: 4, height: 4, ...extra });
    const table = { columns: ['name', 'image'], rows: [['a', cell('media/t/20/0_1.png')]] };
    // without the runs' hashes: the same path is two runs' files, another path can be the same image
    expect(diffTables(table, table, 0)[0]).toMatchObject({ status: 'unknown', changed: new Set(), unknown: new Set([1]) });
    expect(diffTables(table, { ...table, rows: [['a', cell('media/t/10/0_1.png')]] }, 0)[0].status).toBe('unknown');
    // with them: changed only when they differ
    const same = { new: { 'media/t/20/0_1.png': { md5: 'x' } }, reference: { 'media/t/20/0_1.png': { md5: 'x' }, 'media/t/10/0_1.png': { md5: 'x' } } };
    const different = { ...same, reference: { 'media/t/20/0_1.png': { md5: 'y' } } };
    expect(diffTables(table, table, 0, same)[0].status).toBe('same');
    expect(diffTables(table, { ...table, rows: [['a', cell('media/t/10/0_1.png', { width: 8 })]] }, 0, same)[0].status).toBe('same');
    expect(diffTables(table, table, 0, different)[0].status).toBe('changed');
    // an image against nothing did change
    expect(diffTables(table, { ...table, rows: [['a', null]] }, 0)[0].status).toBe('changed');
  });
});

describe('the timeline rows', () => {
  it('merges the keys logged at the same steps, and keeps apart the others', () => {
    const rows = mergeRows([
      { key: 'val/samples', kind: 'image', steps: [0, 200] },
      { key: 'val/boxes', kind: 'image', steps: [0, 200] },
      { key: 'tts', kind: 'audio', steps: [0, 200] },
      { key: 'weights', kind: 'histogram', steps: [0, 100, 200] },
      { key: 'old', kind: 'image', steps: [0, 200], only_ref: true },
    ]);
    expect(rows.map(r => [r.label, r.keys.length, r.kind])).toEqual([
      ['3 keys', 3, null], ['weights', 1, 'histogram'], ['old', 1, 'image'],
    ]);
  });
});

describe("the timeline's preview", () => {
  const line = (step, key, index, id, kind = 'image') => JSON.stringify({ _step: step, key, kind, index, id, path: `media/${key}/${step}_${index}.png` });
  const model_new = parseMedia([line(0, 'a', 0, 'x'), line(0, 'a', 1, 'y'), line(10, 'a', 0, 'y'), line(10, 'a', 1, 'x'), line(5, 'b', 0, 'x'), line(5, 'answer', 0, null, 'text')].join('\n'));
  const model_ref = parseMedia([line(0, 'a', 0, 'y'), line(0, 'a', 1, 'x'), line(7, 'old', 0, 'z')].join('\n'));
  const paths = found => found && [found.key, found.new?.item.path ?? null, found.new?.step ?? null, found.reference?.item.path ?? null, found.reference?.step ?? null];

  it("shows the same sample of each run, at each run's nearest earlier step", () => {
    expect(paths(previewAt(model_new, model_ref, ['a', 'b', 'answer', 'old'], 10))).toEqual(['a', 'media/a/10_1.png', 10, 'media/a/0_1.png', 0]);
    // the sample users are on
    expect(paths(previewAt(model_new, model_ref, ['a', 'b'], 10, { key: 'a', sample: 'id:y' }))).toEqual(['a', 'media/a/10_0.png', 10, 'media/a/0_0.png', 0]);
  });

  it('shows the key users are on, else one that logged images at that step', () => {
    // nothing of a at step 5: b logged there
    expect(paths(previewAt(model_new, model_ref, ['a', 'b', 'answer'], 5))).toEqual(['b', 'media/b/5_0.png', 5, null, null]);
    expect(paths(previewAt(model_new, model_ref, ['a', 'b'], 5, { key: 'a' }))).toEqual(['a', 'media/a/0_0.png', 0, 'media/a/0_1.png', 0]);
    // a key only the reference logged
    expect(paths(previewAt(model_new, model_ref, ['a', 'old'], 7))).toEqual(['old', null, null, 'media/old/7_0.png', 7]);
    // only images: texts say their keys instead
    expect(previewAt(model_new, null, ['answer'], 5)).toBe(null);
    expect(previewAt(model_new, null, ['a'], 5)).toBe(null);
  });
});

it('labels axes with round numbers, without the rounding errors of their sums', () => {
  expect(axisTicks(0, 1, 600)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1]);
  expect(axisTicks(-0.3, 0.3, 700)).toEqual([-0.3, -0.2, -0.1, 0, 0.1, 0.2, 0.3]);
  expect(axisTicks(0, 100, 600)).toEqual([0, 20, 40, 60, 80, 100]);
  expect(axisTicks(5, 5, 600)).toEqual([5]);
});
