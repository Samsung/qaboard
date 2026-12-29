/**
 * What people marked in time on a run's input, over the run's sounds and videos.
 * Run with: cd webapp && npm test -- timedAnnotations
 */
import { createElement } from 'react';
import { act, renderHook } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { annotatedInputsQuery, inputAnnotationsQuery } from '../../inputs/annotations';
import { usePrefsStore } from '../../stores/prefs';
import { timed_annotations, useTimedAnnotations } from '../timedAnnotations';

const shown = (found, output, choices, options) => timed_annotations(found, output, choices, { show_others: true, ...options }).regions;

const interval = (start, end, box = {}) => ({ type: 'interval', start, end, ...box });
const box = { x: 10, y: 20, w: 30, h: 40, image_width: 640, image_height: 480 };
const annotation = (id, region, more) => ({ id, group: 1, labels: ['wind'], description: '', color: null, region, ...region, ...more });
const found = { groups: [{ id: 1, name: 'review/sounds', color: '#ff0000' }], annotations: [
  annotation(1, interval(1, 2)), annotation(2, interval(3, 4, box)), annotation(3, { type: 'bbox', ...box }),
] };
const run = (annotations, more) => ({ id: 7, data: { annotations }, ...more });

test("a sound's have a time and no box, a video's both; read-only, in their set's color", () => {
  expect(shown(found, run([]), {})).toEqual([{ id: '1', start: 1, end: 2, label: 'wind', color: '#ff0000', layer: { label: 'review/sounds' }, readOnly: true }]);
  expect(shown(found, run([]), {}, { boxes: true })).toMatchObject([{ id: '1' }, { id: '2', x: 10, w: 30, imageWidth: 640, start: 3 }]);
  // no track for nothing
  expect(shown({ ...found, annotations: [] }, run([]), {})).toBeUndefined();
  expect(shown(undefined, undefined, {})).toBeUndefined();
});

test('those the run used are as they were then, once', () => {
  const used = { id: 1, set: 'review/sounds', labels: ['wind'], region: interval(1, 2) };
  expect(shown(found, run([used]), {}).map(r => r.id)).toEqual(['used:1']);
  // moved since: both
  expect(shown(found, run([{ ...used, region: interval(0, 2) }]), {}).map(r => [r.id, r.start])).toEqual([['used:1', 0], ['1', 1]]);
});

test("the sets' show when people ask, those the run used always do. They have no name but their labels'", () => {
  const used = { id: 9, set: 'truth', labels: [], region: interval(5, 6) };
  expect(timed_annotations(found, run([used]), {})).toEqual({
    regions: [{ id: 'used:9', start: 5, end: 6, label: undefined, description: undefined, layer: { label: 'Used by this run · truth' }, readOnly: true }], others: 1,
  });
  expect(timed_annotations(found, run([]), {}, { boxes: true })).toEqual({ regions: undefined, others: 2 });
  expect(shown(found, run([used]), {})).toHaveLength(2);
  // those hidden aren't counted
  expect(timed_annotations(found, run([]), { 'set:1': { on: false } }).others).toBe(0);
});

test('sets people hid on images are hidden here too', () => {
  expect(shown(found, run([]), { 'set:1': { on: false } })).toBeUndefined();
  expect(shown(found, run([]), { 'ns:review/': { on: false } })).toBeUndefined();
});

test("nothing over the files of a run about some seconds of its input: they may be only these seconds", () => {
  const output = run([], { extra_parameters: { input_region: interval(1, 2) } });
  expect(shown(found, output, {})).toBeUndefined();
  // its code ignored them: they're the whole input's
  expect(shown(found, { ...output, data: { region_not_read: true } }, {})).toHaveLength(1);
});

test('a button of the toolbar shows them, for all the runs', () => {
  const client = new QueryClient();
  client.setQueryData(annotatedInputsQuery('group/project').queryKey, new Set(['abc']));
  client.setQueryData(inputAnnotationsQuery('abc', 'group/project').queryKey, found);
  const wrapper = ({ children }) => createElement(QueryClientProvider, { client }, children);
  const hook = output => renderHook(() => useTimedAnnotations(output, 'group/project'), { wrapper }).result;
  const [first, second, without] = [hook({ ...run([]), test_input_public_id: 'abc' }), hook({ ...run([]), test_input_public_id: 'abc' }), hook({ ...run([]), test_input_public_id: 'none' })];
  expect(first.current).toMatchObject({ regions: undefined, toggle: { text: 'Annotations 1', active: false, 'aria-pressed': false } });
  expect(without.current).toEqual({ regions: undefined, toggle: null });
  act(() => first.current.toggle.onClick());
  expect(second.current).toMatchObject({ regions: [{ id: '1' }], toggle: { active: true } });
  expect(usePrefsStore.getState().timedAnnotations).toBe(true);
  act(() => second.current.toggle.onClick());
  expect(first.current.regions).toBeUndefined();
});
