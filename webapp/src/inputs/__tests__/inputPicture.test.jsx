/**
 * How an input's image shows: its thumbnail at once, then the image server's tiles, the file or the server's preview
 * (pictures.js, InputPicture.jsx), and what's loaded ahead (preload.js).
 * Run with: cd webapp && npm test -- inputPicture
 */
import { act, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { default_site_config } from '../../api/queries';
import { renderWithProviders } from '../../test-utils';
import { InputPicture } from '../InputPicture';
import { input_pictures } from '../pictures';
import { can_preload, preloadInput, usePreloadedInputs } from '../preload';

// jsdom has no canvas: what the image viewer is given
const shown = vi.fn();
vi.mock('../InputImage', () => ({ default: props => { shown(props); return <div data-testid="viewer"/>; } }));

const input = (id, fields) => ({ id, database: '/data', path: `night/${id}.png`, name: `${id}.png`, image_width: 6000, image_height: 4000, ...fields });
const big = { size: 30e6, tiles: true, file_url: '/s/data/night%20b/1.png' };
const thumbnail = (id, size = '') => `/api/v1/inputs/${id}/thumbnail?project=p${size}`;
const pictures = (data, fields) => input_pictures({ project: 'p', input: input(1, fields), data, image_servers: default_site_config.image_servers });
const urls = (...args) => pictures(...args).map(({ image }) => image.url);

const answers = {};
let asked;
beforeEach(() => {
  shown.mockClear();
  asked = [];
  Object.keys(answers).forEach(key => delete answers[key]);
  vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
    const { pathname } = new URL(String(url), 'http://localhost');
    return pathname in answers ? new Response(JSON.stringify(await answers[pathname])) : new Response('{}', { status: 404 });
  });
  // images load, unless they're asked for in another way
  vi.stubGlobal('Image', class extends EventTarget {
    set src(url) {
      if (!url) return;
      asked.push({ url, crossOrigin: this.crossOrigin });
      queueMicrotask(() => this.dispatchEvent(new Event('load')));
    }
  });
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const last = () => shown.mock.lastCall[0];

describe('what shows an input', () => {
  test("a big file the image server shows like browsers: its tiles, else the file, the API's, then the preview", () => {
    const [first] = pictures(big);
    expect(first).toMatchObject({ preview: false, image: { url: '/s/data/night%20b/1.png', href: '/s/data/night%20b/1.png' } });
    expect(first.image.iiif).toBe('/iiif/2/data%2Fnight%20b%2F1.png');
    expect(pictures(big).map(p => p.preview)).toEqual([false, false, true]);
    expect(urls(big)).toEqual(['/s/data/night%20b/1.png', '/api/v1/inputs/1/file?project=p', thumbnail(1, '&size=1024')]);
  });

  test('no tiles for small files, nor for those the image server would show in another orientation', () => {
    expect(pictures({ ...big, size: 2e5 }, { image_width: 1200, image_height: 800 })[0].image.iiif).toBeUndefined();
    expect(pictures({ ...big, tiles: undefined })[0].image).toMatchObject({ url: big.file_url });
    expect(pictures({ ...big, tiles: undefined })[0].image.iiif).toBeUndefined();
  });

  test('without the address of the file: the API. Formats browsers don\'t decode: the preview', () => {
    expect(urls({})).toEqual(['/api/v1/inputs/1/file?project=p', thumbnail(1, '&size=1024')]);
    expect(urls(undefined)).toHaveLength(2);
    expect(pictures(big, { path: 'a.raw' })).toMatchObject([{ preview: true }]);
  });
});

describe('the viewer', () => {
  test('the thumbnail from the start, then the tiles, in the same viewer; the next source when one fails', async () => {
    let answer;
    answers['/api/v1/inputs/1'] = new Promise(resolve => { answer = resolve; });
    const onPreview = vi.fn();
    renderWithProviders(<InputPicture project="p" input={input(1)} onPreview={onPreview}/>);
    await screen.findByTestId('viewer');
    const placeholder = { url: thumbnail(1), larger: thumbnail(1, '&size=1024'), width: 6000, height: 4000 };
    expect(last().image).toEqual({ loading: true, label: '1.png', placeholder });
    const viewer = screen.getByTestId('viewer');
    answer(big);
    await waitFor(() => expect(last().image.iiif).toBeTruthy());
    expect(last().image.placeholder).toEqual(placeholder);
    expect(screen.getByTestId('viewer')).toBe(viewer);
    // the viewer downloads the file itself: nothing else does
    expect(asked).toEqual([]);
    act(() => last().onImageError({ message: 'refused' }));
    expect(last().image).toMatchObject({ url: '/api/v1/inputs/1/file?project=p' });
    expect(onPreview).toHaveBeenCalledTimes(1);
    expect(onPreview).toHaveBeenLastCalledWith(false);
    act(() => last().onImageError({ message: 'not found' }));
    // annotations aren't in the preview's pixels
    expect(onPreview).toHaveBeenLastCalledWith(true);
    await waitFor(() => expect(last().image.url).toBe(thumbnail(1, '&size=1024')));
    expect(asked).toEqual([{ url: thumbnail(1, '&size=1024'), crossOrigin: 'anonymous' }]);
  });

  test("the server doesn't say where the file is: the API's", async () => {
    renderWithProviders(<InputPicture project="p" input={input(2)}/>);
    await waitFor(() => expect(shown.mock.lastCall?.[0].image.url).toBe('/api/v1/inputs/2/file?project=p'));
  });
});

describe('ahead', () => {
  const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const preload = (id, signal = new AbortController().signal, fields) => preloadInput({ queryClient: client(), project: 'p', input: input(id, fields), image_servers: default_site_config.image_servers, signal });

  test('a small file is loaded whole; a preview of a big one, never the file', async () => {
    answers['/api/v1/inputs/11'] = { size: 2e5, file_url: '/s/data/11.png' };
    answers['/api/v1/inputs/12'] = { ...big, tiles: undefined };
    answers['/api/v1/inputs/13'] = { size: 1e3, file_url: '/s/data/13.wav' };
    await preload(11, undefined, { image_width: 100, image_height: 100 });
    await preload(12);
    await preload(13, undefined, { path: 'a.wav' });
    // in the mode the viewer asks for it, or browsers download it again
    expect(asked).toEqual([{ url: '/s/data/11.png', crossOrigin: 'anonymous' }, { url: thumbnail(12, '&size=1024'), crossOrigin: 'anonymous' }]);
  });

  test('not on slow connections, nor when people save data', () => {
    expect(can_preload(undefined)).toBe(true);
    expect(can_preload({ effectiveType: '4g' })).toBe(true);
    for (const connection of [{ saveData: true }, { effectiveType: '3g' }, { effectiveType: 'slow-2g' }]) expect(can_preload(connection)).toBe(false);
  });

  test('the next input then the previous one, once people stay; none when they go on', async () => {
    vi.useFakeTimers();
    for (const id of [21, 22, 23]) answers[`/api/v1/inputs/${id}`] = big;
    const Around = ({ ids }) => { usePreloadedInputs({ project: 'p', around: ids.map(id => id && input(id)) }); return null; };
    const queryClient = client();
    const ui = ids => <QueryClientProvider client={queryClient}><Around ids={ids}/></QueryClientProvider>;
    const { rerender } = render(ui([21, false]));
    await act(() => vi.advanceTimersByTimeAsync(200));
    rerender(ui([22, 23]));
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(asked).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(asked.map(({ url }) => url)).toEqual([thumbnail(22, '&size=1024'), thumbnail(23, '&size=1024')]);
  });
});
