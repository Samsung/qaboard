// The `type` of a visualization in qaboard.yaml: those a viewer opens. `qa doctor` warns about the others, tested on
// the same list. Run with: cd webapp && npx vitest run src/viewers/__tests__/viewerTypes.test.jsx
import fs from 'fs';
import path from 'path';
import { screen } from '@testing-library/react';
import { renderWithProviders } from '../../test-utils';
import { OutputViewer } from '../OutputViewer';

const shown = vi.hoisted(() => ({}));
vi.mock('../../utils/loadable', () => ({ loadable: () => props => { shown.type = props.type; return <div data-testid="viewer"/>; } }));

const types = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures/file-types.json'), 'utf8')).viewer_type;
const show = type => renderWithProviders(<OutputViewer type={type} path="result.dat" output_new={{ id: 1 }}/>);

it.each(types.yes)('%s has a viewer', type => {
  show(type);
  expect(screen.getByTestId('viewer')).toBeInTheDocument();
});

it.each(types.no)("%s doesn't", type => {
  show(type);
  expect(screen.getByText(/No viewer for the type/)).toHaveTextContent(type);
});

it('text is text/plain', () => {
  show('text');
  expect(shown.type).toBe('text/plain');
});
