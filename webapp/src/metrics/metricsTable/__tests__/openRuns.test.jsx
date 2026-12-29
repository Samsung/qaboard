// The rows of the metrics tables open their run in the run pane (src/routing/currentRun.js)
import { act, fireEvent, screen, waitFor } from '@testing-library/react';

import { TableCompare, TableKpi } from '../../tables';
import { OpensRunsContext, openRun, useCurrentRunStore } from '../../../routing/currentRun';
import { history } from '../../../routing/router';
import { metrics_fill_defaults } from '../../metricDefinitions';
import { renderWithProviders } from '../../../test-utils';

const id_of = letter => letter.repeat(16);
const available_metrics = metrics_fill_defaults({ psnr: { label: 'PSNR', smaller_is_better: false } });
const output = (id, letter, psnr, extra) => ({
  id, public_id: id_of(letter), test_input_path: `${letter}.jpg`, configurations: ['base'], extra_parameters: {}, metrics: { psnr }, platform: 'linux', ...extra,
});
const ref_batch = { outputs: { 9: output(9, 'z', 30) }, filtered: { outputs: [9] } };
const new_batch = {
  outputs: {
    1: output(1, 'a', 29, { reference_id: 9 }),
    2: output(2, 'b', 30, { reference_id: 9 }),
    3: output(3, 'c', 31, { reference_id: 9 }),
  },
  // the tables' order is the batch's
  filtered: { outputs: [3, 2, 1] },
  used_metrics: new Set(['psnr']),
  metrics_with_refs: new Set(['psnr']),
  sorted_extra_parameters: [],
  data: {},
};
const show = (Table = TableCompare, opens = () => true) => renderWithProviders(<OpensRunsContext value={opens}>
  <Table new_batch={new_batch} ref_batch={ref_batch} metrics={['psnr']} available_metrics={available_metrics}/>
</OpensRunsContext>);
const row = letter => document.querySelector(`tr[data-run="${id_of(letter)}"]`);
const open_button = letter => screen.getByRole('button', { name: `Open the outputs of ${letter}.jpg` });
const current = () => useCurrentRunStore.getState().run;

beforeEach(() => history.push('/group/repo/commit/1234'));

test.each([['Diff', TableCompare], ['Table', TableKpi]])('%s: a click on a cell or on the run opens it, and marks its row', (_, Table) => {
  show(Table);
  fireEvent.click(row('b').querySelector('td'));
  expect(current()).toBe(id_of('b'));
  expect(row('b')).toHaveAttribute('aria-current', 'true');
  expect(open_button('b')).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(row('a').querySelector('.run-name'));
  expect(current()).toBe(id_of('a'));
  expect(document.querySelectorAll('tr[aria-current]')).toHaveLength(1);
  expect(useCurrentRunStore.getState().shown).toEqual(['c', 'b', 'a'].map(id_of));
});

test('not from tags, modified clicks, or when people select text', () => {
  show();
  fireEvent.click(row('b').querySelector('.bp6-tag'));
  fireEvent.click(row('b').querySelector('td'), { ctrlKey: true });
  const selection = vi.spyOn(window, 'getSelection').mockReturnValue({ isCollapsed: false, toString: () => 'b.jpg', containsNode: () => true });
  fireEvent.click(row('b').querySelector('td'));
  expect(current()).toBe(null);
  // a selection elsewhere on the page doesn't matter
  selection.mockReturnValue({ isCollapsed: false, toString: () => 'other', containsNode: () => false });
  fireEvent.click(row('b').querySelector('td'));
  expect(current()).toBe(id_of('b'));
});

test('with the keyboard: one stop of the Tab key, the arrows, Enter', async () => {
  show();
  const stops = () => [...document.querySelectorAll('[data-open-run]')].filter(button => button.tabIndex === 0);
  expect(stops()).toEqual([open_button('c')]);
  open_button('c').focus();
  fireEvent.keyDown(open_button('c'), { key: 'ArrowDown' });
  await waitFor(() => expect(open_button('b')).toHaveFocus());
  expect(stops()).toEqual([open_button('b')]);
  expect(current()).toBe(null);
  // Enter on a button is a click
  fireEvent.click(open_button('b'));
  expect(current()).toBe(id_of('b'));
});

test('only the runs shown are in the order: "Only runs that changed"', () => {
  show();
  act(() => openRun(id_of('b')));
  fireEvent.click(screen.getByRole('checkbox', { name: /Only runs that changed/ }));
  expect(useCurrentRunStore.getState()).toMatchObject({ run: id_of('b'), shown: ['c', 'a'].map(id_of) });
});

test('where there is no pane, rows are only rows', () => {
  show(TableCompare, null);
  expect(row('b')).toBe(null);
  expect(screen.queryByRole('button', { name: /Open the outputs/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getAllByRole('row').at(-1).querySelector('td'));
  expect(current()).toBe(null);
});
