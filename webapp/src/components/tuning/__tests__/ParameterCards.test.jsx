/**
 * "By parameters": one card per test, its run chosen with sliders.
 * Run with: cd webapp && npm test -- ParameterCards
 */
import { screen, fireEvent, within, act } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { ParameterCards } from '../ParameterCards';
import { explore } from '../explore';
import { history } from '../../../routing/router';
import { renderWithProviders } from '../../../test-utils';

// the card: which run it shows, against which
vi.mock('../../../viewers/OutputCard', () => ({
  OutputCard: ({ output_new, output_ref, keep_files, labels }) => <div data-testid="card" data-keep={String(!!keep_files)} data-labels={labels ? `${labels.new} | ${labels.reference}` : ''}>
    run {output_new.id} vs {output_ref ? output_ref.id : 'none'}
  </div>,
}));

let next_id = 1;
const run = (input, params, metrics) => ({ id: next_id++, test_input_path: input, configurations: ['base'], params, metrics, reference_id: 1000 });
// 3 strengths by 2 modes on 2 images, without strength 4 + slow on b.png
const grid = () => [1, 2, 4].flatMap(strength => ['fast', 'slow'].flatMap(mode => ['a.png', 'b.png']
  .filter(input => !(input === 'b.png' && strength === 4 && mode === 'slow'))
  .map(input => run(input, { strength, mode }, { psnr: 30 + strength + (mode === 'slow' ? 1 : 0) }))));
const ref_batch = { outputs: { 1000: { id: 1000 } } };
const metrics = { default_metric: 'psnr', available_metrics: { psnr: { label: 'PSNR' } } };

const show = outputs => renderWithProviders(<HistoryRouter history={history}>
  <ParameterCards explored={explore(outputs)} ref_batch={ref_batch} metrics={metrics} card_props={{}}/>
</HistoryRouter>, { siteConfig: {} });

const card_of = name => screen.getAllByTestId('parameter-card').find(el => el.dataset.test === name);
const shown = name => within(card_of(name)).getByTestId('card').textContent;
const by_id = outputs => Object.fromEntries(outputs.map(o => [o.id, o]));

describe('ParameterCards', () => {
  beforeEach(() => history.replace('/isp/denoise/commit/c0ffee?selected_views=output-list&by_parameters=1'));

  it('shows one card per test, with a slider per parameter, and moves all the tests together', () => {
    const outputs = grid();
    const runs = by_id(outputs);
    show(outputs);
    expect(screen.getAllByTestId('parameter-card').map(el => el.dataset.test)).toEqual(['a.png · base', 'b.png · base']);
    const first = shown('a.png · base');
    expect(runs[first.match(/run (\d+)/)[1]].params).toEqual({ strength: 1, mode: 'fast' });
    expect(first).toContain('vs 1000');
    expect(within(card_of('a.png · base')).getByTestId('card').dataset.keep).toBe('true');

    const slider = within(within(card_of('a.png · base')).getByTestId('parameter-strength')).getByRole('slider', { name: 'strength' });
    fireEvent.keyDown(slider, { key: 'ArrowRight', which: 39, keyCode: 39 });
    for (const name of ['a.png · base', 'b.png · base']) {
      const id = shown(name).match(/run (\d+)/)[1];
      expect(runs[id].params).toEqual({ strength: 2, mode: 'fast' });
    }
  });

  it("shows the closest run when a test doesn't have the values, and says so", () => {
    const outputs = grid();
    const runs = by_id(outputs);
    history.replace(`/isp/denoise/commit/c0ffee?by_parameters=1&parameters=${encodeURIComponent(JSON.stringify({ strength: 4, mode: 'slow' }))}`);
    show(outputs);
    expect(runs[shown('a.png · base').match(/run (\d+)/)[1]].params).toEqual({ strength: 4, mode: 'slow' });
    // a step on a number is closer than another category
    expect(runs[shown('b.png · base').match(/run (\d+)/)[1]].params).toEqual({ strength: 2, mode: 'slow' });
    expect(within(card_of('b.png · base')).getByText(/No run of this test has exactly these values/)).toBeInTheDocument();
    expect(within(card_of('a.png · base')).queryByText(/No run of this test has exactly these values/)).toBeNull();
  });

  it('compares with pinned values instead of the reference', () => {
    const outputs = grid();
    const runs = by_id(outputs);
    history.replace(`/isp/denoise/commit/c0ffee?by_parameters=1&pinned=${encodeURIComponent(JSON.stringify({ strength: 2, mode: 'slow' }))}`);
    show(outputs);
    const ref = shown('a.png · base').match(/vs (\d+)/)[1];
    expect(runs[ref].params).toEqual({ strength: 2, mode: 'slow' });
    expect(runs[ref].test_input_path).toBe('a.png');
    // the images are named by their values, not "new" and the reference's name
    expect(within(card_of('a.png · base')).getByTestId('card').dataset.labels).toBe('strength: 1, mode: fast | pinned: strength: 2, mode: slow');
  });

  it('lets one test have its own values', () => {
    const outputs = grid();
    const runs = by_id(outputs);
    show(outputs);
    fireEvent.click(within(card_of('b.png · base')).getByRole('button', { name: 'Values for this test only' }));
    const mode = within(within(card_of('b.png · base')).getByTestId('parameter-mode')).getByText('slow');
    act(() => fireEvent.click(mode));
    expect(runs[shown('b.png · base').match(/run (\d+)/)[1]].params).toEqual({ strength: 1, mode: 'slow' });
    expect(runs[shown('a.png · base').match(/run (\d+)/)[1]].params).toEqual({ strength: 1, mode: 'fast' });
  });

  it('says which tests miss parameter sets, and nothing on the others', () => {
    show(grid());
    expect(within(card_of('b.png · base')).getByText('5 of 6 parameter sets')).toBeInTheDocument();
    expect(within(card_of('a.png · base')).queryByText(/parameter sets/)).toBeNull();
  });

  it('keeps long values in their card: no segments, cut in the middle, the full value in the tooltip', () => {
    // a command line tried on both images, with a threshold
    const long = n => `--pipeline full --denoise nlm --sharpen unsharp --tonemap filmic --gamma 2.2 --variant ${n}`;
    show(['a.png', 'b.png'].flatMap(input => [1, 2].flatMap(variant => [1, 2, 3].map(t => run(input, { args: long(variant), t }, { psnr: t })))));
    const control = within(card_of('a.png · base')).getByTestId('parameter-args');
    const select = within(control).getByRole('combobox', { name: 'args' });
    expect(select).toHaveAttribute('title', long(1));
    const labels = within(select).getAllByRole('option').map(o => o.textContent);
    expect(labels.every(l => l.length <= 48)).toBe(true);
    // what tells them apart
    expect(labels).toEqual(['…--variant 1', '…--variant 2']);
  });

  it('opens on a test once, then forgets it', () => {
    history.replace('/isp/denoise/commit/c0ffee?by_parameters=1&test=b.png%20%C2%B7%20base');
    const scrolled = [];
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function () { scrolled.push(this.dataset.test); };
    try {
      show(grid());
    } finally {
      Element.prototype.scrollIntoView = original;
    }
    expect(scrolled).toEqual(['b.png · base']);
    expect(history.location.search).not.toContain('test=');
  });
});
