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
const commit = (id, label, inputs) => ({ id, is_loaded: true, batches: { [label]: {
  id: `${id}-1`, label, data: {},
  outputs: Object.fromEntries(inputs.map((input, i) => [`${id}${i}`, { id: `${id}${i}`, test_input_path: input, input_path: `/${input}`, configurations: [], extra_parameters: {}, test_input_metadata: {}, platform: 'linux', metrics: {} }])),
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

it('is for references that have none of them: else each run says it', () => {
  show(['night/moon', 'sun'], ['day/beach', 'sun']);
  expect(line()).toBeNull();
  expect(screen.getByText(/no reference/)).toBeInTheDocument();
});

it('leaves what people chose alone: a filter, rules', () => {
  show(['night/moon'], ['day/beach'], { selected: { filter_batch_ref: 'beach' } });
  expect(line()).toBeNull();
});
