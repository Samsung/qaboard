// The controls of the 3D viewers: our keys and speeds, on top of three.js's OrbitControls
import * as THREE from 'three';
import { OrbitControls } from '../threejs';

const WIDTH = 800;
const HEIGHT = 400;
let element;
let camera;
let controls;

const setup = new_camera => {
  camera = new_camera;
  camera.position.set(0, 0, 10);
  controls = new OrbitControls(camera, element);
  controls.update();
};
beforeEach(() => {
  element = document.createElement('div');
  Object.defineProperties(element, { clientWidth: { value: WIDTH }, clientHeight: { value: HEIGHT } });
  element.setPointerCapture = () => {};
  element.releasePointerCapture = () => {};
  document.body.append(element);
  setup(new THREE.PerspectiveCamera(90, WIDTH / HEIGHT, 0.1, 100));
});
afterEach(() => {
  controls.dispose();
  element.remove();
});

// jsdom has no PointerEvent with coordinates
const pointer = (target, type, clientX, clientY, button = 0) =>
  target.dispatchEvent(Object.assign(new MouseEvent(type, { bubbles: true, clientX, clientY, button }), { pointerId: 1, pointerType: 'mouse' }));
const drag = (dx, dy, button) => {
  pointer(element, 'pointerdown', 0, 0, button);
  pointer(document, 'pointermove', dx, dy);
  pointer(document, 'pointerup', dx, dy);
};
const press = keyCode => window.dispatchEvent(new KeyboardEvent('keydown', { keyCode, cancelable: true }));
const wheel = deltaY => element.dispatchEvent(new WheelEvent('wheel', { deltaY, cancelable: true }));

test('a drag across the view turns once around, in a wide view too', () => {
  drag(WIDTH / 4, 0);
  expect(controls.getAzimuthalAngle()).toBeCloseTo(-Math.PI / 2);
  drag(0, HEIGHT / 8);
  expect(controls.getPolarAngle()).toBeCloseTo(Math.PI / 4);
});

test('the wheel zooms by 5% per step, however far the browser scrolls', () => {
  wheel(-100);
  expect(camera.position.z).toBeCloseTo(9.5);
  wheel(-4);
  expect(camera.position.z).toBeCloseTo(9.5 * 0.95);
  wheel(100);
  wheel(100);
  expect(camera.position.z).toBeCloseTo(10);
});

test('W and S move forward and back, A D and arrows sideways, by 7 pixels', () => {
  const pixels = 7 * 20 / HEIGHT;   // the view is 20 high at the target
  press(87);
  expect(controls.target.z).toBeCloseTo(-pixels);
  expect(camera.position.z).toBeCloseTo(10 - pixels);
  press(83);
  expect(controls.target.z).toBeCloseTo(0);
  press(65);
  expect(controls.target.x).toBeCloseTo(-pixels);
  press(39);
  press(68);
  expect(controls.target.x).toBeCloseTo(pixels);
  press(38);
  expect(controls.target.y).toBeCloseTo(pixels);
  press(40);
  expect(controls.target.y).toBeCloseTo(0);
});

test("keys don't stop the page from scrolling, nor work when the controls are disabled or gone", () => {
  expect(press(40)).toBe(true);   // not prevented
  const { y } = controls.target;
  controls.enabled = false;
  press(40);
  controls.enabled = true;
  controls.dispose();
  press(40);
  expect(controls.target.y).toBe(y);
});

test('orthographic views zoom and pan, without moving forward', () => {
  controls.dispose();
  setup(new THREE.OrthographicCamera(-20, 20, 10, -10, 0.1, 100));
  wheel(-100);
  expect(camera.zoom).toBeCloseTo(1 / 0.95);
  press(87);
  expect(controls.target.toArray()).toEqual([0, 0, 0]);
  press(37);
  expect(controls.target.x).toBeCloseTo(-7 * 40 / WIDTH * 0.95);
});

test('with damping, a move is spread over frames and goes as far as the drag, times the speed', () => {
  controls.enableDamping = true;
  controls.dampingFactor = 0.25;
  controls.rotateSpeed = 4;
  drag(WIDTH / 16, 0);
  expect(controls.getAzimuthalAngle()).toBeCloseTo(-Math.PI / 8);   // the first step is the drag's
  for (let i = 0; i < 60; i++) controls.update();
  expect(controls.getAzimuthalAngle()).toBeCloseTo(-Math.PI / 2);
});
