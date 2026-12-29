/**
 * What people chose to see over the images, and the links that carry it.
 * Run with: cd webapp && npm test -- layerChoices
 */
import { act, renderHook } from '@testing-library/react';

import { history } from '../../../routing/router';
import { usePrefsStore } from '../../../stores/prefs';
import { changeLayerChoices, layers_from_query, layers_to_query, link_with_layers, useLayerChoices, useLayersOfLink } from '../layerChoices';

const TRUTH = { on: true, name: 'truth/a, b~c' };
const choices = { 'set:abc': TRUTH, 'ns:noise/': { on: true, name: 'noise/' }, 'logged-ref': { on: false, name: 'Boxes of main' }, 'label:a,b': { on: false, name: 'a,b' }, score: { on: true, name: 'score', min: 0.55 } };
const own = () => usePrefsStore.getState().imageLayers;
beforeEach(() => act(() => history.push('/p/commit/abc?reference=main')));

test('in an address and back', () => {
  expect(layers_to_query({ 'set:abc': { on: true, name: 'truth/objects' }, 'logged-ref': { on: false, name: 'x' } })).toBe('set:abc~truth/objects,-logged-ref');
  // the names of the boxes are what the image says
  expect(layers_from_query(layers_to_query(choices))).toEqual({ ...choices, 'logged-ref': { on: false, name: 'logged-ref' } });
  expect(layers_from_query('')).toEqual({});
  expect(layers_from_query(undefined)).toBeNull();
  expect(layers_from_query(['a', 'b'])).toBeNull();
  expect(layers_from_query('score:nope,%E0%A4%A').score.min).toBe(0);
});

test('a copied link has what people see, when they chose something', () => {
  expect(link_with_layers('p')).toBe(`${window.location.origin}/p/commit/abc?reference=main`);
  act(() => usePrefsStore.getState().setImageLayers('p', { 'set:abc': TRUTH }));
  const link = new URL(link_with_layers('p'));
  expect(link.searchParams.get('reference')).toBe('main');
  expect(layers_from_query(link.searchParams.get('layers'))).toEqual({ 'set:abc': TRUTH });
});

test('who opens it sees that, and keeps their own choices', () => {
  const mine = { used: { on: false, name: 'Used by this run' } };
  act(() => usePrefsStore.getState().setImageLayers('p', mine));
  const { result } = renderHook(() => [useLayerChoices('p'), useLayersOfLink()]);
  expect(result.current).toEqual([mine, false]);
  act(() => history.push(`/p/commit/abc?reference=main&layers=${encodeURIComponent('set:abc~truth/objects')}`));
  expect(result.current).toEqual([{ 'set:abc': { on: true, name: 'truth/objects' } }, true]);
  // what they change stays with the link
  act(() => changeLayerChoices('p', latest => ({ ...latest, 'label:car': { on: false, name: 'car' } })));
  expect(Object.keys(result.current[0])).toEqual(['set:abc', 'label:car']);
  expect(window.location.search).toContain('reference=main');
  expect(own()).toEqual({ p: mine });
  // back to theirs
  act(() => changeLayerChoices('p', () => null));
  expect(result.current).toEqual([mine, false]);
  expect(window.location.search).toBe('?reference=main');
  act(() => changeLayerChoices('p', () => null));
  expect(own()).toEqual({});
});
