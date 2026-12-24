/** Run with: cd webapp && npm test -- components/__tests__/MixedArtifactsCallout */
import { screen } from '@testing-library/react';
import { renderWithProviders } from '../../test-utils';
import { MixedArtifactsCallout } from '../messages';

const run = (id, artifacts, props) => ({ id, data: artifacts ? { artifacts } : {}, test_input_path: `${id}.jpg`, configurations: [], ...props });
const [A, B] = ['a'.repeat(64), 'b'.repeat(64)];

it('says when runs used different artifacts of their commit', () => {
  renderWithProviders(<MixedArtifactsCallout runs={[run(1, A), run(2, A), run(3, B), run(4)]}/>);
  expect(screen.getByText('These runs used different artifacts')).toBeInTheDocument();
  expect(screen.getByText('aaaaaaaa').parentElement).toHaveTextContent('2 runs with aaaaaaaa');
  expect(screen.getByText('bbbbbbbb').parentElement).toHaveTextContent('1 run with bbbbbbbb');
});

it('says nothing when they used the same, or ran in a checkout', () => {
  renderWithProviders(<MixedArtifactsCallout runs={[run(1, A), run(2, A), run(3), run(4, B, { deleted: true })]}/>);
  expect(screen.queryByText('These runs used different artifacts')).not.toBeInTheDocument();
});
