// How the new runs found their run in a reference: the comparison header says it on each reference's row
import { describe, expect, it } from 'vitest';
import { match_counts } from '../batches';

const run = (id, path, configurations = ['base']) => ({
  id, test_input_path: path, input_path: `/db/${path}`, test_input_metadata: {},
  configurations, configurations_str: JSON.stringify(configurations), extra_parameters: {}, extra_parameters_str: '{}', platform: 'linux',
});
const batch = runs => ({ label: 'default', outputs: Object.fromEntries(runs.map(r => [r.id, r])) });

describe('match_counts', () => {
  const new_batch = batch([run(1, 'a.png'), run(2, 'b.png'), run(3, 'c.png')]);
  it('counts the runs with the same input and settings, those that differ, and those without a run', () => {
    const commit = { batches: { default: batch([run(11, 'a.png'), run(12, 'b.png', ['int8'])]) } };
    expect(match_counts(new_batch, { commit, batch: 'default', filter: '' })).toMatchObject({
      total: 3, same: 1, differ: 1, missing: 1, differences: { configurations: 1, platform: 0 },
    });
  });
  it("doesn't know without the reference's runs", () => {
    const commit = { batches: { default: { label: 'default', outputs: {}, valid_outputs: 3 } } };
    expect(match_counts(new_batch, { commit, batch: 'default', filter: '' })).toBeNull();
  });
});
