// What the web app, `qa` and the server each compute, and must answer the same: tests/fixtures/ (Python's side:
// tests/test_same_answers.py, backend/tests/test_same_answers.py)
import fs from 'fs';
import path from 'path';

import { reference_branch_of } from '../defaults';
import { runs_state, runs_url } from '../runs/state';

const read = name => JSON.parse(fs.readFileSync(path.join(import.meta.dirname, '../../../tests/fixtures', name), 'utf8'));
const branches = read('reference-branch.json');
const runs_page = read('runs-page.json');

it.each(branches.cases)('the reference branch: $project, default branch $default_branch', ({ project, default_branch, is }) => {
  expect(reference_branch_of({ data: { qatools_config: { project }, git: { default_branch } } })).toBe(is);
});

describe("the Runs page's address", () => {
  // the state, as the arguments of qaboard.runs()
  const reads = (search, experiment) => {
    const state = runs_state(search, experiment ?? '');
    return {
      scope: state.scope, since: state.from || state.days, until: state.to || null, status: state.status.length ? state.status : null,
      include_ci: state.ci, filter: state.q || null, user: state.user || null,
      // the run open in the page, else the selected ones
      selected: (state.run === null ? state.selected : [state.run]).map(String), nb_selected: state.not_in_link.selected,
    };
  };
  it.each(runs_page.cases)('$search $experiment', ({ search, experiment, reads: expected }) => {
    expect(reads(search, experiment)).toEqual(expected);
  });

  it('has no other key: does qaboard.runs(url) read it?', () => {
    // computed from the others
    const computed = ['not_in_link', 'lost', 'has_days'];
    const changes = {
      ...Object.fromEntries(Object.keys(runs_state('')).filter(key => !computed.includes(key)).map(key => [key, 'x'])),
      scope: 'mine', days: 7, status: ['failed'], ci: true, lines: 'mean', hidden: [], selected: ['1'.repeat(16)], metrics: ['loss'], sort: { key: 'loss' },
      series: { smoothing: 0.5, log: true, x: 'time' },
    };
    const written = new Set(Object.entries(changes).flatMap(([key, change]) => {
      const { search } = runs_url({ pathname: '/p/runs', search: '', state: undefined }, { [key]: change });
      return [...new URLSearchParams(search).keys()];
    }));
    const known = new Set([...runs_page.keys.read_by_both, ...runs_page.keys.only_the_page]);
    expect([...written].filter(key => !known.has(key)), 'add them to tests/fixtures/runs-page.json: `keys` says how').toEqual([]);
  });
});
