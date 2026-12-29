/**
 * The annotations a run's images show: those it used, and the sets its `view.images.annotations` asks for (regionProviders.js).
 * Run with: cd webapp && npm test -- runAnnotations
 */
import { isGroupShown, opens_on_annotations, qaboardAnnotationsToRegions, run_annotations } from '../regionProviders';

const box = (x, y = 0) => ({ type: 'bbox', x, y, w: 10, h: 10 });
const run = (...annotations) => ({ data: annotations.length ? { annotations } : {} });
const sky = { id: 'skyskyskyskyskys', set: 'noise/flat', labels: ['sky'], version: 1, region: { ...box(5), image_width: 100, image_height: 50 } };
// what the server has now
const found = (x = 5) => qaboardAnnotationsToRegions({
  sets: [{ id: 1, name: 'noise/flat', project: 'p' }, { id: 2, name: 'review', project: 'p', inherited: true }],
  facts: [{ id: 10, public_id: sky.id, set_id: 1, key: 'sky', region: box(x) }, { id: 11, public_id: 'roadroadroadroad', set_id: 1, key: 'road', region: box(60) }, { id: 12, set_id: 2, key: 'flare', region: box(80) }],
  image_width: 100, image_height: 50,
});
const shown = ({ groups, regions }, choices) => {
  const ids = new Set(groups.filter(group => isGroupShown(group, choices)).map(group => group.id));
  return regions.filter(region => ids.has(region.group)).map(region => region.label);
};

test('those the run used, before the server answers, then not the whole sets', () => {
  const before = run_annotations(undefined, run(sky), undefined);
  expect(before.regions).toEqual([expect.objectContaining({ x: 5, y: 0, w: 10, h: 10, imageWidth: 100, imageHeight: 50, label: 'sky', detail: 'noise/flat' })]);
  const after = run_annotations(found(), run(sky), undefined);
  expect(shown(after)).toEqual(['sky']);
  expect(after.groups.map(group => group.label)).toEqual(['Used by this run', 'noise/flat', 'review']);
  // the same box isn't drawn twice when people show its set, and what people pick wins
  expect(shown(after, { 1: true })).toEqual(['sky', 'road']);
  expect(shown(after, { used: false })).toEqual([]);
  expect(opens_on_annotations(run(sky), undefined)).toBe(true);
});

test("a box redrawn since: where the run used it, and it says so", () => {
  const after = run_annotations(found(30), run(sky), undefined);
  expect(shown(after)).toEqual(['sky (redrawn since)']);
  expect(after.regions[0]).toMatchObject({ x: 5, detail: expect.stringContaining('As this run used it') });
  expect(shown(after, { 1: true })).toEqual(['sky (redrawn since)', 'sky (now)', 'road']);
});

test('`view.images.annotations` adds the sets of these names', () => {
  expect(shown(run_annotations(found(), run(sky), [{ set: 'review' }]))).toEqual(['sky', 'flare']);
  expect(shown(run_annotations(found(), run(), [{ set: 'review' }]))).toEqual(['flare']);
  // a set of this name in the project and one in its parent: both
  const both = found();
  expect(shown(run_annotations({ ...both, groups: both.groups.map(group => ({ ...group, label: 'review' })) }, run(), [{ set: 'review' }]))).toEqual(['sky', 'road', 'flare']);
  // no set of this name
  expect(shown(run_annotations(found(), run(), [{ set: 'nope' }]))).toEqual([]);
  expect(shown(run_annotations(found(), run(sky), [{ set: 'nope' }]))).toEqual(['sky']);
  expect(opens_on_annotations(run(), [{ set: 'review' }])).toBe(true);
  // none: people can still open them
  expect(opens_on_annotations(run(sky), false)).toBe(false);
});

test('a run that used none, and says nothing: the sets, like before', () => {
  const sets = found();
  expect(run_annotations(sets, run(), undefined)).toBe(sets);
  expect(opens_on_annotations(run(), undefined)).toBe(false);
});

test("regions of types this version doesn't know are skipped, one by one", () => {
  const later = { id: 'maskmaskmaskmask', labels: ['person'], region: { type: 'mask', path: 'mask.png' } };
  expect(shown(run_annotations(undefined, run(later, sky, null, { id: 'x' }), undefined))).toEqual(['sky']);
  expect(run_annotations(undefined, run(later), undefined)).toBeUndefined();
});
