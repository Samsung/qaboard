/** Folder inputs: in words, the frames their tiles go through, and their files in the viewer */
import { fireEvent, screen, act } from '@testing-library/react';

import { renderWithProviders } from '../../test-utils';
import { file_kind } from '../api';
import { parse_folder, folder_words, folder_details, frame_at, next_to_load, siblings_of, image_groups, same_moment, first_shown } from '../folders';
import { Thumbnail } from '../InputGrid';
import FolderFiles from '../FolderFiles';

const sequence = { kind: 'sequence', count: 240, format: '.png', frames: ['frame_0.png', 'frame_120.png', 'frame_239.png'] };

describe('what a folder is, in words', () => {
  test('counts', () => {
    expect(folder_words(sequence)).toBe('240 frames');
    expect(folder_words({ kind: 'sequence', count: 20000, truncated: true })).toBe('20,000+ frames');
    expect(folder_words({ kind: 'images', count: 1 })).toBe('1 image');
    expect(folder_words({ kind: 'empty', count: 0 })).toBe('Empty folder');
    // a newer server, a file
    expect(folder_words({ kind: 'hologram', count: 3 })).toBeNull();
    expect(folder_words(null)).toBeNull();
    expect(folder_details({ kind: 'cameras', count: 4, each: 120 })).toBe('A folder with 4 cameras, 120 images each');
  });
  test('the header', () => {
    expect(parse_folder(JSON.stringify(sequence))).toEqual(sequence);
    for (const wrong of [null, undefined, '', 'x', '3', 'null', '{}']) expect(parse_folder(wrong)).toBeNull();
  });
  test('the frame under the pointer, and what loads next', () => {
    expect([100, 199, 200, 399, 400, 50, 900].map(x => frame_at(x, 100, 300, 3))).toEqual([0, 0, 1, 2, 2, 0, 2]);
    expect(frame_at(10, 0, 0, 3)).toBe(0);
    expect(next_to_load(1, 3, new Map())).toBe(1);
    expect(next_to_load(1, 3, new Map([[1, true]]))).toBe(2);
    expect(next_to_load(1, 3, new Map([[0, true], [1, true], [2, false]]))).toBeNull();
  });
});

const files = names => names.map(name => ({ name, url: `/s/data/${name}` }));

describe('the files of a folder', () => {
  const drive = files(['notes.txt', 'rgb/1.jpg', 'rgb/2.jpg', 'rgb/3.jpg', 'masks/1.png', 'masks/3.png']);
  test('previous and next stay in the folder', () => {
    expect(siblings_of(drive, 'rgb/2.jpg', file_kind).map(f => f.name)).toEqual(['rgb/1.jpg', 'rgb/2.jpg', 'rgb/3.jpg']);
  });
  test('the folders of images, by the part of their path that tells them apart', () => {
    expect(image_groups(drive, file_kind).map(g => g.label)).toEqual(['rgb', 'masks']);
    expect(image_groups(files(['cam0/data/1.png', 'cam1/data/1.png', 'calibration/1.png']), file_kind).map(g => g.label)).toEqual(['cam0', 'cam1', 'calibration']);
    expect(image_groups(files(['1.png', '2.png']), file_kind)).toEqual([]);
  });
  test('the same moment in another folder: by name, else by place', () => {
    expect(same_moment(drive, 'rgb/3.jpg', 'masks', file_kind)).toBe('masks/3.png');
    expect(same_moment(drive, 'rgb/2.jpg', 'masks', file_kind)).toBe('masks/3.png');
    expect(same_moment(drive, 'notes.txt', 'masks', file_kind)).toBe('masks/1.png');
  });
  test('first, what is on the tile', () => {
    expect(first_shown(drive, 'rgb/2.jpg', file_kind)).toBe('rgb/2.jpg');
    // not in the files listed: the middle of its folder
    expect(first_shown(drive, 'rgb/77.jpg', file_kind)).toBe('rgb/2.jpg');
    expect(first_shown(drive, null, file_kind)).toBe('rgb/1.jpg');
    expect(first_shown([], null, file_kind)).toBeUndefined();
  });
});

describe('the tile', () => {
  const input = { id: 7, database: '/data', path: 'drives/highway', name: 'highway' };
  let loads;
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    loads = [];
    vi.stubGlobal('Image', class {
      listeners = {};
      addEventListener(name, f) { this.listeners[name] = f; }
      set src(url) { loads.push({ url, load: () => this.listeners.load() }); }
    });
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, headers: new Headers({ 'X-QABoard-Folder': JSON.stringify(sequence) }), json: async () => ({}) })));
  });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  const tile = async () => {
    const onClick = vi.fn();
    const view = renderWithProviders(<button onClick={onClick}><Thumbnail project="p" input={input}/></button>);
    const img = view.container.querySelector('img');
    fireEvent.load(img);
    await screen.findByText('240 frames');
    const picture = view.container.querySelector('[data-folder="sequence"]');
    picture.getBoundingClientRect = () => ({ left: 0, width: 300 });
    return { ...view, picture, onClick };
  };

  test('says what the folder is, without another request to the server', async () => {
    await tile();
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/inputs/7/thumbnail'), expect.objectContaining({ cache: 'force-cache' }));
    expect(loads).toEqual([]);
  });

  test('the pointer goes through the frames, one load at a time', async () => {
    const { picture, container, onClick } = await tile();
    fireEvent.pointerEnter(picture, { pointerType: 'mouse', clientX: 150 });
    await act(() => vi.advanceTimersByTime(50));
    expect(loads).toEqual([]);
    await act(() => vi.advanceTimersByTime(100));
    expect(loads.map(l => l.url)).toEqual([expect.stringMatching(/thumbnail.*&frame=1$/)]);
    expect(container.querySelector('[data-frame]')).toBeNull();
    act(() => loads[0].load());
    expect(container.querySelector('[data-frame]')).toHaveAttribute('data-frame', '1');
    expect(screen.getByText('frame_120.png')).toBeInTheDocument();
    // the last one stays until the next is there
    fireEvent.pointerMove(picture, { pointerType: 'mouse', clientX: 10 });
    expect(container.querySelector('[data-frame]')).toHaveAttribute('data-frame', '1');
    act(() => loads.at(-1).load());
    expect(container.querySelector('[data-frame]')).toHaveAttribute('data-frame', '0');
    fireEvent.pointerLeave(picture);
    expect(container.querySelector('[data-frame]')).toBeNull();
    expect(screen.getByText('240 frames')).toBeInTheDocument();
    // the tile still gets its clicks
    fireEvent.click(picture);
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  test('crossing it, or touching it, loads nothing', async () => {
    const { picture } = await tile();
    fireEvent.pointerEnter(picture, { pointerType: 'mouse', clientX: 10 });
    fireEvent.pointerLeave(picture);
    await act(() => vi.advanceTimersByTime(500));
    fireEvent.pointerEnter(picture, { pointerType: 'touch', clientX: 10 });
    await act(() => vi.advanceTimersByTime(500));
    expect(loads).toEqual([]);
  });
});

describe('the viewer', () => {
  const View = ({ name, url }) => <output data-url={url}>{name}</output>;
  const input = { id: 7, path: 'drive' };
  const show = data => renderWithProviders(<FolderFiles project="p" input={input} data={data} FileView={View}/>);
  const shown = () => screen.getByRole('status').textContent;

  test('starts on the tile\'s frame, and goes through the others', () => {
    const { container } = show({ files: files(['rgb/1.jpg', 'rgb/2.jpg', 'rgb/3.jpg', 'masks/2.png', 'notes.txt']), folder: { ...sequence, count: 3, cover: 'rgb/2.jpg' } });
    expect(shown()).toBe('rgb/2.jpg');
    expect(container).toHaveTextContent('2 / 3');
    fireEvent.click(screen.getByRole('button', { name: 'Next frame' }));
    expect(shown()).toBe('rgb/3.jpg');
    expect(screen.getByRole('button', { name: 'Next frame' })).toBeDisabled();
    fireEvent.keyDown(window, { key: '.' });
    expect(shown()).toBe('rgb/3.jpg');
    fireEvent.keyDown(window, { key: ',' });
    expect(shown()).toBe('rgb/2.jpg');
    fireEvent.click(screen.getByRole('radio', { name: 'masks' }));
    expect(shown()).toBe('masks/2.png');
    fireEvent.change(screen.getByRole('combobox', { name: 'File shown' }), { target: { value: 'notes.txt' } });
    expect(shown()).toBe('notes.txt');
  });
  test('says when it lists some of the files, and when there are none', () => {
    const first = show({ files: files(['1.png', '9.png']), files_truncated: true, folder: { ...sequence, cover: '1.png' } });
    expect(first.container).toHaveTextContent('2 of its files');
    first.unmount();
    show({ files: [], folder: { kind: 'empty', count: 0 } });
    expect(screen.getByText('An empty folder')).toBeInTheDocument();
  });
});
