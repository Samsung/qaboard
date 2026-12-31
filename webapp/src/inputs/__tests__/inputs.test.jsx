/**
 * Tests for the inputs and collections (docs/design/inputs-and-collections.md): the API's queries, the helpers, the
 * grid's selection, the Inputs page, the dialogs, the Collections page, a collection's page and the collections' panel.
 * Run with: cd webapp && npm test -- inputs
 */
import { screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import { QueryClient } from '@tanstack/react-query';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { RouteMatch, history } from '../../routing/router';
import { route_paths } from '../../routing/route_paths';
import { renderWithProviders, code } from '../../test-utils';
import { toaster } from '../../toaster';
import {
  inputsQuery, inputs_params, inputs_filters_from_query, collectionQuery, collectionInputsQuery, fetchMemberIds,
  is_text, set_meta_text, checkFiles, add_checks, folder_children, in_folder, meta_sort, parse_meta_sort, sort_label, folder_from, foldersQuery, facetsQuery, refetch_while_stale, stale_refetch_ms, max_stale_refetches, exclude_meta, invert_meta, is_excluded, is_range, full_path, toggle_meta, stringify_meta, describe_filters, set_meta_range, describe_meta, format_number, parse_meta, normalize_folder, normalize_name, name_problem, collection_ref, parse_ref, in_repository,
  python_snippet, yaml_snippet, batch_name, next_members, organize_collections, collections_tree, pin_key, pin_label,
  is_pinned_for, thumbnail_url, input_file_url, is_browser_image, input_name, collection_path, inputs_path, database_label, setPin,
  selection_provenance, filters_key, fetchMatchingIds, is_smart, looks_like_path,
} from '../api';
import { click_selection, toggle_selection, select_all, move_focus, empty_selection, select_matching, selected_inputs } from '../gridSelection';
import { crop_badge, grid_layout, default_input_meta, thumbnail_retry, Thumbnail, InputGrid, ThumbnailNotice } from '../InputGrid';
import { check_summary } from '../CheckFiles';
import InputsPage from '../InputsPage';
import { input_page_of } from '../runInput';
import { facet_kind } from '../Metadata';
import CollectionPage from '../CollectionPage';
import CollectionsPage from '../CollectionsPage';
import { CollectionsPanel } from '../CollectionsPanel';
import { InputViewer, run_location, runs_count } from '../InputViewer';
import { SaveCollectionDialog, AddToCollectionDialog } from '../CollectionDialogs';
import { copyWithToast } from '../../utils/clipboard';
import { usePrefsStore } from '../../stores/prefs';

vi.mock('../../utils/clipboard', async original => ({ ...await original(), copyWithToast: vi.fn() }));


const alice = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice A' };

const input = (id, fields = {}) => ({
  id, database: '/data/captures', path: `night/street/IMG_${String(id).padStart(4, '0')}.raw`, name: `IMG_${String(id).padStart(4, '0')}.raw`,
  folder: 'night/street', runs: 3, first_run_at: '2026-10-01T10:00:00Z', last_run_at: '2026-11-01T10:00:00Z',
  thumbnail_url: `/api/v1/inputs/${id}/thumbnail?project=p`, ...fields,
});
const inputs = Array.from({ length: 6 }, (_, i) => input(i + 1));

const collection = (fields = {}) => ({
  ref: fields.name ?? 'night/hard-cases',
  id: 7, project: 'p', name: 'night/hard-cases', description: 'Hard night scenes', created_by: { id: 1, user_name: 'alice', full_name: 'Alice A' },
  created_at: '2026-11-01T10:00:00Z', updated_at: '2026-11-02T10:00:00Z', archived: false, latest_version: 2, size: 3,
  favorite: false, pinned_for: [], pinned: false, can_edit: true, inherited: false, ...fields,
});

// Answers the API calls the components make, and records them
const stubApi = (answers = {}) => {
  const calls = [];
  vi.stubGlobal('fetch', vi.fn(async (url, init = {}) => {
    const method = init.method ?? 'GET';
    calls.push({ url, method, body: init.body ? JSON.parse(init.body) : undefined });
    const key = Object.keys(answers).find(k => `${method} ${url}`.startsWith(k));
    const answer = key ? answers[key] : {};
    const [status, body] = typeof answer === 'function' ? answer(url, init) : [200, answer];
    return new Response(JSON.stringify(body), { status });
  }));
  return calls;
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.mocked(toaster.show).mockClear();
});

// `url`: null for where people went already
const renderAt = (route, url, ui, options = {}) => {
  if (url !== null) history.replace(url);
  const { pathname } = history.location;
  const params = route === 'collection'
    ? { project_id: 'p', collection_id: /\/collections\/(\d+)/.exec(pathname)[1] }
    : { project_id: 'p' };
  return renderWithProviders(
    <HistoryRouter history={history}><RouteMatch match={{ path: route_paths[route], url: pathname, params }}>{ui}</RouteMatch></HistoryRouter>,
    { user: alice, ...options },
  );
};
const query_of = () => Object.fromEntries(new URLSearchParams(window.location.search));


describe('the API', () => {
  test('the ids of every matching input', async () => {
    const calls = stubApi({ 'GET /api/v1/inputs?': { ids: [3, 1], total: 2, too_many: false, max: 50000 } });
    expect(await fetchMatchingIds('p/q', { q: ' night ', folder: 'a/b', live: false, sort: 'path' })).toEqual({ ids: [3, 1], total: 2, too_many: false, max: 50000 });
    const url = new URL(calls[0].url, 'http://x');
    expect(Object.fromEntries(url.searchParams)).toEqual({ project: 'p/q', q: 'night', folder: 'a/b', live: '0', unreachable: 'hide', sort: 'path', fields: 'id' });
  });

  test('inputs: the defaults stay out of the cache key, pages follow the total', async () => {
    const options = inputsQuery('p', inputs_filters_from_query({}));
    expect(options.queryKey).toEqual(['inputs', 'p', { project: undefined, q: undefined, folder: undefined, database: undefined, meta: undefined, live: 1, missing: undefined, unreachable: 'hide', sort: 'last_run' }]);
    const filtered_filters = inputs_filters_from_query({ q: ' night ', folder: '/data//night/', live: '0', sort: 'path', database: '/data/a', meta: '{"weather":["rain"]}' });
    const filtered = inputsQuery('p', filtered_filters);
    expect(filtered.queryKey[2]).toEqual({ project: undefined, q: 'night', folder: '/data/night', database: '/data/a', meta: '{"weather":["rain"]}', live: 0, missing: undefined, unreachable: 'hide', sort: 'path' });
    expect(inputs_params('p', { live: false })).toMatchObject({ project: 'p', live: 0 });
    expect(options.getNextPageParam({ inputs: [1, 2], total: 5 }, [{ inputs: [1, 2], total: 5 }])).toBe(2);
    expect(options.getNextPageParam({ inputs: [5], total: 5 }, [{ inputs: [1, 2, 3, 4], total: 5 }, { inputs: [5] }])).toBeUndefined();
    // the server counts on the first page only: the next ones have total null, or none
    expect(options.getNextPageParam({ inputs: [3], total: null }, [{ inputs: [1, 2], total: 5 }, { inputs: [3], total: null }])).toBe(3);
    expect(options.getNextPageParam({ inputs: [3, 4, 5] }, [{ inputs: [1, 2], total: 5 }, { inputs: [3, 4, 5] }])).toBeUndefined();
    // no total at all: on while pages are full
    const full = Array.from({ length: 200 }, (_, i) => i);
    expect(options.getNextPageParam({ inputs: full }, [{ inputs: full }])).toBe(200);
    expect(options.getNextPageParam({ inputs: [1] }, [{ inputs: full }, { inputs: [1] }])).toBeUndefined();

    const calls = stubApi({ 'GET /api/v1/inputs': { inputs: [input(1)], total: 1, databases: [], folders: [] } });
    const queryClient = new QueryClient();
    await queryClient.fetchInfiniteQuery(filtered);
    expect(calls[0].url).toBe('/api/v1/inputs?project=p&q=night&folder=%2Fdata%2Fnight&database=%2Fdata%2Fa&meta=%7B%22weather%22%3A%5B%22rain%22%5D%7D&live=0&unreachable=hide&sort=path&facets=0&limit=200&offset=0');
    // the counts are asked for apart: the folders with the count, and the metadata
    expect([foldersQuery('p', filtered_filters, '/data/night').queryKey[3], facetsQuery('p', filtered_filters).queryKey[3]].map(k => [k.facets, k.folder, k.sort, k.limit])).toEqual([['folders', '/data/night', undefined, 1], ['metadata', '/data/night', undefined, 1]]);
  });

  test('smart search: a text or an input ranks the matches, the sort and the metadata facets leave it out', () => {
    const filters = inputs_filters_from_query({ ask: ' a cyclist at night ', similar: '7', sort: 'path', folder: '/data' });
    expect(is_smart(filters)).toBe(true);
    expect(is_smart(inputs_filters_from_query({ sort: 'path' }))).toBe(false);
    // the text wins over the input, and the sort doesn't apply
    expect(inputs_params('p', filters)).toMatchObject({ ask: 'a cyclist at night', similar: undefined, sort: undefined, folder: '/data' });
    expect(inputs_params('p', { similar: 'abc', sort: 'path' })).toMatchObject({ ask: undefined, similar: 'abc', sort: undefined });
    // the metadata facets count every match: the same request with or without a ranking
    expect(facetsQuery('p', filters).queryKey[3]).toMatchObject({ ask: undefined, similar: undefined, facets: 'metadata' });
    expect(foldersQuery('p', filters, '').queryKey[3]).toMatchObject({ ask: 'a cyclist at night', facets: 'folders' });
    // a ranked selection isn't the same selection as the unranked one
    expect(filters_key(filters)).not.toBe(filters_key({ ...filters, ask: '' }));
    expect(describe_filters({ ask: 'lens flare', live: false })).toEqual(['smart search "lens flare"']);
    expect(describe_filters({ similar: 'abc', live: false })).toEqual(['looking like input abc']);
  });

  test('unknown sorts and folders are normalized from the URL', () => {
    expect(inputs_filters_from_query({ sort: 'size', folder: ' a//b/ ', live: 'false', meta: 'not json' })).toEqual({ q: '', folder: 'a/b', database: '', meta: {}, recorded: '', modified: '', live: false, missing: 'hide', unreachable: 'hide', origin: '', sort: 'last_run', ask: '', similar: '', annotation_set: '', label: '', has_annotations: false });
    expect(inputs_filters_from_query({ meta: '{"iso": [800, true], "x": [], "w": "rain"}' }).meta).toEqual({ iso: ['800', 'true'], w: ['rain'] });
  });

  test('inputs made from runs: a filter, out of the URL and the cache keys by default', () => {
    expect(inputs_filters_from_query({}).origin).toBe('');
    expect(inputs_filters_from_query({ origin: 'runs' }).origin).toBe('runs');
    expect(inputs_filters_from_query({ origin: 'mars' }).origin).toBe('');
    expect(inputs_params('p', { origin: '' }).origin).toBeUndefined();
    expect(inputs_params('p', { origin: 'runs' }).origin).toBe('runs');
    expect(describe_filters({ live: false, origin: 'runs' })).toEqual(['only inputs made from runs']);
  });

  test('inputs whose file is missing: hidden by default, and checked a chunk at a time', async () => {
    expect(inputs_filters_from_query({}).missing).toBe('hide');
    expect(inputs_filters_from_query({ missing: 'only' }).missing).toBe('only');
    expect(inputs_filters_from_query({ missing: 'maybe' }).missing).toBe('hide');
    // the default stays out of the URL and the cache keys
    expect(inputs_params('p', { missing: 'hide' }).missing).toBeUndefined();
    expect(inputs_params('p', { missing: 'show' }).missing).toBe('show');
    expect(describe_filters({ live: false, missing: 'only' })).toEqual(['only inputs whose file is missing']);
    expect(describe_filters({ live: false, missing: 'hide' })).toEqual([]);
    // not on the server: hidden by default too, which the server must be told (scripts see them by default)
    expect(inputs_filters_from_query({}).unreachable).toBe('hide');
    expect(inputs_filters_from_query({ unreachable: 'only' }).unreachable).toBe('only');
    expect(inputs_params('p', {}).unreachable).toBe('hide');
    expect(inputs_params('p', { unreachable: 'show' }).unreachable).toBeUndefined();
    expect(describe_filters({ live: false, unreachable: 'only' })).toEqual(['only inputs not on the server']);

    const calls = stubApi({ 'POST /api/v1/inputs/check-files': { checked: 2, found: 1, missing: 1, unknown: 0, marked: 1, cleared: 0, after: 9, done: true, unreachable: [] } });
    await checkFiles('p', { q: 'night', missing: 'only', live: true, sort: 'path' }, 4);
    expect(calls[0]).toMatchObject({ method: 'POST', url: '/api/v1/inputs/check-files?project=p&q=night&live=1', body: { after: 4 } });
    const first = add_checks(null, { checked: 500, found: 480, missing: 10, unknown: 10, marked: 10, cleared: 0, after: 500, done: false, unreachable: [{ folder: '/data/usb', count: 10 }] });
    const total = add_checks(first, { checked: 20, found: 18, missing: 0, unknown: 2, marked: 0, cleared: 3, after: 530, done: true, unreachable: [{ folder: '/data/usb', count: 2 }] });
    expect(total).toEqual({ checked: 520, found: 498, missing: 10, unknown: 12, marked: 10, cleared: 3, hidden_folders: 0, folders_back: 0, after: 530, done: true, unreachable: [{ folder: '/data/usb', count: 12 }] });
    expect(check_summary(total)).toBe('Checked 520 inputs: 10 files are missing (10 newly hidden), 3 files are back');
    expect(check_summary({ checked: 1, missing: 0, cleared: 0 })).toBe('Checked 1 input: no file is missing');
  });

  test('collections: keys, the project users look from, every member', async () => {
    // keyed by the id as the URL says it: an integer id, or a public id (publicIds.js)
    expect(collectionQuery('7', null, 'p/sub').queryKey).toEqual(['collection', '7', 'latest', 'p/sub']);
    expect(collectionQuery(7, '2').queryKey).toEqual(['collection', '7', 2, null]);
    expect(collectionQuery('abcdefgh234567ab').queryKey).toEqual(['collection', 'abcdefgh234567ab', 'latest', null]);
    expect(collectionQuery('abcdefgh234567ab').enabled).toBe(true);
    expect(collectionQuery('nope').enabled).toBe(false);
    expect(collectionInputsQuery(7, 2, { q: ' ', project: 'p' }).queryKey).toEqual(['collection-inputs', '7', 2, { q: undefined, project: 'p' }]);
    const calls = stubApi({
      'GET /api/v1/collections/7/inputs?version=2&project=p&limit=2&offset=0': { inputs: [input(1), input(2)], total: 3 },
      'GET /api/v1/collections/7/inputs?version=2&project=p&limit=2&offset=2': { inputs: [input(3)], total: 3 },
    });
    expect(await fetchMemberIds(7, 2, { page: 2, project: 'p' })).toEqual([1, 2, 3]);
    expect(calls).toHaveLength(2);
  });

  test('pins are sent in the query string too: proxies drop the body of DELETEs', async () => {
    const calls = stubApi();
    await setPin(7, null, true);
    await setPin(7, 12, false);
    expect(calls[0]).toMatchObject({ method: 'PUT', url: '/api/v1/collections/7/pins?group=', body: { group: null } });
    expect(calls[1]).toMatchObject({ method: 'DELETE', url: '/api/v1/collections/7/pins?group=12' });
  });
});


describe('counts the server is still counting', () => {
  it('are asked for again while the answer is stale, a few times at most', () => {
    const query = (data, dataUpdateCount = 1) => ({ state: { data, dataUpdateCount } });
    expect(facetsQuery('p', {}).refetchInterval).toBe(refetch_while_stale);
    expect(refetch_while_stale(query({ stale: true, metadata: [] }))).toBe(stale_refetch_ms);
    expect(refetch_while_stale(query({ stale: false, metadata: [] }))).toBe(false);
    // an older server says nothing, a request that failed has no data
    expect(refetch_while_stale(query({ metadata: [] }))).toBe(false);
    expect(refetch_while_stale(query(undefined, 0))).toBe(false);
    expect(refetch_while_stale(query({ stale: true }, max_stale_refetches + 1))).toBe(false);
  });
});

describe('helpers', () => {
  test('inputs added before any run say so', () => {
    expect(default_input_meta({ runs: 0, database: '/data' })).toMatch(/^no runs yet · /);
    expect(default_input_meta({ runs: 1, database: '/data' })).toMatch(/^1 run · /);
    expect(default_input_meta({ runs: 3 })).toBe('3 runs');
    expect(default_input_meta({ runs: 3, database: 'tests/data', path: 'a.png' }, { folder: false })).toBe('in the repository · 3 runs');
  });

  test("a selection's provenance, for its version's notes", () => {
    const filters = { q: ' night ', folder: 'night/street', database: '', live: true };
    expect(selection_provenance({ count: 212, filters, matching: { filters, count: 212 } }))
      .toBe('From Inputs: search "night", folder night/street, hiding inputs whose runs were deleted — 212 inputs');
    expect(selection_provenance({ count: 2431, filters, matching: { filters: { database: '/data/lab', live: false }, count: 2432 } }))
      .toBe('From Inputs: database /data/lab — 2,431 of the 2,432 matching inputs');
    expect(selection_provenance({ count: 1, filters: { live: false } })).toBe('From Inputs, picked by hand: all inputs — 1 input');
    // the sort orders the same inputs
    expect(filters_key({ ...filters, sort: 'path' })).toBe(filters_key({ ...filters, q: 'night' }));
    expect(filters_key(filters)).not.toBe(filters_key({ ...filters, live: false }));
  });

  test('folders: of the full paths, from the folder every input is in', () => {
    expect(normalize_folder(' /data//night/ ')).toBe('/data/night');
    expect(normalize_folder('night//street/')).toBe('night/street');
    expect(normalize_folder('/')).toBe('');
    // inputs in buckets keep their URL's scheme
    expect(normalize_folder(' s3://frames//night/ ')).toBe('s3://frames/night');
    expect(normalize_folder('s3://')).toBe('');
    expect(folder_children('', { location: '', folders: [{ folder: 's3://frames', name: 's3://frames', count: 2 }] })).toEqual([{ folder: 's3://frames', name: 's3://frames', count: 2 }]);
    expect(folder_children('s3://frames', { location: 's3://frames/drives', total: 2, folders: [] })).toEqual([{ folder: 's3://frames/drives', name: 'drives', count: 2 }]);
    // the tree's rows under a folder: its subfolders, named from it
    const night = { folder: '/mnt/x/night', name: 'night', count: 3 };
    expect(folder_children('', { location: '/mnt/x', folders: [night], total: 5 })).toEqual([night]);
    // inputs in absolute and relative folders: no common folder, the rows say which
    expect(folder_children('', { location: '', folders: [{ folder: '/mnt', name: 'mnt', count: 3 }, { folder: 'inputs', name: 'inputs', count: 2 }] }).map(f => f.name)).toEqual(['/mnt', 'inputs']);
    // single folders are skipped: "2024/night"
    expect(folder_children('/mnt/x', { location: '/mnt/x/2024', folders: [{ folder: '/mnt/x/2024/night', name: 'night', count: 3 }] })).toEqual([{ folder: '/mnt/x/2024/night', name: '2024/night', count: 3 }]);
    // every input in one deeper folder: that one
    expect(folder_children('/mnt/x', { location: '/mnt/x/a/b', folders: [], total: 7 })).toEqual([{ folder: '/mnt/x/a/b', name: 'a/b', count: 7 }]);
    expect(folder_children('/mnt/x', { location: '/mnt/x', folders: [], total: 7 })).toEqual([]);
    expect(folder_children('/mnt/x', undefined)).toEqual([]);
    expect([in_folder('/a/b/c', '/a/b'), in_folder('/a/b', '/a/b'), in_folder('/a/bc', '/a/b'), in_folder('', '/a')]).toEqual([true, true, false, false]);
    // sorts: by a metadata key too
    expect(inputs_filters_from_query({ sort: 'meta_desc:iso' }).sort).toBe('meta_desc:iso');
    expect(inputs_filters_from_query({ sort: 'nope' }).sort).toBe('last_run');
    expect([meta_sort('iso'), meta_sort('a:b', true)]).toEqual(['meta:iso', 'meta_desc:a:b']);
    expect(parse_meta_sort('meta_desc:a:b')).toEqual({ key: 'a:b', descending: true });
    expect(parse_meta_sort('path')).toBeNull();
    expect([sort_label('meta:iso'), sort_label('meta_desc:iso'), sort_label('path')]).toEqual(['iso, lowest first', 'iso, highest first', 'Path, A to Z']);
    expect(full_path({ database: '/data/', path: '/night/a.png' })).toBe('/data/night/a.png');
    expect(full_path({ database: '.', path: 'a.png' })).toBe('a.png');
    expect(full_path({ full_path: '/x/a.png', database: '/y', path: 'a.png' })).toBe('/x/a.png');
    // relative databases: in the project's repository
    expect(in_repository({ database: 'tests/data', path: 'a.png' })).toBe(true);
    expect(in_repository({ database: '.', path: 'a.png' })).toBe(true);
    for (const database of ['/data', 'C:/data', '//server/share', '\\\\server\\share']) expect(in_repository({ database, path: 'a.png' })).toBe(false);
    expect(in_repository({})).toBe(false);
    expect(folder_from('/data/x/night/cam0/1.png', '/data/x')).toBe('./night/cam0');
    expect(folder_from('/data/x/1.png', '/data/x')).toBe('./');
    expect(folder_from('/data/x/1.png', '/data/x/')).toBe('./');
    // no folder in common ("/" or none): the full folder, its "/" kept
    expect(folder_from('/data/x/1.png', '')).toBe('/data/x');
    expect(folder_from('/data/x/1.png', '/')).toBe('/data/x');
    expect(folder_from('/data/x/1.png', undefined)).toBe('/data/x');
    expect(folder_from('/1.png', '')).toBe('/');
    expect(folder_from('/other/1.png', '/data')).toBe('/other');
    // in the repository: relative, as they are
    expect(folder_from('tests/data/1.png', '')).toBe('tests/data');
    expect(folder_from('1.png', '')).toBe('');
  });

  test('metadata filters', () => {
    expect(toggle_meta({}, 'weather', 'rain')).toEqual({ weather: ['rain'] });
    expect(toggle_meta({ weather: ['rain'] }, 'weather', 'snow')).toEqual({ weather: ['rain', 'snow'] });
    expect(toggle_meta({ weather: ['rain'] }, 'weather', 'rain')).toEqual({});
    expect(stringify_meta({})).toBe('');
    expect(stringify_meta({ iso: ['800'] })).toBe('{"iso":["800"]}');
    expect(describe_filters({ meta: { weather: ['rain', 'snow'] }, live: false })).toEqual(['weather rain or snow']);
    // values to leave out: {not: [values]}
    expect(exclude_meta({}, 'weather', 'rain')).toEqual({ weather: { not: ['rain'] } });
    expect(exclude_meta({ weather: { not: ['rain'] } }, 'weather', 'snow')).toEqual({ weather: { not: ['rain', 'snow'] } });
    expect(exclude_meta({ weather: { not: ['rain'] } }, 'weather', 'rain')).toEqual({});
    // keeping a value replaces those left out, and the other way
    expect(toggle_meta({ weather: { not: ['rain'] } }, 'weather', 'snow')).toEqual({ weather: ['snow'] });
    expect(exclude_meta({ weather: ['snow'], iso: { min: 1, max: null } }, 'weather', 'rain')).toEqual({ weather: { not: ['rain'] }, iso: { min: 1, max: null } });
    expect(invert_meta({ weather: ['rain', 'snow'] }, 'weather')).toEqual({ weather: { not: ['rain', 'snow'] } });
    expect(invert_meta({ weather: { not: ['rain'] } }, 'weather')).toEqual({ weather: ['rain'] });
    expect(invert_meta({ iso: { min: 1, max: 2 } }, 'iso')).toEqual({ iso: { min: 1, max: 2 } });
    expect(parse_meta('{"weather": {"not": ["rain", 3]}, "x": {"not": []}}')).toEqual({ weather: { not: ['rain', '3'] } });
    expect(stringify_meta({ weather: { not: ['rain'] } })).toBe('{"weather":{"not":["rain"]}}');
    expect([is_excluded({ not: ['a'] }), is_range({ not: ['a'] }), is_range({ min: 1, max: null }), is_excluded(['a'])]).toEqual([true, false, true, false]);
    expect(describe_filters({ meta: { weather: { not: ['rain', 'snow'] } }, live: false })).toEqual(['weather not rain or snow']);
  });

  test('metadata ranges', () => {
    expect(parse_meta('{"iso": {"min": 200, "max": 800}, "lux": {"min": "a", "max": 2}, "x": {"min": null}, "w": ["rain"]}'))
      .toEqual({ iso: { min: 200, max: 800 }, lux: { min: null, max: 2 }, w: ['rain'] });
    expect(set_meta_range({ w: ['rain'] }, 'iso', { min: 200 })).toEqual({ w: ['rain'], iso: { min: 200, max: null } });
    expect(set_meta_range({ iso: { min: 200, max: null } }, 'iso', null)).toEqual({});
    // ticking a value replaces the range
    expect(toggle_meta({ iso: { min: 200, max: 800 } }, 'iso', '100')).toEqual({ iso: ['100'] });
    expect(stringify_meta({ iso: { min: 200, max: null } })).toBe('{"iso":{"min":200,"max":null}}');
    expect(describe_meta('iso', { min: 200, max: 800 })).toBe('iso 200 to 800');
    expect(describe_meta('scene', { text: 'tunnel -rain' })).toBe('scene contains "tunnel -rain"');
    expect(describe_meta('iso', { min: 200, max: null })).toBe('iso ≥ 200');
    expect(describe_meta('iso', { min: null, max: 1600 })).toBe('iso ≤ 1,600');
    expect(describe_meta('iso', { min: 800, max: 800 })).toBe('iso 800');
    expect(describe_filters({ meta: { lux: { min: 0.00123, max: 2.456 } }, live: false })).toEqual(['lux 0.00123 to 2.46']);
    expect(format_number(0)).toBe('0');
    // numbers with a few values are ticked, a filter in the URL wins
    const iso = { key: 'iso', type: 'number', distinct: 6, histogram: [{ start: 100, end: 255, count: 3 }], values: [] };
    expect(facet_kind(iso, undefined)).toBe('range');
    expect(facet_kind(iso, ['800'])).toBe('values');
    expect(facet_kind({ ...iso, distinct: 3 }, undefined)).toBe('values');
    expect(facet_kind({ ...iso, distinct: 3 }, { min: 1, max: null })).toBe('range');
    expect(facet_kind({ ...iso, type: 'string' }, undefined)).toBe('values');
  });

  test('names, like the server normalizes them', () => {
    expect(normalize_name(' night / hard  cases ')).toBe('night/hard cases');
    expect(name_problem('')).toMatch(/Give the collection a name/);
    expect(name_problem('night/hard-cases_2.v1')).toBeNull();
    expect(name_problem('night:hard?')).toMatch(/not “:” “\?”/);
    expect(name_problem('a'.repeat(201))).toMatch(/at most 200/);
  });

  test('references', () => {
    expect(collection_ref(collection())).toBe('night/hard-cases');
    expect(collection_ref(collection(), 2)).toBe('night/hard-cases@2');
    expect(collection_ref(collection({ ref: undefined, inherited: true, project: 'a' }), 'latest')).toBe('a:night/hard-cases@latest');
    expect(parse_ref('a/b:night/hard@2')).toEqual({ project: 'a/b', name: 'night/hard', version: 2 });
    expect(parse_ref('night/hard')).toEqual({ project: null, name: 'night/hard', version: null });
    expect(parse_ref('night/hard@latest').version).toBe('latest');
    expect(collection_path('a/b', collection(), 2)).toBe('/a/b/collections/7?version=2');
    expect(inputs_path('p', { add_to: 7, q: '' })).toBe('/p/inputs?add_to=7');
  });

  test('code to copy', () => {
    expect(python_snippet('night/hard-cases@2')).toBe([
      'from qaboard import collections', '', 'collection = collections.get("night/hard-cases@2")', 'print(collection.version, len(collection))',
      'for item in collection:', '    print(item.absolute_path)  # item.database / item.path',
    ].join('\n'));
    // objects, not tuples: they will say more about each input
    expect(python_snippet('night/hard-cases@2')).not.toContain('for database, path');
    // collections have their own key, next to `inputs`
    expect(yaml_snippet('night/hard-cases@2', 'night/Hard Cases')).toBe([
      'hard-cases:', '  configurations: [base]', '  collections:', '    - night/hard-cases@2',
    ].join('\n'));
    expect(batch_name('a/!!!')).toBe('collection');
  });

  test('the next version: removed inputs go, added ones come once, at the end', () => {
    expect(next_members([1, 2, 3], { removed: [2], added: [3, 4, 4, 5] })).toEqual([1, 3, 4, 5]);
  });

  test('pinned, favorites, groups, then the ancestors', () => {
    const list = [
      collection({ id: 1, name: 'night/b' }),
      collection({ id: 2, name: 'night/a', favorite: true }),
      collection({ id: 3, name: 'ci', pinned_for: [{ id: null, name: null }], pinned: true }),
      collection({ id: 4, name: 'calib', project: 'parent', inherited: true }),
    ];
    const { pinned, favorites, own, ancestors } = organize_collections(list, 'p');
    expect(pinned.map(c => c.id)).toEqual([3]);
    expect(favorites.map(c => c.id)).toEqual([2]);
    expect(own.map(c => c.id)).toEqual([3, 2, 1]);
    expect(ancestors).toEqual([{ project: 'parent', collections: [list[3]] }]);
    const tree = collections_tree(own, 'x');
    expect(tree.collections.map(c => c.name)).toEqual(['ci']);
    expect(tree.groups[0]).toMatchObject({ name: 'night', path: 'x/night', count: 2 });
    expect(tree.groups[0].collections.map(c => c.name)).toEqual(['night/a', 'night/b']);
    expect(pin_key({ id: null })).toBe('everyone');
    expect(pin_key(null)).toBe('everyone');
    expect(pin_label({ id: 3, name: 'af-team' })).toBe('af-team');
    expect(is_pinned_for(list[2], null)).toBe(true);
  });

  test('inputs', () => {
    // the project it's seen from: the server checks it sees the input
    expect(thumbnail_url('p', input(1))).toBe('/api/v1/inputs/1/thumbnail?project=p');
    expect(thumbnail_url('group/repo', input(1), 1024)).toBe('/api/v1/inputs/1/thumbnail?project=group%2Frepo&size=1024');
    expect(input_file_url('group/repo', input(1))).toBe('/api/v1/inputs/1/file?project=group%2Frepo');
    expect(is_browser_image('a/b.JPG')).toBe(true);
    expect(is_browser_image('a/b.raw')).toBe(false);
    expect(input_name({ id: 3, path: 'a\\b\\c.png' })).toBe('c.png');
    expect(database_label('/data/indoor/2024')).toBe('indoor/2024');
    expect(run_location('a/b', { commit: 'abc', batch: 'nightly' }, { path: 'x/y.raw' })).toBe('/a/b/commit/abc?batch=nightly&filter=x%2Fy.raw');
  });
});


describe('selecting in the grid', () => {
  const loaded = [input(1), input(2), undefined, input(4), input(5)];
  const item_at = i => loaded[i];
  const ids = state => [...state.selected.keys()];

  test('click, ctrl+click, shift+click, ctrl+shift+click', () => {
    let state = click_selection(empty_selection, 0, item_at);
    expect(ids(state)).toEqual([1]);
    // once something is selected, a plain click adds or removes, like ctrl+click
    expect(ids(click_selection(state, 1, item_at))).toEqual([1, 2]);
    expect(ids(click_selection(click_selection(state, 1, item_at), 0, item_at))).toEqual([2]);
    state = click_selection(state, 1, item_at, { toggle: true });
    expect(ids(state)).toEqual([1, 2]);
    state = click_selection(state, 1, item_at, { toggle: true });
    expect(ids(state)).toEqual([1]);
    expect(state.anchor).toBe(1);
    // the range skips what isn't loaded
    state = click_selection(click_selection(empty_selection, 0, item_at), 4, item_at, { shift: true });
    expect(ids(state)).toEqual([1, 2, 4, 5]);
    // the anchor stays; with inputs selected, shift+click adds the range
    state = click_selection(state, 1, item_at, { shift: true });
    expect(ids(state)).toEqual([1, 2, 4, 5]);
    expect(state.anchor).toBe(0);
    state = click_selection(click_selection(empty_selection, 4, item_at), 3, item_at, { toggle: true });
    expect(ids(state).sort()).toEqual([4, 5]);
    // ctrl+shift+click adds the range to what was selected
    state = click_selection({ ...state, anchor: 0 }, 1, item_at, { shift: true, toggle: true });
    expect(ids(state).sort()).toEqual([1, 2, 4, 5]);
    expect(click_selection(state, 2, item_at)).toBe(state);
    expect(ids(toggle_selection(state, 0, item_at)).sort()).toEqual([2, 4, 5]);
    expect(ids(select_all(5, item_at))).toEqual([1, 2, 4, 5]);
  });

  test('every matching input, loaded or not', () => {
    const matching = { key: 'k', filters: { q: 'night', live: true } };
    const state = select_matching([9, 1, 2, 7], new Map([[1, input(1)]]), matching);
    // the server's order; those not loaded are known by their id
    expect(ids(state)).toEqual([9, 1, 2, 7]);
    expect(state.matching).toEqual({ ...matching, count: 4 });
    expect(selected_inputs(state, new Map([[2, input(2)]])).map(i => i.id)).toEqual([1, 2]);
    // ctrl+click, and a click now that inputs are selected, keep where the selection came from
    const toggled = toggle_selection(state, 0, item_at);
    expect(ids(toggled)).toEqual([9, 2, 7]);
    expect(toggled.matching.count).toBe(4);
    expect(click_selection(state, 0, item_at)).toEqual(toggled);
  });

  test('arrows move in rows and columns', () => {
    expect(move_focus(5, 'ArrowRight', { count: 10, columns: 4 })).toBe(6);
    expect(move_focus(5, 'ArrowDown', { count: 10, columns: 4 })).toBe(9);
    expect(move_focus(8, 'ArrowDown', { count: 10, columns: 4 })).toBe(9);
    expect(move_focus(1, 'ArrowUp', { count: 10, columns: 4 })).toBe(0);
    expect(move_focus(3, 'End', { count: 10, columns: 4 })).toBe(9);
    expect(move_focus(3, 'x', { count: 10, columns: 4 })).toBeNull();
  });

  test('as many columns as fit', () => {
    expect(grid_layout(1000).columns).toBe(5);
    expect(grid_layout(100).columns).toBe(1);
  });
});


const inputs_answer = (list = inputs, fields = {}) => ({
  inputs: list, total: list.length, databases: [{ database: '/data/captures', count: 6 }, { database: '/data/lab', count: 2 }],
  root: '/data', location: '/data/captures/night', here: 0,
  folders: [{ folder: '/data/captures/night/street', name: 'street', count: 6 }],
  metadata: [{ key: 'weather', count: 6, distinct: 2, values: [{ value: 'rain', count: 4 }, { value: 'snow', count: 2 }] }], ...fields,
});

// The first page of `total` matching inputs, the ids of all of them with fields=id
const matching_api = (total, { too_many = false } = {}) => (url) => {
  const params = new URL(url, 'http://x').searchParams;
  if (params.get('fields') === 'id') return [200, too_many ? { ids: [], total: null, too_many: true, max: 50000 } : { ids: Array.from({ length: total }, (_, i) => i + 1), total, too_many: false, max: 50000 }];
  return [200, params.get('offset') === '0' ? inputs_answer(inputs, { total }) : { inputs: [], total: null }];
};

describe('the Inputs page', () => {
  test('inputs whose file is missing: hidden, counted, shown on demand, and checked', async () => {
    let checks = 0;
    const calls = stubApi({
      'GET /api/v1/inputs?': url => {
        const params = new URL(url, 'http://x').searchParams;
        const shown = params.get('missing') === 'show' ? [...inputs, input(7, { file_missing_since: '2026-11-30T10:00:00Z' })] : inputs;
        return [200, inputs_answer(shown, { missing: checks ? 3 : 1 })];
      },
      'GET /api/v1/collections': { collections: [] },
      'POST /api/v1/inputs/check-files': () => {
        checks += 1;
        return [200, checks === 1
          ? { checked: 4, found: 3, missing: 1, unknown: 0, marked: 1, cleared: 0, after: 4, done: false, unreachable: [] }
          : { checked: 3, found: 0, missing: 1, unknown: 2, marked: 1, cleared: 0, after: 7, done: true, unreachable: [{ folder: '/data/usb', count: 2 }] }];
      },
    });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    fireEvent.click(await screen.findByRole('button', { name: '1 hidden: file missing' }));
    await waitFor(() => expect(query_of().missing).toBe('show'));
    const tile = await screen.findByRole('gridcell', { name: 'IMG_0007.raw' });
    expect(within(tile).getByText('file missing')).toBeInTheDocument();
    expect(tile).toHaveAccessibleDescription(/^\.\/street · 3 runs file missing$/);

    fireEvent.click(screen.getByRole('button', { name: 'Check files' }));
    const status = await screen.findByText(/Checked 7 inputs: 2 files are missing \(2 newly hidden\)/);
    expect(status.closest('[role=status]')).toHaveTextContent('2 inputs not checked: their folder looks unmounted');
    expect(status.closest('[role=status]')).toHaveTextContent('/data/usb (2)');
    expect(calls.filter(c => c.method === 'POST').map(c => c.body)).toEqual([{ after: 0 }, { after: 4 }]);
    // the list and its counts are asked for again
    expect(await screen.findByText('with 3 whose file is missing')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show only the missing ones' }));
    await waitFor(() => expect(query_of().missing).toBe('only'));
  });

  test('inputs made from runs: counted, then the only ones shown', async () => {
    stubApi({
      'GET /api/v1/inputs?': url => {
        const params = new URL(url, 'http://x').searchParams;
        return [200, inputs_answer(params.get('origin') === 'runs' ? inputs.slice(0, 2) : inputs, { from_runs: 2 })];
      },
      'GET /api/v1/collections': { collections: [] },
    });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    fireEvent.click(await screen.findByRole('button', { name: '2 from runs' }));
    await waitFor(() => expect(query_of().origin).toBe('runs'));
    await waitFor(() => expect(screen.queryByRole('gridcell', { name: 'IMG_0003.raw' })).not.toBeInTheDocument());
    expect(screen.getByText('from runs')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    await waitFor(() => expect(query_of().origin).toBeUndefined());
  });

  test('no path has the text typed, but annotations have it as their label', async () => {
    const calls = stubApi({
      'GET /api/v1/inputs?': url => {
        const params = new URL(url, 'http://x').searchParams;
        // the labels of what matches: none when nothing does
        return [200, params.get('q') ? inputs_answer([]) : { ...inputs_answer(inputs), labels: [{ label: 'lens flares', count: 4 }, { label: 'Flare', count: 2 }, { label: 'car', count: 1 }] }];
      },
      'GET /api/v1/collections': { collections: [] },
    });
    renderAt('inputs', '/p/inputs?q=flare', <InputsPage/>);
    expect(await screen.findByRole('heading', { name: 'No path has “flare”' })).toBeInTheDocument();
    // the very label first
    expect(screen.getAllByRole('button', { name: /^Show the inputs labeled/ }).map(b => b.textContent)).toEqual(['Show the inputs labeled Flare', 'Show the inputs labeled lens flares']);
    fireEvent.click(screen.getByRole('button', { name: 'Show the inputs labeled Flare' }));
    await waitFor(() => expect(query_of()).toEqual({ label: 'Flare' }));
    expect(await screen.findByRole('gridcell', { name: 'IMG_0001.raw' })).toBeInTheDocument();
    expect(calls.some(c => c.url.includes('label=Flare') && c.url.includes('facets=0'))).toBe(true);
  });

  test('no path nor label has the text typed', async () => {
    stubApi({
      'GET /api/v1/inputs?': url => [200, new URL(url, 'http://x').searchParams.get('q') ? inputs_answer([]) : { ...inputs_answer(inputs), labels: [{ label: 'car', count: 1 }] }],
      'GET /api/v1/collections': { collections: [] },
    });
    renderAt('inputs', '/p/inputs?q=flare', <InputsPage/>);
    expect(await screen.findByText('No inputs match')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /labeled/ })).toBeNull();
  });

  test("from a run's menu: once its input is closed, the way back to the run", async () => {
    stubApi({ 'GET /api/v1/inputs?': inputs_answer(inputs), 'GET /api/v1/inputs/1': { ...inputs[0], same_path: [] }, 'GET /api/v1/collections': { collections: [] } });
    history.replace('/p/commit/abc?reference=main');
    input_page_of({ public_id: 'runrunrunrunrunr', test_input_public_id: '1', test_input_path: inputs[0].path, test_input_database: inputs[0].database }, 'p').open();
    expect(history.location.pathname).toBe('/p/inputs');
    renderAt('inputs', null, <InputsPage/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Close the viewer' }));
    // at the run: the page can show many
    const back = await screen.findByRole('link', { name: 'Back to the run' });
    expect(back).toHaveAttribute('href', '/p/commit/abc?reference=main&run=runrunrunrunrunr');
    await waitFor(() => expect(back).toHaveFocus());
  });

  test('smart search: the main box where the server has a model, the paths are searched above the folders', async () => {
    const calls = stubApi({
      'GET /api/v1/inputs?': url => {
        const params = new URL(url, 'http://x').searchParams;
        if (!params.get('ask')) return [200, inputs_answer(inputs)];
        return [200, inputs_answer([inputs[2], inputs[0]], { total: 2, smart: { model: 'ViT-B-32', ranked: 2, matches: 6 } })];
      },
      'GET /api/v1/collections': { collections: [] },
    });
    renderAt('inputs', '/p/inputs?q=night', <InputsPage/>, { siteConfig: { smart_search: true } });
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    // the path search keeps what the link searched
    const paths = within(screen.getByRole('complementary', { name: 'Filters' })).getByRole('searchbox', { name: 'Search paths' });
    expect(paths).toHaveValue('night');
    fireEvent.change(paths, { target: { value: 'night/street' } });
    await waitFor(() => expect(query_of().q).toBe('night/street'));
    const box = screen.getByRole('searchbox', { name: 'Smart search: what the images show' });
    fireEvent.change(box, { target: { value: 'a pedestrian at night' } });
    await waitFor(() => expect(query_of().ask).toBe('a pedestrian at night'));
    await waitFor(() => expect(calls.some(c => c.url.includes('ask=a+pedestrian+at+night') && c.url.includes('facets=0'))).toBe(true));
    // ranked: no sort, and the matches not indexed yet are said
    expect(await screen.findByText('4 matches not indexed yet')).toBeInTheDocument();
    expect(screen.getByText('The most similar first')).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Sort by' })).not.toBeInTheDocument();
    // the metadata facets are those of every match
    expect(calls.filter(c => c.url.includes('facets=metadata')).every(c => !c.url.includes('ask='))).toBe(true);
    // a path typed in the smart search box: one click searches the paths
    fireEvent.change(box, { target: { value: 'IMG_0042' } });
    fireEvent.click(await screen.findByRole('button', { name: /“IMG_0042” looks like a path: search the paths instead/ }));
    await waitFor(() => expect(query_of()).toMatchObject({ q: 'IMG_0042' }));
    expect(query_of().ask).toBeUndefined();
    expect(box).toHaveValue('');
  });

  test('a path, not a description: what the smart search box offers to search in the paths', () => {
    for (const text of ['night/street', 'C:\\data', 'frame.png', 'IMG_0042', 'cam-01', 'scene_003.raw']) expect(looks_like_path(text)).toBe(true);
    for (const text of ['', 'tree', 'a pedestrian at night', 'lens flare', '3 cars', 'night']) expect(looks_like_path(text)).toBe(false);
  });

  test('no smart search in projects admins left out: one box, for the paths', async () => {
    stubApi({ 'GET /api/v1/inputs?': { ...inputs_answer(inputs), smart_search: false }, 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>, { siteConfig: { smart_search: true } });
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    await waitFor(() => expect(screen.queryByRole('searchbox', { name: 'Smart search: what the images show' })).not.toBeInTheDocument());
    expect(screen.getByRole('searchbox', { name: 'Search inputs' })).toBeInTheDocument();
    expect(screen.queryByRole('searchbox', { name: 'Search paths' })).not.toBeInTheDocument();
  });

  test('no smart search on servers without a model', async () => {
    stubApi({ 'GET /api/v1/inputs?': inputs_answer(inputs), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    expect(screen.queryByRole('searchbox', { name: 'Smart search: what the images show' })).not.toBeInTheDocument();
    expect(screen.queryByRole('searchbox', { name: 'Search paths' })).not.toBeInTheDocument();
  });

  test("where people don't open the server's folders, all inputs are shown, without Check files", async () => {
    // the team's inputs are out of the server's reach: that's normal, and the page doesn't say it
    expect(inputs_filters_from_query({}, { shared_paths: false }).unreachable).toBe('show');
    expect(inputs_filters_from_query({ unreachable: 'only' }, { shared_paths: false }).unreachable).toBe('show');
    const calls = stubApi({ 'GET /api/v1/inputs?': inputs_answer(inputs, { offline: 6 }), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>, { siteConfig: { storage: { shared_folders: false, shared_paths: false } } });
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    expect(calls.filter(c => c.url.startsWith('/api/v1/inputs?')).every(c => !c.url.includes('unreachable='))).toBe(true);
    expect(screen.queryByText(/not on the server/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Check files' })).not.toBeInTheDocument();
  });

  test('select all matching, beyond those loaded, then save them with where they came from', async () => {
    const calls = stubApi({
      'GET /api/v1/inputs?': matching_api(450),
      'GET /api/v1/collections': { collections: [] },
      'POST /api/v1/collections': () => [201, collection({ id: 9, name: 'night/all', latest_version: 1 })],
    });
    renderAt('inputs', '/p/inputs?folder=night&q=street', <InputsPage/>);
    const tile = await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    // the thumbnails say the project they're seen from: the server checks it sees the input
    expect(tile.querySelector('img')).toHaveAttribute('src', '/api/v1/inputs/1/thumbnail?project=p');
    fireEvent.click(screen.getByRole('button', { name: /^Select the \d+ shown$/ }));
    const banner = await screen.findByText('All 6 loaded inputs are selected.');
    fireEvent.click(within(banner.parentElement).getByRole('button', { name: 'Select all 450 matching' }));
    expect(await screen.findByText(/matching inputs are selected/)).toBeInTheDocument();
    const ids_call = calls.find(c => c.url.includes('fields=id'));
    expect(ids_call.url).toContain('folder=night');
    expect(ids_call.url).toContain('q=street');
    const bar = screen.getByRole('region', { name: 'Selection' });
    expect(within(bar).getByText('450 inputs selected')).toBeInTheDocument();
    // their paths aren't all loaded
    expect(within(bar).getByRole('button', { name: 'Copy paths' })).toHaveAttribute('aria-disabled', 'true');

    fireEvent.click(within(bar).getByRole('button', { name: 'Save as collection' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('450 inputs')).toBeInTheDocument();
    const notes = 'From Inputs: search "street", folder night, hiding inputs whose runs were deleted — 450 inputs';
    expect(within(dialog).getByLabelText(/Notes for version 1/)).toHaveValue(notes);
    fireEvent.change(within(dialog).getByLabelText('Collection name'), { target: { value: 'night/all' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save collection' }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST')).toBe(true));
    const body = calls.find(c => c.method === 'POST').body;
    expect(body.inputs).toEqual(Array.from({ length: 450 }, (_, i) => i + 1));
    expect(body.notes).toBe(notes);
    await waitFor(() => expect(toaster.show).toHaveBeenCalled());
    const open = vi.mocked(toaster.show).mock.calls.at(-1)[0].action;
    expect(open.text).toBe('Open collection');
    // a link to it, and a plain click navigates in the app
    expect(open.href).toMatch(/^\/p\/collections\/\w+$/);
    const push = vi.spyOn(history, 'push').mockImplementation(() => {});
    const click = { button: 0, preventDefault: vi.fn() };
    open.onClick(click);
    expect(click.preventDefault).toHaveBeenCalled();
    expect(push).toHaveBeenCalledWith(open.href);
    push.mockRestore();
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Selection' })).not.toBeInTheDocument());
  });

  test('a ctrl+click after selecting all matching unselects one, Escape clears', async () => {
    stubApi({ 'GET /api/v1/inputs?': matching_api(450), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    fireEvent.click(screen.getAllByRole('button', { name: 'Select all 450 matching' })[0]);
    const bar = await screen.findByRole('region', { name: 'Selection' });
    await waitFor(() => expect(within(bar).getByText('450 inputs selected')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('gridcell', { name: 'IMG_0002.raw' }), { ctrlKey: true });
    expect(within(bar).getByText('449 inputs selected')).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('grid'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Selection' })).not.toBeInTheDocument());
  });

  test('filters that match more than a collection holds ask to narrow them', async () => {
    const calls = stubApi({ 'GET /api/v1/inputs?': matching_api(60000), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    expect(screen.getByRole('button', { name: 'Select all 60,000 matching' })).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(screen.getByRole('button', { name: /^Select the \d+ shown$/ }));
    expect(await screen.findByText(/more than a collection holds \(50,000\): narrow them/)).toBeInTheDocument();
    expect(calls.some(c => c.url.includes('fields=id'))).toBe(false);
  });

  test('the server may say there are too many after all', async () => {
    stubApi({ 'GET /api/v1/inputs?': matching_api(450, { too_many: true }), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    fireEvent.click(screen.getAllByRole('button', { name: 'Select all 450 matching' })[0]);
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ intent: 'warning' })));
    expect(screen.queryByRole('region', { name: 'Selection' })).not.toBeInTheDocument();
  });

  test('selecting everything when all are loaded says so in the notes', async () => {
    const calls = stubApi({
      'GET /api/v1/inputs?': inputs_answer(),
      'GET /api/v1/collections': { collections: [] },
      'POST /api/v1/collections': () => [201, collection({ id: 9, name: 'all', latest_version: 1 })],
    });
    renderAt('inputs', '/p/inputs?live=0', <InputsPage/>);
    await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    // nothing more to load: no "matching" button
    expect(screen.queryByRole('button', { name: /matching/ })).not.toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('grid'), { key: 'a', ctrlKey: true });
    fireEvent.click(within(screen.getByRole('region', { name: 'Selection' })).getByRole('button', { name: 'Save as collection' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText(/Notes for version 1/)).toHaveValue('From Inputs: all inputs — 6 inputs');
    expect(calls.some(c => c.url.includes('fields=id'))).toBe(false);
  });

  test('lists the inputs, filters by folder, metadata and search in the URL', async () => {
    const calls = stubApi({ 'GET /api/v1/inputs?': inputs_answer(), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs?folder=%2Fdata%2Fcaptures%2Fnight', <InputsPage/>);
    expect(await screen.findByRole('gridcell', { name: 'IMG_0001.raw' })).toBeInTheDocument();
    expect(calls.find(c => c.url.startsWith('/api/v1/inputs?') && !c.url.includes('facets=folders')).url).toContain('folder=%2Fdata%2Fcaptures%2Fnight');

    // a tree from the folder every input is in, by its full path, asked without the folder filter
    const folders = screen.getByRole('navigation', { name: 'Folders' });
    const root = await within(folders).findByTitle('Show the inputs of every folder of /data/captures/night');
    expect(root).toHaveAttribute('aria-pressed', 'false');
    expect(calls.find(c => c.url.includes('facets=folders')).url).not.toContain('folder=');
    // the arrow looks inside a folder: its subfolders are asked for, the inputs shown don't change
    fireEvent.click(within(folders).getByRole('button', { name: 'Show the folders in street' }));
    await waitFor(() => expect(calls.some(c => c.url.includes('facets=folders') && c.url.includes('folder=%2Fdata%2Fcaptures%2Fnight%2Fstreet'))).toBe(true));
    expect(query_of().folder).toBe('/data/captures/night');
    expect(within(folders).getByRole('button', { name: 'Hide the folders in street' })).toHaveAttribute('aria-expanded', 'true');
    // its name shows its inputs; the tree stays where it is
    fireEvent.click(within(folders).getByTitle('Show the inputs in /data/captures/night/street'));
    await waitFor(() => expect(query_of().folder).toBe('/data/captures/night/street'));
    expect(await within(folders).findByTitle('Show the inputs in /data/captures/night/street')).toHaveAttribute('aria-pressed', 'true');
    expect(root).toBeInTheDocument();
    // the filter is also a tag next to the count
    expect(screen.getByTitle('In /data/captures/night/street')).toBeInTheDocument();
    fireEvent.click(root);
    await waitFor(() => expect(query_of().folder).toBeUndefined());
    expect(root).toHaveAttribute('aria-pressed', 'true');
    // where each input is, from the folder shown
    expect(await screen.findByRole('gridcell', { name: 'IMG_0001.raw' })).toHaveTextContent('street');

    fireEvent.click(within(screen.getByRole('region', { name: 'Metadata' })).getByRole('checkbox', { name: /rain/ }));
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ weather: ['rain'] }));
    fireEvent.click(await within(await screen.findByRole('region', { name: 'Metadata' })).findByRole('checkbox', { name: /snow/ }));
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ weather: ['rain', 'snow'] }));

    fireEvent.click(screen.getByRole('switch', { name: 'Hide inputs whose runs were deleted' }));
    await waitFor(() => expect(query_of().live).toBe('0'));

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search inputs' }), { target: { value: 'IMG_0001' } });
    await waitFor(() => expect(query_of().q).toBe('IMG_0001'));
  });

  test('metadata: numbers as a range over their histogram, true/false, a search in many values', async () => {
    const histogram = [{ start: 100, end: 255, count: 3 }, { start: 255, end: 410, count: 0 }, { start: 410, end: 565, count: 2 }];
    const metadata = [
      { key: 'iso', count: 5, distinct: 6, type: 'number', min: 100, max: 565, integers: true, histogram, values: [{ value: '100', count: 3 }] },
      { key: 'hdr', count: 6, distinct: 2, type: 'boolean', values: [{ value: 'false', count: 4 }, { value: 'true', count: 2 }] },
      { key: 'scene', count: 6, distinct: 240, type: 'string', values: Array.from({ length: 20 }, (_, i) => ({ value: `street-${i}`, count: 1 })) },
    ];
    const calls = stubApi({
      'GET /api/v1/inputs/metadata-values': { key: 'scene', count: 1, distinct: 1, type: 'string', values: [{ value: 'tunnel-015', count: 16 }] },
      'GET /api/v1/inputs?': inputs_answer(inputs, { metadata }),
      'GET /api/v1/collections': { collections: [] },
    });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    const region = await screen.findByRole('region', { name: 'Metadata' });
    // a bin of the histogram: its range, the integers in it
    fireEvent.click(await within(region).findByRole('button', { name: '100 to 254: 3 inputs' }));
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ iso: { min: 100, max: 254 } }));
    expect(await screen.findByText('iso 100 to 254')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Clear the range of iso' }));
    await waitFor(() => expect(query_of().meta).toBeUndefined());
    // typed bounds, the other left open
    const at_least = await within(screen.getByRole('region', { name: 'Metadata' })).findByRole('textbox', { name: 'iso at least' });
    fireEvent.change(at_least, { target: { value: '200' } });
    fireEvent.blur(at_least);
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ iso: { min: 200, max: null } }));
    expect(calls.at(-1).url).toContain(`meta=${encodeURIComponent('{"iso":{"min":200,"max":null}}')}`);

    // true/false
    expect(await within(await screen.findByRole('region', { name: 'Metadata' })).findByRole('checkbox', { name: /True/ })).toBeInTheDocument();

    // more values than listed: a search on the server, with the page's filters
    fireEvent.click(within(await screen.findByRole('region', { name: 'Metadata' })).getByRole('button', { name: /^scene/ }));
    fireEvent.change(await screen.findByRole('searchbox', { name: 'Search the values of scene' }), { target: { value: 'tunnel' } });
    fireEvent.click(await screen.findByRole('checkbox', { name: /tunnel-015/ }));
    const search = calls.find(c => c.url.startsWith('/api/v1/inputs/metadata-values'));
    expect(search.url).toContain('key=scene');
    expect(search.url).toContain('search=tunnel');
    expect(search.url).toContain(`meta=${encodeURIComponent('{"iso":{"min":200,"max":null}}')}`);
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ iso: { min: 200, max: null }, scene: ['tunnel-015'] }));
  });

  test('metadata: a filter on text in the URL, none without a word', () => {
    expect(parse_meta('{"scene":{"text":" tunnel -rain "}}')).toEqual({ scene: { text: 'tunnel -rain' } });
    // while people type: no filter yet, like on the server
    for (const text of ['', ' - ', '"', '""', '-"', 3]) expect(parse_meta({ scene: { text } })).toEqual({});
    expect(parse_meta({ scene: { text: '-r' }, sensor: { text: 'a-' } })).toEqual({ scene: { text: '-r' }, sensor: { text: 'a-' } });
    expect([is_text({ text: 'a' }), is_range({ text: 'a' }), is_text(['a']), is_text({ min: 1 })]).toEqual([true, false, false, false]);
    expect(set_meta_text({ scene: ['a'], iso: ['1'] }, 'scene', 'b')).toEqual({ scene: { text: 'b' }, iso: ['1'] });
    expect(set_meta_text({ scene: { text: 'b' } }, 'scene', '')).toEqual({});
  });

  test('metadata: typing keeps the inputs whose value has the words, ticking values replaces it', async () => {
    const scenes = names => names.map(value => ({ value, count: 2 }));
    const metadata = [
      { key: 'scene', count: 16, distinct: 8, type: 'string', values: scenes(['street', 'tunnel', 'tunnel exit', 'park', 'beach', 'indoor', 'snow', 'fog']) },
      { key: 'weather', count: 16, distinct: 3, type: 'string', values: scenes(['rain', 'snow', 'sun']) },
    ];
    const calls = stubApi({
      'GET /api/v1/inputs/metadata-values': { key: 'scene', count: 4, distinct: 2, type: 'string', values: scenes(['tunnel', 'tunnel exit']) },
      'GET /api/v1/inputs?': inputs_answer(inputs, { metadata }),
      'GET /api/v1/collections': { collections: [] },
    });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    const meta = () => query_of().meta && JSON.parse(query_of().meta);
    const box = await screen.findByRole('searchbox', { name: 'Search the values of scene' });
    // a few values: ticking them is enough
    expect(screen.queryByRole('searchbox', { name: 'Search the values of weather' })).not.toBeInTheDocument();
    fireEvent.change(box, { target: { value: 'tunnel ' } });
    await waitFor(() => expect(meta()).toEqual({ scene: { text: 'tunnel' } }));
    expect(await screen.findByText('scene contains "tunnel"')).toBeInTheDocument();
    expect(calls.some(c => c.url.includes(`meta=${encodeURIComponent('{"scene":{"text":"tunnel"}}')}`))).toBe(true);
    await waitFor(() => expect(screen.queryByRole('checkbox', { name: /park/ })).not.toBeInTheDocument());
    // a value it found: the filter is the value, the box keeps its text to tick others
    fireEvent.click(screen.getByRole('checkbox', { name: /tunnel exit/ }));
    await waitFor(() => expect(meta()).toEqual({ scene: ['tunnel exit'] }));
    expect(box).toHaveValue('tunnel ');
    // none ticked anymore: the text again
    fireEvent.click(await screen.findByRole('checkbox', { name: /tunnel exit/, checked: true }));
    await waitFor(() => expect(meta()).toEqual({ scene: { text: 'tunnel' } }));
    // the ticked value's tag, removed above the grid: the box doesn't keep a text that filters nothing
    fireEvent.click(await screen.findByRole('checkbox', { name: /tunnel exit/ }));
    fireEvent.click(within((await screen.findByText('scene tunnel exit')).closest('.bp6-tag')).getByRole('button'));
    await waitFor(() => expect(box).toHaveValue(''));
    expect(meta()).toBeUndefined();
    fireEvent.change(box, { target: { value: 'tunnel' } });
    await waitFor(() => expect(meta()).toEqual({ scene: { text: 'tunnel' } }));
    // cleared from the tag above the grid
    fireEvent.click(within((await screen.findByText('scene contains "tunnel"')).closest('.bp6-tag')).getByRole('button'));
    await waitFor(() => expect(meta()).toBeUndefined());
    await waitFor(() => expect(box).toHaveValue(''));
  });

  test('metadata: a value per input (capture ids) is only searched, the values ticked stay to be removed', async () => {
    const ids = n => Array.from({ length: Math.min(n, 20) }, (_, i) => ({ value: `cap-${i}`, count: 1 }));
    const metadata = [
      { key: 'capture', count: 240, distinct: 240, type: 'string', values: ids(240) },
      // all their values are listed: ticked like others
      { key: 'station', count: 4, distinct: 4, type: 'string', values: ids(4) },
      // most are different, not all
      { key: 'scene', count: 241, distinct: 240, type: 'string', values: ids(240).map((v, i) => i ? v : { ...v, count: 2 }) },
    ];
    stubApi({
      'GET /api/v1/inputs/metadata-values': { key: 'capture', count: 1, distinct: 1, type: 'string', values: [{ value: 'cap-137', count: 1 }] },
      'GET /api/v1/inputs?': inputs_answer(inputs, { metadata }),
      'GET /api/v1/collections': { collections: [] },
    });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    const region = () => screen.findByRole('region', { name: 'Metadata' });
    const key = async name => within((await within(await region()).findByRole('button', { name })).closest('.qa-meta-key'));
    fireEvent.click(await within(await region()).findByRole('button', { name: /^capture/ }));
    expect((await key(/^capture/)).getByText('Each input has its own value: search them above')).toBeInTheDocument();
    expect((await key(/^capture/)).queryByRole('checkbox')).not.toBeInTheDocument();
    expect((await key(/^capture/)).queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();
    expect((await key(/^station/)).getAllByRole('checkbox')).toHaveLength(4);
    fireEvent.click((await key(/^scene/)).getByRole('button', { name: /^scene/ }));
    expect((await key(/^scene/)).getAllByRole('checkbox')).toHaveLength(5);

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search the values of capture' }), { target: { value: '137' } });
    fireEvent.click(await screen.findByRole('checkbox', { name: /cap-137/ }));
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ capture: ['cap-137'] }));
    // not among the 20 the server lists: shown without the search, to remove it. Its name has no count then: until the
    // typing pauses, the search's answer still shows, "cap-137 1"
    fireEvent.change(await screen.findByRole('searchbox', { name: 'Search the values of capture' }), { target: { value: '' } });
    await waitFor(async () => expect((await key(/^capture/)).getByRole('checkbox', { name: 'cap-137' })).toBeChecked());
    expect((await key(/^capture/)).getAllByRole('checkbox')).toHaveLength(1);
    fireEvent.click((await key(/^capture/)).getByRole('checkbox', { name: 'cap-137' }));
    await waitFor(() => expect(query_of().meta).toBeUndefined());
  });

  test('metadata: numbers written as text get a range, on a log scale when they span decades', async () => {
    usePrefsStore.setState({ metadataScales: {} });
    const log_histogram = Array.from({ length: 20 }, (_, i) => ({ start: 100 * 2 ** (i / 20 * 6), end: 100 * 2 ** ((i + 1) / 20 * 6), count: i % 4 ? 0 : 2 }));
    log_histogram[0].start = 100;
    log_histogram[19].end = 6400;
    const histogram = Array.from({ length: 20 }, (_, i) => ({ start: 100 + i * 315, end: 100 + (i + 1) * 315, count: i < 2 ? 5 : 0 }));
    const metadata = [
      { key: 'iso', count: 10, distinct: 7, type: 'number', numbers_as_text: true, min: 100, max: 6400, integers: true, histogram, log_histogram, values: [{ value: '800', count: 3 }] },
    ];
    stubApi({ 'GET /api/v1/inputs?': inputs_answer(inputs, { metadata }), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    const region = await screen.findByRole('region', { name: 'Metadata' });
    // guessed from its name: log
    expect(await within(region).findByRole('group', { name: 'Histogram of iso, log scale' })).toBeInTheDocument();
    expect(within(region).getByTitle(/written as text/)).toBeInTheDocument();
    // a log bin: the integers in it
    fireEvent.click(within(region).getByRole('button', { name: '100 to 123: 2 inputs' }));
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ iso: { min: 100, max: 123 } }));
    // back to linear: remembered for the project's key (the sidebar is drawn again with the new filters)
    const again = await screen.findByRole('region', { name: 'Metadata' });
    fireEvent.click(await within(again).findByRole('radio', { name: 'Linear' }));
    expect(await within(again).findByRole('group', { name: 'Histogram of iso' })).toBeInTheDocument();
    expect(usePrefsStore.getState().metadataScales).toEqual({ p: { iso: 'linear' } });
    // the guess again: nothing to remember
    fireEvent.click(within(again).getByRole('radio', { name: 'Log' }));
    expect(usePrefsStore.getState().metadataScales).toEqual({ p: {} });
  });

  test('open an input from its tile, sort by a metadata key, copy the folder', async () => {
    const metadata = [
      { key: 'iso', count: 6, distinct: 6, type: 'number', min: 100, max: 565, integers: true, histogram: [{ start: 100, end: 565, count: 6 }], values: [] },
      { key: 'sensor', count: 6, distinct: 1, type: 'string', values: [{ value: 'imx', count: 6 }] },
    ];
    const calls = stubApi({ 'GET /api/v1/inputs?': inputs_answer(inputs, { metadata }), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    // the button on a tile opens it, without selecting it
    fireEvent.click(await screen.findByRole('button', { name: 'Open IMG_0002.raw' }));
    await waitFor(() => expect(query_of().input).toBe('night/street/IMG_0002.raw'));
    expect(screen.queryByRole('region', { name: 'Selection' })).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Close the viewer' }));
    await waitFor(() => expect(query_of().input).toBeUndefined());

    // the keys that tell inputs apart, both ways
    const sort = screen.getByRole('combobox', { name: 'Sort by' });
    expect(within(sort).getAllByRole('option').map(o => o.textContent)).toEqual(['Last used', 'Newest', 'Recorded last', 'Modified last', 'File owner', 'Most runs', 'Path, A to Z', 'Path, Z to A', 'File name', 'iso, lowest first', 'iso, highest first']);
    fireEvent.change(sort, { target: { value: 'meta_desc:iso' } });
    await waitFor(() => expect(query_of().sort).toBe('meta_desc:iso'));
    await waitFor(() => expect(calls.some(c => c.url.includes('sort=meta_desc%3Aiso'))).toBe(true));
    // the previous inputs stay while the next ones load: no skeletons
    expect(screen.getByRole('gridcell', { name: 'IMG_0001.raw' })).toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: "Copy the folder's path" }));
    expect(copyWithToast).toHaveBeenCalledWith('/data/captures/night', expect.objectContaining({ what: 'the folder' }));
  });

  test('metadata: leave values out, invert, clear', async () => {
    const calls = stubApi({ 'GET /api/v1/inputs?': inputs_answer(), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    const metadata = () => screen.findByRole('region', { name: 'Metadata' });
    fireEvent.click(await within(await metadata()).findByRole('button', { name: 'Leave out weather rain' }));
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ weather: { not: ['rain'] } }));
    await waitFor(() => expect(calls.some(c => c.url.includes('facets=0') && c.url.includes(`meta=${encodeURIComponent('{"weather":{"not":["rain"]}}')}`))).toBe(true));
    expect(await screen.findByText('weather not rain')).toBeInTheDocument();
    expect(await within(await metadata()).findByRole('button', { name: 'Leave out weather rain' })).toHaveAttribute('aria-pressed', 'true');
    // all but rain => only rain
    fireEvent.click(within(await metadata()).getByRole('button', { name: 'Invert' }));
    await waitFor(() => expect(JSON.parse(query_of().meta)).toEqual({ weather: ['rain'] }));
    expect(await within(await metadata()).findByRole('checkbox', { name: /rain/ })).toBeChecked();
    fireEvent.click(within(await metadata()).getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(query_of().meta).toBeUndefined());
  });

  test('the inputs show before they are counted', async () => {
    let count;
    const counted = new Promise(resolve => { count = resolve; });
    vi.stubGlobal('fetch', vi.fn(async url => {
      // the page of inputs answers at once, the counts when the test says
      if (!String(url).includes('facets=0') && String(url).startsWith('/api/v1/inputs?')) await counted;
      return new Response(JSON.stringify(String(url).startsWith('/api/v1/inputs?') ? (String(url).includes('facets=0') ? { inputs, total: null, folders: null, metadata: null } : inputs_answer()) : { collections: [] }), { status: 200 });
    }));
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    expect(await screen.findByRole('gridcell', { name: 'IMG_0001.raw' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Metadata' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Select all/ })).not.toBeInTheDocument();
    count();
    expect(await screen.findByRole('region', { name: 'Metadata' })).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Select all' })).toBeInTheDocument();
  });

  test('many folders: a filter, the metadata still in view', async () => {
    const folders = Array.from({ length: 40 }, (_, i) => ({ folder: `/data/captures/night/drive_${String(i).padStart(3, '0')}`, name: `drive_${String(i).padStart(3, '0')}`, count: 3 }));
    stubApi({ 'GET /api/v1/inputs?': inputs_answer(inputs, { folders }), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    const nav = await screen.findByRole('navigation', { name: 'Folders' });
    await within(nav).findByTitle('Show the inputs in /data/captures/night/drive_039');
    fireEvent.change(within(nav).getByRole('searchbox', { name: 'Filter the folders' }), { target: { value: '_01' } });
    expect(within(nav).getAllByTitle(/Show the inputs in .*drive_/)).toHaveLength(10);
    expect(screen.getByRole('region', { name: 'Metadata' })).toBeInTheDocument();
  });

  test('select inputs, then save them as a collection', async () => {
    const calls = stubApi({
      'GET /api/v1/inputs?': inputs_answer(),
      'GET /api/v1/collections': { collections: [] },
      'POST /api/v1/collections': () => [201, collection({ id: 9, name: 'night/hard', latest_version: 1 })],
    });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    fireEvent.click(await screen.findByRole('gridcell', { name: 'IMG_0001.raw' }));
    fireEvent.click(screen.getByRole('gridcell', { name: 'IMG_0003.raw' }), { shiftKey: true });
    const bar = screen.getByRole('region', { name: 'Selection' });
    expect(within(bar).getByText('3 inputs selected')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('gridcell', { name: 'IMG_0002.raw' }), { ctrlKey: true });
    expect(within(bar).getByText('2 inputs selected')).toBeInTheDocument();

    fireEvent.click(within(bar).getByRole('button', { name: 'Save as collection' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('p:')).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText('Collection name'), { target: { value: ' night / hard ' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save collection' }));
    await waitFor(() => expect(calls.some(c => c.method === 'POST')).toBe(true));
    // personal by default, like milestones
    expect(calls.find(c => c.method === 'POST').body).toEqual({ project: 'p', name: 'night/hard', inputs: [1, 3], notes: 'From Inputs, picked by hand: hiding inputs whose runs were deleted — 2 inputs', shared: false });
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Selection' })).not.toBeInTheDocument());
  });

  test('developers share a collection with the project when they save it, others make personal ones', async () => {
    const calls = stubApi({
      'GET /api/v1/inputs?': inputs_answer(),
      'GET /api/v1/collections': { collections: [], can_create: true, can_share: true },
      'POST /api/v1/collections': () => [201, collection({ id: 9, name: 'night/hard', latest_version: 1, shared: true })],
    });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    fireEvent.click(await screen.findByRole('gridcell', { name: 'IMG_0001.raw' }));
    fireEvent.click(within(screen.getByRole('region', { name: 'Selection' })).getByRole('button', { name: 'Save as collection' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Collection name'), { target: { value: 'night/hard' } });
    fireEvent.click(within(dialog).getByRole('radio', { name: 'Everyone on the project' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save collection' }));
    await waitFor(() => expect(calls.find(c => c.method === 'POST')?.body?.shared).toBe(true));
  });

  test('users who can\'t create collections (signed out) see why', async () => {
    stubApi({ 'GET /api/v1/inputs?': inputs_answer(), 'GET /api/v1/collections': { collections: [], can_create: false } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    fireEvent.click(await screen.findByRole('gridcell', { name: 'IMG_0001.raw' }));
    const bar = screen.getByRole('region', { name: 'Selection' });
    await waitFor(() => expect(within(bar).getByRole('button', { name: 'Save as collection' })).toHaveAttribute('aria-disabled', 'true'));
    expect(within(bar).getByRole('button', { name: 'Add to collection…' })).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(within(bar).getByRole('button', { name: 'Save as collection' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.mouseEnter(within(bar).getByRole('button', { name: 'Save as collection' }));
    expect(await screen.findByText(/Sign in to save collections/)).toBeInTheDocument();
    // copying paths needs nothing: their full path
    fireEvent.click(within(bar).getByRole('button', { name: 'Copy path' }));
    expect(copyWithToast).toHaveBeenCalledWith('/data/captures/night/street/IMG_0001.raw', { what: 'the path' });
  });

  test('the keyboard: arrows, shift, space, Enter opens the viewer, Escape closes it', async () => {
    stubApi({ 'GET /api/v1/inputs?': inputs_answer(), 'GET /api/v1/inputs/2': { ...input(2), runs: [] }, 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    const first = await screen.findByRole('gridcell', { name: 'IMG_0001.raw' });
    const grid = screen.getByRole('grid');
    fireEvent.click(first);
    fireEvent.keyDown(grid, { key: 'ArrowRight', shiftKey: true });
    expect(screen.getByText('2 inputs selected')).toBeInTheDocument();
    fireEvent.keyDown(grid, { key: ' ' });
    expect(screen.getByText('1 input selected')).toBeInTheDocument();
    fireEvent.keyDown(grid, { key: 'Enter' });
    await waitFor(() => expect(query_of().input).toBe('night/street/IMG_0002.raw'));
    const viewer = await screen.findByRole('dialog', { name: 'IMG_0002.raw, 2 of 6' });
    expect(viewer).toBeInTheDocument();
    fireEvent.keyDown(window, { key: 'ArrowRight' });
    await waitFor(() => expect(query_of().input).toBe('night/street/IMG_0003.raw'));
    fireEvent.click(screen.getByRole('button', { name: 'Close the viewer' }));
    await waitFor(() => expect(query_of().input).toBeUndefined());
  });

  test('says when nothing matches, and how to see more', async () => {
    stubApi({ 'GET /api/v1/inputs?': inputs_answer([]), 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs?q=nothing', <InputsPage/>);
    expect(await screen.findByText('No inputs match')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show inputs whose runs were deleted' }));
    await waitFor(() => expect(query_of().live).toBe('0'));
    fireEvent.click(await screen.findByRole('button', { name: 'Clear the filters' }));
    await waitFor(() => expect(query_of().q).toBeUndefined());
  });

  test('errors say what happened', async () => {
    stubApi({ 'GET /api/v1/inputs?': () => [500, { error: 'The database is down' }], 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <InputsPage/>);
    expect(await screen.findByText('The database is down')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });
});


describe('the save dialog', () => {
  test('a name that exists: open it, or add the inputs to it', async () => {
    const existing = collection({ id: 4, name: 'night/hard', latest_version: 2 });
    const calls = stubApi({
      'POST /api/v1/collections/4/versions': () => [201, { ...existing, latest_version: 3 }],
      'POST /api/v1/collections': () => [409, { error: 'name_taken', id: 4 }],
      'GET /api/v1/collections/4/inputs': { inputs: [input(1)], total: 1 },
      'GET /api/v1/collections': { collections: [existing] },
    });
    const onClose = vi.fn();
    renderAt('inputs', '/p/inputs', <SaveCollectionDialog project="p" inputs={[input(1), input(2)]} isOpen onClose={onClose}/>);
    expect([...document.querySelectorAll('.qa-strip-thumb img')].map(img => img.getAttribute('src'))).toEqual(['/api/v1/inputs/1/thumbnail?project=p', '/api/v1/inputs/2/thumbnail?project=p']);
    fireEvent.change(screen.getByLabelText('Collection name'), { target: { value: 'night/hard' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save collection' }));
    expect(await screen.findByText('night / hard already exists')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open it' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add the 2 inputs to it' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(calls.find(c => c.url === '/api/v1/collections/4/versions').body).toEqual({ inputs: [1, 2], base_version: 2, notes: 'Added 1 input' });
  });

  test('adding says how many are already in the collection', async () => {
    const target = collection({ id: 4, name: 'night/hard', latest_version: 2, size: 2 });
    const calls = stubApi({
      'POST /api/v1/collections/4/versions': () => [201, { ...target, latest_version: 3 }],
      'GET /api/v1/collections/4/inputs': { inputs: [input(1), input(2)], total: 2 },
      'GET /api/v1/collections/4': target,
      'GET /api/v1/collections': { collections: [target] },
    });
    const onClose = vi.fn();
    // ids without every Input loaded: after "Select all matching"
    renderAt('inputs', '/p/inputs', <AddToCollectionDialog project="p" ids={[1, 2, 3, 4]} inputs={[input(1)]} notes='From Inputs: folder night — 4 inputs' isOpen onClose={onClose} initial={4}/>);
    expect(await screen.findByText(/2 already in it, 2 will be added/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save version 3' }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    // the notes say how many were added, then where they came from
    expect(calls.find(c => c.url === '/api/v1/collections/4/versions').body).toEqual({ inputs: [1, 2, 3, 4], base_version: 2, notes: 'Added 2 inputs. From Inputs: folder night — 4 inputs' });
    const open = vi.mocked(toaster.show).mock.calls.at(-1)[0].action;
    expect(open.text).toBe('Open collection');
    // a link to it, and a plain click navigates in the app
    expect(open.href).toMatch(/^\/p\/collections\/\w+$/);
    const push = vi.spyOn(history, 'push').mockImplementation(() => {});
    const click = { button: 0, preventDefault: vi.fn() };
    open.onClick(click);
    expect(click.preventDefault).toHaveBeenCalled();
    expect(push).toHaveBeenCalledWith(open.href);
    push.mockRestore();
  });

  test('adding inputs that are all in it already: nothing to save', async () => {
    const target = collection({ id: 4, name: 'night/hard', latest_version: 2, size: 2 });
    stubApi({ 'GET /api/v1/collections/4/inputs': { inputs: [input(1), input(2)], total: 2 }, 'GET /api/v1/collections': { collections: [target] } });
    renderAt('inputs', '/p/inputs', <AddToCollectionDialog project="p" ids={[2, 1]} isOpen onClose={() => {}} initial={4}/>);
    expect(await screen.findByText(/All 2 are already in it/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save version 3' })).toBeDisabled();
  });

  test("names the server wouldn't take are explained before saving", async () => {
    const calls = stubApi({ 'GET /api/v1/collections': { collections: [] } });
    renderAt('inputs', '/p/inputs', <SaveCollectionDialog project="p" inputs={[input(1)]} isOpen onClose={() => {}}/>);
    fireEvent.change(screen.getByLabelText('Collection name'), { target: { value: 'what?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save collection' }));
    expect(await screen.findByText(/not “\?”/)).toBeInTheDocument();
    expect(calls.some(c => c.method === 'POST')).toBe(false);
  });
});


const versions = [
  { version: 2, created_by: { user_name: 'bob', full_name: 'Bob B' }, created_at: '2026-11-02T10:00:00Z', notes: 'Removed blurry ones', size: 3 },
  { version: 1, created_by: { user_name: 'alice', full_name: 'Alice A' }, created_at: '2026-11-01T10:00:00Z', notes: '', size: 4 },
];
const collection_answer = (fields = {}) => ({ ...collection(), version: versions[0], versions, ...fields });

describe('a collection', () => {
  test('says how many of its inputs have a missing file', async () => {
    stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: [inputs[0], input(2, { file_missing_since: '2026-11-30T10:00:00Z' })], total: 2, missing: 1 },
      'GET /api/v1/collections/7': collection_answer(),
      'GET /api/v1/collections': { collections: [collection()] },
    });
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    expect(await screen.findByText('1 input of this version has a missing file')).toBeInTheDocument();
    const tile = await screen.findByRole('gridcell', { name: 'IMG_0002.raw' });
    expect(within(tile).getByText('file missing')).toBeInTheDocument();
    expect(within(screen.getByRole('gridcell', { name: 'IMG_0001.raw' })).queryByText('file missing')).toBeNull();
  });

  test('its header, versions, inputs, and how to use it', async () => {
    stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: inputs.slice(0, 3), total: 3 },
      'GET /api/v1/collections/7': collection_answer(),
      'GET /api/v1/collections': { collections: [collection()] },
    });
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    expect(await screen.findByRole('heading', { name: /^night ?\/ ?hard-cases$/ })).toBeInTheDocument();
    // back to the Collections, not the Inputs: they're two pages
    const breadcrumb = screen.getByRole('navigation', { name: 'Breadcrumb' });
    expect(within(breadcrumb).getByRole('link', { name: /Collections/ })).toHaveAttribute('href', '/p/collections');
    expect(within(breadcrumb).queryByRole('link', { name: /Inputs/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Version 2, the latest: pick another' })).toBeInTheDocument();
    expect(screen.getByText('Hard night scenes')).toBeInTheDocument();
    const tile = await screen.findByRole('gridcell', { name: 'IMG_0003.raw' });
    expect(tile.querySelector('img')).toHaveAttribute('src', '/api/v1/inputs/3/thumbnail?project=p');
    expect(screen.getByText('Removed blurry ones')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /Python/ }));
    await waitFor(() => expect(query_of().tab).toBe('python'));
    expect(screen.getByLabelText('Python', { selector: 'pre' })).toHaveTextContent('collections.get("night/hard-cases@2")');
    expect(screen.getByLabelText('Python', { selector: 'pre' })).toHaveTextContent('for item in collection:');
    expect(screen.getByLabelText('Python', { selector: 'pre' })).toHaveTextContent('item.absolute_path');
    fireEvent.click(screen.getByRole('radio', { name: /The latest/ }));
    expect(screen.getByLabelText('Python', { selector: 'pre' })).toHaveTextContent('collections.get("night/hard-cases")');

    fireEvent.click(screen.getByRole('tab', { name: /Batch file/ }));
    expect(screen.getByLabelText('qa/batches.yaml')).toHaveTextContent('collections: - night/hard-cases@2');
    fireEvent.click(screen.getByRole('button', { name: 'Copy the YAML' }));
    expect(copyWithToast).toHaveBeenCalledWith(expect.stringContaining('  collections:\n    - night/hard-cases@2'), { what: 'the YAML' });
  });

  test('favorite', async () => {
    let favorite = false;
    const calls = stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: [], total: 0 },
      'GET /api/v1/collections/7': () => [200, collection_answer({ favorite })],
      'GET /api/v1/collections': () => [200, { collections: [collection({ favorite })] }],
      'PUT /api/v1/collections/7/favorite': () => { favorite = true; return [200, { id: 7, favorite }]; },
    });
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Add to favorites' }));
    expect(await screen.findByRole('button', { name: 'Favorite' })).toHaveAttribute('aria-pressed', 'true');
    expect(calls.find(c => c.method === 'PUT').url).toBe('/api/v1/collections/7/favorite?project=p');
    expect(screen.getByText('This version has no inputs')).toBeInTheDocument();
  });

  test('archiving shows at once, with an Undo; it goes back if the server refuses', async () => {
    let archived = false;
    let refuses = false;
    let answer;
    const calls = stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: [], total: 0 },
      'GET /api/v1/collections/7': () => [200, collection_answer({ archived })],
      'GET /api/v1/collections': () => [200, { collections: [collection({ archived })] }],
      'PATCH /api/v1/collections/7': (url, init) => {
        if (refuses) return [403, { error: 'Developers only' }];
        archived = JSON.parse(init.body).archived;
        return [200, collection_answer({ archived })];
      },
    });
    const send = fetch.getMockImplementation();
    fetch.mockImplementation(async (url, init) => {
      if (init?.method === 'PATCH') await new Promise(resolve => { answer = resolve; });
      return send(url, init);
    });
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    const archive = async () => {
      fireEvent.click(await screen.findByRole('button', { name: 'More actions' }));
      fireEvent.click(await screen.findByRole('menuitem', { name: 'Archive' }));
      expect(await screen.findByText(/Archived: it's hidden from lists/)).toBeInTheDocument();
    };
    await archive();
    expect(toaster.show).not.toHaveBeenCalled();
    await act(async () => answer());
    await waitFor(() => expect(toaster.show).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining('Archived night / hard-cases') })));
    const { action } = vi.mocked(toaster.show).mock.lastCall[0];
    expect(action.text).toBe('Undo');
    await act(async () => { action.onClick(); });
    await waitFor(() => expect(screen.queryByText(/Archived: it's hidden from lists/)).toBeNull());
    await act(async () => answer());
    expect(calls.filter(c => c.method === 'PATCH').map(c => c.body)).toEqual([{ archived: true }, { archived: false }]);
    await waitFor(() => expect(toaster.show).toHaveBeenLastCalledWith(expect.objectContaining({ message: 'Unarchived night / hard-cases', action: undefined })));

    refuses = true;
    await archive();
    await act(async () => answer());
    await waitFor(() => expect(screen.queryByText(/Archived: it's hidden from lists/)).toBeNull());
    expect(toaster.show).toHaveBeenLastCalledWith(expect.objectContaining({ message: 'Could not archive the collection: Developers only' }));
  });

  test('pins show at once: two quick ones, the first refused', async () => {
    const groups = [{ id: 11, name: 'optics' }, { id: 12, name: 'isp' }];
    let pinned_for = [];
    const answers = {};
    stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: [], total: 0 },
      'GET /api/v1/collections/7': () => [200, collection_answer({ pinned_for })],
      'GET /api/v1/collections': () => [200, { collections: [collection({ pinned_for })], my_groups: groups }],
    });
    const send = fetch.getMockImplementation();
    fetch.mockImplementation((url, init) => init?.method === 'PUT'
      ? new Promise(resolve => { answers[JSON.parse(init.body).group] = (status, body) => resolve(new Response(JSON.stringify(body), { status })); })
      : send(url, init));
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    const pin = async name => {
      if (!screen.queryByRole('menuitem', { name })) fireEvent.click(await screen.findByRole('button', { name: 'Pin' }));
      fireEvent.click(await screen.findByRole('menuitem', { name }));
    };
    const meta = () => document.querySelector('.qa-meta');
    await pin('optics');
    await waitFor(() => expect(meta()).toHaveTextContent('optics'));
    await pin('isp');
    await waitFor(() => expect(meta()).toHaveTextContent('isp'));
    await act(async () => answers[11](403, { error: 'Not in this group' }));
    await waitFor(() => expect(meta()).not.toHaveTextContent('optics'));
    expect(meta()).toHaveTextContent('isp');
    pinned_for = [groups[1]];
    await act(async () => answers[12](200, collection_answer({ pinned_for })));
    await waitFor(() => expect(toaster.show).toHaveBeenLastCalledWith(expect.objectContaining({ message: 'Pinned night / hard-cases for isp' })));
    expect(meta()).toHaveTextContent('isp');
  });

  test('a personal collection: no pins, its creator shares it', async () => {
    let shared = false;
    const calls = stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: [], total: 0 },
      'GET /api/v1/collections/7': () => [200, collection_answer({ shared, mine: true })],
      'GET /api/v1/collections': () => [200, { collections: [collection({ shared, mine: true })] }],
      'PATCH /api/v1/collections/7': () => { shared = true; return [200, collection_answer({ shared, mine: true })]; },
    });
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    expect(await screen.findByText('personal')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Pin' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Share with the project' }));
    await waitFor(() => expect(calls.find(c => c.method === 'PATCH')?.body).toEqual({ shared: true }));
    await waitFor(() => expect(screen.queryByText('personal')).not.toBeInTheDocument());
  });

  test("pinning for everyone follows the collection's project, not the viewed one", async () => {
    // an ancestor's collection seen from p, whose owners can pin for everyone in p but not in the ancestor
    stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: [], total: 0 },
      'GET /api/v1/collections/7': collection_answer({ project: 'group', inherited: true, can_pin_everyone: false }),
      'GET /api/v1/collections': { collections: [collection()], can_pin_everyone: true, my_groups: [] },
    });
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Pin' }));
    const everyone_item = await screen.findByRole('menuitem', { name: /Everyone on the project/ });
    expect(everyone_item).toHaveAttribute('aria-disabled', 'true');
  });

  test('edit: remove inputs, save the next version; someone saved meanwhile: save anyway', async () => {
    let attempts = 0;
    const calls = stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: inputs.slice(0, 3), total: 3 },
      'POST /api/v1/collections/7/versions': () => ++attempts === 1
        ? [409, { error: 'stale_version', base_version: 2, latest_version: 3 }]
        : [201, collection_answer({ latest_version: 4 })],
      'GET /api/v1/collections/7': collection_answer(),
      'GET /api/v1/collections': { collections: [collection()] },
    });
    renderAt('collection', '/p/collections/7', <CollectionPage/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    fireEvent.click(await screen.findByRole('gridcell', { name: 'IMG_0002.raw' }));
    const bar = screen.getByRole('region', { name: 'Editing' });
    fireEvent.click(within(bar).getByRole('button', { name: 'Remove 1' }));
    expect(screen.getByRole('gridcell', { name: 'IMG_0002.raw, removed' })).toBeInTheDocument();
    fireEvent.change(within(bar).getByLabelText('Notes for the new version'), { target: { value: 'Too dark' } });
    fireEvent.click(within(bar).getByRole('button', { name: 'Save version 3' }));

    expect(await screen.findByText(/Someone saved @3/)).toBeInTheDocument();
    expect(calls.find(c => c.method === 'POST').body).toEqual({ inputs: [1, 3], base_version: 2, notes: 'Too dark' });
    fireEvent.click(screen.getByRole('button', { name: 'Save anyway, as @4' }));
    await waitFor(() => expect(attempts).toBe(2));
    expect(calls.filter(c => c.method === 'POST')[1].body).toEqual({ inputs: [1, 3], base_version: 3, notes: 'Too dark' });
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Editing' })).not.toBeInTheDocument());
  });

  test("an older version, and collections that don't exist", async () => {
    stubApi({
      'GET /api/v1/collections/7/inputs': { inputs: inputs.slice(0, 4), total: 4 },
      'GET /api/v1/collections/7': collection_answer({ version: versions[1] }),
      'GET /api/v1/collections/8': () => [404, { error: 'not found' }],
      'GET /api/v1/collections': { collections: [] },
    });
    const { unmount } = renderAt('collection', '/p/collections/7?version=1', <CollectionPage/>);
    expect(await screen.findByText(/You're looking at/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Version 1: pick another' })).toBeInTheDocument();
    unmount();
    renderAt('collection', '/p/collections/8', <CollectionPage/>);
    expect(await screen.findByText('Could not find the collection')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'All collections' })).toHaveAttribute('href', '/p/collections');
  });
});


describe('the Collections page', () => {
  const list = [
    collection({ id: 1, name: 'night/b', description: 'Blurry nights', size: 1, updated_by: { id: 2, user_name: 'bob', full_name: 'Bob B' } }),
    collection({ id: 2, name: 'night/a', favorite: true }),
    collection({ id: 3, name: 'ci/regression', pinned_for: [{ id: 5, name: 'af-team' }], pinned: true }),
    collection({ id: 4, name: 'calib', project: 'parent', inherited: true, ref: 'parent:calib' }),
  ];

  test('regions of inputs are not called inputs', async () => {
    stubApi({ 'GET /api/v1/collections': { collections: [collection({ size: 2, regions: 2, region_inputs: 1 })] } });
    renderAt('collections', '/p/collections', <CollectionsPage/>);
    expect(await screen.findByText(/2 regions of 1 input/)).toBeInTheDocument();
  });

  test('pinned and favorites first, then by group like milestones, and the parent projects\' marked', async () => {
    const calls = stubApi({ 'GET /api/v1/collections': { collections: list }, 'PUT /api/v1/collections/1/favorite': { id: 1, favorite: true } });
    renderAt('collections', '/p/collections', <CollectionsPage/>);
    // the loading skeleton has the same heading: wait for the list
    const pinned = await screen.findByRole('region', { name: 'Pinned' });
    expect(screen.getByRole('heading', { name: 'Collections' })).toBeInTheDocument();
    expect(within(pinned).getByRole('link', { name: 'ci / regression' })).toHaveAttribute('href', '/p/collections/3');
    expect(within(pinned).getByText(/pinned for af-team/)).toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Favorites' })).getByRole('link', { name: 'night / a' })).toBeInTheDocument();
    // grouped by name prefix: "night" holds a and b
    const all = screen.getByRole('region', { name: 'All of p' });
    const night = within(all).getByRole('button', { name: /^night/ });
    expect(night).toHaveAttribute('aria-expanded', 'true');
    const b = within(all).getByRole('link', { name: 'b' });
    expect(b).toHaveAttribute('href', '/p/collections/1');
    // name, description, size, latest version, updated by and when
    const row = b.closest('li');
    expect(row).toHaveTextContent('Blurry nights');
    expect(row).toHaveTextContent('@2 · 1 input');
    expect(row).toHaveTextContent('updated by Bob B');
    // folding a group
    fireEvent.click(night);
    expect(within(all).queryByRole('link', { name: 'b' })).toBeNull();
    fireEvent.click(night);
    // the parent's: listed apart, and marked
    const parent = screen.getByRole('region', { name: 'From parent' });
    expect(within(parent).getByRole('link', { name: 'calib' })).toBeInTheDocument();
    expect(within(parent).getByText('from parent')).toBeInTheDocument();
    // favorites
    fireEvent.click(within(all).getByRole('button', { name: 'Add night / b to favorites' }));
    await waitFor(() => expect(calls.some(c => c.method === 'PUT' && c.url.includes('/collections/1/favorite'))).toBe(true));
  });

  test('search, archived, and how to make a new one', async () => {
    const calls = stubApi({
      'GET /api/v1/collections': url => [200, { collections: url.includes('archived=1') ? [...list, collection({ id: 9, name: 'old', archived: true })] : list }],
    });
    renderAt('collections', '/p/collections', <CollectionsPage/>);
    const search = await screen.findByRole('searchbox', { name: 'Search collections' });
    fireEvent.change(search, { target: { value: 'blurry' } });
    // searching opens the groups
    expect(screen.getByRole('link', { name: 'b' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'calib' })).toBeNull();
    fireEvent.change(search, { target: { value: 'nothing like it' } });
    expect(screen.getByText('No collection matches')).toBeInTheDocument();
    fireEvent.change(search, { target: { value: '' } });

    expect(screen.queryByRole('link', { name: 'old' })).toBeNull();
    fireEvent.click(screen.getByRole('switch', { name: 'Show archived' }));
    expect(await screen.findByRole('link', { name: 'old' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'old' }).closest('li')).toHaveTextContent('archived');
    expect(calls.some(c => c.url.includes('archived=1'))).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: 'New collection' }));
    const help = screen.getByRole('region', { name: 'New collection' });
    expect(help).toHaveTextContent('select inputs, then Save as collection');
    expect(within(help).getByRole('link', { name: /Select inputs/ })).toHaveAttribute('href', '/p/inputs');
  });

  test('none yet: what they are for, and the parent projects\' they can use', async () => {
    stubApi({ 'GET /api/v1/collections': { collections: [list[3]] } });
    renderAt('collections', '/p/collections', <CollectionsPage/>);
    expect(await screen.findByRole('heading', { name: 'No collections in p yet' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Browse inputs/ })).toHaveAttribute('href', '/p/inputs');
    expect(screen.getByRole('link', { name: 'parent:calib' })).toHaveAttribute('href', '/p/collections/4');
    // the batch file's syntax
    expect(screen.getByText(code(/collections:\s+- night\/hard-cases@1/))).toBeInTheDocument();
  });
});


describe('the collections panel', () => {
  test('pinned, favorites, then by group; favorites toggle', async () => {
    const list = [
      collection({ id: 1, name: 'night/b' }),
      collection({ id: 2, name: 'night/a', favorite: true }),
      collection({ id: 3, name: 'ci/regression', pinned_for: [{ id: 5, name: 'af-team' }], pinned: true }),
      collection({ id: 4, name: 'calib', project: 'parent', inherited: true, ref: 'parent:calib' }),
    ];
    const calls = stubApi({ 'GET /api/v1/collections': { collections: list }, 'DELETE /api/v1/collections/2/favorite': { id: 2, favorite: false } });
    renderAt('inputs', '/p/inputs', <CollectionsPanel project="p"/>);
    const panel = await screen.findByRole('menu', { name: 'Collections' });
    expect(await within(panel).findByText('Pinned')).toBeInTheDocument();
    expect(within(panel).getByText('ci / regression')).toBeInTheDocument();
    expect(within(panel).getByText('Favorites')).toBeInTheDocument();
    expect(within(panel).getByText('From parent')).toBeInTheDocument();
    expect(within(panel).getByText('night')).toBeInTheDocument();
    fireEvent.click(within(panel).getAllByRole('button', { name: 'Remove night / a from favorites' })[0]);
    await waitFor(() => expect(calls.some(c => c.method === 'DELETE')).toBe(true));
  });

  test('none yet: what they are, nothing about archived ones or other pages', async () => {
    stubApi({ 'GET /api/v1/collections': { collections: [], archived_count: 0 } });
    renderAt('inputs', '/p/inputs', <CollectionsPanel project="p" on_inputs_page/>);
    expect(await screen.findByText(/No collections yet/)).toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    expect(screen.queryByText(/archived/)).not.toBeInTheDocument();
    expect(screen.queryByText('Browse the inputs')).not.toBeInTheDocument();
    expect(screen.queryByText('All the collections')).not.toBeInTheDocument();
  });

  test('only archived ones: where they are', async () => {
    stubApi({ 'GET /api/v1/collections': { collections: [], archived_count: 2 } });
    renderAt('inputs', '/p/inputs', <CollectionsPanel project="p"/>);
    expect(await screen.findByText(/2 archived, on the Collections page/)).toBeInTheDocument();
    expect(screen.getByText('All the collections')).toBeInTheDocument();
    expect(screen.getByText('Browse the inputs')).toBeInTheDocument();
  });
});

describe('thumbnails', () => {
  const answer = (status, body) => vi.fn(async () => ({ ok: status < 300, status, json: async () => body }));
  test('try again when the server is busy or it worked, else say why', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch');
    fetch.mockImplementation(answer(503, {}));
    expect(await thumbnail_retry('/t', 0)).toEqual({ retry: true });
    fetch.mockImplementation(answer(200, {}));
    expect(await thumbnail_retry('/t', 0)).toEqual({ retry: true });
    fetch.mockImplementation(answer(403, { reason: 'not-listable', detail: 'no_data_folder', error: 'No data folder contains this file' }));
    expect(await thumbnail_retry('/t', 0)).toEqual({ retry: false, reason: 'not-listable', detail: 'no_data_folder', error: 'No data folder contains this file', status: 403 });
    fetch.mockImplementation(answer(404, { reason: 'no_thumbnail' }));
    expect(await thumbnail_retry('/t', 0)).toEqual({ retry: false, reason: 'no_thumbnail', detail: null, error: null, status: 404 });
    // not JSON: a proxy's page, an older server
    fetch.mockImplementation(vi.fn(async () => ({ ok: false, status: 404, json: async () => { throw new SyntaxError('not JSON'); } })));
    expect(await thumbnail_retry('/t', 0)).toEqual({ retry: false, reason: 'unknown', detail: null, error: null, status: 404 });
    expect(await thumbnail_retry('/t', 4)).toEqual({ retry: false, reason: 'busy' });
    fetch.mockRestore();
  });

  test('the placeholder says why there is no preview', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(answer(403, { reason: 'not-listable' }));
    const { container } = renderWithProviders(<Thumbnail project="p/sub" input={input(1)}/>);
    expect(container.querySelector('img')).toHaveAttribute('src', '/api/v1/inputs/1/thumbnail?project=p%2Fsub');
    fireEvent.error(container.querySelector('img'));
    expect(await screen.findByText('Folder not readable')).toHaveAttribute('title', expect.stringContaining('Data folders'));
    expect(fetch).toHaveBeenCalledWith('/api/v1/inputs/1/thumbnail?project=p%2Fsub', expect.anything());
    fetch.mockRestore();
  });

  test('inputs the viewer opens without a picture say what they are', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => /inputs\/1\//.test(url)
      ? { ok: false, status: 404, json: async () => ({ reason: 'no_thumbnail' }) }
      : { ok: false, status: 404, json: async () => ({ reason: 'no_thumbnail', is_folder: true }) });
    const first = renderWithProviders(<Thumbnail project="p" input={input(1, { path: 'calls/0001.wav' })}/>);
    fireEvent.error(first.container.querySelector('img'));
    expect(await screen.findByText('Audio · .wav')).toHaveAttribute('data-kind', 'audio');
    first.unmount();
    const second = renderWithProviders(<Thumbnail project="p" input={input(2, { path: 'slices/indoor' })}/>);
    fireEvent.error(second.container.querySelector('img'));
    expect(await screen.findByText('Folder')).toHaveAttribute('title', expect.stringContaining('its files'));
    fetch.mockRestore();
  });

  test('a decoder that failed, and a folder not on the server, are not "no preview for this format"', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => /inputs\/1\//.test(url)
      ? { ok: false, status: 422, json: async () => ({ reason: 'thumbnail_failed', decoder: 'raw', error: 'The thumbnail decoder `raw` failed on this file (out of memory).' }) }
      : { ok: false, status: 404, json: async () => ({ reason: 'unreachable', folder: '/home/bob', error: 'The server doesn’t see /home/bob.' }) });
    const first = renderWithProviders(<Thumbnail project="p" input={input(1)}/>);
    fireEvent.error(first.container.querySelector('img'));
    expect(await screen.findByText('Preview failed')).toHaveAttribute('title', expect.stringContaining('out of memory'));
    expect(screen.queryByText(/No preview for/)).not.toBeInTheDocument();
    first.unmount();
    const second = renderWithProviders(<Thumbnail project="p" input={input(2)}/>);
    fireEvent.error(second.container.querySelector('img'));
    expect(await screen.findByText('Not on the server')).toHaveAttribute('title', expect.stringContaining('/home/bob'));
    fetch.mockRestore();
  });

  test('three crops of an input say which is which: their labels, else their size', async () => {
    const crop = (x, annotation) => ({ ...input(1), image_width: 100, image_height: 100, region: { x, y: 0, w: 10, h: 20, ...(annotation && { annotation: { id: `box${x}`, ...annotation } }) } });
    const items = [crop(0, { labels: ['flat-dark', 'sky'], set: 'noise/flat', version: 1 }), crop(20, { labels: [], version: 1 }), crop(40)];
    renderWithProviders(<HistoryRouter history={history}><InputGrid project="p" count={3} item_at={i => items[i]} badge={crop_badge}/></HistoryRouter>, { user: alice });
    const tiles = await screen.findAllByRole('gridcell');
    expect(tiles.map(tile => tile.getAttribute('aria-label'))).toEqual(['IMG_0001.raw · flat-dark, sky', 'IMG_0001.raw · 10×20 at (20, 0)', 'IMG_0001.raw · 10×20 at (40, 0)']);
    expect(within(tiles[0]).getByText('flat-dark, sky')).toBeInTheDocument();
    expect(within(tiles[1]).getByText('10×20')).toBeInTheDocument();
    expect(within(tiles[2]).getByText('10×20')).toBeInTheDocument();
  });

  test('above the grid: why thumbnails fail, an example, and what admins do', async () => {
    const error = 'QA-Board reads only its storage and the data folders admins add, and this server requires QABOARD_DATA_ROOTS for data folders, which isn\'t set.';
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => /inputs\/3\//.test(url)
      ? { ok: false, status: 404, json: async () => ({ reason: 'no_thumbnail' }) }
      : { ok: false, status: 403, json: async () => ({ reason: 'not-listable', detail: 'data_roots_unset', error }) });
    const items = [input(1), input(2), input(3)];
    const { container } = renderWithProviders(<HistoryRouter history={history}><InputGrid project="p" count={3} item_at={i => items[i]}/></HistoryRouter>, { user: { ...alice, is_admin: true } });
    // the notice is the grid's sibling, fed by its tiles
    await waitFor(() => expect(container.querySelectorAll('img').length).toBeGreaterThan(0));
    container.querySelectorAll('img').forEach(img => fireEvent.error(img));
    const notice = await screen.findByRole('status');
    expect(within(notice).getByText('Thumbnails can’t be shown')).toBeInTheDocument();
    expect(within(notice).getByText(error)).toBeInTheDocument();
    // the format without a decoder is the tile's business, not the server's setup
    expect(await within(notice).findByText(/2 thumbnails so far/)).toBeInTheDocument();
    expect(within(notice).getByText('/data/captures/night/street/IMG_0001.raw')).toBeInTheDocument();
    expect(within(notice).getByRole('link', { name: 'Open the data folders' })).toHaveAttribute('href', '/admin/storage/locations');
    fireEvent.click(within(notice).getByRole('button', { name: 'Hide this message' }));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    fetch.mockRestore();
  });

  test('the notice: the server\'s setup is for admins, files not found for everyone, folders not on the server for nobody', () => {
    const problems = new Map([
      [1, { input: input(1), problem: { reason: 'not-listable', detail: 'no_data_folder', error: 'No data folder contains this file.' } }],
      [2, { input: input(2), problem: { reason: 'unknown', status: 404 } }],
      [3, { input: input(3), problem: { reason: 'thumbnail_failed', error: 'The thumbnail decoder `raw` failed on this file (out of memory).' } }],
      [4, { input: input(4), problem: { reason: 'unreachable', error: 'The server doesn’t see /home/bob.' } }],
    ]);
    const { unmount } = renderWithProviders(<HistoryRouter history={history}><ThumbnailNotice problems={problems}/></HistoryRouter>, { user: alice });
    // other people's files the server can't preview: not alice's problem, nor hers to fix
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    unmount();
    const with_missing = new Map([...problems, [5, { input: input(5), problem: { reason: 'missing_file' } }]]);
    const second = renderWithProviders(<HistoryRouter history={history}><ThumbnailNotice problems={with_missing} onCheckFiles={vi.fn()}/></HistoryRouter>, { user: alice });
    expect(within(screen.getByRole('status')).getByText(/1 thumbnail so far/)).toBeInTheDocument();
    expect(within(screen.getByRole('status')).getByRole('button', { name: 'Check files' })).toBeInTheDocument();
    second.unmount();
    // admins: the setup, and the decoders that fail (the unmounted folders are hidden from the list: no warning)
    renderWithProviders(<HistoryRouter history={history}><ThumbnailNotice problems={problems}/></HistoryRouter>, { user: { ...alice, is_admin: true } });
    const notice = screen.getByRole('status');
    expect(within(notice).getByText(/3 thumbnails so far/)).toBeInTheDocument();
    expect(within(notice).getByText(/HTTP 404 without saying why/)).toBeInTheDocument();
    expect(within(notice).getByText(/failed on this file \(out of memory\)/)).toBeInTheDocument();
    expect(within(notice).queryByText(/home\/bob/)).not.toBeInTheDocument();
  });

  test("where people don't open the server's folders, it doesn't read their inputs: runs send previews, no setup to fix", async () => {
    const cloud = { storage: { shared_folders: false, shared_paths: false } };
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(answer(403, { reason: 'not-listable', detail: 'no_data_folder', error: 'No data folder contains this file.' }));
    const { container, unmount } = renderWithProviders(<Thumbnail project="p" input={input(1)}/>, { siteConfig: cloud });
    fireEvent.error(container.querySelector('img'));
    expect(await screen.findByText('No preview')).toHaveAttribute('title', 'Runs send a preview when they use this input.');
    unmount();
    fetch.mockRestore();
    const problems = new Map([[1, { input: input(1), problem: { reason: 'not-listable', detail: 'no_data_folder' } }]]);
    renderWithProviders(<HistoryRouter history={history}><ThumbnailNotice problems={problems}/></HistoryRouter>, { user: { ...alice, is_admin: true }, siteConfig: cloud });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });
});


describe('the viewer', () => {
  // the viewers InputViewer loads when needed: on a busy machine their first import takes longer than findBy* waits
  beforeAll(() => Promise.all([import('../InputImage'), import('../../viewers/audio-viewer'), import('../../viewers/text')]), 60_000);

  test('previous and next, and the runs that used the input', async () => {
    stubApi({ 'GET /api/v1/inputs/1': { ...input(1), runs: [{ id: 11, project: 'p/sub', batch: 'nightly', commit: 'abcdef123456', branch: 'main', user: 'bob', origin: 'ci', created_date: '2026-11-01T10:00:00Z', deleted: false, is_failed: true }] } });
    const onIndexChange = vi.fn();
    const onClose = vi.fn();
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={3} item_at={i => inputs[i]} index={0} onIndexChange={onIndexChange} onClose={onClose}/>);
    expect(screen.getByRole('button', { name: 'Previous input' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Next input' }));
    expect(onIndexChange).toHaveBeenCalledWith(1);
    // a dialog over the viewer has its own keys
    const over = document.body.appendChild(document.createElement('div'));
    over.setAttribute('role', 'alertdialog');
    act(() => { fireEvent.keyDown(over, { key: 'ArrowRight' }); fireEvent.keyDown(over, { key: 'PageDown' }); });
    expect(onIndexChange).toHaveBeenCalledTimes(1);
    over.remove();
    act(() => { fireEvent.keyDown(document.body, { key: 'ArrowRight' }); });
    expect(onIndexChange).toHaveBeenCalledTimes(2);
    const run = await screen.findByRole('link', { name: /abcdef12/ });
    expect(run).toHaveAttribute('href', '/p/sub/commit/abcdef123456?batch=nightly&filter=night%2Fstreet%2FIMG_0001.raw');
    expect(within(run).getByText('failed')).toBeInTheDocument();
    // the input's file opens in a new tab: a link (AnchorButton), not a <button> with an href
    const file = screen.getByRole('button', { name: 'File' });
    expect(file.tagName).toBe('A');
    expect(file).toHaveAttribute('href', '/api/v1/inputs/1/file?project=p');
    expect(file).toHaveAttribute('target', '_blank');
  });

  test('find inputs that look like this one, on servers with smart search', async () => {
    stubApi({ 'GET /api/v1/inputs/1': { ...input(1), runs: [] } });
    const onFindSimilar = vi.fn();
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={3} item_at={i => inputs[i]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()} onFindSimilar={onFindSimilar}/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Find similar' }));
    expect(onFindSimilar).toHaveBeenCalledWith(inputs[0]);
  });

  test("no File where people don't open the server's folders: it doesn't read their inputs", async () => {
    stubApi({ 'GET /api/v1/inputs/1': { ...input(1), runs: [] } });
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={3} item_at={i => inputs[i]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()}/>,
      { siteConfig: { storage: { shared_folders: false, shared_paths: false } } });
    expect(await screen.findByRole('button', { name: 'Next input' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'File' })).not.toBeInTheDocument();
  });

  test('what uses the input: its collections, the batches that ran it, and its latest runs, said to be partial', async () => {
    const run = n => ({ id: n, project: 'p', batch: 'nightly', commit: `abcdef12345${n}`, branch: 'main', user: 'bob', origin: 'ci', created_date: '2026-11-01T10:00:00Z', deleted: false, is_failed: false, missed: n === 1 ? [{ reason: 'too dark' }] : null });
    stubApi({ 'GET /api/v1/inputs/1': {
      ...input(1), runs: [run(1), run(2)], runs_count: 1234, runs_limit: 50,
      batches: [{ batch: 'nightly', project: 'p', runs: 1200, last_run_at: '2026-11-01T10:00:00Z', commit: 'abcdef123451', branch: 'main' }, { batch: 'tune', project: 'p/sub', runs: 34, last_run_at: '2026-10-01T10:00:00Z', commit: 'fedcba', branch: 'dev' }],
      collections: [{ id: 7, name: 'night/hard', project: 'p', latest_version: 3, versions: 2, in_latest: true }, { id: 8, name: 'old', project: 'p', latest_version: 2, versions: 1, in_latest: false }],
    } });
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={3} item_at={i => ({ ...inputs[i], runs: 1234 })} index={0} onIndexChange={vi.fn()} onClose={vi.fn()}/>);
    // only the full path: no database + path
    const about = screen.getByRole('complementary', { name: 'About this input' });
    expect(within(about).queryByText('In runs')).not.toBeInTheDocument();
    expect(about).toHaveTextContent('/data/captures/night/street/IMG_0001.raw');
    expect(within(about).getByText('Recent runs')).toBeInTheDocument();
    expect(await within(about).findByText('The 2 latest of 1,234 runs.')).toBeInTheDocument();
    // the one that isn't good enough stands out, amber
    expect(within(about).getByTitle('Misses its targets: too dark')).toHaveTextContent('Missed');
    const batches = within(about).getByRole('list', { name: 'Batches that ran it' });
    expect(within(batches).getByRole('link', { name: /nightly.*1,200 runs/ })).toHaveAttribute('href', '/p/commit/abcdef123451?batch=nightly&filter=night%2Fstreet%2FIMG_0001.raw');
    expect(within(batches).getByRole('link', { name: /tune.*p\/sub.*34 runs/ })).toHaveAttribute('href', expect.stringContaining('/p/sub/commit/fedcba'));
    const collections = within(about).getByRole('list', { name: 'Collections that have it' });
    expect(within(collections).getByRole('link', { name: 'night / hard' })).toHaveAttribute('href', '/p/collections/7');
    expect(within(collections).getByRole('link', { name: /old.*older versions/ })).toBeInTheDocument();
  });

  test('an input opened by its link, not in the list: its runs are a list there', async () => {
    const alone = { ...input(1), runs: [{ id: 11, project: 'p', batch: 'nightly', commit: 'abcdef123456', branch: 'main', created_date: '2026-11-01T10:00:00Z' }], runs_count: 1 };
    stubApi({ 'GET /api/v1/inputs/1': alone });
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={1} item_at={() => alone} index={0} onIndexChange={vi.fn()} onClose={vi.fn()}/>);
    expect(runs_count(alone)).toBe(1);
    expect(runs_count(input(2))).toBe(3);
    expect(await screen.findByRole('link', { name: /abcdef12/ })).toBeInTheDocument();
    expect(screen.queryByText(/latest of/)).not.toBeInTheDocument();
  });

  test('what the input was made from, and what was made from it', async () => {
    const made = { ...input(9, { database: '/exports/alice/p/training', path: 'IMG_0001__gt.raw' }), runs: [],
      made_from: [
        { input: { id: 1, public_id: 'in1', database: '/data/captures', path: 'night/street/IMG_0001.raw', full_path: '/data/captures/night/street/IMG_0001.raw', name: 'IMG_0001.raw' },
          run: { id: 5, public_id: 'r5', project: 'p', commit: 'abcdef1234', batch: 'simulator', deleted: false },
          producer: { file: 'gt.raw', region: { name: 'face', crop: '1,2,3,4' } }, created_at: '2026-12-01T10:00:00Z' },
        { hidden: true, created_at: '2026-11-01T10:00:00Z' },
      ],
      used_to_make: { count: 0, inputs: [] } };
    stubApi({ 'GET /api/v1/inputs/9': made });
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={1} item_at={() => made} index={0} onIndexChange={vi.fn()} onClose={vi.fn()}/>);
    const from = await screen.findByRole('list', { name: 'Made from' });
    expect(within(from).getByRole('link', { name: /IMG_0001\.raw/ })).toHaveAttribute('href', '/p/inputs?input=night/street/IMG_0001.raw&in=/data/captures');
    const run = within(from).getByRole('link', { name: /abcdef12/ });
    expect(run).toHaveAttribute('href', expect.stringMatching(/^\/p\/commit\/abcdef1234\?batch=simulator/));
    expect(run).toHaveTextContent('its gt.raw · region face');
    expect(from).toHaveTextContent("1 run of projects you don't see");
    expect(screen.queryByRole('list', { name: 'Used to make' })).not.toBeInTheDocument();
  });

  test('what was made from an input', async () => {
    const source = { ...input(1), runs: [], made_from: [],
      used_to_make: { count: 7, inputs: [{ id: 9, public_id: 'in9', database: '/exports/x', path: 'a__gt.raw', full_path: '/exports/x/a__gt.raw', name: 'a__gt.raw' }] } };
    stubApi({ 'GET /api/v1/inputs/1': source });
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={1} item_at={() => source} index={0} onIndexChange={vi.fn()} onClose={vi.fn()}/>);
    const used = await screen.findByRole('list', { name: 'Used to make' });
    expect(within(used).getByRole('link', { name: 'a__gt.raw' })).toHaveAttribute('href', '/p/inputs?input=a__gt.raw&in=/exports/x');
    expect(screen.getByText(/The 1 latest of 7 inputs/)).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Made from' })).not.toBeInTheDocument();
  });

  test('a server busy making other thumbnails is asked again, and is not a format without a decoder', async () => {
    vi.useFakeTimers();
    try {
      stubApi({
        'GET /api/v1/inputs/1/thumbnail': () => [503, { reason: 'busy' }],
        'GET /api/v1/inputs/1': { ...input(1), runs: [] },
      });
      // <img>s only tell that they failed
      const asked = [];
      vi.stubGlobal('Image', class extends EventTarget {
        set src(url) {
          asked.push(url);
          queueMicrotask(() => this.dispatchEvent(new Event('error')));
        }
      });
      const wait = ms => act(() => vi.advanceTimersByTimeAsync(ms));
      renderAt('inputs', '/p/inputs', <InputViewer project="p" count={1} item_at={() => input(1)} index={0} onIndexChange={vi.fn()} onClose={vi.fn()}/>);
      await wait(100);
      expect(asked).toEqual(['/api/v1/inputs/1/thumbnail?project=p&size=1024']);
      expect(screen.getByLabelText('Loading the image')).toBeInTheDocument();
      expect(screen.queryByText(/has no decoder/)).not.toBeInTheDocument();
      await wait(1000);
      expect(asked.at(-1)).toBe('/api/v1/inputs/1/thumbnail?project=p&size=1024&attempt=1');
      // still busy after a few times: it says so
      for (const delay of [2000, 3000, 4000, 100]) await wait(delay);
      expect(asked).toHaveLength(5);
      expect(screen.getByText('No preview yet')).toBeInTheDocument();
      expect(screen.getByText(/busy making thumbnails/)).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  test('audio, text and folder inputs open in the viewers of their kind', async () => {
    const items = [
      input(1, { path: 'calls/0001.wav', name: '0001.wav' }),
      input(2, { path: 'tasks/refund.json', name: 'refund.json' }),
      input(3, { path: 'slices/indoor', name: 'indoor' }),
    ];
    stubApi({
      'GET /api/v1/inputs/1': { ...items[0], runs: [], file_url: '/s/data/calls/0001.wav', size: 1000 },
      'GET /api/v1/inputs/2': { ...items[1], runs: [], file_url: '/s/data/tasks/refund.json', size: 9e6 },
      'GET /api/v1/inputs/3': { ...items[2], runs: [], file_url: '/s/data/slices/indoor', is_folder: true, files_truncated: false, files: [
        { name: 'labels.json', size: 20, url: '/s/data/slices/indoor/labels.json' },
        { name: 'images/a.png', size: 2000, url: '/s/data/slices/indoor/images/a.png' },
      ] },
    });
    const view = index => <InputViewer project="p" count={3} item_at={i => items[i]} index={index} onIndexChange={vi.fn()} onClose={vi.fn()}/>;
    let shown_view = renderAt('inputs', '/p/inputs', view(0));
    // the audio viewer, on the file browser's URL
    expect(await screen.findByLabelText('Play 0001.wav')).toHaveAttribute('src', '/s/data/calls/0001.wav');
    expect(screen.getByRole('button', { name: 'File' })).toHaveAttribute('href', '/s/data/calls/0001.wav');
    expect(screen.queryByText(/full screen/)).not.toBeInTheDocument();
    // a text file too big for the viewer: a link
    shown_view.unmount();
    shown_view = renderAt('inputs', '/p/inputs', view(1));
    expect(await screen.findByText('Too big to show')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the file' })).toHaveAttribute('href', '/s/data/tasks/refund.json');
    // a folder: its files, the first image shown first
    shown_view.unmount();
    renderAt('inputs', '/p/inputs', view(2));
    const shown = await screen.findByRole('combobox', { name: 'File shown' });
    expect(shown).toHaveValue('images/a.png');
    expect(within(shown).getAllByRole('option').map(option => option.textContent)).toEqual(['labels.json', 'images/a.png']);
    expect(screen.getByRole('button', { name: 'Folder' })).toHaveAttribute('href', '/s/data/slices/indoor/');
  });

  test('the files that come with the input', async () => {
    stubApi({ 'GET /api/v1/inputs/1': { ...input(1), runs: [], sidecars: [{ name: 'IMG_0001.imgprops', size: 2048, url: '/s/data/night/street/IMG_0001.imgprops' }] } });
    renderAt('inputs', '/p/inputs', <InputViewer project="p" count={3} item_at={i => inputs[i]} index={0} onIndexChange={vi.fn()} onClose={vi.fn()}/>);
    const sidecar = await screen.findByRole('link', { name: /IMG_0001\.imgprops/ });
    expect(sidecar).toHaveAttribute('href', '/s/data/night/street/IMG_0001.imgprops');
    expect(within(sidecar).getByText('2.0 KB')).toBeInTheDocument();
  });
});
