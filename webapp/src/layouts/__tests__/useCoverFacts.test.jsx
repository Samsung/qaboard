// The files of a few runs decide which image all the tiles show
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';

import { makeQueryClient } from '../../test-utils';
import { useCoverFacts } from '../useCoverFacts';

const answers = {};
let requested;
beforeEach(() => {
  for (const path of Object.keys(answers)) delete answers[path];
  requested = [];
  vi.stubGlobal('fetch', vi.fn(async url => {
    const path = new URL(String(url?.url ?? url), 'http://localhost').pathname;
    requested.push(path);
    const answer = await answers[path];
    return answer ? new Response(JSON.stringify(answer.body), { status: answer.status ?? 200 }) : new Response('{}', { status: 404 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const run = (id, reference_id) => ({ id, reference_id, output_dir_url: `/s/${id}`, data: {}, metrics: {} });
const list = (id, hashes) => { answers[`/s/${id}/manifest.outputs.json`] = { body: Object.fromEntries(Object.entries(hashes).map(([path, md5]) => [path, { md5, st_size: 9 }])) }; };
const config = { outputs: { visualizations: [{ name: 'Photo', path: 'photo.png' }, { name: 'Contours', path: 'contours.png' }] } };
const page = { batch: 1, outputs: [run(1, 11), run(2, 12)], ref_batch: { outputs: { 11: run(11), 12: run(12) } }, attention: {}, config, controls: {} };
const renderFacts = props => {
  const queryClient = makeQueryClient();
  return renderHook(useCoverFacts, { initialProps: props, wrapper: ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider> });
};
const still = facts => Object.fromEntries([...facts].map(([id, fact]) => [id, fact.still]));

test('covers wait for the files of a few runs, and what they say holds', async () => {
  for (const id of [1, 2]) list(id, { 'photo.png': 'same', 'contours.png': `new ${id}` });
  for (const id of [11, 12]) list(id, { 'photo.png': 'same', 'contours.png': `reference ${id}` });
  const { result, rerender } = renderFacts(page);
  expect(result.current).toBeNull();
  await waitFor(() => expect(result.current).not.toBeNull());
  const facts = result.current;
  expect(still(facts)).toEqual({ 'photo.png': true, 'contours.png': false });
  // the page is filtered, a run finishes...
  const listed = requested.length;
  rerender({ ...page, outputs: [run(2, 12), run(3)] });
  expect(result.current).toBe(facts);
  expect(requested).toHaveLength(listed);
});

test('a project with one image lists no file', () => {
  const { result } = renderFacts({ ...page, config: { outputs: { visualizations: [config.outputs.visualizations[0]] } } });
  expect(result.current).toEqual(new Map());
  expect(requested).toEqual([]);
});

test('slow storages: decided with the files that came', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  for (const id of [1, 11, 12]) list(id, { 'photo.png': `${id}`, 'contours.png': `${id}` });
  answers['/s/2/manifest.outputs.json'] = new Promise(() => {});
  const { result } = renderFacts(page);
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(result.current).toBeNull();
  await act(() => vi.advanceTimersByTimeAsync(1100));
  expect(still(result.current)).toEqual({ 'photo.png': false, 'contours.png': false });
});
