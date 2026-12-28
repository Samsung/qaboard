/**
 * The filter box keeps the same runs as qaboard.runs(url) and the server (qaboard/filters.py):
 * both are tested against tests/fixtures/filters.json.
 * Run with: cd webapp && npm test -- filterBatch
 */
import { filter_batch } from '../utils/runFilters';
import { normalize_output } from '../api/normalize';
import fixture from '../../../tests/fixtures/filters.json';

describe('filter_batch', () => {
  const batch = { outputs: Object.fromEntries(Object.entries(fixture.outputs).map(([id, o]) => [id, normalize_output(o)])) };

  it('keeps the same runs as qaboard.filters', () => {
    expect(fixture.cases.length).toBeGreaterThan(20);
    for (const { filter, matches } of fixture.cases) {
      expect(filter_batch(batch, filter).outputs, `filter: ${JSON.stringify(filter)}`).toEqual(matches);
    }
  });

  it('compares numbers as numbers', () => {
    const outputs = Object.fromEntries(Object.entries(fixture.on_numbers.outputs).map(([id, o]) => [id, normalize_output(o)]));
    for (const { filter, matches } of fixture.on_numbers.cases)
      expect(filter_batch({ outputs }, filter).outputs, `filter: ${filter}`).toEqual(matches);
  });

  it('status:missed: the runs that worked and miss their targets, also counted', () => {
    const run = fields => ({ test_input_path: 'a', configurations: [], metrics: {}, is_failed: false, is_pending: false, is_running: false, missed: null, ...fields });
    const missed = [{ reason: 'no face found' }];
    const outputs = Object.fromEntries(Object.entries({
      1: run({ missed }), 2: run(), 3: run({ missed, is_failed: true }), 4: run({ missed, is_pending: true, is_running: true }),
    }).map(([id, o]) => [id, normalize_output({ id, ...o })]));
    expect(filter_batch({ outputs }, 'status:missed')).toMatchObject({ outputs: ['1'], valid_outputs: 1, missed_outputs: 1, failed_outputs: 0 });
    expect(filter_batch({ outputs }, '-status:missed').outputs).toEqual(['2', '3', '4']);
    // they worked
    expect(filter_batch({ outputs }, 'status:success').outputs).toEqual(['1', '2']);
  });
});
