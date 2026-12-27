// The 3D view of point clouds (three.js), z up. It draws on demand: when the camera moves or something changes, at
// most once per frame, never in a loop. With two sides (new | reference), both halves share the camera.
import * as THREE from 'three';

import { createRenderer, OrbitControls } from '../threejs';
import { nice_step } from './colors';

// Where the camera looks from, towards the clouds' center
const DIRECTIONS = {
  home: [-0.45, -1.1, 1.0],     // from the south-west, above
  top: [0, -1e-4, 1],           // down the z axis, y up on screen
  front: [0, -1, 0],            // along +y: x to the right, z up
  side: [1, 0, 0],              // along -x: y to the right, z up
};

const KEYS = ['groundtruth', 'reference', 'new'];

// Where clouds go in the scene: one frame, the first cloud's (clouds read with an origin, see cloud.js, are shifted),
// their box, a grid on the ground (the lowest z) with cells of 1, 2 or 5 times a power of 10, and where the axes go:
// at the files' origin, or at a corner of the grid when the origin is far from the points
export const frame_of = clouds => {
  const first = clouds.new ?? clouds.reference ?? clouds.groundtruth;
  if (!first) return null;
  const origin = first.origin;
  const shifts = {};
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  for (const key of KEYS) {
    const cloud = clouds[key];
    if (!cloud) continue;
    const shift = cloud.origin.map((v, a) => v - origin[a]);
    shifts[key] = shift;
    const { positions } = cloud;
    for (let i = 0; i < positions.length; i += 3) {
      for (let a = 0; a < 3; a++) {
        const v = positions[i + a] + shift[a];
        if (v < min[a]) min[a] = v;
        if (v > max[a]) max[a] = v;
      }
    }
  }
  const extent = [0, 1, 2].map(a => max[a] - min[a]);
  const step = nice_step(Math.max(extent[0], extent[1]), 10);
  const grid_min = [Math.floor(min[0] / step) * step, Math.floor(min[1] / step) * step];
  const divisions = Math.max(1, Math.ceil(Math.max(max[0] - grid_min[0], max[1] - grid_min[1]) / step));
  const size = divisions * step;
  // the files' (0, 0, 0)
  const zero = origin.map(v => -v);
  const near = zero[0] >= grid_min[0] - step && zero[0] <= grid_min[0] + size + step
    && zero[1] >= grid_min[1] - step && zero[1] <= grid_min[1] + size + step
    && zero[2] >= min[2] - size && zero[2] <= max[2] + size;
  return {
    origin, shifts, min, max, extent,
    grid: { step, divisions, size, center: [grid_min[0] + size / 2, grid_min[1] + size / 2, min[2]] },
    axes: { at: near ? zero : [grid_min[0], grid_min[1], min[2]], at_origin: near },
  };
};

// How far from the box's center a camera in this direction sees it whole, z up, with some room around.
// half_height: what it sees above its axis at a distance of 1; aspect: the view's width over its height
export const fit_distance = (box, direction, half_height, aspect) => {
  const right = new THREE.Vector3(0, 0, 1).cross(direction).normalize();
  const up = direction.clone().cross(right);
  const center = box.getCenter(new THREE.Vector3());
  let distance = 0;
  for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) {
    const corner = new THREE.Vector3(x, y, z).sub(center);
    const needed = Math.max(Math.abs(corner.dot(right)) / aspect, Math.abs(corner.dot(up))) / half_height;
    distance = Math.max(distance, needed * 1.05 + corner.dot(direction));
  }
  return distance;
};

// The scene people last turned with the mouse. The arrow keys move all the page's clouds: only this one says so
let last_turned = null;

const is_point = value => Array.isArray(value) && value.length === 3 && value.every(Number.isFinite);
// Whether it's a camera, e.g. from a link: see getCamera
export const is_camera = camera => is_point(camera?.position) && is_point(camera?.target) && camera.position.some((v, i) => v !== camera.target[i])
  && (camera.height === undefined || (Number.isFinite(camera.height) && camera.height > 0));

export class PointCloudScene {
  // onMove: called when people move the camera, many times per second
  constructor(canvas, { onMove } = {}) {
    this.renderer = createRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.scene = new THREE.Scene();
    // perspective for the 3D view, orthographic for top, front and side views: there, distances are to scale
    this.perspective = new THREE.PerspectiveCamera(40, 1, 0.01, 1000);
    this.orthographic = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.01, 1000);
    this.perspective.up.set(0, 0, 1);
    this.orthographic.up.set(0, 0, 1);
    this.camera = this.perspective;
    this.half_height = 1;   // of the orthographic view, at zoom 1
    this.controls = new OrbitControls(this.camera, canvas);
    this.placing = false; // the camera moves because we place it, not people
    this.controls.addEventListener('change', () => {
      this.render();
      if (!this.placing) this.placed = null;
      if (!this.placing && last_turned === this) onMove?.();
    });
    this.controls.addEventListener('start', () => { last_turned = this; });
    this.first_camera = null;
    this.placed = null;   // the view() we show, until people move it
    this.layers = {};     // key: { points, positions, colors }
    this.helpers = new THREE.Group();
    this.scene.add(this.helpers);
    this.sides = null;    // [keys on the left, keys on the right], or null for one view
    this.size = { width: 1, height: 1 };
    this.bounds = null;
    this.frame = null;
    this.frames = 0;      // how many times we drew: for tests and measurements
    this.is_dark = false;
    this.show_grid = true;
  }

  render() {
    if (this.frame !== null || this.disposed) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = null;
      this.draw();
    });
  }

  draw() {
    const { width, height } = this.size;
    const renderer = this.renderer;
    const shown = keys => {
      for (const [key, layer] of Object.entries(this.layers))
        layer.points.visible = layer.shown && (!keys || keys.includes(key));
    };
    this.setAspect((this.sides ? width / 2 : width) / height);
    if (!this.sides) {
      renderer.setScissorTest(false);
      renderer.setViewport(0, 0, width, height);
      shown(null);
      renderer.render(this.scene, this.camera);
    } else {
      const half = width / 2;
      renderer.setScissorTest(true);
      this.sides.forEach((keys, s) => {
        renderer.setViewport(s * half, 0, half, height);
        renderer.setScissor(s * half, 0, half, height);
        shown(keys);
        renderer.render(this.scene, this.camera);
      });
      renderer.setScissorTest(false);
    }
    this.frames++;
  }

  setAspect(aspect) {
    const camera = this.camera;
    if (camera.isOrthographicCamera) {
      camera.left = -this.half_height * aspect;
      camera.right = this.half_height * aspect;
      camera.top = this.half_height;
      camera.bottom = -this.half_height;
    } else camera.aspect = aspect;
    camera.updateProjectionMatrix();
  }

  // Our own views still show everything, e.g. when people turn their phone. Theirs stay where they are
  setSize(width, height) {
    this.size = { width, height };
    this.renderer.setSize(width, height, false);
    if (this.placed) this.view(this.placed);
    this.render();
  }

  // clouds: { key: { positions } }, frame: frame_of(clouds)
  setClouds(clouds, frame) {
    for (const [key, layer] of Object.entries(this.layers)) {
      if (clouds[key]?.positions === layer.positions) continue;
      this.scene.remove(layer.points);
      layer.points.geometry.dispose();
      layer.points.material.dispose();
      delete this.layers[key];
    }
    for (const [key, { positions }] of Object.entries(clouds)) {
      if (this.layers[key] || !positions) continue;
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
      const material = new THREE.PointsMaterial({ size: this.point_size ?? 2, sizeAttenuation: false });
      const points = new THREE.Points(geometry, material);
      points.renderOrder = KEYS.indexOf(key);
      this.scene.add(points);
      this.layers[key] = { points, positions, shown: true };
    }
    for (const [key, { points }] of Object.entries(this.layers)) points.position.set(...(frame?.shifts[key] ?? [0, 0, 0]));
    const had_frame = !!this.frame_;
    this.frame_ = frame;
    if (frame) {
      const box = new THREE.Box3(new THREE.Vector3(...frame.min), new THREE.Vector3(...frame.max));
      this.bounds = { box, center: box.getCenter(new THREE.Vector3()), radius: box.getBoundingSphere(new THREE.Sphere()).radius || 1 };
    } else this.bounds = null;
    this.updateHelpers();
    if (!had_frame && frame) {
      if (this.first_camera) this.setCamera(this.first_camera);
      else this.view('home');
    }
    this.render();
  }

  // colors: a function that writes r g b bytes in the array it gets, or null for the solid `color`
  setColors(key, { fill, color }) {
    const layer = this.layers[key];
    if (!layer) return;
    const { geometry, material } = layer.points;
    if (fill) {
      // one buffer per cloud, updated in place: the GPU keeps one too
      let attribute = geometry.getAttribute('color');
      if (!attribute) {
        attribute = new THREE.BufferAttribute(new Uint8Array(layer.positions.length), 3, true);
        geometry.setAttribute('color', attribute);
      }
      fill(attribute.array);
      attribute.needsUpdate = true;
      if (!material.vertexColors) {
        material.vertexColors = true;
        material.needsUpdate = true;
      }
      material.color.set(0xffffff);
    } else {
      if (material.vertexColors) {
        material.vertexColors = false;
        material.needsUpdate = true;
      }
      material.color.set(color);
    }
    this.render();
  }

  setShown(key, shown) {
    if (this.layers[key]) this.layers[key].shown = shown;
    this.render();
  }

  setPointSize(size) {
    this.point_size = size;
    for (const { points } of Object.values(this.layers)) points.material.size = size;
    this.render();
  }

  // [[keys], [keys]] for two halves, or null. The camera stays where it is, and the view shows as much as before
  // horizontally: it moves back (or zooms out) when the view gets narrower
  setSides(sides) {
    if (!!sides === !!this.sides) return;
    const { width, height } = this.size;
    const before = (this.sides ? width / 2 : width) / height;
    const after = (sides ? width / 2 : width) / height;
    this.sides = sides;
    if (this.camera.isOrthographicCamera) this.half_height *= before / after;
    else {
      const target = this.controls.target;
      const offset = this.camera.position.clone().sub(target).multiplyScalar(before / after);
      this.camera.position.copy(target).add(offset);
      this.camera.far *= Math.max(1, before / after);
    }
    this.place();
    this.render();
  }

  setGrid(show, is_dark) {
    this.show_grid = show;
    this.is_dark = is_dark;
    this.updateHelpers();
    this.render();
  }

  clearHelpers() {
    for (const child of this.helpers.children.slice()) {
      this.helpers.remove(child);
      child.geometry?.dispose();
      child.material?.dispose();
    }
  }

  // the grid and the axes of frame_of()
  updateHelpers() {
    this.clearHelpers();
    const frame = this.frame_;
    if (!frame || !this.show_grid || this.disposed) return;
    const { step, divisions, size, center } = frame.grid;
    const color = this.is_dark ? 0x404854 : 0xd3d8de;
    const grid = new THREE.GridHelper(size, divisions, color, color);
    grid.rotation.x = Math.PI / 2;
    grid.position.set(...center);
    this.helpers.add(grid);
    const axes = new THREE.AxesHelper(step);
    axes.position.set(...frame.axes.at);
    this.helpers.add(axes);
  }

  // home: the 3D view, in perspective; top, front, side: orthographic
  view(name = 'home') {
    if (!this.bounds) return;
    this.placed = name;
    const { center, radius } = this.bounds;
    const aspect = (this.sides ? this.size.width / 2 : this.size.width) / this.size.height;
    const direction = new THREE.Vector3(...DIRECTIONS[name]).normalize();
    let camera;
    if (name === 'home') {
      camera = this.perspective;
      const distance = fit_distance(this.bounds.box, direction, Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2), aspect) || radius;
      camera.position.copy(center).addScaledVector(direction, distance);
      camera.near = Math.max(radius / 1000, 1e-4);
      camera.far = distance + radius * 50;
    } else {
      camera = this.orthographic;
      // the box's sides, seen from this direction, fill the view
      const { box } = this.bounds;
      const size = box.getSize(new THREE.Vector3());
      const [w, h] = name === 'top' ? [size.x, size.y] : name === 'front' ? [size.x, size.z] : [size.y, size.z];
      this.half_height = Math.max(h, w / aspect) / 2 * 1.08 || 1;
      camera.zoom = 1;
      camera.position.copy(center).addScaledVector(direction, radius * 3);
      camera.near = -radius * 10;
      camera.far = radius * 20;
    }
    this.camera = camera;
    this.controls.object = camera;
    this.setAspect(aspect);
    this.controls.target.copy(center);
    camera.lookAt(center);
    this.place();
    this.render();
  }

  place() {
    this.placing = true;
    this.controls.update();
    this.placing = false;
  }

  // Where the camera is, in the clouds' frame, to show the same view elsewhere: { position, target }, and the height
  // that fits in the view for those without perspective. As if there were one view: see setSides. null without clouds
  getCamera() {
    if (!this.bounds) return null;
    const { camera, controls: { target } } = this;
    const scale = this.sides ? 0.5 : 1;
    const orthographic = camera.isOrthographicCamera;
    const offset = camera.position.clone().sub(target).multiplyScalar(orthographic ? 1 : scale);
    const position = target.clone().add(offset);
    // to a thousandth of what's in view: links stay short
    const decimals = Math.max(0, 3 - Math.floor(Math.log10(orthographic ? 2 * this.half_height / camera.zoom : offset.length())));
    const round = value => Number(value.toFixed(Math.min(decimals, 20)));
    return {
      position: position.toArray().map(round),
      target: target.toArray().map(round),
      ...(orthographic ? { height: round(2 * this.half_height * scale / camera.zoom) } : {}),
    };
  }

  // The camera of getCamera(). Before the clouds are there: where it goes when they are
  setCamera(state) {
    if (!is_camera(state)) return;
    this.first_camera = state;
    if (!this.bounds) return;
    // its clipping planes
    this.view(state.height ? 'top' : 'home');
    const scale = this.sides ? 2 : 1;
    const target = new THREE.Vector3(...state.target);
    const offset = new THREE.Vector3(...state.position).sub(target);
    if (state.height) {
      this.half_height = state.height / 2 * scale;
      this.camera.zoom = 1;
    } else {
      offset.multiplyScalar(scale);
      this.camera.far = Math.max(this.camera.far, offset.length() + this.bounds.radius * 50);
      this.camera.near = Math.min(this.camera.near, offset.length() / 100);
    }
    this.controls.target.copy(target);
    this.camera.position.copy(target).add(offset);
    this.camera.updateProjectionMatrix();
    this.placed = null;
    this.place();
    this.render();
  }

  dispose() {
    this.disposed = true;
    if (this.frame !== null) cancelAnimationFrame(this.frame);
    this.controls.dispose();
    for (const { points } of Object.values(this.layers)) {
      points.geometry.dispose();
      points.material.dispose();
    }
    this.clearHelpers();
    this.renderer.dispose();
    // browsers keep a few WebGL contexts per page: give this one back now
    this.renderer.forceContextLoss();
  }
}
