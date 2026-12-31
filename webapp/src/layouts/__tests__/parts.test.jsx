// Why a run is where it is, and its metrics: what people read once, and what they don't have to
import { render, screen } from '@testing-library/react';

import { metric_info, metrics_fill_defaults } from '../../metrics/metricDefinitions';
import { run_metrics } from '../metrics';
import { RunMetrics, Why } from '../parts';

const available_metrics = metrics_fill_defaults({ psnr: { label: 'PSNR', suffix: ' dB', smaller_is_better: false } });
const psnr = metric_info(available_metrics, 'psnr');
const run = (metrics, rest) => ({ id: 1, metrics, data: {}, ...rest });
const heard = () => screen.getByTestId('run-why').textContent;
// without what's only for screen readers
const seen = () => {
  const element = screen.getByTestId('run-why').cloneNode(true);
  element.querySelectorAll('.qa-sr-only').forEach(hidden => hidden.remove());
  return element.textContent.trim();
};

test('a run without any change says it to screen readers only', () => {
  render(<Why output={run({ psnr: 40 })} attention={{ kind: 'same' }} available_metrics={available_metrics}/>);
  expect(seen()).toBe('');
  expect(heard()).toBe('Same metrics');
});

test('a failed run says why when its code did, and what it is when no section does', () => {
  const output = run({}, { is_failed: true, data: { error: 'Out of memory' } });
  const { rerender } = render(<Why output={output} attention={{ kind: 'failed' }}/>);
  expect(seen()).toBe('Failed Out of memory');
  rerender(<Why output={output} attention={{ kind: 'failed' }} in_kind/>);
  expect(seen()).toBe('Out of memory');
  expect(heard()).toBe('Failed: Out of memory');
  rerender(<Why output={run({}, { is_failed: true })} attention={{ kind: 'failed' }} in_kind/>);
  expect(seen()).toBe('');
});

describe('metrics', () => {
  const metrics_of = (kind, output_ref) => <RunMetrics {...run_metrics({ metrics: [psnr], available_metrics, max: 3, output: run({ psnr: 36 }), output_ref, attention: { kind, change: { key: 'psnr' } } })}/>;

  test('have a line each when something changed', () => {
    render(metrics_of('regressed', run({ psnr: 40 }, { id: 2 })));
    expect(screen.getByRole('term')).toHaveTextContent('PSNR');
    expect(screen.getAllByRole('definition').map(cell => cell.textContent)).toEqual(['36 dB', '-10%']);
  });

  test('are values on one line when nothing did', () => {
    render(metrics_of('same', run({ psnr: 36 }, { id: 2 })));
    expect(screen.queryByRole('term')).toBeNull();
    expect(screen.getByTestId('run-metrics')).toHaveTextContent(/^PSNR 36 dB$/);
  });
});
