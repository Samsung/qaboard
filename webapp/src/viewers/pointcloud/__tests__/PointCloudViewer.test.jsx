// The point cloud viewer and the page's controls, that its link keeps. The scene, WebGL, is a fake.
import { useEffect, useState } from 'react';
import { act, fireEvent, screen, waitFor } from '@testing-library/react';

import PointCloudViewer from '../PointCloudViewer';
import { renderWithProviders } from '../../../test-utils';

const scenes = [];
vi.mock('../scene', async importOriginal => ({
  ...await importOriginal(),
  PointCloudScene: class {
    constructor(canvas, { onMove }) {
      this.onMove = onMove;
      this.setCamera = vi.fn();
      this.setSides = vi.fn();
      this.view = vi.fn();
      this.camera = { position: [1, 2, 3], target: [0, 0, 0] };
      scenes.push(this);
    }
    getCamera() { return this.camera; }
    setSize() {}
    setClouds() {}
    setColors() {}
    setShown() {}
    setPointSize() {}
    setGrid() {}
    dispose() {}
  },
}));

const ply = `ply\nformat ascii 1.0\nelement vertex 2\nproperty float x\nproperty float y\nproperty float z\nend_header\n0 0 0\n1 1 1\n`;
beforeEach(() => {
  scenes.length = 0;
  vi.stubGlobal('fetch', vi.fn(async () => new Response(ply)));
});

const run = id => ({ id, public_id: `${id}`.repeat(16), output_dir_url: `/s/${id}` });
// the page's controls, each time they change
const onControls = vi.fn();
const controls = () => onControls.mock.lastCall[0];
const Page = ({ initial = {}, ...props }) => {
  const [state, setState] = useState(initial);
  useEffect(() => onControls(state), [state]);
  return [1, 2].map(id => <PointCloudViewer
    key={id} {...props} {...state} output_new={run(id)} output_ref={run(9)} path="map.ply"
    onControlsChange={change => setState(state => ({ ...state, ...change }))}
  />);
};
const show = async props => {
  renderWithProviders(<Page {...props}/>);
  await waitFor(() => expect(screen.getAllByLabelText('Color the points by')).toHaveLength(2));
};

it('colors and lays out all the clouds of the page the same way, from qaboard.yaml until people choose', async () => {
  await show({ color_by: 'height' });
  const selects = () => screen.getAllByLabelText('Color the points by').map(select => select.value);
  expect(selects()).toEqual(['height', 'height']);
  fireEvent.change(screen.getAllByLabelText('Color the points by')[0], { target: { value: 'reference' } });
  expect(selects()).toEqual(['reference', 'reference']);
  fireEvent.click(screen.getAllByRole('radio', { name: 'Side by side' })[1]);
  expect(screen.getAllByRole('radio', { name: 'Side by side' }).map(radio => radio.getAttribute('aria-checked'))).toEqual(['true', 'true']);
  expect(controls()).toEqual({ cloud_color: 'reference', cloud_layout: 'side-by-side' });
});

it("places the link's camera on its own run, and saves where people look from once they stop", async () => {
  const camera = { run: '2'.repeat(16), path: 'map.ply', position: [5, 5, 5], target: [0, 0, 1] };
  await show({ initial: { cloud_camera: camera } });
  const [first, second] = scenes;
  expect(first.setCamera).toHaveBeenCalledWith(null);
  expect(second.setCamera).toHaveBeenCalledWith(camera);

  vi.useFakeTimers();
  onControls.mockClear();
  for (let i = 0; i < 20; i++) {
    first.onMove();
    await act(() => vi.advanceTimersByTimeAsync(30));
  }
  expect(onControls).not.toHaveBeenCalled();
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(onControls).toHaveBeenCalledTimes(1);
  expect(controls()).toEqual({ cloud_camera: { run: '1'.repeat(16), path: 'map.ply', position: [1, 2, 3], target: [0, 0, 0] } });

  // the first view of the other cloud: the link keeps this one's camera
  const reset = screen.getAllByRole('button', { name: 'Reset view' });
  fireEvent.click(reset[1]);
  expect(controls().cloud_camera.run).toBe('1'.repeat(16));
  fireEvent.click(reset[0]);
  expect(controls().cloud_camera).toBeUndefined();
  fireEvent.click(screen.getAllByRole('button', { name: 'Top' })[1]);
  expect(controls().cloud_camera.run).toBe('2'.repeat(16));
});
