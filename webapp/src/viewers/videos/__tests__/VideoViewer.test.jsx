/**
 * The video viewer, with jsdom's <video> elements made to look loaded. Real playback is tested in e2e/videos.spec.js.
 * Run with: cd webapp && npm test -- VideoViewer
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import { renderWithProviders } from '../../../test-utils';
import { http } from '../../../api/http';
import VideoViewer from '../VideoViewer';
import { differencePeaks } from '../VideoCompare';
import { FrameBadge, frameStatus, lossyNote, ValuesBadge } from '../panels';

vi.mock('../../../api/http', async importOriginal => ({ ...await importOriginal(), http: { get: vi.fn(), post: vi.fn() } }));

const output = id => ({ id, output_dir_url: `/s/outputs/${id}` });
const manifest = md5 => ({ 'video.mp4': { md5, st_size: 2_000_000 } });

// What the server reads from the files (backend/videos.py)
const info = (overrides = {}) => ({
  container: 'mov,mp4,m4a,3gp,3g2,mj2', codec: 'h264', profile: 'High', pix_fmt: 'yuv420p', bit_depth: 8,
  chroma_subsampling: '4:2:0', channels: ['Y', 'Cb', 'Cr'], color_range: 'limited', color_matrix: 'BT.709',
  width: 640, height: 360, fps: 25, frame_count: 250, duration: 10, bit_rate: 1.6e6, keyframes: [0, 125],
  lossless: null, audio: [], times: Array.from({ length: 250 }, (_, i) => i / 25),
  ...overrides,
});

// jsdom doesn't implement media playback
const load = (video, { duration = 10, width = 640, height = 360 } = {}) => {
  let paused = true;
  let time = 0;
  Object.defineProperties(video, {
    readyState: { value: 4, configurable: true },
    duration: { value: duration, configurable: true },
    videoWidth: { value: width, configurable: true },
    videoHeight: { value: height, configurable: true },
    seeking: { value: false, configurable: true },
    paused: { get: () => paused, configurable: true },
    currentTime: { get: () => time, set: t => { time = t; }, configurable: true },
    play: { value: vi.fn(() => { paused = false; return Promise.resolve(); }), configurable: true },
    pause: { value: vi.fn(() => { paused = true; }), configurable: true },
  });
  act(() => {
    video.dispatchEvent(new Event('loadedmetadata'));
  });
};

const signed_in = { is_logged: true, user_id: 1, user_name: 'alice', full_name: 'Alice', email: null };
const viewer = (props, { user = signed_in } = {}) => renderWithProviders(<MemoryRouter><VideoViewer
  output_new={output('new')}
  path="video.mp4"
  manifests={{ new: manifest('a'), reference: manifest('b') }}
  {...props}
/></MemoryRouter>, { user });

const labels = container => [...container.querySelectorAll('.qiv-label')].map(label => `${label.textContent}@${label.classList.contains('qiv-label-left') ? 'left' : 'right'}`);

beforeEach(() => {
  localStorage.clear();
  http.get.mockReset();
  http.post.mockReset();
  // by default the server can't read the videos, e.g. without PyAV
  http.get.mockRejectedValue(Object.assign(new Error('Request failed'), { response: { status: 501, data: { error: "The server can't read videos" } } }));
});

describe('VideoViewer', () => {
  it('plays and pauses a video without reference', () => {
    // it used to crash: "TypeError: viewer_reference_ref.current.pause is not a function"
    viewer();
    const video = screen.getByLabelText('New video');
    expect(video).toHaveAttribute('src', '/s/outputs/new/video.mp4');
    expect(screen.queryByLabelText('Reference video')).toBeNull();
    load(video);
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(video.play).toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(video.pause).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Play' })).toBeInTheDocument();
  });

  it('plays both videos', () => {
    const { container } = viewer({ output_ref: output('ref') });
    const video_new = screen.getByLabelText('New video');
    const video_ref = screen.getByLabelText('Reference video');
    expect(video_ref).toHaveAttribute('src', '/s/outputs/ref/video.mp4');
    load(video_new);
    load(video_ref);
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(video_new.play).toHaveBeenCalled();
    expect(video_ref.play).toHaveBeenCalled();
    expect(labels(container)).toEqual(['new@left', 'reference@left']);
  });

  it('says the sizes only when they differ, like the image viewer', () => {
    const { container } = viewer({ output_ref: output('ref') });
    load(screen.getByLabelText('New video'));
    load(screen.getByLabelText('Reference video'));
    expect(labels(container)).toEqual(['new@left', 'reference@left']);
    expect(container.querySelector('.qiv-label').title).toContain('new: 640×360');
    // no line of gestures: they're in the tooltips and the shortcuts
    expect(container.querySelector('.qiv-readout').textContent).toBe('');
    load(screen.getByLabelText('Reference video'), { width: 320, height: 180 });
    expect(labels(container)).toEqual(['new640×360@left', 'reference320×180@left']);
  });

  it('highlights a range of values picked on the histogram', () => {
    // it used to crash: "TypeError: Cannot read properties of undefined (reading 'join')"
    const { container } = viewer({ output_ref: output('ref') });
    load(screen.getByLabelText('New video'));
    load(screen.getByLabelText('Reference video'));
    fireEvent.click(screen.getByRole('button', { name: 'Histogram of the frames' }));
    const histogram = within(container.querySelector('.qiv-histogram'));
    const red = histogram.getByRole('button', { name: 'R' });
    fireEvent.click(red);
    expect(red).toHaveAttribute('aria-pressed', 'true');
    expect(histogram.getByRole('button', { name: 'G' })).toHaveAttribute('aria-pressed', 'false');
    expect(container.querySelectorAll('.video-highlight')).toHaveLength(0);

    // drag from 64 to 128 on a 256px wide histogram
    const plot = histogram.getByRole('slider');
    plot.getBoundingClientRect = () => ({ left: 0, top: 0, width: 256, height: 120, right: 256, bottom: 120 });
    fireEvent.pointerDown(plot, { button: 0, clientX: 64 });
    fireEvent.pointerMove(plot, { clientX: 128 });
    fireEvent.pointerUp(plot, { clientX: 128 });
    expect(plot).toHaveAttribute('aria-valuetext', '64 to 128');
    // over both videos, side by side
    expect(container.querySelectorAll('.video-highlight')).toHaveLength(2);

    fireEvent.click(histogram.getByRole('button', { name: /Stop highlighting/ }));
    expect(container.querySelectorAll('.video-highlight')).toHaveLength(0);
  });

  it('shows one video when the reference is the same file', () => {
    viewer({ output_ref: output('ref'), manifests: { new: manifest('a'), reference: manifest('a') } });
    expect(screen.queryByLabelText('Reference video')).toBeNull();
    expect(screen.getByText('same video as the reference')).toBeInTheDocument();
    expect(screen.queryByRole('radiogroup', { name: 'Comparison' })).toBeNull();
  });

  it('switches comparison modes, and remembers the choice', () => {
    const { container, unmount } = viewer({ output_ref: output('ref') });
    expect(container.querySelector('.video-wipe')).toBeNull();
    fireEvent.click(screen.getByRole('radio', { name: 'Wipe' }));
    expect(container.querySelector('.video-wipe')).not.toBeNull();
    unmount();
    const again = viewer({ output_ref: output('ref') });
    expect(again.container.querySelector('.video-wipe')).not.toBeNull();
  });

  it('toggles like the image viewer: the other video and back, without changing the mode', () => {
    const { container } = viewer({ output_ref: output('ref') });
    load(screen.getByLabelText('New video'));
    load(screen.getByLabelText('Reference video'));
    const shown = () => container.querySelector('.qiv-label')?.textContent ?? null;
    fireEvent.click(screen.getByRole('radio', { name: 'Single' }));
    expect(shown()).toMatch(/^new/);
    fireEvent.keyDown(document.activeElement, { key: 't' });
    expect(shown()).toMatch(/^reference/);
    fireEvent.keyDown(document.activeElement, { key: 't' });
    expect(shown()).toMatch(/^new/);
    expect(screen.getByRole('radio', { name: 'Single' })).toHaveAttribute('aria-checked', 'true');
    expect(container.querySelector('canvas[aria-label="Difference"]')).toBeNull();
    // clicking Single again flips the videos
    fireEvent.click(screen.getByRole('radio', { name: 'Single' }));
    expect(shown()).toMatch(/^reference/);
    // so does a click on the video, like in the image viewer (Shift+click pins a pixel)
    const stage = screen.getByRole('application');
    fireEvent.pointerDown(stage, { button: 0, pointerId: 1, clientX: 10, clientY: 10 });
    fireEvent.pointerUp(stage, { button: 0, pointerId: 1, clientX: 10, clientY: 10 });
    expect(shown()).toMatch(/^new/);
    expect(screen.getByLabelText('New video').paused).toBe(true);
  });

  it('shows the difference between the videos, or alone', () => {
    const { container } = viewer({ output_ref: output('ref') });
    load(screen.getByLabelText('New video'));
    load(screen.getByLabelText('Reference video'));
    fireEvent.click(screen.getByRole('radio', { name: 'Difference' }));
    // between them, with the image viewer's methods
    expect(screen.getByText('difference')).toBeInTheDocument();
    expect(screen.getByLabelText('How to compute the difference')).toHaveValue('perceptual');
    expect(labels(container)).toEqual(['new@left', 'reference@left', 'difference@left']);
    fireEvent.click(screen.getByRole('radio', { name: 'Difference' }));
    // alone, it says of what it is: nothing else on it does
    expect(container.querySelector('.qiv-label-diff')).toHaveTextContent('difference new − reference');
    fireEvent.change(screen.getByLabelText('How to compute the difference'), { target: { value: 'absolute' } });
    expect(screen.getByLabelText('Amplification')).toBeInTheDocument();
  });

  it('gives the keyboard back to the videos after picking a mode', () => {
    viewer({ output_ref: output('ref') });
    fireEvent.click(screen.getByRole('radio', { name: 'Wipe' }));
    // else the arrow keys would change the mode instead of stepping frames
    expect(document.activeElement).toHaveAttribute('role', 'application');
  });

  it('has keyboard shortcuts for the viewer under the mouse', () => {
    const { container } = viewer({ output_ref: output('ref') });
    const video_new = screen.getByLabelText('New video');
    load(video_new);
    load(screen.getByLabelText('Reference video'));
    // not hovered: nothing happens
    fireEvent.keyDown(document, { key: '2' });
    expect(container.querySelector('.video-wipe')).toBeNull();
    fireEvent.pointerEnter(container.querySelector('.video-viewer'));
    fireEvent.keyDown(document, { key: '2' });
    expect(container.querySelector('.video-wipe')).not.toBeNull();
    // t swaps the sides
    expect(labels(container)).toEqual(['new@left', 'reference@right']);
    fireEvent.keyDown(document, { key: 't' });
    expect(labels(container)).toEqual(['reference@left', 'new@right']);
    fireEvent.keyDown(document, { key: ' ' });
    expect(video_new.play).toHaveBeenCalled();
    // < and > change the speed
    fireEvent.keyDown(document, { key: '>' });
    expect(screen.getByLabelText('Speed')).toHaveValue('1.5');
    fireEvent.keyDown(document, { key: '<' });
    fireEvent.keyDown(document, { key: '<' });
    expect(screen.getByLabelText('Speed')).toHaveValue('0.5');
  });

  it('runs a blind test', () => {
    const { container } = viewer({ output_ref: output('ref') });
    load(screen.getByLabelText('New video'));
    load(screen.getByLabelText('Reference video'));
    fireEvent.click(screen.getByRole('radio', { name: 'Wipe' }));
    fireEvent.click(screen.getByRole('button', { name: /Blind test/ }));
    // what shows first, on the left, is A
    expect(labels(container)).toEqual(['A@left', 'B@right']);
    expect(screen.queryByRole('menuitem', { name: /Open the/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Reveal/ }));
    expect(labels(container).join()).toMatch(/new · [AB]/);
    fireEvent.click(screen.getByRole('button', { name: /Done/ }));
    expect(labels(container)).toEqual(['new@left', 'reference@right']);
  });

  it('explains why a video can\'t play', () => {
    viewer();
    const video = screen.getByLabelText('New video');
    Object.defineProperty(video, 'error', { value: { code: 4, message: 'DEMUXER_ERROR_NO_SUPPORTED_STREAMS' } });
    act(() => {
      video.dispatchEvent(new Event('error'));
    });
    expect(screen.getByText('Can\'t play this video')).toBeInTheDocument();
    expect(screen.getByText(/ffmpeg -i input -c:v libx264/)).toBeInTheDocument();
  });

  it('shows animated images', () => {
    viewer({ path: 'anim.webp', output_ref: output('ref'), manifests: { new: {}, reference: {} } });
    expect(screen.getByAltText('New')).toHaveAttribute('src', '/s/outputs/new/anim.webp');
    expect(screen.getByAltText('Reference')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Play' })).toBeNull();
    expect(screen.queryByRole('radio', { name: 'Difference' })).toBeNull();
    // (the site's configuration aside: whether the server reads the inputs' folders)
    expect(http.get.mock.calls.filter(([url]) => url !== '/api/v1/config')).toEqual([]);
  });

  it('encodes file names', () => {
    viewer({ path: 'dir/clip #1.mp4' });
    expect(screen.getByLabelText('New video')).toHaveAttribute('src', '/s/outputs/new/dir/clip%20%231.mp4');
  });

  it('says what\'s in the files, and what differs', async () => {
    http.get.mockImplementation(async (url, { params }) => {
      expect(url).toBe('/api/v1/output/video/info');
      return { data: params.video_url.includes('/ref/') ? info({ codec: 'hevc', profile: 'Main', fps: 30 }) : info() };
    });
    viewer({ output_ref: output('ref') });
    fireEvent.click(screen.getByRole('button', { name: "What's in the files" }));
    const panel = await screen.findByText('Pixel format');
    const table = panel.closest('table');
    expect(within(table).getByText('h264 (High)')).toBeInTheDocument();
    expect(within(table).getByText('hevc (Main)')).toBeInTheDocument();
    expect(within(table).getByText('h264 (High)').closest('tr')).toHaveClass('video-info-differs');
    expect(within(table).getAllByText('yuv420p')[0].closest('tr')).not.toHaveClass('video-info-differs');
    expect(within(table).getAllByText('2.0 MB')).toHaveLength(2);
    expect(screen.getByText(/converts the decoded Y′CbCr with the BT.709 matrix, limited range/)).toBeInTheDocument();
    expect(screen.getByText(/Chroma 4:2:0/)).toBeInTheDocument();
    expect(screen.getByText(/^reference: hevc is lossy unless encoded losslessly/)).toBeInTheDocument();
  });

  it('numbers frames from the file\'s timestamps', async () => {
    http.get.mockResolvedValue({ data: info() });
    viewer();
    const video = screen.getByLabelText('New video');
    load(video);
    expect(await screen.findByText('/ 250')).toBeInTheDocument();
    act(() => { video.currentTime = 2.02; });
    screen.getByRole('application').focus();
    fireEvent.keyDown(document.activeElement, { key: 'ArrowRight' });
    // the middle of frame 51
    expect(video.currentTime).toBeCloseTo(2.06);
  });

  describe('frames numbered like the project does', () => {
    const cut = (id, videos) => ({ ...output(id), configurations: ['base', { view: { videos } }] });
    const frame = () => screen.getByLabelText('Frame').textContent;

    it('shows and takes the numbers of the run, else those of qaboard.yaml', async () => {
      http.get.mockResolvedValue({ data: info() });
      viewer({ output_new: cut('new', { first_frame: 1200 }), first_frame: 1, frame_step: 2 });
      const video = screen.getByLabelText('New video');
      load(video);
      expect(await screen.findByText('in 1200–1698')).toBeInTheDocument();
      expect(frame()).toBe('frame 1200 in 1200–1698');
      expect(screen.getByLabelText('Frame').title).toContain('Frame 0 of the file, counting from 0. Numbered from 1200, by 2');

      // click the number, type another
      fireEvent.click(screen.getByRole('button', { name: '1200' }));
      const field = screen.getByLabelText('Go to frame');
      expect(field).toHaveFocus();
      fireEvent.change(field, { target: { value: '1242' } });
      await act(async () => { fireEvent.keyDown(field, { key: 'Enter' }); });
      // the middle of the file's frame 21
      expect(video.currentTime).toBeCloseTo(21.5 / 25);
      expect(screen.queryByLabelText('Go to frame')).toBeNull();
      expect(screen.getByRole('application')).toHaveFocus();

      // a frame of another part of the recording: it says so, and stays there
      fireEvent.keyDown(document.activeElement, { key: 'g' });
      fireEvent.change(screen.getByLabelText('Go to frame'), { target: { value: '42' } });
      await act(async () => { fireEvent.keyDown(screen.getByLabelText('Go to frame'), { key: 'Enter' }); });
      expect(screen.getByText("Frame 42 isn't in this video: it has 1200–1698")).toBeInTheDocument();
      expect(video.currentTime).toBeCloseTo(21.5 / 25);

      // Escape leaves the field
      fireEvent.keyDown(document.activeElement, { key: 'g' });
      fireEvent.keyDown(screen.getByLabelText('Go to frame'), { key: 'Escape' });
      expect(screen.queryByLabelText('Go to frame')).toBeNull();
      expect(video.currentTime).toBeCloseTo(21.5 / 25);
    });

    it('goes to the frame people click on a plot of the run, once it can', async () => {
      let answer;
      http.get.mockReturnValue(new Promise(resolve => { answer = resolve; }));
      const { rerender } = viewer({ output_new: cut('new', { first_frame: 1200 }), moment: { run: 'new', frame: 1250 } });
      const video = screen.getByLabelText('New video');
      load(video);
      // from the page's link: the server hasn't read the file yet
      expect(video.currentTime).toBe(0);
      answer({ data: info() });
      await waitFor(() => expect(video.currentTime).toBeCloseTo(50.5 / 25));

      const show = moment => act(async () => rerender(<MemoryRouter><VideoViewer
        output_new={cut('new', { first_frame: 1200 })} path="video.mp4" manifests={{ new: manifest('a') }} moment={moment}
      /></MemoryRouter>));
      // another run's, or a time in a recording
      await show({ run: 'other', frame: 1210 });
      await show({ run: 'new', time: 3 });
      expect(video.currentTime).toBeCloseTo(50.5 / 25);
      await show({ run: 'new', frame: 1210 });
      expect(video.currentTime).toBeCloseTo(10.5 / 25);
    });

    it('says the numbers of the differences', async () => {
      http.get.mockResolvedValue({ data: info() });
      const frames = Array.from({ length: 250 }, (_, i) => ({ time: i / 25, ref: i, max: i === 40 ? 60 : 0, changed: 0, value: i === 40 ? 0.2 : 0, regions: [] }));
      http.post.mockResolvedValue({ data: { frames, complete: true, regions: [{ x: 0, y: 0, w: 64, h: 64, value: 0.2, diff: 1, frame: 40, start: 38, end: 42 }] } });
      viewer({ output_new: cut('new', { first_frame: 1200 }), output_ref: cut('ref', { first_frame: 1200 }) });
      const video = screen.getByLabelText('New video');
      load(video);
      load(screen.getByLabelText('Reference video'));
      fireEvent.click(screen.getByRole('button', { name: 'Differences' }));
      expect(await screen.findByText(/most at frame 1240 /)).toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Regions of interest' }));
      fireEvent.click(screen.getByText('Differences, whole video'));
      expect((await screen.findAllByText('#1 · diff 20% · frames 1238–1242 (0.2 s)'))[0]).toBeInTheDocument();
      // the loop too: the file's frames 28 to 52
      expect(screen.getByRole('button', { name: 'Loop on the whole video' })).toHaveTextContent('1228–1252');
      expect(video.currentTime).toBeCloseTo(28.5 / 25);
    });
  });

  it('finds where the videos differ, frame by frame', async () => {
    http.get.mockResolvedValue({ data: info() });
    const frames = Array.from({ length: 250 }, (_, i) => ({
      time: i / 25, ref: i, type: i % 125 ? 'P' : 'I', ref_type: 'P', psnr: null, mad: 0, max: 0, changed: 0, value: 0, regions: [],
    }));
    frames[40] = { ...frames[40], psnr: 31.5, max: 60, changed: 0.02, value: 60 / 255, regions: [{ x: 100, y: 50, w: 64, h: 64, value: 60 / 255, diff: 1 }] };
    http.post.mockResolvedValue({ data: {
      frames, compared: 250, complete: true, reason: null, width: 640, height: 360, max_value: 255,
      regions: [{ x: 100, y: 50, w: 64, h: 64, value: 60 / 255, diff: 1, frame: 40, start: 38, end: 42 }],
    } });
    const { container } = viewer({ output_ref: output('ref') });
    const video = screen.getByLabelText('New video');
    load(video);
    load(screen.getByLabelText('Reference video'));
    fireEvent.click(screen.getByRole('button', { name: 'Differences' }));
    expect(await screen.findByText(/Differ in 1 of 250 frames · most at frame 40 \(by 60, PSNR 31.5 dB\)/)).toBeInTheDocument();
    expect(http.post).toHaveBeenCalledWith('/api/v1/output/video/diff', expect.objectContaining({ path: 'video.mp4', output_dir_url_ref: '/s/outputs/ref' }), expect.anything());
    expect(container.querySelector('.video-difference-strip')).not.toBeNull();
    // the regions, over the whole video: picking one plays when it differs, again and again
    fireEvent.click(screen.getByRole('button', { name: 'Regions of interest' }));
    fireEvent.click(screen.getByText('Differences, whole video'));
    expect((await screen.findAllByText('#1 · diff 24% · frames 38–42 (0.2 s)'))[0]).toBeInTheDocument();
    expect(container.querySelector('.video-region-outline')).not.toBeNull();
    expect(video.play).toHaveBeenCalled();
    expect(video.currentTime).toBeCloseTo(28.5 / 25);
    expect(screen.getByRole('radio', { name: 'Loop' })).toHaveAttribute('aria-checked', 'true');
    // the loop's ends can be changed
    const end = screen.getByRole('slider', { name: 'End of the loop' });
    expect(end).toHaveAttribute('aria-valuenow', '52');
    fireEvent.keyDown(end, { key: 'ArrowRight' });
    expect(end).toHaveAttribute('aria-valuenow', '53');
    expect(screen.getByRole('button', { name: 'Loop on the whole video' })).toHaveTextContent('28–53');
    // or the one frame where it differs most, paused. It's remembered
    fireEvent.click(screen.getByRole('radio', { name: 'Worst frame' }));
    expect(video.paused).toBe(true);
    expect(video.currentTime).toBeCloseTo(40.5 / 25);
    expect(screen.queryByRole('slider', { name: 'End of the loop' })).toBeNull();
    expect(JSON.parse(localStorage.getItem('qaboard:video-viewer:region-plays'))).toBe('frame');
    // l goes from one to the other
    screen.getByRole('application').focus();
    fireEvent.keyDown(document.activeElement, { key: 'l' });
    expect(video.paused).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Loop on the whole video' }));
    expect(screen.queryByRole('slider', { name: 'End of the loop' })).toBeNull();
    // n goes to the next frame where they differ most
    act(() => { video.currentTime = 0; });
    screen.getByRole('application').focus();
    fireEvent.keyDown(document.activeElement, { key: 'n' });
    expect(video.currentTime).toBeCloseTo(40.5 / 25);
  });

  it('shows the regions people asked for once they are found', async () => {
    http.get.mockResolvedValue({ data: info() });
    let answer;
    http.post.mockReturnValue(new Promise(resolve => { answer = resolve; }));
    viewer({ output_ref: output('ref') });
    const video = screen.getByLabelText('New video');
    load(video);
    load(screen.getByLabelText('Reference video'));
    fireEvent.click(screen.getByRole('button', { name: 'Regions of interest' }));
    fireEvent.click(screen.getByText('Differences, whole video'));
    expect(video.play).not.toHaveBeenCalled();
    const frames = Array.from({ length: 250 }, (_, i) => ({ time: i / 25, ref: i, max: i === 100 ? 60 : 0, changed: 0, value: i === 100 ? 0.2 : 0, regions: [] }));
    answer({ data: { frames, complete: true, regions: [{ x: 0, y: 0, w: 64, h: 64, value: 0.2, diff: 1, frame: 100, start: 100, end: 100 }] } });
    expect((await screen.findAllByText('#1 · diff 20% · frame 100 only'))[0]).toBeInTheDocument();
    await waitFor(() => expect(video.play).toHaveBeenCalled());
  });

  it("compares with the run's input or another of its videos, like the image viewer", async () => {
    http.get.mockResolvedValue({ data: info() });
    http.post.mockResolvedValue({ data: { frames: [], compared: 0, complete: true, reason: null, regions: [] } });
    const run = { ...output('new'), test_input_database: '/data/clips', test_input_path: 'aisle drive.mp4' };
    const files = { 'video.mp4': { md5: 'a', st_size: 1 }, 'gt/video.mp4': { md5: 'c', st_size: 1 }, 'log.txt': { md5: 'd', st_size: 1 } };
    const { container } = viewer({ output_new: run, output_ref: output('ref'), manifests: { new: files, reference: manifest('b') } });
    fireEvent.click(screen.getByRole('button', { name: /vs reference/ }));
    const options = within(screen.getByRole('listbox', { name: 'Compare with' })).getAllByRole('option');
    expect(options.map(option => option.textContent)).toEqual([
      expect.stringMatching(/^reference/),
      expect.stringMatching(/^input.*aisle drive\.mp4/),
      expect.stringMatching(/^gt\/video\.mp4Same name, in gt\//),
    ]);
    expect(screen.getByPlaceholderText('Find a video…')).toBeInTheDocument();
    // the input takes the reference's place: played from its folder, compared by the server
    fireEvent.click(options[1]);
    const other = screen.getByLabelText('Reference video');
    expect(other.getAttribute('src')).toBe('/s/data/clips/aisle%20drive.mp4');
    expect(container.querySelector('.video-viewer')).toHaveClass('qiv-vs-other');
    load(screen.getByLabelText('New video'));
    load(other);
    fireEvent.click(screen.getByRole('button', { name: 'Differences' }));
    await screen.findByText(/Identical decoded frames/);
    expect(http.post).toHaveBeenCalledWith('/api/v1/output/video/diff', expect.objectContaining({
      path: 'video.mp4', output_dir_url_ref: '/s/data/clips', path_ref: 'aisle drive.mp4',
    }), expect.anything());
    expect(http.get).toHaveBeenCalledWith('/api/v1/output/video/info', expect.objectContaining({ params: { video_url: '/s/data/clips/aisle%20drive.mp4' } }));
    // c goes back to the reference, then to the video picked last
    screen.getByRole('application').focus();
    fireEvent.keyDown(document.activeElement, { key: 'c' });
    expect(screen.getByLabelText('Reference video').getAttribute('src')).toBe('/s/outputs/ref/video.mp4');
    fireEvent.keyDown(document.activeElement, { key: 'c' });
    expect(screen.getByLabelText('Reference video').getAttribute('src')).toBe('/s/data/clips/aisle%20drive.mp4');
  });

  it('compares a run without reference with its other videos', () => {
    const files = { 'out/video.mp4': { md5: 'a', st_size: 1 }, 'in/video.mp4': { md5: 'a', st_size: 1 } };
    viewer({ path: 'out/video.mp4', manifests: { new: files } });
    expect(screen.queryByLabelText('Reference video')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Compare with…/ }));
    fireEvent.click(screen.getByRole('option', { name: /in\/video\.mp4/ }));
    expect(screen.getByLabelText('Reference video').getAttribute('src')).toBe('/s/outputs/new/in/video.mp4');
    expect(screen.getByText('same data as video.mp4')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show the video alone' }));
    expect(screen.queryByLabelText('Reference video')).toBeNull();
  });

  it('says to sign in, to those who ask, to read and compare the decoded frames', async () => {
    viewer({ output_ref: output('ref') }, { user: { is_logged: false, user_id: null, user_name: null, full_name: null, email: null } });
    // the server only reads the videos for signed-in users: we don't ask
    // (the site's configuration aside: whether the server reads the inputs' folders)
    expect(http.get.mock.calls.filter(([url]) => url !== '/api/v1/config')).toEqual([]);
    // nothing until they ask, and nothing looks like it failed
    expect(screen.queryByText(/Sign in/)).toBeNull();
    const differences = screen.getByRole('button', { name: 'Differences' });
    expect(differences).toBeDisabled();
    expect(differences).toHaveAttribute('title', expect.stringMatching(/^Sign in/));
    expect(document.querySelector('.qiv-warning:not(.qiv-label)')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Pixel values' }));
    expect(screen.getByRole('radio', { name: /Decoded values/ })).toBeDisabled();
    expect(screen.getByText(/Sign in \(in the sidebar\) to read the decoded values/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: "What's in the files" }));
    expect(screen.getByText(/Sign in \(in the sidebar\) to see what's in the files/)).toBeInTheDocument();
    expect(http.post).not.toHaveBeenCalled();
  });

  it('says when the server can\'t compare the videos', async () => {
    http.post.mockRejectedValue(Object.assign(new Error('Request failed'), { response: { status: 400, data: { error: 'The videos have different sizes: 640x360 and 320x180' } } }));
    viewer({ output_ref: output('ref') });
    fireEvent.click(screen.getByRole('button', { name: 'Differences' }));
    expect(await screen.findByTitle('The videos have different sizes: 640x360 and 320x180')).toBeInTheDocument();
  });
});

describe('lossyNote', () => {
  it('warns only when the values may not be those the code computed', () => {
    const file = (codec, lossless) => ({ codec, lossless });
    expect(lossyNote([file('vp9', true), file('ffv1', true)])).toBeNull();
    // the server didn't read them
    expect(lossyNote([undefined, null])).toBeNull();
    expect(lossyNote([file('vp9', true), file('h264', false)])).toMatchObject({ text: 'lossy', title: expect.stringContaining('h264 changed the values') });
    // the file doesn't say
    expect(lossyNote([file('hevc', null)])).toMatchObject({ text: 'may be lossy' });
  });
});

describe('ValuesBadge', () => {
  const badge = (drawn, lossy = null) => render(<ValuesBadge drawn={drawn} lossy={lossy} />).container.textContent;
  it('says which values are written, and what is wrong with them', () => {
    expect(badge(null)).toBe('');
    expect(badge({ hint: 'pause' })).toBe("Pause to read the pixels' values");
    expect(badge({ source: 'decoded', mode: 'Y Cb Cr, 8-bit', loading: false })).toBe('Y Cb Cr, 8-bit');
    expect(badge({ source: 'decoded', mode: 'Y Cb Cr, 8-bit', loading: false }, { text: 'lossy', title: 'why' })).toBe('Y Cb Cr, 8-bit · lossy');
    expect(badge({ source: 'display', loading: false, error: 'Request failed' })).toBe("8-bit RGB, as displayed: the server can't decode this frame");
  });
});

describe('FrameBadge', () => {
  it('shows only when the videos show different frames', () => {
    const at = index => ({ index, exact: true, mediaTime: index / 25 });
    const badge = (a, b) => {
      const snapshot = { ready: true, playing: false, settled: true, frame: a, presented: at(a), presentedReference: at(b) };
      return render(<FrameBadge controller={{ subscribe: () => () => {}, getSnapshot: () => snapshot }} comparing names={{ new: 'new', reference: 'reference' }} />).container.textContent;
    };
    expect(badge(12, 12)).toBe('');
    expect(badge(12, 6)).toBe('new 12 · reference 6');
  });
});

describe('differencePeaks', () => {
  const peaks = values => differencePeaks(values.map(value => ({ value })));

  it('finds the frame that differs most in each place where the videos differ', () => {
    expect(peaks([0, 0.1, 0.6, 0.8, 0.2, 0, 1, 0.9, 0])).toEqual([3, 6]);
    // the first frame of a flat peak
    expect(peaks([0, 0.5, 0.5, 0, 0])).toEqual([1]);
    expect(peaks([0, 0, 0])).toEqual([]);
    expect(differencePeaks(undefined)).toEqual([]);
  });

  it('finds the frames that stand out when every frame differs, e.g. with a new denoiser', () => {
    expect(peaks([0.39, 0.40, 0.38, 0.45, 0.39, 0.39, 0.41, 0.37, 0.50, 0.40, 0.39, 0.47, 0.38])).toEqual([3, 8, 11]);
    // none stands out
    expect(peaks([0.4, 0.4, 0.4, 0.4])).toEqual([0]);
  });
});

describe('frameStatus', () => {
  const names = { new: 'new', reference: 'reference' };
  const paused = { ready: true, playing: false, settled: true, frame: 12 };
  it('says whether the frames shown are exact', () => {
    expect(frameStatus({ ...paused, playing: true }, true, names).kind).toBe('playing');
    expect(frameStatus({ ...paused, presented: { index: 12, exact: true, mediaTime: 0.48 }, presentedReference: { index: 12, exact: true, mediaTime: 0.48 } }, true, names))
      .toMatchObject({ kind: 'exact', text: 'Frame 12 · both' });
    expect(frameStatus({ ...paused, presented: { index: 12, exact: false, mediaTime: 0.48 }, presentedReference: { index: 12, exact: false, mediaTime: 0.48 } }, true, names))
      .toMatchObject({ kind: 'estimated', text: 'Frame 12?' });
    expect(frameStatus({ ...paused, presented: { index: 12, exact: true, mediaTime: 0.48 }, presentedReference: { index: 6, exact: true, mediaTime: 0.48 } }, true, names))
      .toMatchObject({ kind: 'mismatch', text: 'new 12 · reference 6' });
    expect(frameStatus({ ...paused, presented: null }, false, names).kind).toBe('unknown');
  });

  it("uses each video's own numbers", () => {
    const at = index => ({ index, exact: true, mediaTime: index / 25 });
    const status = (reference_first, numbers = [12, 12]) => frameStatus({ ...paused, presented: at(numbers[0]), presentedReference: at(numbers[1]) }, true, names, {
      new: { first: 1200, step: 1 }, reference: { first: reference_first, step: 1 },
    });
    expect(status(1200)).toMatchObject({ kind: 'exact', text: 'Frame 1212 · both', title: expect.stringContaining('frame 12 of the file') });
    expect(status(1000)).toMatchObject({ kind: 'mismatch', text: 'new 1212 · reference 1012', title: expect.stringContaining('number their frames differently') });
  });
});
