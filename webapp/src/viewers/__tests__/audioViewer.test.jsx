// The audio viewer in QA-Board: qaboard.yaml's options, the page's controls, the runs' preset regions.
import { useEffect, useState } from 'react';
import { fireEvent, render as renderIn, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import AudioFileViewer, { timeRegions } from '../audio-viewer';
import { presetRegions } from '../images/regionProviders';
import { encodeWav } from '../audio/wav';

const sound = encodeWav([new Float32Array(16000).fill(0.5)], 8000);
beforeEach(() => vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, arrayBuffer: async () => sound.slice(0) }))));
afterEach(() => vi.unstubAllGlobals());

const render = node => {
  const client = new QueryClient();
  return renderIn(node, { wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> });
};
const run = (id, more) => ({ id, public_id: `${id}`.repeat(16), output_dir_url: `/s/${id}`, ...more });
// the page's controls, each time they change
const onControls = vi.fn();
const controls = () => onControls.mock.lastCall[0];
const Page = ({ runs, initial = {}, ...props }) => {
  const [state, setState] = useState(initial);
  useEffect(() => onControls(state), [state]);
  return runs.map(output => <div key={output.id} data-testid={`run-${output.id}`}>
    <AudioFileViewer {...props} {...state} output_new={output} path="out.wav" onControlsChange={changes => setState(state => ({ ...state, ...changes }))}/>
  </div>);
};
const spectrograms = () => screen.getAllByRole('radio', { name: 'Spectrogram' }).map(radio => radio.getAttribute('aria-checked'));

it('opens on the view of qaboard.yaml, until people choose for all the sounds of the page', async () => {
  render(<Page runs={[run(1), run(2)]} view="spectrogram"/>);
  await screen.findAllByText(/8 kHz/);
  expect(spectrograms()).toEqual(['true', 'true']);
  fireEvent.click(screen.getAllByRole('radio', { name: 'Waveform' })[0]);
  expect(controls()).toEqual({ audio_view: 'waveform' });
  expect(spectrograms()).toEqual(['false', 'false']);
});

it('opens on the difference with `mode: difference`, as images do, until people choose', async () => {
  render(<Page runs={[run(1)]} output_ref={run(2)} mode="difference"/>);
  await screen.findAllByText(/8 kHz/);
  const difference = screen.getByLabelText('Difference');
  await waitFor(() => expect(difference).toBeChecked());
  fireEvent.click(difference);
  expect(controls()).toEqual({ audio_difference: false });
  expect(difference).not.toBeChecked();
});

it("shows the page's region on its own run only, and keeps the last one", async () => {
  render(<Page runs={[run(1, { test_input_metadata: { roi: [{ label: 'Double talk', start: 0.5, end: 1 }] } }), run(2)]} initial={{ audio_region: { run: '2'.repeat(16), path: 'out.wav', start: 1, end: 1.5 } }}/>);
  await screen.findAllByText(/8 kHz/);
  const [first, second] = screen.getAllByRole('button', { name: 'Loop the selection' });
  expect(first).toBeDisabled();
  expect(second).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: 'Double talk' }));
  expect(controls().audio_region).toEqual({ run: '1'.repeat(16), path: 'out.wav', start: 0.5, end: 1 });
  // clearing the other sound's doesn't forget this one
  fireEvent.click(screen.getAllByRole('button', { name: 'Clear the selection' })[1]);
  expect(controls().audio_region.run).toBe('1'.repeat(16));
  fireEvent.click(screen.getByRole('button', { name: 'Clear the selection' }));
  expect(controls().audio_region).toBeUndefined();
});

it('ignores links and options that mean nothing', async () => {
  render(<Page runs={[run(1)]} view="cepstrum" initial={{ audio_view: 3, audio_region: { run: 1, path: 'out.wav', start: 'x', end: null } }}/>);
  await screen.findByText(/8 kHz/);
  expect(screen.getByRole('radio', { name: 'Waveform' })).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByRole('button', { name: 'Loop the selection' })).toBeDisabled();
});

it('tells the regions of sounds from those of images, under the same key', () => {
  const output = run(1, { test_input_metadata: { roi: [{ x: 0, y: 0, w: 10, h: 10, label: 'Sky' }] }, configurations: ['base', { roi: [{ label: 'Double talk', start: 6, end: 8 }, { start: 3, end: 2 }] }] });
  expect(timeRegions(output)).toEqual([{ label: 'Double talk', start: 6, end: 8 }]);
  expect(presetRegions(output).map(region => region.label)).toEqual(['Sky']);
});
