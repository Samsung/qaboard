// How a metric's change reads and what color it gets on run cards, in the Summary and in the Metrics diff
import { screen, within } from '@testing-library/react';
import { Classes } from '@blueprintjs/core';
import { renderWithProviders } from '../../test-utils';

import { metrics_fill_defaults } from '../../utils/metricDefinitions';
import { format } from '../../utils/numbers';
import { MetricsSummary } from '../summary/MetricsSummary';
import { MetricTag } from '../MetricTag';
import { TableCompare } from '../tables';

const available_metrics = metrics_fill_defaults({
  slack: { label: 'Slack', suffix: ' ps', smaller_is_better: false },
  drift: { label: 'Drift', smaller_is_better: true },
  memory: { label: 'Memory', suffix: ' MB', smaller_is_better: true, precision: 0 },
  failures: { label: 'Failures', smaller_is_better: true, target: 0, aggregation: 'sum' },
  sdr: { label: 'SDR', suffix: ' dB', smaller_is_better: false, change: 'absolute' },
  accuracy: { label: 'Accuracy', suffix: '%', scale: 100, smaller_is_better: false, change: 'absolute' },
  passed: { label: 'Passed', suffix: '%', scale: 100, smaller_is_better: false },
});

const card = (key, value, value_ref) => {
  const { container } = renderWithProviders(<MetricTag metrics_new={{ [key]: value }} metrics_ref={{ [key]: value_ref }} metric_info={available_metrics[key]}/>);
  const tag = container.querySelector('[title*=" vs the reference run\'s "]')?.closest(`.${Classes.ROUND}`);
  if (!tag) return null;
  const color = tag.classList.contains(Classes.INTENT_SUCCESS) ? 'green' : tag.classList.contains(Classes.INTENT_DANGER) ? 'red' : 'gray';
  return [tag.textContent, color];
};

describe('run cards', () => {
  it('say if negative values got better', () => {
    expect(card('slack', -2, -4)).toEqual(['+50%', 'green']);
    expect(card('slack', 7.1, -4.1)).toEqual(['+273%', 'green']);
    expect(card('slack', -6, -4)).toEqual(['-50%', 'red']);
  });

  it('say the change in the unit of the metric, and the reference, in a tooltip', () => {
    renderWithProviders(<MetricTag metrics_new={{ slack: 7 }} metrics_ref={{ slack: 5 }} metric_info={available_metrics.slack}/>);
    expect(screen.getByTitle("+2 ps vs the reference run's 5 ps")).toHaveTextContent('+40%');
  });

  it('say from what a value changed when the reference is close to 0', () => {
    expect(card('drift', 1.5, 0.0003)).toEqual(['from 3e-4', 'red']);
    expect(card('failures', 2, 0)).toEqual(['from 0', 'red']);
    expect(card('slack', 0, 3)).toEqual(['-100%', 'red']);
  });

  it("give the change in the metric's unit when it asks for it", () => {
    expect(card('sdr', 21.9, 26.6)).toEqual(['-4.7 dB', 'red']);
    expect(card('sdr', 1, 0)).toEqual(['+1 dB', 'green']);
    expect(card('accuracy', 0.87, 0.9)).toEqual(['-3 pts', 'red']);
  });

  it('say nothing without a change, or without numbers', () => {
    expect(card('drift', 2, 2)).toBeNull();
    expect(card('drift', 2, undefined)).toBeNull();
    expect(card('drift', 'high', 'low')).toBeNull();
  });
});

const runs = (metrics, side) => Object.fromEntries(metrics.map((values, i) => [`${side}${i}`, {
  id: `${side}${i}`, reference_id: `r${i}`, test_input_path: `${i}.png`, test_input_metadata: {}, configurations: [], platform: 'linux', extra_parameters: {}, params: {}, metrics: values,
}]));
const batch = (metrics, side) => {
  const outputs = runs(metrics, side);
  const keys = new Set(metrics.flatMap(Object.keys));
  return { data: {}, outputs, filtered: { outputs: Object.keys(outputs) }, used_metrics: keys, metrics_with_refs: keys };
};
const texts = cells => cells.map(cell => cell.textContent);

describe('the Summary', () => {
  const summary = (new_metrics, ref_metrics) => {
    renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: Object.keys(new_metrics[0]) }} new_batch={batch(new_metrics, 'n')} ref_batch={batch(ref_metrics, 'r')}/>);
    return screen.getAllByRole('row').slice(1).map(row => texts(within(row).getAllByRole('cell')).slice(0, 3));
  };

  it('averages metrics that are 0 or 1: 1 of 4 is 25%, not 0%', () => {
    expect(summary([1, 0, 0, 0].map(passed => ({ passed })), [1, 1, 0, 0].map(passed => ({ passed })))).toEqual([['25%', '-50%', '50%']]);
    expect(texts(screen.getAllByRole('columnheader')).slice(1, 4)).toEqual(['new average', 'Change', 'reference average']);
  });

  it('says how each number is computed when they differ', () => {
    const rows = summary([{ passed: 1, drift: 3, failures: 1 }, { passed: 0, drift: 3, failures: 2 }], [{ passed: 1, drift: 0.001, failures: 1 }, { passed: 1, drift: 0.001, failures: 1 }]);
    expect(rows).toEqual([['50%average', '-50%', '100%average'], ['3average', '+3', '0.001average'], ['3sum', '+50%', '2sum']]);
    expect(texts(screen.getAllByRole('columnheader')).slice(1, 4)).toEqual(['new', 'Change', 'reference']);
  });

  it("doesn't color the change of sums over different numbers of runs", () => {
    summary([{ failures: 1 }, { failures: 1 }], [{ failures: 1 }]);
    expect(screen.getByText('+100%').closest(`.${Classes.TAG}`)).not.toHaveClass(Classes.INTENT_DANGER);
  });
});

it('the Metrics diff rounds like the metric says, and gives no percentage near 0', () => {
  renderWithProviders(<TableCompare metrics={[]} available_metrics={available_metrics}
    new_batch={batch([{ memory: 347.0859375, drift: 1.5003 }], 'n')} ref_batch={batch([{ memory: 267, drift: 0.0003 }], 'r')}/>);
  const row = screen.getAllByRole('row').at(-1);
  expect(texts(within(row).getAllByRole('cell'))).toEqual(['1.5 (from 3e-4)', '80 (30%)']);
});

it("shows changes in the metric's unit in the Summary and in the Metrics diff", () => {
  const [new_batch, ref_batch] = [batch([{ sdr: 21.9 }], 'n'), batch([{ sdr: 26.6 }], 'r')];
  const { unmount } = renderWithProviders(<MetricsSummary metrics={{ available_metrics, summary_metrics: ['sdr'] }} new_batch={new_batch} ref_batch={ref_batch}/>);
  expect(texts(screen.getAllByRole('cell')).slice(0, 3)).toEqual(['21.9 dB', '-4.7 dB', '26.6 dB']);
  unmount();
  renderWithProviders(<TableCompare metrics={[]} available_metrics={available_metrics} new_batch={new_batch} ref_batch={ref_batch}/>);
  expect(texts(within(screen.getAllByRole('row').at(-1)).getAllByRole('cell'))).toEqual(['-4.7 dB']);
});

it('a precision of 0 gives whole numbers', () => {
  expect([80.0859375, 0.96, 0.02, -3.6, 0, 1234567].map(value => format(value, { precision: 0 }))).toEqual(['80', '1', '0.02', '-4', '0', '1,234,567']);
});
