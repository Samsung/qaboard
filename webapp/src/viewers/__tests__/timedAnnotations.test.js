/**
 * What people marked in time on a run's input, over the run's sounds and videos.
 * Run with: cd webapp && npm test -- timedAnnotations
 */
import { timed_annotations } from '../timedAnnotations';

const interval = (start, end, box = {}) => ({ type: 'interval', start, end, ...box });
const box = { x: 10, y: 20, w: 30, h: 40, image_width: 640, image_height: 480 };
const annotation = (id, region, more) => ({ id, group: 1, labels: ['wind'], description: '', color: null, region, ...region, ...more });
const found = { groups: [{ id: 1, name: 'review/sounds', color: '#ff0000' }], annotations: [
  annotation(1, interval(1, 2)), annotation(2, interval(3, 4, box)), annotation(3, { type: 'bbox', ...box }),
] };
const run = (annotations, more) => ({ id: 7, data: { annotations }, ...more });

test("a sound's have a time and no box, a video's both; read-only, in their set's color", () => {
  expect(timed_annotations(found, run([]), {})).toEqual([{ id: '1', start: 1, end: 2, label: 'wind', color: '#ff0000', layer: { label: 'review/sounds' }, readOnly: true }]);
  expect(timed_annotations(found, run([]), {}, { boxes: true })).toMatchObject([{ id: '1' }, { id: '2', x: 10, w: 30, imageWidth: 640, start: 3 }]);
  // no track for nothing
  expect(timed_annotations({ ...found, annotations: [] }, run([]), {})).toBeUndefined();
  expect(timed_annotations(undefined, undefined, {})).toBeUndefined();
});

test('those the run used are as they were then, once', () => {
  const used = { id: 1, set: 'review/sounds', labels: ['wind'], region: interval(1, 2) };
  expect(timed_annotations(found, run([used]), {}).map(r => r.id)).toEqual(['used:1']);
  // moved since: both
  expect(timed_annotations(found, run([{ ...used, region: interval(0, 2) }]), {}).map(r => [r.id, r.start])).toEqual([['used:1', 0], ['1', 1]]);
});

test('sets people hid on images are hidden here too', () => {
  expect(timed_annotations(found, run([]), { 'set:1': { on: false } })).toBeUndefined();
  expect(timed_annotations(found, run([]), { 'ns:review/': { on: false } })).toBeUndefined();
});

test("nothing over the files of a run about some seconds of its input: they may be only these seconds", () => {
  const output = run([], { extra_parameters: { input_region: interval(1, 2) } });
  expect(timed_annotations(found, output, {})).toBeUndefined();
  // its code ignored them: they're the whole input's
  expect(timed_annotations(found, { ...output, data: { region_not_read: true } }, {})).toHaveLength(1);
});
