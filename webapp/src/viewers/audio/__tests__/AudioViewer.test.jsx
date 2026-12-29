// The audio viewer, with WAVs it decodes itself: jsdom has no Web Audio (nor canvas).
// Run with: cd webapp && npm test -- --run src/viewers/audio
import { act, fireEvent, render, screen, within } from '@testing-library/react';

import { AudioViewer, CompactAudioViewer } from '../AudioViewer';
import { encodeWav } from '../wav';

const sine = (seconds, rate, amplitude) => Float32Array.from({ length: seconds * rate }, (_, i) => amplitude * Math.sin(2 * Math.PI * 440 * i / rate));
// the same noise, late by some samples
const noise = (length, late) => Float32Array.from({ length }, (_, i) => i < late ? 0 : 0.5 * Math.sin((i - late) ** 2));
const files = {
  '/new.wav': encodeWav([sine(2, 8000, 0.5), sine(2, 8000, 0.5)], 8000),
  '/ref.wav': encodeWav([sine(3, 8000, 1)], 16000),
  '/same.wav': encodeWav([sine(2, 8000, 0.5), sine(2, 8000, 0.5)], 8000),
  '/quiet.wav': encodeWav([sine(2, 8000, 0.25), sine(2, 8000, 0.25)], 8000),
  // 4 samples late
  '/late.wav': encodeWav([noise(8000, 4)], 8000),
  '/noise.wav': encodeWav([noise(8000, 0)], 8000),
  '/song.mp3': new TextEncoder().encode('ID3 not really an mp3').buffer,
};

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async url => files[url]
    ? { ok: true, arrayBuffer: async () => files[url].slice(0) }
    : { ok: false, status: 404, statusText: 'NOT FOUND' }));
});
afterEach(() => vi.unstubAllGlobals());

const labels = { new: 'my-branch', reference: 'main' };

describe('the audio viewer', () => {
  it('shows the file and its reference, with their metadata, without moving while it decodes', async () => {
    const { container } = render(<AudioViewer src="/new.wav" src_ref="/ref.wav" labels={labels} caption="step 10"/>);
    // the tracks' places are kept while they decode
    expect(container.querySelectorAll('.qa-audio-lane')).toHaveLength(2);
    expect(screen.getAllByText('decoding…')).toHaveLength(2);
    expect(await screen.findByText(/8 kHz · stereo/)).toBeInTheDocument();
    expect(screen.getByText('my-branch')).toBeInTheDocument();
    expect(screen.getByText('main')).toBeInTheDocument();
    expect(screen.getByText('step 10')).toBeInTheDocument();
    // a sine at 0.5: peak -6 dBFS, RMS -9 dBFS
    expect(screen.getByText(/8 kHz · stereo · 0:02\.000 · peak -6\.0 dBFS · RMS -9\.0 dBFS · -\d+\.\d LUFS/)).toBeInTheDocument();
    expect(screen.getByText(/16 kHz · mono · 0:01\.500 · peak 0\.0 dBFS/)).toBeInTheDocument();
    expect(screen.getByText(/clipped/)).toBeInTheDocument();
    // the shared axis is as long as the longest
    expect(screen.getByRole('slider', { name: 'Position' })).toHaveAttribute('aria-valuetext', '0:00.000 of 0:02.000');
    expect(screen.getByRole('button', { name: 'Play my-branch' })).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'B · main' })).toBeInTheDocument();
    // different rates: no difference, and it says why
    expect(screen.getByLabelText('Difference')).toBeDisabled();
  });

  it('matches loudness by default, and says by how much', async () => {
    render(<AudioViewer src="/new.wav" src_ref="/quiet.wav" labels={labels}/>);
    // 6 dB louder: played 6 dB quieter
    expect(await screen.findByText('−6.0 dB to match')).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Match loudness'));
    expect(screen.queryByText('−6.0 dB to match')).not.toBeInTheDocument();
  });

  it('switches what is heard, and seeks, with the keyboard', async () => {
    render(<AudioViewer src="/new.wav" src_ref="/ref.wav" labels={labels}/>);
    await screen.findByText(/16 kHz/);
    const position = screen.getByRole('slider', { name: 'Position' });
    expect(screen.getByRole('radio', { name: 'A · my-branch' })).toHaveAttribute('aria-checked', 'true');
    fireEvent.keyDown(position, { key: 'b' });
    expect(screen.getByRole('radio', { name: 'B · main' })).toHaveAttribute('aria-checked', 'true');
    fireEvent.keyDown(position, { key: 'ArrowRight' });
    expect(position).toHaveAttribute('aria-valuetext', '0:01.000 of 0:02.000');
    fireEvent.keyDown(position, { key: 'ArrowRight', shiftKey: true });
    expect(position).toHaveAttribute('aria-valuetext', '0:02.000 of 0:02.000');
    fireEvent.keyDown(position, { key: '0' });
    expect(position).toHaveAttribute('aria-valuetext', '0:00.000 of 0:02.000');
    fireEvent.keyDown(position, { key: '?' });
    expect(within(screen.getByRole('dialog', { name: 'Keyboard shortcuts' })).getByText('Match loudness')).toBeInTheDocument();
    fireEvent.keyDown(position, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('has its position slider next to the buttons of the tracks, and gives it the keyboard after a click', async () => {
    render(<AudioViewer src="/new.wav" src_ref="/ref.wav" labels={labels}/>);
    await screen.findByText(/16 kHz/);
    const position = screen.getByRole('slider', { name: 'Position' });
    expect(position).toBeEmptyDOMElement();
    fireEvent.click(screen.getByText(/16 kHz/));
    expect(position).toHaveFocus();
  });

  it('zooms in and out', async () => {
    render(<AudioViewer src="/new.wav" labels={labels}/>);
    await screen.findByText(/8 kHz/);
    // around the playhead
    fireEvent.click(screen.getByRole('button', { name: 'Zoom in' }));
    expect(screen.getByText('0:00.000–0:01.000')).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('slider', { name: 'Position' }), { key: '+' });
    expect(screen.getByText('0:00.000–0:00.500')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show everything' }));
    expect(screen.queryByText(/–0:00.500/)).not.toBeInTheDocument();
  });

  it('shows the difference of tracks at the same rate', async () => {
    render(<AudioViewer src="/new.wav" src_ref="/same.wav" labels={labels}/>);
    await screen.findAllByText(/8 kHz/);
    await act(async () => fireEvent.click(screen.getByLabelText('Difference')));
    // computed off the render, and it says so meanwhile
    expect(screen.getByText('computing the difference…')).toBeInTheDocument();
    expect(await screen.findByText('identical samples')).toBeInTheDocument();
    expect(screen.queryByText('computing the difference…')).not.toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Δ · Difference' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: 'Spectrogram' }));
    expect(screen.getByText(/louder in my-branch/)).toBeInTheDocument();
  });

  it('opens on the view, the difference and the region it is given, and says what people change', async () => {
    const onViewChange = vi.fn(), onDifferenceChange = vi.fn(), onSelectionChange = vi.fn();
    render(<AudioViewer
      src="/new.wav" src_ref="/same.wav" labels={labels} view="spectrogram" onViewChange={onViewChange}
      difference onDifferenceChange={onDifferenceChange} region={{ start: 0.5, end: 1 }} onSelectionChange={onSelectionChange}
    />);
    expect(await screen.findByText('identical samples')).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'Spectrogram' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('slider', { name: 'Position' })).toHaveAttribute('aria-valuetext', '0:00.500 of 0:02.000');
    const loop = screen.getByRole('button', { name: 'Loop the selection' });
    expect(loop).toHaveAttribute('aria-pressed', 'true');
    // nothing is said until people do something
    expect(onSelectionChange).not.toHaveBeenCalled();

    fireEvent.click(loop);
    expect(onSelectionChange).toHaveBeenLastCalledWith({ start: 0.5, end: 1, loop: false });
    fireEvent.click(screen.getByRole('button', { name: 'Clear the selection' }));
    expect(onSelectionChange).toHaveBeenLastCalledWith(null);
    // the page decides
    fireEvent.click(screen.getByRole('radio', { name: 'Waveform' }));
    expect(onViewChange).toHaveBeenCalledWith('waveform');
    expect(screen.getByRole('radio', { name: 'Spectrogram' })).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(screen.getByLabelText('Difference'));
    expect(onDifferenceChange).toHaveBeenCalledWith(false);
  });

  it('ignores a region after the end of the file, and zooms on one too short to see', async () => {
    const { unmount } = render(<AudioViewer src="/new.wav" labels={labels} region={{ start: 5, end: 6 }}/>);
    await screen.findByText(/8 kHz/);
    expect(screen.getByRole('button', { name: 'Loop the selection' })).toBeDisabled();
    unmount();
    render(<AudioViewer src="/new.wav" labels={labels} region={{ start: 1, end: 1.02 }}/>);
    expect(await screen.findByText('0:00.980–0:01.040')).toBeInTheDocument();
  });

  it('goes from one preset region to the next, and loops them', async () => {
    const onSelectionChange = vi.fn();
    render(<AudioViewer
      src="/new.wav" labels={labels} onSelectionChange={onSelectionChange}
      regions={[{ label: 'Double talk', start: 0.5, end: 1 }, { start: 1, end: 1.5 }, { label: 'Too late', start: 8, end: 9 }]}
    />);
    await screen.findByText(/8 kHz/);
    const presets = within(screen.getByRole('group', { name: 'Regions' }));
    // those after the end of the file aren't offered, those without a label say their times
    expect(presets.getAllByRole('button').map(button => button.textContent)).toEqual(['Double talk', '0:01.000–0:01.500']);
    fireEvent.click(presets.getByRole('button', { name: 'Double talk' }));
    expect(onSelectionChange).toHaveBeenLastCalledWith({ start: 0.5, end: 1, loop: true });
    const position = screen.getByRole('slider', { name: 'Position' });
    expect(position).toHaveAttribute('aria-valuetext', '0:00.500 of 0:02.000');
    fireEvent.keyDown(position, { key: ']' });
    expect(onSelectionChange).toHaveBeenLastCalledWith({ start: 1, end: 1.5, loop: true });
    expect(position).toHaveAttribute('aria-valuetext', '0:01.000 of 0:02.000');
    fireEvent.keyDown(position, { key: ']' });
    expect(presets.getByRole('button', { name: 'Double talk' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(presets.getByRole('button', { name: 'Double talk' }));
    expect(onSelectionChange).toHaveBeenLastCalledWith(null);
  });

  it('draws waveforms in dB, on demand, and tells the app that remembers it', async () => {
    const onWaveformDb = vi.fn();
    render(<AudioViewer src="/quiet.wav" labels={labels} onWaveformDb={onWaveformDb}/>);
    await screen.findByText(/8 kHz/);
    fireEvent.click(screen.getByLabelText('dB scale'));
    expect(screen.getByLabelText('dB scale')).toBeChecked();
    expect(onWaveformDb).toHaveBeenCalledWith(true);
    // it's the waveform's
    fireEvent.click(screen.getByRole('radio', { name: 'Spectrogram' }));
    expect(screen.queryByLabelText('dB scale')).not.toBeInTheDocument();
  });

  it('subtracts the sounds once aligned, on demand', async () => {
    render(<AudioViewer src="/late.wav" src_ref="/noise.wav" labels={labels}/>);
    await screen.findAllByText(/8 kHz/);
    expect(screen.queryByLabelText('Align')).not.toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByLabelText('Difference')));
    expect(await screen.findByText(/^peak -?\d/)).toBeInTheDocument();
    expect(screen.getByLabelText('Align')).not.toBeChecked();
    await act(async () => fireEvent.click(screen.getByLabelText('Align')));
    expect(await screen.findByText('aligned: my-branch is 4 samples (0.5 ms) late')).toBeInTheDocument();
    expect(screen.getByText('identical samples')).toBeInTheDocument();
  });

  it('shows the file alone without a reference, or when it is missing', async () => {
    const { unmount } = render(<AudioViewer src="/new.wav" labels={labels}/>);
    expect(await screen.findByText(/8 kHz/)).toBeInTheDocument();
    expect(screen.queryByRole('radio', { name: /^A/ })).not.toBeInTheDocument();
    unmount();
    render(<AudioViewer src="/new.wav" src_ref="/missing.wav" labels={labels}/>);
    expect(await screen.findByText(/Could not load main: 404 NOT FOUND/)).toBeInTheDocument();
    expect(screen.getByText(/8 kHz/)).toBeInTheDocument();
  });

  it("falls back to the browser's player when it can't decode", async () => {
    const onError = vi.fn();
    const { container } = render(<AudioViewer src="/song.mp3" src_ref="/ref.wav" labels={labels} onError={onError}/>);
    expect(await screen.findByText(/This browser can't decode the file/)).toBeInTheDocument();
    expect(container.querySelectorAll('audio[controls]')).toHaveLength(2);
    expect(screen.getByLabelText('Play my-branch')).toHaveAttribute('src', '/song.mp3');
    expect(onError).toHaveBeenCalledTimes(1);
  });
});

describe('when the app pauses it', () => {
  const card = (paused, src) => <AudioViewer src={src} labels={labels} paused={paused}/>;

  it('stops, and stays where it was', async () => {
    const node = () => ({ gain: { value: 1, setTargetAtTime() {} }, connect() {}, disconnect() {}, start() {}, stop: vi.fn() });
    const sources = [];
    vi.stubGlobal('AudioContext', class {
      state = 'running';
      currentTime = 0;
      createGain = node;
      createBuffer = () => ({ duration: 2, copyToChannel() {} });
      createBufferSource = () => { sources.push(node()); return sources.at(-1); };
    });
    const { rerender } = render(card(false, '/new.wav'));
    await screen.findByText(/8 kHz · stereo/);
    // the player is created in an effect, after the text shows
    await act(async () => {});
    fireEvent.click(screen.getByRole('button', { name: /^Play/ }));
    expect(screen.getByRole('button', { name: /^Pause/ })).toBeInTheDocument();
    expect(sources[0].stop).not.toHaveBeenCalled();
    rerender(card(true, '/new.wav'));
    expect(sources[0].stop).toHaveBeenCalled();
    rerender(card(false, '/new.wav'));
    expect(await screen.findByRole('button', { name: /^Play/ })).toBeInTheDocument();
  });

  it("also with the browser's player", async () => {
    const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    const { rerender } = render(card(false, '/song.mp3'));
    await screen.findByText(/This browser can't decode the file/);
    expect(pause).not.toHaveBeenCalled();
    rerender(card(true, '/song.mp3'));
    expect(pause).toHaveBeenCalledTimes(1);
    pause.mockRestore();
  });
});

describe('the compact audio viewer', () => {
  it('is a row with play and A/B, that expands into the full viewer', async () => {
    render(<CompactAudioViewer src="/new.wav" src_ref="/quiet.wav" labels={labels} caption="sample 3" onExpand={() => {}}/>);
    expect(screen.getByText('sample 3')).toBeInTheDocument();
    expect(await screen.findByText('0:02.0')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Hear my-branch' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Hear main' }));
    expect(screen.getByRole('button', { name: 'Hear main' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('expands in place with AudioViewer compact', async () => {
    render(<AudioViewer compact src="/new.wav" labels={labels}/>);
    await screen.findByText('0:02.0');
    fireEvent.click(screen.getByRole('button', { name: 'Expand' }));
    expect(await screen.findByText(/8 kHz · stereo/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Collapse' }));
    expect(screen.getByRole('button', { name: 'Expand' })).toBeInTheDocument();
  });
});
