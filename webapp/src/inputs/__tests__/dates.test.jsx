/**
 * Tests for the Inputs page's date filters: ranges of days in the URL, the timeline, the shortcuts, the calendar.
 * Run with: cd webapp && npm test -- inputs/__tests__/dates
 */
import { useState } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { DateTime } from 'luxon';

import { clean_days, date_shortcuts, default_kind, describe_days, describe_estimated, max_bars, parse_days, recorded_of, slid_days, slider_of, timeline } from '../dates';
import { Dates } from '../Dates';
// Dates loads it on demand: on a busy CI host its first import takes longer than waitFor's 5 s
import '../../components/DateRangeInput';
import { describe_filters, facetsQuery, filters_key, inputs_filters_from_query, inputs_params } from '../api';

describe('ranges of days', () => {
  test('are read from the URL, open-ended or a day, in order', () => {
    expect(parse_days('2025-03-01..2025-03-31')).toEqual({ from: '2025-03-01', to: '2025-03-31' });
    expect(parse_days('2025-03-01..')).toEqual({ from: '2025-03-01', to: null });
    expect(parse_days('..2025-03-31')).toEqual({ from: null, to: '2025-03-31' });
    expect(clean_days('2025-03-01..2025-03-01')).toBe('2025-03-01');
    expect(clean_days('2025-03-31..2025-03-01')).toBe('2025-03-01..2025-03-31');
    // anything else is no filter, not an error of the server
    for (const wrong of ['', '..', 'yesterday', '2025-02-30', '2025-03-01..x', '2025-01-01..2025-01-02..2025-01-03', undefined, 2025])
      expect(clean_days(wrong)).toBe('');
  });

  test('in words', () => {
    expect(['2025-03-01..2025-03-31', '2025-01-01..2025-12-31', '2025-03-02..2025-03-08', '2025-03-02..2025-04-08', '2024-12-02..2025-04-08', '2025-03-01..', '..2025-03-01', '2025-03-01', ''].map(describe_days))
      .toEqual(['March 2025', '2025', 'Mar 2 – 8, 2025', 'Mar 2 – Apr 8, 2025', 'Dec 2, 2024 – Apr 8, 2025', 'since Mar 1, 2025', 'until Mar 1, 2025', 'Mar 1, 2025', '']);
  });

  test('go to the API, and say which inputs are selected', () => {
    const filters = inputs_filters_from_query({ recorded: '2025-03-01..2025-03-31', live: '0' });
    expect(inputs_params('p', filters)).toMatchObject({ recorded: '2025-03-01..2025-03-31', modified: undefined });
    expect(describe_filters(filters)).toEqual(['recorded March 2025']);
    expect(filters_key(filters)).not.toBe(filters_key({ ...filters, recorded: '' }));
    expect(facetsQuery('p', filters).queryKey[3]).toMatchObject({ recorded: '2025-03-01..2025-03-31', facets: 'metadata' });
    // a day of modification times starts at the viewer's midnight
    vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({ timeZone: 'Asia/Jerusalem' });
    expect(inputs_params('p', { modified: '2025-03-01' })).toMatchObject({ modified: '2025-03-01', tz: 'Asia/Jerusalem' });
    vi.restoreAllMocks();
  });
});

describe('the timeline', () => {
  test('has days, weeks, months, quarters or years, empty ones too, and loses no input', () => {
    const units = [['2025-03-05', 'day'], ['2025-07-01', 'week'], ['2027-01-01', 'month'], ['2032-01-01', 'quarter'], ['2045-01-01', 'year']];
    for (const [last, unit] of units) {
      const { unit: got, bars } = timeline([['2025-03-01', 3], [last, 2]]);
      expect(got).toBe(unit);
      expect(bars.length).toBeLessThanOrEqual(max_bars);
      expect(bars.reduce((n, bar) => n + bar.count, 0)).toBe(5);
      expect([bars[0].count, bars.at(-1).count]).toEqual([3, 2]);
    }
    expect(timeline([['2025-03-01', 3], ['2025-03-03', 1]]).bars.map(b => b.count)).toEqual([3, 0, 1]);
    expect(timeline([]).bars).toEqual([]);
  });
});

describe('the slider under the timeline', () => {
  const { unit, bars } = timeline([['2025-01-10', 3], ['2027-03-02', 1]]);
  const n = bars.length;
  test('has its handles around the bars of the range', () => {
    expect([unit, n]).toEqual(['month', 27]);
    expect(slider_of(bars, null)).toEqual([0, n]);
    expect(slider_of(bars, { from: '2025-02-01', to: '2025-02-28' })).toEqual([1, 2]);
    expect(slider_of(bars, { from: '2025-02-10', to: null })).toEqual([1, n]);
    // a range from the calendar, before or after every input
    expect(slider_of(bars, { from: '2020-01-01', to: '2020-02-01' })).toEqual([0, 0]);
    expect(slider_of(bars, { from: '2030-01-01', to: null })).toEqual([n, n]);
  });

  test('gives whole bars, no limit at the ends, and keeps the day of the handle people left alone', () => {
    expect(slid_days(bars, [1, 3], null)).toEqual({ from: '2025-02-01', to: '2025-03-31' });
    expect(slid_days(bars, [0, 3], null)).toEqual({ from: null, to: '2025-03-31' });
    expect(slid_days(bars, [0, n], { from: '2025-02-01', to: '2025-02-28' })).toEqual({ from: null, to: null });
    expect(slid_days(bars, [1, 5], { from: '2025-02-10', to: '2025-02-20' })).toEqual({ from: '2025-02-10', to: '2025-05-31' });
    // never empty: the bar next to both handles
    expect(slid_days(bars, [2, 2], null)).toEqual({ from: '2025-03-01', to: '2025-03-31' });
    expect(slid_days(bars, [n, n], null)).toEqual({ from: '2027-03-01', to: null });
  });
});

test('the shortcuts: "about a year ago" is a month on each side', () => {
  const shortcuts = Object.fromEntries(date_shortcuts(DateTime.fromISO('2026-12-22T10:00')).map(({ label, from, to }) => [label, `${from}..${to}`]));
  expect(shortcuts).toMatchObject({ 'Past week': '2026-12-15..2026-12-22', 'About a year ago': '2025-11-22..2026-01-22', 2025: '2025-01-01..2025-12-31' });
});

test('the date shown first: when they were recorded, unless the other is filtered', () => {
  expect(default_kind({})).toBe('recorded');
  expect(default_kind({ modified: '2025-03-01' })).toBe('modified');
  expect(default_kind({ modified: '2025-03-01', recorded: '2025-03-01' })).toBe('recorded');
});

test('without a recording date: the file\'s, else the first run\'s, and it says so', () => {
  const first_run_at = '2025-05-05T10:00:00Z', file_created_at = '2025-04-04T10:00:00Z';
  expect(recorded_of({ recorded_at: '2025-03-03T10:00:00', file_created_at, first_run_at })).toEqual({ date: '2025-03-03T10:00:00', from: 'recorded' });
  expect(recorded_of({ recorded_at: null, file_created_at, first_run_at })).toEqual({ date: file_created_at, from: 'file' });
  expect(recorded_of({ first_run_at })).toEqual({ date: first_run_at, from: 'run' });
  expect(recorded_of({})).toBeNull();
  expect(describe_estimated({ file: 26, run: 4 })).toBe('26 dated by their file, 4 by their first run');
  expect(describe_estimated({ file: 0, run: 1 })).toBe('1 dated by its first run');
  expect(describe_estimated({ file: 0, run: 0 })).toBe('');
});

describe('the Date section', () => {
  const dates = {
    recorded: { count: 7, unknown: 0, days: [['2025-03-01', 3], ['2025-03-03', 4]], estimated: { file: 2, run: 1 } },
    modified: { count: 5, unknown: 2, days: [['2025-06-10', 5]] },
  };
  const Page = ({ onFilters, initial = {}, answer = dates }) => {
    const [filters, setFilters] = useState({ recorded: '', modified: '', ...initial });
    return <Dates dates={answer} filters={filters} setFilters={changes => { onFilters?.(changes); setFilters({ ...filters, ...changes }); }}/>;
  };

  test('a bar keeps its days, again clears; the other date has its own filter', () => {
    const onFilters = vi.fn();
    render(<Page onFilters={onFilters}/>);
    const section = screen.getByRole('region', { name: 'Date' });
    expect(within(section).getByText('2 dated by their file, 1 by its first run')).toBeInTheDocument();
    const bar = within(section).getByRole('button', { name: 'Mar 1, 2025: 3 inputs' });
    expect(within(section).getByRole('button', { name: 'Mar 2, 2025: 0 inputs' })).toBeDisabled();
    fireEvent.click(bar);
    expect(onFilters).toHaveBeenLastCalledWith({ recorded: '2025-03-01' });
    expect(bar).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(bar);
    expect(onFilters).toHaveBeenLastCalledWith({ recorded: '' });
    fireEvent.click(within(section).getByRole('radio', { name: 'Modified' }));
    fireEvent.click(within(section).getByRole('button', { name: 'Jun 10, 2025: 5 inputs' }));
    expect(onFilters).toHaveBeenLastCalledWith({ modified: '2025-06-10' });
    expect(within(section).getByText('2 inputs with no modified date: left out')).toBeInTheDocument();
  });

  test('the slider: a range of days, live while people drag, a filter once they release it', () => {
    const onFilters = vi.fn();
    render(<Page onFilters={onFilters}/>);
    const start = screen.getByRole('slider', { name: 'Start of the days recorded' });
    fireEvent.keyDown(start, { key: 'ArrowRight' });
    // 3 days, the first left out
    expect(screen.getByText('since Mar 2, 2025')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mar 1, 2025: 3 inputs' })).not.toHaveClass('qa-in-range');
    expect(onFilters).not.toHaveBeenCalled();
    fireEvent.keyUp(start, { key: 'ArrowRight' });
    expect(onFilters).toHaveBeenCalledExactlyOnceWith({ recorded: '2025-03-02..' });
    expect(start).toHaveAttribute('aria-valuetext', 'Mar 2, 2025');
    // back to the end: no filter
    fireEvent.keyDown(start, { key: 'ArrowLeft' });
    fireEvent.keyUp(start, { key: 'ArrowLeft' });
    expect(onFilters).toHaveBeenLastCalledWith({ recorded: '' });
    // all the inputs in one bar: nothing to slide
    fireEvent.click(screen.getByRole('radio', { name: 'Modified' }));
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
  });

  test('the calendar: a shortcut, and only one end once it closes', async () => {
    const onFilters = vi.fn();
    render(<Page onFilters={onFilters}/>);
    const first = await waitFor(() => {
      const field = screen.getByLabelText('First day recorded');
      expect(field).toBeEnabled();
      return field;
    });
    fireEvent.focus(first);
    fireEvent.click(await screen.findByText('Past week'));
    const { from, to } = date_shortcuts().find(s => s.label === 'Past week');
    expect(onFilters).toHaveBeenLastCalledWith({ recorded: `${from}..${to}` });
    fireEvent.click(screen.getByRole('button', { name: 'Clear the days recorded' }));
    expect(onFilters).toHaveBeenLastCalledWith({ recorded: '' });

    onFilters.mockClear();
    fireEvent.focus(first);
    fireEvent.change(first, { target: { value: '2025-03-02' } });
    // still picking
    expect(onFilters).not.toHaveBeenCalled();
    fireEvent.keyDown(first, { key: 'Escape' });
    fireEvent.mouseDown(document.body);
    await waitFor(() => expect(onFilters).toHaveBeenLastCalledWith({ recorded: '2025-03-02..' }));
  });

  test('says when there are no dates yet, and is not there on older servers', () => {
    const none = { count: 0, unknown: 4, days: [] };
    const { unmount } = render(<Page answer={{ recorded: none, modified: none }}/>);
    expect(screen.getByText(/No dates yet/)).toBeInTheDocument();
    unmount();
    render(<Page answer={null}/>);
    expect(screen.queryByRole('region', { name: 'Date' })).not.toBeInTheDocument();
  });
});
