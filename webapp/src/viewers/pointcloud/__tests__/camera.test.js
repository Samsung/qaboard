// The camera of the point clouds, kept in links. Without WebGL: a renderer that draws nothing
import * as THREE from 'three';

import { frame_of, is_camera, PointCloudScene } from '../scene';

vi.mock('../../threejs', async importOriginal => ({
  ...await importOriginal(),
  createRenderer: () => Object.fromEntries(['setPixelRatio', 'setSize', 'render', 'setViewport', 'setScissor', 'setScissorTest', 'dispose', 'forceContextLoss'].map(name => [name, () => {}])),
}));

const clouds = { new: { positions: Float32Array.from([0, 0, 0, 20, 12, 3]), count: 2, origin: [0, 0, 0] } };
const sides = [['new'], ['reference']];
let scenes = [];
const scene = (options, camera) => {
  const canvas = document.createElement('canvas');
  Object.defineProperties(canvas, { clientWidth: { value: 800 }, clientHeight: { value: 400 } });
  canvas.setPointerCapture = () => {};
  canvas.releasePointerCapture = () => {};
  document.body.append(canvas);
  const created = new PointCloudScene(canvas, options);
  scenes.push([created, canvas]);
  created.setSize(800, 400);
  created.setCamera(camera);
  created.setClouds(clouds, frame_of(clouds));
  return created;
};
afterEach(() => {
  scenes.forEach(([created, canvas]) => {
    created.dispose();
    canvas.remove();
  });
  scenes = [];
});
const pointer = (target, type, clientX, clientY) =>
  target.dispatchEvent(Object.assign(new MouseEvent(type, { bubbles: true, clientX, clientY }), { pointerId: 1, pointerType: 'mouse' }));
const turn = created => {
  const [, canvas] = scenes.find(([other]) => other === created);
  pointer(canvas, 'pointerdown', 0, 0);
  pointer(document, 'pointermove', 120, 40);
  pointer(document, 'pointerup', 120, 40);
};
const seen = ({ camera, controls, half_height }) => [...camera.position.toArray(), ...controls.target.toArray(), camera.isOrthographicCamera ? half_height / camera.zoom : 0];
const expectSame = (a, b) => seen(a).forEach((value, i) => expect(value).toBeCloseTo(seen(b)[i], 1));

it('shows a link what the sender saw: turned, from above, overlaid or side by side', () => {
  for (const split of [false, true]) for (const view of ['home', 'top']) {
    const sender = scene();
    if (split) sender.setSides(sides);
    sender.view(view);
    turn(sender);
    const camera = JSON.parse(JSON.stringify(sender.getCamera()));
    // the clouds come, then the reference's: the view splits
    const receiver = scene({}, camera);
    if (split) receiver.setSides(sides);
    expect(receiver.camera.isOrthographicCamera ?? false).toBe(view === 'top');
    expectSame(receiver, sender);
  }
});

it('says when people move the camera, not when the app does', () => {
  const onMove = vi.fn();
  const created = scene({ onMove });
  created.setSides(sides);
  created.view('top');
  created.setSides(null);
  expect(onMove).not.toHaveBeenCalled();
  turn(created);
  expect(onMove).toHaveBeenCalled();
});

it('ignores what is not a camera', () => {
  for (const camera of [null, {}, { position: [0, 0, 1] }, { position: [0, 0, 'x'], target: [0, 0, 0] }, { position: [1, 1, 1], target: [1, 1, 1] }, { position: [0, 0, 1], target: [0, 0, 0], height: 0 }])
    expect(is_camera(camera)).toBe(false);
  expectSame(scene({}, { position: [0, 0, 1] }), scene());
});

it('sees the whole cloud from the first view, one view or two', () => {
  for (const split of [null, sides]) {
    const created = scene();
    created.setSides(split);
    created.view('home');
    created.camera.updateMatrixWorld();
    const { min, max } = created.bounds.box;
    const corners = [min.x, max.x].flatMap(x => [min.y, max.y].flatMap(y => [min.z, max.z].map(z => new THREE.Vector3(x, y, z).project(created.camera))));
    const furthest = Math.max(...corners.flatMap(({ x, y }) => [Math.abs(x), Math.abs(y)]));
    expect(furthest).toBeLessThan(1);
    // and it fills the view
    expect(furthest).toBeGreaterThan(0.85);
  }
});
