// When the reference ran none of the inputs, the page says it once, and offers what does.
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { ProvideComparison } from '../../comparison/useComparison';
import { compute_batches } from '../../selectors/batches';
import { history } from '../../routing/router';
import { renderWithProviders } from '../../test-utils';
import { ReferenceMatchTag } from '../ReferenceMatchTag';
import { UnrelatedReference } from '../UnrelatedReference';

const rules = { pairs: [], prefer: [], pins: {}, custom: false };
const run_of = (id, input) => ({ id, test_input_path: input, input_path: `/${input}`, configurations: [], extra_parameters: {}, test_input_metadata: {}, platform: 'linux', metrics: {} });
// an input, or [input, x]: a region of it
const with_strings = output => ({ ...output, extra_parameters_str: JSON.stringify(output.extra_parameters) });
const run = (id, input) => typeof input === 'string' ? with_strings(run_of(id, input))
  : with_strings({ ...run_of(id, input[0]), extra_parameters: { input_region: { type: 'bbox', x: input[1], y: 0, w: 9, h: 9 } } });
const commit = (id, label, inputs) => ({ id, is_loaded: true, batches: { [label]: {
  id: `${id}-1`, label, data: {},
  outputs: Object.fromEntries(inputs.map((input, i) => [`${id}${i}`, run(`${id}${i}`, input)])),
} } });

const show = (new_inputs, ref_inputs, { same_inputs = [], selected: more = {} } = {}) => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(same_inputs))));
  history.replace('/p/commit/aaa?reference=bbb&batch=night-v2');
  const new_commit = commit('aaa', 'night-v2', new_inputs), ref_commit = commit('bbb', 'default', ref_inputs);
  const selected = {
    new_project: 'p', ref_project: 'p', selected_batch_new: 'night-v2', selected_batch_ref: 'default', filter_batch_new: '', filter_batch_ref: '', reference_rules: rules, ref_index: 0,
    references: [{ project: 'p', commit_id: 'bbb', batch: 'default', filter: '', label: '' }], ...more,
  };
  const comparison = { selected, labels: { new: 'new', reference: 'main' }, new_commit, ref_commit, ...compute_batches({ new_commit, ref_commit, selected: { ...selected, rules: selected.reference_rules }, metrics: {} }) };
  renderWithProviders(<HistoryRouter history={history}><ProvideComparison value={comparison}>
    <UnrelatedReference/>
    {Object.values(comparison.new_batch.outputs).map(output => <ReferenceMatchTag key={output.id} output={output}/>)}
  </ProvideComparison></HistoryRouter>);
};
const line = () => screen.queryByTestId('unrelated-reference');
const night_v1 = { id: 9, label: 'night-v1', project: 'p', commit: { id: 'ccc' }, same_inputs: { shared: 2, total: 2 } };

afterEach(() => vi.unstubAllGlobals());

it('says it once, not on each run, and offers the batch that ran them', async () => {
  show(['night/moon', 'night/street'], ['day/beach', 'sun'], { same_inputs: [night_v1] });
  expect(line()).toHaveTextContent('main ran none of these 2 inputs');
  expect(screen.queryByText(/no reference/)).toBeNull();
  await act(async () => fireEvent.click(await screen.findByRole('button', { name: 'Compare with night-v1 (2/2)' })));
  const query = () => new URLSearchParams(history.location.search);
  await waitFor(() => expect(query().get('reference')).toBe('ccc'));
  expect(query().get('batch_ref')).toBe('night-v1');
});

it('offers to pair the names of inputs that look renamed', async () => {
  show(['v2/moon', 'v2/street'], ['v1/moon', 'v1/street']);
  expect(line()).toHaveTextContent('pairs 2 runs');
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Pair v2 → v1' })));
  await waitFor(() => expect(new URLSearchParams(history.location.search).get('pair')).toBe('v2|v1'));
});

describe('the reference ran these inputs, not these regions', () => {
  const pairs = () => screen.queryByRole('button', { name: /^Pair/ });
  it('says so, and offers no other photo to pair', () => {
    show([['avenue.jpg', 1], ['avenue.jpg', 20], ['crosswalk.jpg', 5]], ['avenue.jpg', 'crosswalk.jpg', 'night.jpg']);
    expect(line()).toHaveTextContent('main ran these 2 inputs whole, not these regions: there is nothing to compare. Run this batch on main to compare them.');
    expect(line()).not.toHaveTextContent('Renamed');
    expect(pairs()).toBeNull();
  });
  it('...or other regions of them', () => {
    show([['avenue.jpg', 1]], [['avenue.jpg', 2], 'crosswalk.jpg']);
    expect(line()).toHaveTextContent('main ran this input, not this region:');
    expect(pairs()).toBeNull();
  });
  it('...or regions of them only', () => {
    show(['avenue.jpg', 'crosswalk.jpg'], [['avenue.jpg', 2], ['crosswalk.jpg', 2]]);
    expect(line()).toHaveTextContent('main only ran regions of these 2 inputs:');
    expect(pairs()).toBeNull();
  });
  it('some of them: names are paired for the others only', () => {
    show(['v2/street', 'v2/sun', ['night', 3]], ['v1/street', 'v1/sun', 'night']);
    expect(line()).toHaveTextContent('main ran 1 of these 3 inputs whole, not this region');
    expect(line()).toHaveTextContent('pairs 2 runs');
  });
  it('without the line, each run says it', () => {
    show([['avenue.jpg', 1], 'crosswalk.jpg', 'night.jpg'], ['avenue.jpg', ['crosswalk.jpg', 4], 'night.jpg']);
    expect(line()).toBeNull();
    expect(screen.getByText('new area')).toBeInTheDocument();
    expect(screen.getByText('not run whole')).toBeInTheDocument();
  });
});

it('is for references that have none of them: else each run says it', () => {
  show(['night/moon', 'sun'], ['day/beach', 'sun']);
  expect(line()).toBeNull();
  expect(screen.getByText(/no reference/)).toBeInTheDocument();
});

it('leaves what people chose alone: a filter, rules', () => {
  show(['night/moon'], ['day/beach'], { selected: { filter_batch_ref: 'beach' } });
  expect(line()).toBeNull();
});
