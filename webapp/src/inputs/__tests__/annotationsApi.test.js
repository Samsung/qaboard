/**
 * Annotations (docs/design/annotations.md): boxes, facts about inputs in sets on the server (docs/rfcs/input-facts.md).
 * The API calls and their conversions, the helpers, the Inputs page's filters and the run viewers' "QA-Board annotations" regions. No React here: the panel's tests are in annotations.test.jsx.
 * Run with: cd webapp && npm test -- annotations
 */
import { describe, test, expect, vi, afterEach } from 'vitest';

import {
  annotationGroupsQuery, inputAnnotationsQuery, annotationHistoryQuery, groupLabelsQuery, createAnnotation, updateAnnotation,
  deleteAnnotation, restoreAnnotation, createAnnotationGroup, stale_annotation, group_name_problem, normalize_group_name,
  default_draw_group, drawable_groups, listed_groups, sharing_words, is_narrower, other_annotators, OWN_GROUP, annotation_region, to_input_pixels, clean_labels, key_value, fact_changes, from_fact,
  describe_change, normalize_annotation, same_aspect, method_label, input_size, is_saved_id, temporary_id, is_group_visible,
} from '../annotations';
import { annotation_frame } from '../useAnnotationEditor';
import { relabel } from '../picked';
import { member_key, member_of, next_members, key_of_member } from '../api';
import { crop_view } from '../InputGrid';
import { inputs_filters_from_query, inputs_params, describe_filters, filters_key } from '../api';
import { qaboardAnnotationsToRegions, regionProviders, set_color } from '../../viewers/images/regionProviders';


// Answers the API calls (the longest matching prefix; a function answers [status, body]), and records them
const stubApi = (answers = {}) => {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ url, method, body: init.body ? JSON.parse(init.body) : undefined });
    const key = Object.keys(answers).sort((a, b) => b.length - a.length).find(k => `${method} ${url}`.startsWith(k));
    const answer = key ? answers[key] : {};
    const [status, body] = typeof answer === 'function' ? answer(url, init) : [200, answer];
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  }));
  return calls;
};
afterEach(() => vi.unstubAllGlobals());

// a set as the app uses it, and as the server sends it
const group = (id, fields = {}) => ({ id, project: 'p', name: `g${id}`, description: '', kind: 'project', shared: true, personal: false, mine: false, can_edit: true, archived: false, inherited: false, count: 0, ...fields });
const fact_set = (id, fields = {}) => { const { personal: _, ...set } = group(id, fields); return set; };
// a box as the app uses it, and as the server sends it (a fact)
const annotation = (id, fields = {}) => ({ id, group: 1, input: 5, x: 10, y: 20, w: 30, h: 40, image_width: 400, image_height: 300, labels: [], description: '', color: null, method: 'manual', version: 1, can_edit: true, ...fields });
const fact = (id, { labels = [], description = '', x = 10, y = 20, w = 30, h = 40, image_width = 400, image_height = 300, ...fields } = {}) => ({
  id, set_id: 1, input_id: 5, region: { x, y, w, h, ...(image_width ? { image_width, image_height } : {}) },
  key: labels[0] ?? '', value: labels.length > 1 || description ? { ...(labels.length > 1 ? { labels: labels.slice(1) } : {}), ...(description ? { description } : {}) } : null,
  method: 'manual', version: 1, can_edit: true, ...fields,
});


describe('the API', () => {
  test("attributes from tools: kept when labels or the description change", () => {
    const base = from_fact({ ...fact(9), key: 'car', value: { description: 'n', attributes: { score: 0.9 } } });
    expect(fact_changes({ labels: ['bus'] }, base)).toEqual({ key: 'bus', value: { description: 'n', attributes: { score: 0.9 } } });
    expect(fact_changes({ description: '' }, base)).toEqual({ key: 'car', value: { attributes: { score: 0.9 } } });
    expect(fact_changes({ x: 1 }, base)).toEqual({ region: { x: 1 } });
  });

  test('queries: sets, an input\'s boxes, history, labels', async () => {
    const calls = stubApi({
      'GET /api/v1/fact-sets': { sets: [fact_set(1), fact_set(2, { shared: false, kind: 'personal' })], can_create: true, own_set_name: 'alice/annotations' },
      'GET /api/v1/inputs/5/facts': { facts: [fact(9), { ...fact(10), region: null }, { ...fact(11), region: { type: 'interval', start: 1, end: 2 } }, { ...fact(12), region: { type: 'polygon', points: [] } }], sets: [fact_set(1)] },
      'GET /api/v1/facts/9/history': { changes: [{ version: 1, action: 'create', before: null, after: { region: { x: 1, y: 2, w: 3, h: 4 }, key: 'car', value: null } }] },
      'GET /api/v1/fact-sets/1/labels': { labels: [{ label: 'night', count: 3 }] },
    });
    const groups = annotationGroupsQuery('a/b');
    expect(groups.queryKey).toEqual(['fact-sets', 'a/b', { archived: false }]);
    // personal: not shared
    expect((await groups.queryFn({})).groups.map(g => [g.id, g.personal])).toEqual([[1, false], [2, true]]);
    expect(calls[0].url).toBe('/api/v1/fact-sets?project=a%2Fb&archived=0');
    const of_input = inputAnnotationsQuery(5, 'a/b');
    // regions only: facts about the whole input, or about regions of a type this app doesn't know, aren't drawn
    const { annotations, ...rest } = await of_input.queryFn({});
    expect(annotations.map(a => a.id)).toEqual([9, 11]);
    expect(annotations[0]).toMatchObject({ ...fact(9), ...annotation(9), start: null, end: null });
    expect(annotations[1]).toMatchObject({ x: null, start: 1, end: 2 });
    expect(rest).toEqual({ groups: [group(1)], image_width: null, image_height: null });
    expect(calls[1].url).toBe('/api/v1/inputs/5/facts?project=a%2Fb');
    expect(inputAnnotationsQuery(null, 'p').enabled).toBe(false);
    expect((await annotationHistoryQuery(9, 1).queryFn({}))[0]).toMatchObject({ version: 1, action: 'create', before: null, after: { x: 1, y: 2, w: 3, h: 4, labels: ['car'] } });
    // annotations being saved have no history yet
    expect(annotationHistoryQuery('new-1').enabled).toBe(false);
    expect(await groupLabelsQuery(1, ' ni ').queryFn({})).toEqual([{ label: 'night', count: 3 }]);
    expect(calls[3].url).toBe('/api/v1/fact-sets/1/labels?q=ni');
    // from a subproject: the project looked from (a set of the parent project is written from there)
    await groupLabelsQuery(1, '', 'a/b').queryFn({});
    expect(calls[4].url).toBe('/api/v1/fact-sets/1/labels?project=a%2Fb');
    await annotationHistoryQuery(9, 1, 'a/b').queryFn({});
    expect(calls[5].url).toBe('/api/v1/facts/9/history?project=a%2Fb');
  });

  test("facts as boxes: the key is the main label, the value the others and a description; the server's set_id and input_id", async () => {
    stubApi({ 'GET /api/v1/inputs/5/facts': { facts: [{ ...fact('bbbbbbbbbbbbbbbb'), set_id: 'aaaaaaaaaaaaaaaa', input_id: 'cccccccccccccccc' }], sets: [], image_width: 4000, image_height: 3000 } });
    const found = await inputAnnotationsQuery(5, 'a/b').queryFn({});
    expect(found.annotations[0]).toMatchObject({ group: 'aaaaaaaaaaaaaaaa', input: 'cccccccccccccccc' });
    expect([found.image_width, found.image_height]).toEqual([4000, 3000]);
    expect(from_fact(fact(9, { labels: ['car', 'red'], description: 'flare?' }))).toMatchObject({ labels: ['car', 'red'], description: 'flare?', x: 10, image_width: 400 });
    expect(normalize_annotation({ set_id: 7, input_id: 5, region: { x: 1, y: 2, w: 3, h: 4 }, key: '' })).toMatchObject({ group: 7, input: 5, labels: [], description: '', image_width: null });
    expect(key_value({ labels: [' car', 'red', 'car'], description: ' n ' })).toEqual({ key: 'car', value: { labels: ['red'], description: 'n' } });
    expect(key_value({ labels: [], description: '' })).toEqual({ key: '', value: null });
    // a change of the labels sends the description as saved, and the reverse
    const base = { labels: ['car', 'red'], description: 'n' };
    expect(fact_changes({ labels: ['bus'] }, base)).toEqual({ key: 'bus', value: { description: 'n' } });
    expect(fact_changes({ description: '' }, base)).toEqual({ key: 'car', value: { labels: ['red'] } });
    expect(fact_changes({ x: 5, w: 2 }, base)).toEqual({ region: { x: 5, w: 2 } });
    expect(is_saved_id('bbbbbbbbbbbbbbbb') && is_saved_id(9) && !is_saved_id('new-1')).toBe(true);
  });

  test('changes send the version they saw; deletes say it in the query string', async () => {
    const calls = stubApi({ 'POST /api/v1/inputs/5/facts': () => [201, fact(9)], 'POST /api/v1/fact-sets': () => [201, fact_set(3, { shared: false })] });
    expect(await createAnnotation(5, { group: 1, x: 1, y: 2, w: 3, h: 4, labels: ['car', 'red'], image_width: 400, image_height: 300 })).toMatchObject(annotation(9));
    expect(calls[0]).toMatchObject({ method: 'POST', body: { set: 1, region: { x: 1, y: 2, w: 3, h: 4, image_width: 400, image_height: 300 }, key: 'car', value: { labels: ['red'] }, method: 'manual' } });
    await updateAnnotation(9, 3, { x: 5, labels: ['a'] }, undefined, { labels: ['b'], description: 'n' });
    expect(calls[1]).toMatchObject({ method: 'PATCH', url: '/api/v1/facts/9', body: { region: { x: 5 }, key: 'a', value: { description: 'n' }, version: 3 } });
    await deleteAnnotation(9, 4);
    expect(calls[2]).toMatchObject({ method: 'DELETE', url: '/api/v1/facts/9?version=4' });
    await restoreAnnotation(9);
    expect(calls[3]).toMatchObject({ method: 'POST', url: '/api/v1/facts/9/restore' });
    expect((await createAnnotationGroup({ project: 'p', name: ' review / flare ', kind: 'personal' })).personal).toBe(true);
    expect(calls[4].body).toEqual({ project: 'p', name: 'review/flare', kind: 'personal' });
    // the user's own set, that the server makes: not named
    await createAnnotation(5, { group: OWN_GROUP, x: 1, y: 2, w: 3, h: 4 }, 'p');
    expect(calls[5].body).not.toHaveProperty('set');
  });

  test('colors: kept when the rest changes; what is not a color is ignored', () => {
    const base = from_fact({ ...fact(9), key: 'car', value: { color: '#e5484d', description: 'why' } });
    expect(base).toMatchObject({ color: '#e5484d', description: 'why' });
    expect(from_fact({ ...fact(9), value: { color: 'url(http://x)' } }).color).toBe(null);
    expect(fact_changes({ labels: ['bus'] }, base)).toEqual({ key: 'bus', value: { color: '#e5484d', description: 'why' } });
    expect(fact_changes({ color: null }, base)).toEqual({ key: 'car', value: { description: 'why' } });
    expect(set_color({ color: 'tomato', color_index: 2 })).toBe('tomato');
    // automatic: the same wherever the set shows
    expect([0, 1].map(color_index => set_color({ color: null, color_index }))).toEqual(['#fbb360', '#ee66ee']);
  });

  test('several boxes relabeled: one label for another is a correction, in its place', () => {
    expect(relabel(['truk', 'red'], { added: ['car'], removed: ['truk'] })).toEqual(['car', 'red']);
    // one that hadn't it gets the new one too
    expect(relabel(['red'], { added: ['car'], removed: ['truk'] })).toEqual(['red', 'car']);
    expect(relabel(['truk', 'car'], { added: ['car'], removed: ['truk'] })).toEqual(['car']);
    expect(relabel(['a', 'b', 'c'], { added: ['d', 'a'], removed: ['b'] })).toEqual(['a', 'c', 'd']);
    expect(relabel(['a'], { removed: ['a'] })).toEqual([]);
  });

  test('409 stale_version: the current box', () => {
    const error = (status, data) => ({ response: { status, data } });
    expect(stale_annotation(error(409, { reason: 'stale_version', version: 4, fact: fact(9, { version: 4 }) }))).toMatchObject({ id: 9, version: 4, x: 10 });
    expect(stale_annotation(error(409, { reason: 'stale_version' }))).toBe(null);
    // other conflicts aren't about versions
    expect(stale_annotation(error(409, { reason: 'archived_set' }))).toBe(undefined);
    expect(stale_annotation(error(500, {}))).toBe(undefined);
  });
});


describe('helpers', () => {
  test('set names: like paths, like collections\'', () => {
    expect(normalize_group_name(' review /  flare  boxes/ ')).toBe('review/flare boxes');
    expect(group_name_problem('review/flare')).toBe(null);
    expect(group_name_problem('~alice/sandbox')).toMatch('“~”');
    expect(group_name_problem('a:b')).toMatch('“:”');
    expect(group_name_problem(' / ')).toBe('Give the set a name.');
  });

  test('the set to draw into: the one picked last, else one of theirs, never someone else\'s', () => {
    const groups = [group(1, { can_edit: false }), group(2, { name: 'a' }), group(3, { name: 'z', mine: true }), group(4, { mine: true, archived: true })];
    // theirs first
    expect(drawable_groups(groups).map(g => g.id)).toEqual([3, 2]);
    expect(default_draw_group(groups, 2).id).toBe(2);
    expect(default_draw_group(groups, 1).id).toBe(3);
    expect(default_draw_group(groups, null).id).toBe(3);
    expect(default_draw_group([group(2)], null)).toBe(null);
  });

  test('who sees and edits a set, in words', () => {
    const bob = { id: 2, user_name: 'bob', full_name: 'Bob B' };
    const words = fields => sharing_words(group(1, { kind: 'everyone', others_can_edit: false, created_by: bob, ...fields }));
    expect(words({ mine: true })).toBe('Everyone who can open the input sees it. Only you edit it.');
    expect(words({})).toBe('Everyone who can open the input sees it. Only Bob B edits it.');
    expect(words({ kind: 'project', project: 'a/b', others_can_edit: true })).toBe('Only seen from a/b. Everyone who sees it can edit its annotations.');
    expect(words({ others_can_edit: true })).toBe('Everyone who can open the input sees it, and can edit its annotations.');
    expect(words({ kind: 'personal', mine: true })).toBe('Only you see it.');
    expect(['everyone', 'project', 'personal'].map(kind => is_narrower(kind, group(1, { kind: 'project' })))).toEqual([false, false, true]);
    // who loses something when it's restricted: not who made it
    expect(other_annotators({ created_by: bob, annotators: [{ user: bob, count: 1 }, { user: { id: 3 }, count: 2 }, { user: null, count: 1 }] }).map(a => a.count)).toEqual([2, 1]);
  });

  test('the sets listed: theirs first, and those with annotations of the input', () => {
    const groups = [group(1, { name: 'b' }), group(2, { name: 'a', mine: true }), group(3, { name: 'c', mine: true }), group(4, { name: 'd' })];
    expect(listed_groups(groups, [annotation(1, { group: 1 }), annotation(2, { group: 3 })]).map(g => [g.id, g.shown_count])).toEqual([[3, 1], [2, 0], [1, 1]]);
    expect(is_group_visible(group(1), undefined)).toBe(true);
    expect(is_group_visible(group(1), { 1: false })).toBe(false);
    // archived: only when they turned it on since
    expect(is_group_visible(group(1, { archived: true }), undefined)).toBe(false);
    expect(is_group_visible(group(1, { archived: true }), { 1: true })).toBe(false);
    expect(is_group_visible(group(1, { archived: true }), { 'archived:1': true })).toBe(true);
  });

  test('annotations as editable regions, in the input\'s pixels', () => {
    expect(annotation_region(annotation(9, { labels: ['a', 'b'] }), { color: 'red' })).toEqual({
      id: 9, x: 10, y: 20, w: 30, h: 40, imageWidth: 400, imageHeight: 300, label: 'a, b', color: 'red', readOnly: false,
    });
    // without its image's size: the input's
    expect(annotation_region(annotation(9, { image_width: null, image_height: null, can_edit: false }), { fallback_size: { width: 800, height: 600 } }))
      .toMatchObject({ imageWidth: 800, imageHeight: 600, readOnly: true });
    // the size the server recorded, never the metadata's nor a preview's
    expect(input_size({ image_width: 800, image_height: '600' })).toEqual({ width: 800, height: 600 });
    expect(input_size({ metadata: { width: 800, height: 600 } })).toBe(null);
    expect(input_size({})).toBe(null);
  });

  test("the frame of annotations: the input's pixels, never a preview's (bug: rectangles on raws were in the preview's)", () => {
    const known = { width: 4000, height: 3000 };
    // known: on the file or its preview alike
    expect(annotation_frame({ known, shown: { width: 1024, height: 768 }, preview: true })).toEqual({ size: known, problem: null });
    expect(annotation_frame({ known, shown: known, preview: false })).toEqual({ size: known, problem: null });
    // unknown: the file shown is the input; its preview isn't, nothing is drawn there
    expect(annotation_frame({ known: null, shown: { width: 640, height: 480 }, preview: false }).size).toEqual({ width: 640, height: 480 });
    const on_preview = annotation_frame({ known: null, shown: { width: 1024, height: 768 }, preview: true });
    expect(on_preview.size).toBe(null);
    expect(on_preview.problem).toMatch(/size isn't known/);
    // a preview shaped otherwise (a rotated photo whose preview isn't): nothing placed on it
    expect(annotation_frame({ known: { width: 3000, height: 4000 }, shown: { width: 1024, height: 768 }, preview: true }).size).toBe(null);
    // an image server's rendering of a raw: scaled when it's smaller, nothing placed on it when it's turned or cropped
    expect(annotation_frame({ known, shown: { width: 2000, height: 1500 }, preview: false, rendered: true })).toEqual({ size: known, problem: null });
    const turned = annotation_frame({ known, shown: { width: 3000, height: 4000 }, preview: false, rendered: true });
    expect(turned.size).toBe(null);
    expect(turned.problem).toMatch(/shows 3000×4000.*input \(4000×3000\)/);
    expect(same_aspect({ width: 1024, height: 683 }, { width: 6000, height: 4000 })).toBe(true);
    expect(same_aspect({ width: 683, height: 1024 }, { width: 6000, height: 4000 })).toBe(false);
  });

  test("collections' members about a region of their input (crops)", () => {
    const input = { id: 5, image_width: 400, image_height: 300 };
    const crop = { ...input, region: { x: 10, y: 20, w: 30, h: 40 } };
    // the same input with two regions: two members, two tiles
    expect(member_key(input)).toBe(5);
    expect(member_key(crop)).toBe('5@10,20,30,40');
    expect(member_of(crop)).toEqual({ input: 5, region: crop.region });
    expect(member_of(input)).toBe(5);
    expect(key_of_member({ input: 5, region: crop.region })).toBe(member_key(crop));
    // removing a crop keeps the whole input and the other crops; adding one twice adds it once
    const members = [5, { input: 5, region: crop.region }, { input: 5, region: { x: 0, y: 0, w: 1, h: 1 } }];
    expect(next_members(members, { removed: ['5@10,20,30,40'] })).toEqual([5, { input: 5, region: { x: 0, y: 0, w: 1, h: 1 } }]);
    expect(next_members(members, { added: [{ input: 5, region: crop.region }, 6] })).toEqual([...members, 6]);
    // shown by an SVG viewBox over the thumbnail, in the input's pixels; unknown without the input's size
    expect(crop_view(crop.region, input)).toEqual({ viewBox: '10 20 30 40', width: 400, height: 300 });
    expect(crop_view(crop.region, { id: 5 })).toBe(null);
  });

  test('rectangles drawn on a preview are saved in the input\'s pixels, when its size is known', () => {
    const drawn = { x: 10, y: 20, w: 30, h: 40, imageWidth: 1024, imageHeight: 768 };
    expect(to_input_pixels(drawn, { width: 4096, height: 3072 })).toEqual({ x: 40, y: 80, w: 120, h: 160, image_width: 4096, image_height: 3072 });
    expect(to_input_pixels(drawn, null)).toEqual({ x: 10, y: 20, w: 30, h: 40, image_width: 1024, image_height: 768 });
    expect(to_input_pixels({ ...drawn, imageWidth: 4096, imageHeight: 3072 }, { width: 4096, height: 3072 })).toMatchObject({ x: 10, image_width: 4096 });
  });

  test('what users type in labels', () => {
    expect(clean_labels([' night', 'night', '', 'street '])).toEqual(['night', 'street']);
  });

  test('ids of annotations being saved', () => {
    const id = temporary_id();
    expect(is_saved_id(id)).toBe(false);
    expect(is_saved_id(12)).toBe(true);
    expect(is_saved_id('12')).toBe(true);
  });

  test('history and methods in words', () => {
    expect(method_label('manual')).toBe('Drawn by hand');
    expect(method_label('model:yolo-v8')).toBe('Model yolo-v8');
    const before = { x: 1, y: 2, w: 3, h: 4, labels: ['day'], description: '' };
    expect(describe_change({ action: 'create', after: before })).toEqual(['Created 3×4 at (1, 2), labels day']);
    expect(describe_change({ action: 'update', before, after: { ...before, x: 5 } })).toEqual(['Moved to (5, 2)']);
    expect(describe_change({ action: 'update', before, after: { ...before, w: 9, labels: ['night'], description: 'flare' } }))
      .toEqual(['Resized to 9×4 at (1, 2)', 'Labels: +night −day', 'Description: flare']);
    expect(describe_change({ action: 'update', before: { ...before, description: 'x' }, after: before })).toEqual(['Description removed']);
    expect(describe_change({ action: 'delete' })).toEqual(['Deleted']);
  });
});


describe("the Inputs page's filters", () => {
  test('by set, label and "with annotations", in the URL', () => {
    const filters = inputs_filters_from_query({ fact_set: '3', label: 'night', has_facts: '1' });
    expect(filters).toMatchObject({ fact_set: '3', label: 'night', has_facts: true });
    expect(inputs_params('p', filters)).toMatchObject({ fact_set: '3', label: 'night', has_facts: 1 });
    // not a set id: ignored
    expect(inputs_filters_from_query({ fact_set: 'x' }).fact_set).toBe('');
    const none = inputs_params('p', inputs_filters_from_query({}));
    expect([none.fact_set, none.label, none.has_facts]).toEqual([undefined, undefined, undefined]);
    expect(filters_key(filters)).not.toBe(filters_key(inputs_filters_from_query({})));
    expect(describe_filters({ ...filters, fact_set_name: 'isp/defects', live: false })).toEqual(['annotations of isp/defects', 'label "night"']);
    expect(describe_filters({ has_facts: true, live: false })).toEqual(['with annotations']);
  });
});


describe('run viewers: QA-Board annotations', () => {
  const provider = () => regionProviders().find(p => p.id === 'annotations-qaboard');

  test('a set of the run\'s input, in the Annotations section, when the run says its input and it has some', async () => {
    const p = provider();
    expect(p).toMatchObject({ section: 'Annotations', auto: true, overview: true, source: 'qaboard', label: 'QA-Board annotations', group_noun: 'set' });
    const run = { id: 1, test_input_public_id: 'cccccccccccccccc' };
    const annotated_inputs = new Set(['cccccccccccccccc']);
    expect(p.available({ output_new: run, annotated_inputs })).toBe(true);
    // an input without annotations, or not known yet: no request for every run's viewer
    expect(p.available({ output_new: run, annotated_inputs: new Set() })).toBe(false);
    expect(p.available({ output_new: run })).toBe(false);
    // too many to list
    expect(p.available({ output_new: run, annotated_inputs: null })).toBe(true);
    expect(p.available({ output_new: { id: 1 }, annotated_inputs })).toBe(false);
    expect(p.available({ output_new: { ...run, deleted: true }, annotated_inputs })).toBe(false);
    expect(p.key({ output_new: run, path: 'out.png', project: 'p/sub' })).toEqual(['cccccccccccccccc', 'p/sub']);

    const calls = stubApi({ 'GET /api/v1/inputs/cccccccccccccccc/facts': { facts: [fact(9, { labels: ['night'], description: 'flare' })], sets: [fact_set(1, { name: 'isp/defects' }), fact_set(2)] } });
    const found = await p.find({ output_new: { ...run, test_input_metadata: {} }, project: 'p/sub' }, {});
    expect(calls[0].url).toBe('/api/v1/inputs/cccccccccccccccc/facts?project=p%2Fsub');
    // only the sets with boxes on the input
    expect(found.groups).toHaveLength(1);
    expect(found.groups[0]).toMatchObject({ id: 1, label: 'isp/defects', count: 1, url: '/p/sub/inputs?input=cccccccccccccccc' });
    expect(found.regions[0]).toMatchObject({ id: 9, group: 1, x: 10, imageWidth: 400, label: 'night', description: 'flare', href: '/p/sub/inputs?input=cccccccccccccccc', hrefLabel: 'Edit in Inputs' });

    // a server without facts: none
    stubApi({ 'GET /api/v1/inputs/cccccccccccccccc/facts': () => [404, { error: 'Not found' }] });
    expect(await p.find({ output_new: run, project: 'p' }, {})).toEqual({ groups: [], regions: [] });
  });

  test('regions are scaled from the input\'s size when the box doesn\'t say it', () => {
    const unsized = fact(9, { image_width: null });
    const found = qaboardAnnotationsToRegions({ facts: [unsized], sets: [fact_set(1)], image_width: 800, image_height: 600 });
    expect(found.regions[0]).toMatchObject({ imageWidth: 800, imageHeight: 600, label: 'g1' });
    expect(found.regions[0].href).toBe(undefined);
    // the input's size unknown: not drawn in whatever image is shown (its metadata isn't its size)
    expect(qaboardAnnotationsToRegions({ facts: [unsized], sets: [fact_set(1)] }).regions).toEqual([]);
    // facts about the whole input: no region
    expect(qaboardAnnotationsToRegions({ facts: [{ ...fact(9), region: null }], sets: [fact_set(1)] }).regions).toEqual([]);
  });
});
