import fs from "fs";
import path from "path";
import { describe, expect, it } from "vitest";

import { guessed_direction } from "../metricDirections";
import { metric_info } from "../utils/metricDefinitions";
import { with_key_metrics } from "../keyMetrics";

// tests/test_metric_directions.py reads the same file
const names = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, '../../../tests/fixtures/metric-directions.json'), 'utf8'));

describe('guessed_direction', () => {
  it.each([['lower', true], ['higher', false], ['unknown', null]])('%s is better', (list, expected) => {
    expect(names[list].filter(name => guessed_direction(name) !== expected)).toEqual([]);
  });

  it('is only for metrics nobody defines, and says it is a guess', () => {
    expect(metric_info({}, 'rmse')).toMatchObject({ smaller_is_better: true, direction_guessed: true, declared: false });
    expect(metric_info({}, 'mean')).toMatchObject({ smaller_is_better: null });
    expect(metric_info({}, 'mean').direction_guessed).toBeUndefined();
    const neither = { rmse: { smaller_is_better: null } };
    expect(metric_info(neither, 'rmse')).toBe(neither.rmse);
  });

  it("gives way to what the project's owners say", () => {
    const of = definition => with_key_metrics({ available_metrics: {} }, { key: [], definitions: { rmse: definition } }).available_metrics.rmse;
    expect(of({ smaller_is_better: null }).smaller_is_better).toBeNull();
    expect(of({ smaller_is_better: null }).direction_guessed).toBeUndefined();
    expect(of({ smaller_is_better: false })).toMatchObject({ smaller_is_better: false });
    // a tolerance doesn't say which way is better: still a guess
    expect(of({ tolerance: '2%' })).toMatchObject({ smaller_is_better: true, direction_guessed: true, tolerance: '2%' });
  });
});
