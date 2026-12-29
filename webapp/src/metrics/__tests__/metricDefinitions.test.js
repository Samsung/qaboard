// What is a metric, and what is a run's status. Run with: npx vitest run src/metrics/__tests__/metricDefinitions.test.js
import { is_run_status, with_undeclared_metrics } from '../metricDefinitions';

test('the step statuses of pipelines run by projects are not metrics', () => {
  // what the pipelines projects run in their own run() return: their cards show them as steps
  expect(is_run_status("step 2: {'batch': 'images'}")).toBe(true);
  expect(is_run_status('step 3: [1, 2]')).toBe(true);
  expect(is_run_status('is_failed')).toBe(true);
  // metrics named like steps
  expect(is_run_status('step 2: latency')).toBe(false);
  expect(is_run_status('steps')).toBe(false);
  expect(Object.keys(with_undeclared_metrics({}, ['psnr', "step 1: {'run': 'python report.py'}", 'is_failed']))).toEqual(['psnr']);
});
