// What the commit page header's pickers list: recent batches, where they already are, what users paste
import {
  batch_counts, commit_counts, filter_batches, is_batch_of, is_ci, is_user, next_index, own_label, parse_go, parse_person, places_of,
} from '../pickerLogic';

const sha = '7e3b91c0a1b2c3d4e5f60718293a4b5c6d7e8f90';
const batch = (id, label, origin, extra = {}) => ({
  id, label, origin, project: 'p', valid_outputs: 2, failed_outputs: 1, pending_outputs: 0,
  commit: { id: sha, branch: 'feature/denoise', message: 'Denoise: lower the threshold\n\nIn dark areas' }, ...extra,
});

test('the CI batches are hidden unless asked for; words filter on the label, project, branch, id and message', () => {
  const batches = [batch(1, '@ada| tune', 'local'), batch(2, 'default', 'ci'), batch(3, 'old', null), batch(4, 'sweep', 'webapp', { project: 'q' })];
  expect(is_ci(batches[2])).toBe(true);
  expect(filter_batches(batches).map(b => b.id)).toEqual([1, 4]);
  expect(filter_batches(batches, { show_ci: true }).map(b => b.id)).toEqual([1, 2, 3, 4]);
  expect(filter_batches(batches, { text: 'TUNE denoise' }).map(b => b.id)).toEqual([1]);
  expect(filter_batches(batches, { text: ' q ' }).map(b => b.id)).toEqual([4]);
  expect(filter_batches(batches, { text: 'dark 7e3b' }).map(b => b.id)).toEqual([1, 4]);
  expect(filter_batches(batches, { text: 'nothing' })).toEqual([]);
  expect(filter_batches(undefined)).toEqual([]);
  expect(own_label('@ada| tune')).toBe('tune');
  expect(own_label('nightly')).toBe('nightly');
});

test('says where a batch already is on the page: its project, commit (full or short id) and batch', () => {
  const rows = [
    { key: 'new', project: 'p', commit_id: sha, batch: 'default' },
    { key: 0, project: 'p', commit_id: sha.slice(0, 7), batch: 'sweep' },
    { key: 1, project: 'q', commit_id: sha, batch: 'sweep' },
    { key: 2, project: 'p', commit_id: undefined, batch: 'sweep' },
  ];
  expect(places_of(batch(1, 'sweep', 'webapp'), rows).map(r => r.key)).toEqual([0]);
  expect(places_of(batch(1, 'default', 'ci'), rows).map(r => r.key)).toEqual(['new']);
  expect(places_of(batch(1, 'other', 'ci'), rows)).toEqual([]);
});

test('counts runs of a batch, and of all the batches of a commit', () => {
  expect(batch_counts(batch(1, 'a', 'ci'))).toEqual({ valid: 2, failed: 1, missed: 0, pending: 0 });
  expect(batch_counts(undefined)).toEqual({ valid: 0, failed: 0, missed: 0, pending: 0 });
  expect(commit_counts({ batches: { a: { valid_outputs: 3, missed_outputs: 2 }, b: { failed_outputs: 2, pending_outputs: 1 } } })).toEqual({ valid: 3, failed: 2, missed: 2, pending: 1 });
});

test('reads commit ids, links to commit pages and branch names', () => {
  expect(parse_go('')).toBe(null);
  expect(parse_go('  7E3B91C ')).toEqual({ sha: '7e3b91c' });
  expect(parse_go('origin/feature/denoise')).toEqual({ branch: 'feature/denoise' });
  expect(parse_go('two words')).toBe(null);
  expect(parse_go(`https://qa.example.com/group/my%20repo/commit/${sha}?reference=abc`)).toEqual({ sha, project: 'group/my repo' });
  expect(parse_go('/group/repo/commit/7e3b91c')).toEqual({ sha: '7e3b91c', project: 'group/repo' });
});

test('reads names of people, but not in links and ids', () => {
  expect(parse_person('ada')).toEqual({ name: 'ada', is_explicit: false });
  expect(parse_person(' Lin Okafor ')).toEqual({ name: 'Lin Okafor', is_explicit: false });
  expect(parse_person('author: "Lin Okafor"')).toEqual({ name: 'Lin Okafor', is_explicit: true });
  expect(parse_person('committer:ada')).toEqual({ name: 'ada', is_explicit: true });
  for (const text of ['', undefined, 'a', '7e3b91c', '1234', 'author:', 'feature/denoise', `/p/commit/${sha}`]) expect(parse_person(text)).toBe(null);
});

test("someone's batches: of their commits, or that they started", () => {
  const theirs = batch(1, 'default', 'ci', { commit: { id: sha, committer_name: 'Lin Okafor' } });
  const started = batch(2, 'sweep', 'webapp', { user_name: 'lin' });
  expect([theirs, started, batch(3, 'lin', 'webapp')].map(b => is_batch_of(b, 'LIN'))).toEqual([true, true, false]);
  expect(filter_batches([theirs, started], { text: 'okafor', show_ci: true }).map(b => b.id)).toEqual([1]);
  expect(is_user('Ada Lovelace', { user_name: 'ada', full_name: 'ada lovelace' })).toBe(true);
  expect(is_user('Ada', { user_name: 'ada', full_name: null })).toBe(true);
  expect(is_user(undefined, { user_name: null, full_name: null })).toBe(false);
});

test('moves in the list with the keys, wrapping around with the arrows', () => {
  expect(next_index('ArrowDown', -1, 3)).toBe(0);
  expect(next_index('ArrowDown', 2, 3)).toBe(0);
  expect(next_index('ArrowUp', 0, 3)).toBe(2);
  expect(next_index('ArrowUp', 2, 3)).toBe(1);
  expect(next_index('Home', 2, 3)).toBe(0);
  expect(next_index('End', 0, 3)).toBe(2);
  expect(next_index('PageDown', 0, 20)).toBe(8);
  expect(next_index('PageUp', 3, 20)).toBe(0);
  expect(next_index('ArrowDown', 0, 0)).toBe(-1);
  expect(next_index('a', 1, 3)).toBe(1);
});
