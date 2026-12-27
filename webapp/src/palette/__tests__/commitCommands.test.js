// What Ctrl+K offers on a commit's page (commitCommands.js)
import { commit_commands, layout_commands, next_of_kind } from '../commitCommands';
import { icon_names } from '../../../blueprintIcons.js';
import { run_layouts } from '../../stores/prefs';

const outputs = Object.fromEntries([1, 2, 3, 4, 5].map(id => [id, { id, public_id: null }]));
const kinds = { 1: 'failed', 2: 'regressed', 3: 'regressed', 4: 'improved', 5: 'same' };
const attention = Object.fromEntries(Object.entries(kinds).map(([id, kind]) => [id, { kind }]));
const commands = (props = {}) => commit_commands({
  selected_views: ['visualizations'], has_results: true, has_local_changes: false,
  new_batch: { outputs, filtered: { outputs: [1, 2, 3, 4, 5] } }, attention, sections: null, current_run: null,
  filter: '', layouts: ['cards', 'tiles', 'rows'], layout: 'cards',
  view_url: view => `/commit?selected_views=${view}`,
  goToView: vi.fn(), goToRun: vi.fn(), setFilter: vi.fn(), setLayout: vi.fn(), toggleOptions: vi.fn(),
  ...props,
});
const keys = list => list.map(({ key }) => key);
const command = (list, key) => list.find(command => command.key === key);

it('goes to the next run of a kind, in the order of the page, then from the start again', () => {
  const next_regressed = current_run => {
    const goToRun = vi.fn();
    command(commands({ current_run, goToRun }), 'next-regressed').run();
    return goToRun.mock.calls[0][0];
  };
  expect(next_regressed(null)).toBe(2);
  expect(next_regressed(2)).toBe(3);
  expect(next_regressed(3)).toBe(2);
  // from a run of another kind
  expect(next_regressed(1)).toBe(2);
  expect(next_regressed(5)).toBe(2);
  expect(next_of_kind([], 0)).toBeNull();
});

it('follows the order of the sections, not the one of the runs', () => {
  const goToRun = vi.fn();
  command(commands({ goToRun, sections: [{ ids: [3, 2] }, { ids: [1, 4, 5] }] }), 'next-regressed').run();
  expect(goToRun).toHaveBeenCalledWith(3);
});

it('only offers the kinds that runs have, where the page shows runs', () => {
  expect(keys(commands())).toEqual(expect.arrayContaining(['next-failed', 'next-regressed', 'next-improved']));
  expect(keys(commands())).not.toContain('next-missed');
  expect(command(commands(), 'next-regressed').subtitle).toBe('2 runs');
  expect(command(commands(), 'next-failed').subtitle).toBe('1 run');
  expect(keys(commands({ goToRun: null })).filter(key => key.startsWith('next-'))).toEqual([]);
});

it('filters the failed runs, and shows them all again', () => {
  const setFilter = vi.fn();
  command(commands({ setFilter, filter: 'night' }), 'failed-filter').run();
  expect(setFilter).toHaveBeenLastCalledWith('night status:failed');
  const filtered = commands({ setFilter, filter: 'night status:failed' });
  expect(command(filtered, 'failed-filter').title).toBe('Show all the runs');
  command(filtered, 'failed-filter').run();
  expect(setFilter).toHaveBeenLastCalledWith('night');
  expect(keys(filtered)).not.toContain('clear-filter');
  command(commands({ setFilter, filter: 'night' }), 'clear-filter').run();
  expect(setFilter).toHaveBeenLastCalledWith('');
});

it('offers the other layouts and views, not those shown', () => {
  expect(keys(commands())).toEqual(expect.arrayContaining(['layout-tiles', 'layout-rows', 'view-logs']));
  expect(keys(commands())).not.toEqual(expect.arrayContaining(['layout-cards']));
  expect(keys(commands())).not.toContain('view-visualizations');
  expect(keys(commands())).not.toContain('view-local-changes');
  expect(keys(commands({ has_local_changes: true }))).toContain('view-local-changes');
  expect(command(commands(), 'view-logs').url).toBe('/commit?selected_views=logs');
});

it('without results, only offers the views that need none', () => {
  const list = keys(commands({ has_results: false, new_batch: { outputs: {} }, layouts: [], goToRun: null, toggleOptions: undefined }));
  expect(list).toEqual(['view-artifacts', 'view-test-lists', 'view-tuning']);
});

it('has a command and an icon for each layout', () => {
  const icons = icon_names();
  expect(Object.keys(layout_commands).sort()).toEqual([...run_layouts].sort());
  for (const { icon } of commands({ layouts: run_layouts, layout: null, has_local_changes: true })) expect(icons.has(icon)).toBe(true);
});
