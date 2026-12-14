// The recording viewer with a fake Rerun viewer (jsdom has no WebGL): what it starts, with which options, and what it
// shows around it. The real viewer is checked in e2e/recordings.spec.js.
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { RecordingViewer, formatSize } from '../RecordingViewer';

const fakeRerun = ({ fail } = {}) => {
  const started = [];
  class WebViewer {
    constructor() {
      this.listeners = {};
      this.time = undefined;
      this.setTime = vi.fn(async () => {});
      this.overridePanelState = vi.fn();
      this.stop = vi.fn();
    }
    async start(src, parent, options) {
      if (fail) throw new Error('WebGL 2 is not available');
      started.push({ src, options, viewer: this });
      parent.appendChild(document.createElement('canvas'));
    }
    on(event, callback) {
      (this.listeners[event] ??= []).push(callback);
      return () => {};
    }
    async getState() {
      return {
        activeStoreId: 'r',
        loading: [],
        recordings: [{ storeId: 'r', timelines: [{ name: 'log_time', timeType: 'timestamp', timeRange: { start: 0n, end: 10n } }], currentTime: { timeline: 'log_time', time: 0n } }],
        views: [],
      };
    }
    async getBlueprint() { return { blueprint: {} }; }
    async setBlueprint() { return {}; }
  }
  return { loader: async () => ({ WebViewer }), started };
};

const labels = { new: 'feature', reference: 'main', colors: { new: '#2d72d2', reference: '#9752fe' } };

describe('the recording viewer', () => {
  it('shows the new recording next to the reference, synced, and offline', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer src="/s/new/recording.mcap" src_ref="/s/ref/recording.mcap" labels={labels} sizes={{ new: 9_712_452 }} loader={loader}/>);
    await waitFor(() => expect(started).toHaveLength(2));
    expect(started.map(s => s.src).sort()).toEqual([`${location.origin}/s/new/recording.mcap`, `${location.origin}/s/ref/recording.mcap`]);
    // no usage data, no update checks: servers can be offline
    for (const { options } of started) {
      expect(options).toMatchObject({ analytics: 'off', checkForUpdatesOnStartup: false, hideWelcomeScreen: true });
      // two viewers share a page's memory
      expect(options.memoryLimit).toBe('1500MiB');
    }
    expect(screen.getByRole('region', { name: 'feature: recording.mcap' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'main: recording.mcap' })).toBeInTheDocument();
    expect(screen.getByText('9.7 MB')).toBeInTheDocument();
    expect(screen.getAllByLabelText('Download recording.mcap').map(a => a.getAttribute('href')).sort()).toEqual(['/s/new/recording.mcap', '/s/ref/recording.mcap']);
    expect(screen.getByRole('button', { name: /Time synced/ })).toBeInTheDocument();
    // the panels are hidden in the card
    await waitFor(() => expect(started[0].viewer.overridePanelState).toHaveBeenCalledWith('blueprint', 'hidden'));
    // loaded: ready for tests and screenshots
    await waitFor(() => expect(container.querySelector('[data-loaded]')).not.toBeNull());
  });

  it('switches A/B: one recording at a time, both loaded', async () => {
    const { loader, started } = fakeRerun();
    const { container } = render(<RecordingViewer src="/s/new/recording.mcap" src_ref="/s/ref/recording.mcap" labels={labels} loader={loader}/>);
    await waitFor(() => expect(started).toHaveLength(2));
    // hidden elements have no accessible name
    const pane = name => container.querySelector(`section[aria-label="${name}: recording.mcap"]`);
    fireEvent.click(screen.getByRole('button', { name: 'A/B' }));
    const pane_ref = pane('main');
    expect(pane_ref).toHaveAttribute('aria-hidden', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'B: main' }));
    expect(pane_ref).not.toHaveAttribute('aria-hidden');
    expect(pane('feature')).toHaveAttribute('aria-hidden', 'true');
    expect(started).toHaveLength(2);
  });

  it('shows the new recording alone without a reference, at the time asked', async () => {
    const { loader, started } = fakeRerun();
    render(<RecordingViewer src="/s/new/recording.rrd" labels={labels} loader={loader} time="end"/>);
    await waitFor(() => expect(started).toHaveLength(1));
    expect(started[0].options.memoryLimit).toBeUndefined();
    expect(screen.queryByRole('button', { name: 'A/B' })).toBeNull();
    await waitFor(() => expect(started[0].viewer.setTime).toHaveBeenCalledWith({ timeline: 'log_time', timestampNanos: 10n, playState: 'paused' }));
  });

  it("says when the 3D viewer can't start", async () => {
    const { loader } = fakeRerun({ fail: true });
    render(<RecordingViewer src="/s/new/recording.mcap" labels={labels} loader={loader}/>);
    expect(await screen.findByText(/WebGL 2 is not available/)).toBeInTheDocument();
    expect(screen.getByText(/Download the file to open it in Rerun or Foxglove/)).toBeInTheDocument();
  });

  it('formats sizes', () => {
    expect(formatSize(512)).toBe('512 B');
    expect(formatSize(17_904_834)).toBe('17.9 MB');
    expect(formatSize(1_234_567_890)).toBe('1.2 GB');
    expect(formatSize(undefined)).toBeUndefined();
  });
});
