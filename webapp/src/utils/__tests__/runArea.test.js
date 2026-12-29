/**
 * What the regions of inputs that runs are about are called: tests/fixtures/area-labels.json, like qaboard/matching.py.
 * Run with: cd webapp && npm test -- runArea
 */
import fixture from '../../../../tests/fixtures/area-labels.json';
import { normalize_commit } from '../../api/normalize';
import { runName } from '../runName';
import { area_label, area_labels } from '../runArea';

const run = ({ path = 'street.png', region, annotations }, index = 0) => ({
  id: index, test_input_database: '/data', test_input_path: path, configurations: [], platform: 'linux',
  extra_parameters: region === undefined ? {} : { input_region: region }, data: annotations ? { annotations } : {},
});

test.each(fixture.cases.map(c => [c.name, c]))('like qa: %s', (_, { runs, labels }) => {
  expect(area_labels(runs.map(run))).toEqual(labels);
});

test("runs' names end with their area", () => {
  const annotations = [{ id: 'a', labels: ['flat-dark', 'sky'] }], region = { type: 'bbox', x: 0, y: 1, w: 2, h: 3 };
  expect(runName(run({ region, annotations }))).toBe('street.png · flat-dark, sky');
  expect(runName({ ...run({ region, annotations }), test_input_metadata: { label: 'Street' } })).toBe('Street · flat-dark, sky');
  expect(runName(run({ region }))).toBe('street.png · 2×3 at (0, 1)');
  expect(runName(run({}))).toBe('street.png');
});

test("a batch's runs about two areas with the same labels have two names", () => {
  const annotations = id => [{ id, labels: ['sky'] }], region = x => ({ type: 'bbox', x, y: 0, w: 8, h: 8 });
  const outputs = Object.fromEntries([{ region: region(0), annotations: annotations('a') }, { region: region(9), annotations: annotations('b') }, {}].map((o, i) => [i, run(o, i)]));
  const runs = Object.values(normalize_commit({ batches: { default: { outputs } } }).batches.default.outputs);
  expect(runs.map(runName)).toEqual(['street.png · sky 8×8 at (0, 0)', 'street.png · sky 8×8 at (9, 0)', 'street.png']);
  expect(area_label(runs[2])).toBeNull();
});
