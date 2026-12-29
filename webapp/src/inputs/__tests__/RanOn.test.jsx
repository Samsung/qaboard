/**
 * Which collection a batch ran on, and whether it's still the latest version.
 * Run with: cd webapp && npm test -- RanOn
 */
import { screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { Menu } from '@blueprintjs/core';

import { renderWithProviders } from '../../test-utils';
import { RanOnMenuItem, RanOnTags, collections_of } from '../RanOn';

const run = (collection, id, version) => ({ data: { collection, collection_id: id, collection_version: version } });
const RELEASE = run('street-release@3', 7, 3);
const fetches = () => fetch.mock.calls.map(([url]) => String(url?.url ?? url));

beforeEach(() => vi.stubGlobal('fetch', vi.fn(async () => Response.json({ collections: [
  { id: 7, public_id: 'releasereleasere', name: 'street-release', latest_version: 4 }, { id: 8, public_id: 'nightnightnightn', name: 'night', latest_version: 2 },
] }))));
afterEach(() => vi.unstubAllGlobals());

const tags = outputs => renderWithProviders(<MemoryRouter><RanOnTags project="p" batch={{ outputs: Object.fromEntries(outputs.map((o, i) => [i, o])) }}/></MemoryRouter>);

test('of the runs, each version once, the most used first', () => {
  expect(collections_of([run('a/b:night@2', 8, 2), RELEASE, RELEASE, { data: {} }, { data: { collection: 5 } }, {}]).map(({ ref, count }) => [ref, count])).toEqual([['street-release@3', 2], ['night@2', 1]]);
  // batches from before ids: the text says it
  expect(collections_of([{ data: { collection: 'night@1' } }])).toEqual([expect.objectContaining({ ref: 'night@1', version: 1 })]);
});

test('a batch says it, linked, and when there is a later version', async () => {
  tags([RELEASE, run('night@2', 8, 2)]);
  const old = await screen.findByRole('link', { name: 'street-release@3 · latest: @4' });
  expect(old).toHaveAttribute('href', '/p/collections/releasereleasere?version=3');
  expect(screen.getByRole('link', { name: 'night@2' })).toBeInTheDocument();
});

test('one the server does not list: its name. Batches without any do not ask', async () => {
  const { unmount } = tags([run('mine@1', 99, 1)]);
  expect(await screen.findByText('mine')).toBeInTheDocument();
  expect(screen.queryByRole('link')).toBeNull();
  unmount();
  fetch.mockClear();
  tags([{ data: {} }]);
  expect(fetches().filter(url => url.includes('collections'))).toEqual([]);
});

test("in the run's menu", async () => {
  renderWithProviders(<MemoryRouter><Menu><RanOnMenuItem project="p" output={RELEASE}/></Menu></MemoryRouter>);
  expect(await screen.findByRole('menuitem', { name: /street-release@3.*latest: @4/ })).toHaveAttribute('href', '/p/collections/releasereleasere?version=3');
});
