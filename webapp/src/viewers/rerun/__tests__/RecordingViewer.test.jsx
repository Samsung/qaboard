// The recording viewer with a fake Rerun viewer (jsdom has no WebGL): what it starts, with which options, and what it
// shows around it. The real viewer is checked in e2e/recordings.spec.js.
import { createRef } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RecordingViewer, formatSize } from '../RecordingViewer';

const fakeRerun = ({ fail, stuck, ranges = {}, starting } = {}) => {
  const started = [];
  const asked = []; // the parents of the viewers that began to start
  class WebViewer {
    constructor() {
      this.ready = false;
      this.opened = [];
      this.setTime = vi.fn(async () => {});
      this.overridePanelState = vi.fn();
      this.stop = vi.fn(() => { this.ready = false; });
    }
    async start(src, parent, options) {
      asked.push(parent);
      await starting?.[asked.length - 1];
      if (fail) throw new Error('WebGL 2 is not available');
      this.ready = true;
      this.parent = parent;
      started.push({ options, viewer: this });
      parent.appendChild(document.createElement('canvas'));
    }
    async open(src) { this.opened.push(src); }
    on() { return () => {}; }
    async getState() {
      const [start, end] = ranges[started.findIndex(({ viewer }) => viewer === this)] ?? [0n, 10n];
      return {
        activeStoreId: 'r',
        loading: stuck ? [{ name: 'recording' }] : [],
        recordings: this.opened.length && !stuck ? [{ storeId: 'r', timelines: [{ name: 'log_time', timeType: 'timestamp', timeRange: { start, end } }], currentTime: { timeline: 'log_time', time: start } }] : [],
        views: [],
      };
    }
    async getLogs() { return []; }
    async getBlueprint() { return { blueprint: {} }; }
    async setBlueprint() { return {}; }
  }
  return { loader: async () => ({ WebViewer }), started, asked };
};

const labels = { new: 'feature', reference: 'main', colors: { new: '#2d72d2', reference: '#9752fe' } };
const pair = { src: '/s/new/recording.mcap', src_ref: '/s/ref/recording.mcap', labels };
const settled = container => waitFor(() => expect(container.querySelector('[data-loaded]')).not.toBeNull());

let downloaded;
beforeEach(() => {
  downloaded = [];
  vi.stubGlobal('fetch', vi.fn(async (url, { headers } = {}) => {
    if (headers?.Range) return new Response('', { status: 416 });
    downloaded.push(url);
    return url.includes('missing') ? new Response('', { status: 404 }) : new Response('recording');
  }));
  URL.createObjectURL = vi.fn(() => `blob:${downloaded.length}`);
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => vi.unstubAllGlobals());

describe('the recording viewer', () => {
  it('shows the new recording next to the reference, synced, and offline', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer {...pair} sizes={{ new: 9_712_452 }} loader={loader}/>);
    await settled(container);
    expect(started).toHaveLength(2);
    expect(downloaded.sort()).toEqual(['/s/new/recording.mcap', '/s/ref/recording.mcap']);
    // no usage data, no update checks: servers can be offline
    for (const { options, viewer } of started) {
      expect(options).toMatchObject({ analytics: 'off', checkForUpdatesOnStartup: false, hideWelcomeScreen: true });
      // two viewers share a page's memory
      expect(options.memoryLimit).toBe('1500MiB');
      expect(viewer.opened).toEqual([expect.stringMatching(/^blob:/)]);
    }
    // the files are in Rerun's memory: ours are freed
    expect(URL.revokeObjectURL).toHaveBeenCalled();
    expect(screen.getByRole('region', { name: 'feature: recording.mcap' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'main: recording.mcap' })).toBeInTheDocument();
    expect(screen.getByText('9.7 MB')).toBeInTheDocument();
    expect(screen.getAllByLabelText('Download recording.mcap').map(a => a.getAttribute('href')).sort()).toEqual(['/s/new/recording.mcap', '/s/ref/recording.mcap']);
    expect(screen.getByRole('button', { name: 'Synced' })).toBeInTheDocument();
    // both start at the same time: nothing to choose
    expect(screen.queryByRole('button', { name: 'Same timestamps' })).toBeNull();
    // the panels are hidden in the card
    expect(started[0].viewer.overridePanelState).toHaveBeenCalledWith('blueprint', 'hidden');
  });

  it('downloads Rerun once: the second viewer starts after the first', async () => {
    let downloaded_rerun;
    const { loader, asked } = fakeRerun({ starting: [new Promise(resolve => { downloaded_rerun = resolve; })] });
    const { container } = render(<RecordingViewer {...pair} loader={loader}/>);
    await waitFor(() => expect(asked).toHaveLength(1));
    // the recordings don't wait for it
    await waitFor(() => expect(downloaded).toHaveLength(2));
    expect(asked).toHaveLength(1);
    downloaded_rerun();
    await settled(container);
    expect(asked).toHaveLength(2);
  });

  it('starts the second viewer when the first is closed before it started', async () => {
    const { loader, asked, started } = fakeRerun({ starting: [new Promise(() => {})] });
    const first = render(<RecordingViewer src={pair.src} labels={labels} loader={loader}/>);
    await waitFor(() => expect(asked).toHaveLength(1));
    const second = render(<RecordingViewer src={pair.src_ref} labels={labels} loader={loader}/>);
    first.unmount();
    await settled(second.container);
    expect(started).toHaveLength(1);
  });

  it('plays from the start once both are loaded', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer {...pair} loader={loader}/>);
    await settled(container);
    await waitFor(() => expect(started.flatMap(({ viewer }) => viewer.setTime.mock.calls.map(([o]) => o)).filter(o => o.playState === 'playing')).toHaveLength(1));
  });

  it('offers the same timestamps for recordings of the same time', async () => {
    const { loader } = fakeRerun({ ranges: { 0: [0n, 100n], 1: [20n, 90n] } });
    const { container } = render(<RecordingViewer {...pair} loader={loader}/>);
    await settled(container);
    expect(screen.getByRole('button', { name: 'Same timestamps' })).toBeInTheDocument();
  });

  it('switches A/B: one recording at a time, both loaded', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer {...pair} loader={loader}/>);
    await waitFor(() => expect(started).toHaveLength(2));
    // hidden elements have no accessible name
    const pane = name => container.querySelector(`section[aria-label="${name}: recording.mcap"]`);
    fireEvent.click(screen.getByRole('button', { name: 'A/B' }));
    const pane_ref = pane('main');
    expect(pane_ref).toHaveAttribute('aria-hidden', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'B: main' }));
    await waitFor(() => expect(pane_ref).not.toHaveAttribute('aria-hidden'));
    expect(pane('feature')).toHaveAttribute('aria-hidden', 'true');
    expect(started).toHaveLength(2);
  });

  it('shows the new recording alone without a reference, at the time asked', async () => {
    const { loader, started } = fakeRerun();
    render(<RecordingViewer src="/s/new/recording.rrd" labels={labels} loader={loader} time="end"/>);
    await waitFor(() => expect(started).toHaveLength(1));
    expect(started[0].options.memoryLimit).toBe('2300MiB');
    expect(screen.queryByRole('button', { name: 'A/B' })).toBeNull();
    await waitFor(() => expect(started[0].viewer.setTime).toHaveBeenCalledWith({ timeline: 'log_time', timestampNanos: 10n, playState: 'paused' }));
    // Rerun shows .rrd files while they download
    expect(started[0].viewer.opened).toEqual([`${location.origin}/s/new/recording.rrd`]);
    expect(downloaded).toEqual([]);
  });

  it('goes to a time, for what is around the viewer', async () => {
    const { loader, started } = fakeRerun();
    const ref = createRef();
    const { container } = render(<RecordingViewer ref={ref} src="/s/new/recording.mcap" labels={labels} loader={loader}/>);
    await settled(container);
    await act(async () => { expect(await ref.current.seek(1.5)).toBe(true); });
    expect(started[0].viewer.setTime).toHaveBeenLastCalledWith({ timeline: 'log_time', timestampNanos: 1_500_000_000n, playState: 'paused' });
  });

  it("goes there once people open it, and doesn't open it", async () => {
    const { loader, started } = fakeRerun();
    const ref = createRef();
    const { container } = render(<RecordingViewer {...pair} ref={ref} sizes={{ new: 113e6, reference: 120e6 }} loader={loader}/>);
    const button = await screen.findByRole('button', { name: 'Open both' });
    await act(async () => { expect(await ref.current.seek(1.5)).toBe(false); });
    expect(started).toHaveLength(0);
    fireEvent.click(button);
    await settled(container);
    const calls = started.map(({ viewer }) => viewer.setTime.mock.calls.map(([options]) => options));
    expect(calls[0]).toContainEqual({ timeline: 'log_time', timestampNanos: 1_500_000_000n, playState: 'paused' });
    // it stays there
    expect(calls.flat().filter(options => options.playState === 'playing')).toEqual([]);
  });

  it('A/B shows the side whose time it is', async () => {
    const { loader } = fakeRerun();
    const ref = createRef();
    const { container } = render(<RecordingViewer {...pair} ref={ref} loader={loader}/>);
    await settled(container);
    fireEvent.click(screen.getByRole('button', { name: 'A/B' }));
    const hidden = () => ['feature', 'main'].filter(name => container.querySelector(`section[aria-label="${name}: recording.mcap"]`).getAttribute('aria-hidden') === 'true');
    expect(hidden()).toEqual(['main']);
    await act(async () => { await ref.current.seek(1, 'reference'); });
    expect(hidden()).toEqual(['feature']);
    await act(async () => { await ref.current.seek(1); });
    expect(hidden()).toEqual(['main']);
  });

  it('asks before opening large recordings', async () => {
    const { loader, started } = fakeRerun();
    render(<RecordingViewer {...pair} sizes={{ new: 113e6, reference: 120e6 }} loader={loader}/>);
    expect(await screen.findByText(/These recordings are 113 MB and 120 MB\. Opening them takes about .* of memory/)).toBeInTheDocument();
    expect(started).toHaveLength(0);
    expect(downloaded).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Open both' }));
    await waitFor(() => expect(started).toHaveLength(2));
  });

  it('opens one at a time when both are too much', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer {...pair} sizes={{ new: 390e6, reference: 390e6 }} loader={loader}/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Open feature' }));
    await settled(container);
    expect(downloaded).toEqual(['/s/new/recording.mcap']);
    expect(screen.queryByRole('button', { name: 'Side by side' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'B: main' }));
    await waitFor(() => expect(downloaded).toEqual(['/s/new/recording.mcap', '/s/ref/recording.mcap']));
    expect(started[0].viewer.stop).toHaveBeenCalled();
  });

  it("doesn't open what is too large: it says what to do instead", async () => {
    const { loader, started } = fakeRerun();
    render(<RecordingViewer src="/s/new/recording.mcap" sizes={{ new: 2_000_000_000 }} labels={labels} loader={loader}/>);
    expect(await screen.findByText('This recording is too large to open here')).toBeInTheDocument();
    expect(screen.getByText(/open it in Rerun or Foxglove on your computer/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Download 2.0 GB' })).toHaveAttribute('href', '/s/new/recording.mcap');
    expect(screen.queryByRole('button', { name: 'Open anyway' })).toBeNull();
    expect(started).toHaveLength(0);
  });

  it('opens a recording that may be too large when people want to: alone, downloaded by Rerun', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer {...pair} sizes={{ new: 700e6, reference: 18e6 }} loader={loader}/>);
    expect(await screen.findByText('This recording may be too large to open here')).toBeInTheDocument();
    expect(screen.getByText(/We estimate that it needs about .* the page may be slow or stop/)).toBeInTheDocument();
    await waitFor(() => expect(started).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', { name: 'Open anyway' }));
    await waitFor(() => expect(started).toHaveLength(2));
    // the reference is closed: it has all the memory
    expect(started[0].viewer.stop).toHaveBeenCalled();
    expect(started[1].options.memoryLimit).toBe('2300MiB');
    await settled(container);
    // browsers can't keep files this large for us
    expect(started[1].viewer.opened).toEqual([`${location.origin}/s/new/recording.mcap`]);
    expect(screen.getByRole('button', { name: 'A: feature' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Side by side' })).toBeNull();
    expect(screen.queryByText(/too large/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'B: main' }));
    await waitFor(() => expect(started).toHaveLength(3));
  });

  it('says when Rerun runs out of memory while it opens a recording', async () => {
    const { loader, started } = fakeRerun({ stuck: true });
    render(<RecordingViewer src="/s/new/recording.mcap" sizes={{ new: 700e6 }} labels={labels} loader={loader}/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Open anyway' }));
    await waitFor(() => expect(started[0]?.viewer.opened).toHaveLength(1));
    act(() => { window.dispatchEvent(new ErrorEvent('error', { error: new WebAssembly.RuntimeError('unreachable') })); });
    expect(await screen.findByText('Rerun stopped')).toBeInTheDocument();
    expect(screen.getByText(/It ran out of memory\. Download it/)).toBeInTheDocument();
    expect(started[0].viewer.stop).toHaveBeenCalled();
  });

  it("says when the 3D viewer can't start", async () => {
    const { loader } = fakeRerun({ fail: true });
    render(<RecordingViewer src="/s/new/recording.mcap" labels={labels} loader={loader}/>);
    expect(await screen.findByText(/WebGL 2 is not available/)).toBeInTheDocument();
    expect(screen.getByText(/open it in Rerun or Foxglove/)).toBeInTheDocument();
  });

  it("says when a recording can't be downloaded, and shows the other", async () => {
    const { loader } = fakeRerun();
    const { container } = render(<RecordingViewer {...pair} src_ref="/s/missing/recording.mcap" loader={loader}/>);
    expect(await screen.findByText(/The server doesn't have this file anymore/)).toBeInTheDocument();
    await settled(container);
    expect(screen.getByRole('button', { name: 'From above' })).toBeEnabled();
  });

  it('says when Rerun crashes, instead of its own panel', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer src="/s/new/recording.mcap" labels={labels} loader={loader}/>);
    await settled(container);
    started[0].viewer.ready = false;
    started[0].viewer.parent.innerHTML = '<h1>Rerun has crashed.</h1>';
    expect(await screen.findByText('Rerun stopped', {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.queryByText('Rerun has crashed.')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(started).toHaveLength(2));
  });

  it('says what happened to each recording, once', async () => {
    const outcomes = [];
    const onOutcome = ({ side, outcome, anyway }) => outcomes.push(`${side} ${outcome}${anyway ? ' anyway' : ''}`);
    const { loader } = fakeRerun();
    const { container } = render(<RecordingViewer {...pair} sizes={{ new: 700e6, reference: 120e6 }} loader={loader} onOutcome={onOutcome}/>);
    fireEvent.click(await screen.findByRole('button', { name: 'Open' }));
    await settled(container);
    expect(outcomes).toEqual(['new may_not_fit', 'reference asked', 'reference opened']);
    fireEvent.click(screen.getByRole('button', { name: 'Open anyway' }));
    await waitFor(() => expect(outcomes.slice(3)).toEqual(['new opened anyway']));
    fireEvent.click(screen.getByRole('button', { name: 'B: main' }));
    await settled(container);
    expect(outcomes).toHaveLength(4);
  });

  it('says why a recording failed', async () => {
    const onOutcome = vi.fn();
    const { loader, started } = fakeRerun({ stuck: true });
    render(<RecordingViewer src="/s/new/recording.mcap" sizes={{ new: 9e6 }} labels={labels} loader={loader} onOutcome={onOutcome}/>);
    await waitFor(() => expect(started[0]?.viewer.opened).toHaveLength(1));
    act(() => { window.dispatchEvent(new ErrorEvent('error', { error: new WebAssembly.RuntimeError('unreachable') })); });
    await waitFor(() => expect(onOutcome.mock.calls).toEqual([[{ side: 'new', size: 9e6, outcome: 'out_of_memory', anyway: false }]]));
  });

  it('formats sizes', () => {
    expect(formatSize(512)).toBe('512 B');
    expect(formatSize(17_904_834)).toBe('17.9 MB');
    expect(formatSize(1_234_567_890)).toBe('1.2 GB');
    expect(formatSize(undefined)).toBeUndefined();
  });
});
