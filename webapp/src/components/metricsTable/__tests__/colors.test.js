import { target_quality } from '../colors';

test.each([
  ['higher is better', { smaller_is_better: false, target: 30, target_passfail: true }, { 29.9: 0, 30: 1, 30.1: 1 }],
  ['lower is better', { smaller_is_better: true, target: 0, target_passfail: true }, { 1: 0, 0: 1 }],
])('a pass/fail target is met by the value itself: %s', (_, metric, expected) => {
  for (const [value, quality] of Object.entries(expected)) expect(target_quality(metric, Number(value))).toBe(quality);
});

test('from a target of 0, any miss is red, and exactly 0 is green', () => {
  expect([0, 1, 200].map(value => target_quality({ smaller_is_better: true, target: 0 }, value))).toEqual([0.75, 0, 0]);
  expect([-1, 0, 3].map(value => target_quality({ smaller_is_better: false, target: 0 }, value))).toEqual([0, 0.75, 1]);
});
