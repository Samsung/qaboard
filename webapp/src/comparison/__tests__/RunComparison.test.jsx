// On a run card, with 3 results or more: one line per run, and behind "Details" the metrics and settings matrices
// Run with: cd webapp && npm test -- RunComparison
import { fireEvent, render, screen, within } from '@testing-library/react';

import { RunComparison } from '../RunComparison';
import { shown_sides } from '../sides';
import { side_color } from '../../design/sideColors';
import { usePrefsStore } from '../../stores/prefs';
import { metrics_fill_defaults } from '../../metrics/metricDefinitions';

const run = (id, metrics, extra) => ({ id, test_input_path: 'low_light/0412.png', configurations: ['base'], extra_parameters: {}, platform: 'linux', metrics, ...extra });
const available_metrics = metrics_fill_defaults({
  psnr: { label: 'PSNR', suffix: ' dB', smaller_is_better: false },
  runtime: { label: 'Runtime', suffix: ' ms', smaller_is_better: true },
});
const metrics = { main_metrics: ['psnr', 'runtime'], available_metrics };
const awb_run = { output: run('b1', { psnr: 31.7, runtime: 40 }, { configurations: ['awb-v2'] }), mismatch: { configurations: ['awb-v2'], platform: null, test_input_path: null, extra_parameters: null } };
const sides = (base = 'reference') => shown_sides({
  new_side: { label: 'new', color: side_color(0) },
  reference: { label: 'develop', color: side_color(1) },
  together: [
    { key: 'reference-2', index: 1, label: 'v2.3 release', color: side_color(2), find: () => ({ output: undefined, mismatch: null }) },
    { key: 'reference-3', index: 2, label: 'best AWB', color: side_color(3), find: () => awb_run },
  ],
  base,
});
const show = (props = {}) => render(<RunComparison
  sides={sides()} output_new={run('n1', { psnr: 32.6, runtime: 38 })} output_ref={run('r1', { psnr: 31.4, runtime: 41 })} metrics={metrics} {...props}
/>);
const side = key => within(document.querySelector(`.qa-strip-side[data-side="${key}"]`));

beforeEach(() => usePrefsStore.setState({ comparisonDetails: 'line', metricsMatrixLayout: 'auto' }));

test("one line: each result's main metric and its change vs the baseline, and a warning when its run differs or is missing", () => {
  show();
  expect(side('new').getByText('32.6')).toBeInTheDocument();
  // the changes are compact, colored, and in words on hover: which way they read depends on the baseline
  expect(side('new').getByText('+4%')).toHaveClass('better');
  expect(side('new').getByText('+4%')).toHaveAttribute('title', 'new is 3.8% higher than develop, the baseline');
  expect(side('reference').getByRole('img', { name: 'the baseline' })).toBeInTheDocument();
  expect(side('reference').queryByText(/%/)).not.toBeInTheDocument();
  expect(side('new').queryByRole('img', { name: 'the baseline' })).not.toBeInTheDocument();
  expect(side('reference').getByText('31.4')).toBeInTheDocument();
  expect(side('reference-2').getByText('no run')).toBeInTheDocument();
  expect(side('reference-3').getByText('31.7')).toBeInTheDocument();
  expect(side('reference-3').getByText('≠ config')).toBeInTheDocument();
  expect(side('new').queryByText(/≠|no run/)).not.toBeInTheDocument();
  // the matrices are behind Details
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

test('Details shows the metrics matrix: the best value in bold only, changes vs the baseline under the other values, the baseline tinted', () => {
  show();
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  const matrix = document.querySelector('.qa-metrics-matrix');
  // 4 results, 2 metrics: a row per result
  expect(matrix).toHaveAttribute('data-rows', 'results');
  const [, new_row, base_row, missing_row, awb_row] = within(matrix).getAllByRole('row');
  expect(new_row).toHaveTextContent('new32.6 dB+4%38 ms-7%');
  expect([...new_row.querySelectorAll('.is-best')].map(cell => cell.querySelector('.qa-value').textContent)).toEqual(['32.6 dB', '38 ms']);
  expect(matrix).not.toHaveTextContent(/best$/i);
  expect(new_row.querySelectorAll('.qa-delta.better')).toHaveLength(2);
  // the baseline has no change, and its row is tinted
  expect(base_row).toHaveClass('is-base');
  expect(base_row).toHaveTextContent('develop31.4 dB41 ms');
  expect(base_row.querySelector('.qa-delta')).toBeNull();
  expect(missing_row.querySelectorAll('td[aria-label="No value"]')).toHaveLength(2);
  expect(awb_row.querySelector('.is-best')).toBeNull();
  // collapses again
  fireEvent.click(screen.getByRole('button', { name: 'Details' }));
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

test('users flip the matrix, and it is remembered; the baseline is then a column', () => {
  usePrefsStore.setState({ comparisonDetails: 'matrices' });
  show();
  fireEvent.click(screen.getByRole('button', { name: 'Show a row per metric' }));
  expect(usePrefsStore.getState().metricsMatrixLayout).toBe('metrics');
  const matrix = document.querySelector('.qa-metrics-matrix');
  expect(matrix).toHaveAttribute('data-rows', 'metrics');
  const [header, psnr] = within(matrix).getAllByRole('row');
  expect([...header.querySelectorAll('th')].map(th => th.textContent)).toEqual(['Metric', 'new', 'develop', 'v2.3 release', 'best AWB']);
  expect(header.querySelectorAll('th')[2]).toHaveClass('is-base');
  expect(psnr.querySelectorAll('td')[1]).toHaveClass('is-base');
  expect(psnr.querySelectorAll('td')[0]).toHaveClass('is-best');
});

test('new as the baseline: the references say how they changed vs new', () => {
  usePrefsStore.setState({ comparisonDetails: 'matrices' });
  show({ sides: sides('new') });
  const [, new_row, reference_row] = within(document.querySelector('.qa-metrics-matrix')).getAllByRole('row');
  expect(new_row).toHaveClass('is-base');
  expect(new_row.querySelector('.qa-delta')).toBeNull();
  expect(reference_row.querySelectorAll('.qa-delta.worse')).toHaveLength(2);
  expect(reference_row.querySelector('.qa-delta')).toHaveAttribute('title', 'develop is 3.7% lower than new, the baseline');
});

test('from a baseline of 0, the change itself, not a percentage', () => {
  show({ output_new: run('n1', { psnr: 32.6, runtime: 2 }), output_ref: run('r1', { psnr: 31.4, runtime: 0 }), metrics: { ...metrics, main_metrics: ['runtime', 'psnr'] } });
  expect(side('new').getByText('+2')).toHaveClass('worse');
  expect(side('new').getByText('+2')).toHaveAttribute('title', 'new is 2 ms higher than develop, the baseline, which is 0 ms');
  expect(side('new').queryByText(/%/)).not.toBeInTheDocument();
});

test('the settings matrix: only what differs, marked when not like the baseline, an empty row without a run', () => {
  usePrefsStore.setState({ comparisonDetails: 'matrices' });
  show();
  const matrix = document.querySelector('.qa-settings-matrix');
  expect(within(matrix).getAllByRole('columnheader').map(th => th.textContent)).toEqual(['Result', 'configuration', 'Run compared']);
  const [, , base_row, missing_row, awb_row] = within(matrix).getAllByRole('row');
  expect(base_row).toHaveClass('is-base');
  expect(base_row.querySelector('.differs')).toBeNull();
  // the run of the reference compared can be picked, as from the card's menu
  expect(within(base_row).getByRole('button', { name: "Pick develop's run…" })).toBeInTheDocument();
  expect(missing_row).toHaveTextContent('No run for this input');
  expect(awb_row.querySelector('.differs')).toHaveTextContent('awb-v2');
  expect(awb_row).toHaveTextContent('≠ config');
});
