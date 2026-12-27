// The settings of the difference, its legend, and the badge of the values written on the pixels
import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import { DiffLegend, DiffSettings, ValuesBadge } from '../panels';
import { PixelTiles } from '../pixelTiles';

const AGGREGATION = 'Zoomed out, what a point shows of the pixels under it';

describe('the settings of the difference', () => {
  const settings = (diff, props = {}) => {
    const onChange = vi.fn();
    const view = render(<DiffSettings diff={diff} onChange={onChange} {...props} />);
    return { onChange, ...view };
  };

  it('toggles the log scale, keeping the method and its setting', () => {
    const { onChange, rerender } = settings({ method: 'deltaE', max: 2 });
    const log = screen.getByRole('button', { name: 'Log' });
    expect(log).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(log);
    expect(onChange).toHaveBeenLastCalledWith({ method: 'deltaE', max: 2, scale: 'log' });
    rerender(<DiffSettings diff={{ method: 'deltaE', max: 2, scale: 'log' }} onChange={onChange} />);
    expect(screen.getByRole('button', { name: 'Log' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Log' }));
    expect(onChange.mock.lastCall[0]).toMatchObject({ method: 'deltaE', max: 2 });
    expect(onChange.mock.lastCall[0].scale).toBeUndefined();
  });

  it('says an amplification it does not offer itself, e.g. from a link', () => {
    const { rerender, onChange } = settings({ method: 'signed', gain: 3 });
    const amplification = screen.getByRole('combobox', { name: 'Amplification' });
    expect(amplification).toHaveDisplayValue('×3');
    expect([...amplification.options].map(option => option.text)).toEqual(['×1', '×2', '×3', '×4', '×8', '×16', '×32', '×64']);
    rerender(<DiffSettings diff={{ method: 'signed', gain: 4 }} onChange={onChange} />);
    expect([...screen.getByRole('combobox', { name: 'Amplification' }).options]).toHaveLength(7);
  });

  it('has no log scale for "Any change"', () => {
    settings({ method: 'exact' });
    expect(screen.queryByRole('button', { name: 'Log' })).toBe(null);
  });

  it('offers what a point shows zoomed out only with the values from the app, in "Absolute"', () => {
    const { rerender, onChange } = settings({ method: 'absolute' });
    expect(screen.queryByRole('combobox', { name: AGGREGATION })).toBe(null);
    rerender(<DiffSettings diff={{ method: 'perceptual' }} onChange={onChange} aggregations />);
    expect(screen.queryByRole('combobox', { name: AGGREGATION })).toBe(null);
    rerender(<DiffSettings diff={{ method: 'absolute', gain: 8 }} onChange={onChange} aggregations />);
    const select = screen.getByRole('combobox', { name: AGGREGATION });
    expect(select).toHaveValue('max');
    expect(Array.from(select.options).map(option => option.textContent)).toEqual(['Zoomed out: largest', 'Zoomed out: RMS', 'Zoomed out: mean']);
    fireEvent.change(select, { target: { value: 'rms' } });
    expect(onChange).toHaveBeenLastCalledWith({ method: 'absolute', gain: 8, aggregation: 'rms' });
    // its tooltip says what it shows
    expect(select.getAttribute('title')).toMatch(/largest difference/);
  });

  it('keeps the scale and the aggregation across methods', () => {
    const { onChange } = settings({ method: 'absolute', gain: 8, scale: 'log', aggregation: 'mean' }, { aggregations: true });
    fireEvent.change(screen.getByRole('combobox', { name: 'How to compute the difference' }), { target: { value: 'perceptual' } });
    expect(onChange).toHaveBeenLastCalledWith({ method: 'perceptual', max: 0.05, scale: 'log', aggregation: 'mean' });
    fireEvent.change(screen.getByRole('combobox', { name: 'How to compute the difference' }), { target: { value: 'exact' } });
    expect(onChange.mock.lastCall[0]).toMatchObject({ method: 'exact', aggregation: 'mean' });
  });

  it('keeps the log scale through "Any change", which has none', () => {
    // what the app stored when users picked "Any change" on the log scale
    const { onChange } = settings({ method: 'exact', scale: 'log' });
    fireEvent.change(screen.getByRole('combobox', { name: 'How to compute the difference' }), { target: { value: 'absolute' } });
    expect(onChange).toHaveBeenLastCalledWith({ method: 'absolute', gain: 4, scale: 'log' });
  });
});


describe('the legend of the difference', () => {
  it('shows a spinner while the values load, then nothing', () => {
    const { rerender } = render(<DiffLegend diff={{ method: 'absolute' }} values={{ status: 'loading', error: null }} />);
    expect(screen.getByRole('progressbar', { name: "Comparing the images' own values" })).toBeTruthy();
    rerender(<DiffLegend diff={{ method: 'absolute' }} values={{ status: 'shown', error: null }} />);
    expect(screen.queryByRole('progressbar')).toBe(null);
    expect(screen.queryByText(/values/)).toBe(null);
    expect(screen.queryByText(/parts from the display/)).toBe(null);
    // the tooltip says where the difference comes from
    expect(screen.getByText('Absolute').closest('.qiv-legend').getAttribute('title')).toMatch(/images' own values/);
  });

  it('warns when parts of the values failed', () => {
    render(<DiffLegend diff={{ method: 'perceptual' }} values={{ status: 'shown', error: 'Cannot read out.tiff' }} />);
    const warning = screen.getByText('parts from the display');
    expect(warning.closest('[title]').getAttribute('title')).toMatch(/Cannot read out.tiff/);
  });

  it('warns about the 8-bit display when the values failed for deeper images', async () => {
    const tiles = new PixelTiles();
    tiles.setGetPixels(vi.fn(async (_, { w, h }) => ({ data: new Uint16Array(w * h), width: w, height: h, channels: 1, mode: 'I;16' })));
    const size = { width: 10, height: 10 };
    render(<DiffLegend diff={{ method: 'exact' }} tiles={tiles} compared={[{ image: '/a.tif', size, name: 'new' }]} values={{ status: 'failed', error: 'timeout' }} />);
    const warning = await screen.findByText('8-bit display');
    expect(warning.closest('[title]').getAttribute('title')).toMatch(/couldn't compare the images' own values: timeout/);
  });

  it('says the difference is of the display when the server could not compare 8-bit images', () => {
    render(<DiffLegend diff={{ method: 'absolute' }} values={{ status: 'failed', error: 'timeout' }} />);
    expect(screen.getByText('from the display').closest('[title]').getAttribute('title')).toMatch(/couldn't compare the images' own values.*timeout/);
  });

  it('says the scale, and the aggregation once the values show', () => {
    const { rerender } = render(<DiffLegend diff={{ method: 'absolute', scale: 'log', aggregation: 'rms' }} values={{ status: 'loading', error: null }} />);
    expect(screen.getByText('Absolute, log')).toBeTruthy();
    rerender(<DiffLegend diff={{ method: 'absolute', scale: 'log', aggregation: 'rms' }} values={{ status: 'shown', error: null }} />);
    expect(screen.getByText('Absolute, log, RMS')).toBeTruthy();
    expect(screen.getByText('Absolute, log, RMS').closest('.qiv-legend').getAttribute('title')).toMatch(/root mean square/);
  });

  it('tells which image is further from the target', () => {
    render(<DiffLegend diff={{ method: 'perceptual' }} names={['new', 'reference']} versus="input.png" values={{ status: 'loading', error: null }} />);
    expect(screen.getByText('red: new further · blue: closer')).toBeTruthy();
    expect(screen.getByText('red: new further · blue: closer').getAttribute('title')).toMatch(/further from input.png than reference/);
    // the values from the app are of the images, not of their errors
    expect(screen.queryByRole('progressbar')).toBe(null);
  });
});


describe('the badge of the values written on the pixels', () => {
  it("says nothing for 8-bit images' own values", () => {
    const { container } = render(<ValuesBadge drawn={{ source: 'image', mode: 'RGB' }} />);
    expect(container.textContent).toBe('');
    expect(container.querySelector('.qiv-values-badge')).toBe(null);
  });

  it('says the format of deeper ones, and when they load', () => {
    const { rerender } = render(<ValuesBadge drawn={{ source: 'image', mode: 'I;16' }} />);
    expect(screen.getByText('I;16')).toBeTruthy();
    rerender(<ValuesBadge drawn={{ source: 'image', mode: 'RGB', loading: true }} />);
    expect(screen.getByRole('progressbar', { name: 'Loading the values' })).toBeTruthy();
  });

  it('says when the values are the displayed ones', () => {
    render(<ValuesBadge drawn={{ source: 'display' }} />);
    expect(screen.getByText('displayed values, 8-bit')).toBeTruthy();
  });

  it('shows nothing without values', () => {
    const { container } = render(<ValuesBadge drawn={null} />);
    expect(container.innerHTML).toBe('');
  });
});
