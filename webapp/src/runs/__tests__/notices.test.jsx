/**
 * What the Runs page says when it can't do as people expect: a link without their selection, a filter on a metric.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { fireEvent, render, screen } from '@testing-library/react';

import { history } from '../../routing/router';
import { LinkNotice, MetricFilterHint } from '../notices';
import { FILTER_FIELDS } from '../table';
import { current_runs_state, runs_state, updateRuns } from '../state';

describe('a selection too large for a link', () => {
  const ids = Array.from({ length: 600 }, (_, i) => 1e14 + i);
  const show = () => render(<LinkNotice state={current_runs_state()}/>);

  it('is said before people share it, and not otherwise', () => {
    history.push('/p/runs');
    updateRuns({ selected: ids.slice(0, 3) });
    const { container, unmount } = show();
    expect(container).toBeEmptyDOMElement();
    unmount();
    updateRuns({ selected: ids });
    expect(history.location.search).toBe('?nb_selected=600');
    show();
    expect(screen.getByRole('note')).toHaveTextContent("A link to this page won't have the 600 runs ticked: they are too many.");
  });

  it('changes when as many other runs are ticked, and Back finds the one before', async () => {
    history.push('/p/runs');
    updateRuns({ selected: ids });
    updateRuns({ selected: [...ids.slice(1), 7] });
    expect(current_runs_state().selected.at(-1)).toBe(7);
    updateRuns({ run: 5 }, { replace: false });
    updateRuns({ selected: [] });
    expect(current_runs_state()).toMatchObject({ selected: [], run: 5 });
    const back = new Promise(resolve => { const stop = history.listen(() => { stop(); resolve(); }); });
    history.back();
    await back;
    expect(current_runs_state()).toMatchObject({ run: null, selected: [...ids.slice(1), 7] });
  });

  it('is said to those who open its link, until they close it', () => {
    history.push('/p/runs?q=lr&nb_selected=600&nb_hidden=1200');
    show();
    expect(screen.getByText('The page had 600 runs ticked and 1,200 hidden, too many for a link:', { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'OK' }));
    expect(history.location.search).toBe('?q=lr');
    expect(runs_state(history.location.search).lost).toEqual({ selected: 0, hidden: 0 });
  });
});

describe('a filter that finds nothing', () => {
  const said = (q, metric_keys) => {
    const { container, unmount } = render(<MetricFilterHint q={q} metric_keys={metric_keys}/>);
    const text = container.textContent;
    unmount();
    return text;
  };
  it('says that it only reads parameters', () => {
    expect(said('resnet val/mAP>0.5', ['val/mAP'])).toMatch(/^val\/mAP is a metric: filters only read parameters\. To find the best runs/);
    // metrics that aren't declared: we don't know which it is
    expect(said('val/mAP>0.5')).toBe('val/mAP was looked for among the parameters: filters don\'t read metrics.');
  });
  it("doesn't when it compares nothing, or what every run has", () => {
    expect(said('resnet -warmup')).toBe('');
    expect(said('user:alice status:failed changes:local')).toBe('');
    expect(said('')).toBe('');
  });
  it('knows what the server writes for every run, as key:value (searched_text)', () => {
    const read = path => readFileSync(join(import.meta.dirname, '../../../..', path), 'utf8');
    const between = (code, start, end) => code.slice(code.indexOf(start), code.indexOf(end));
    const written = between(read('qaboard/filters.py'), 'def searched_text(', 'def searched_text_of(') + between(read('backend/backend/api/runs.py'), 'def searched_text(', '@app.route("/api/v1/runs")');
    const keys = [...written.matchAll(/[\s'"]([a-z]+):(?=[a-z{])/g)].map(match => match[1]);
    expect(new Set(keys)).toEqual(FILTER_FIELDS);
    expect(keys).toContain('experiment');
  });
});
