// What our 3D viewers (tof/, pointcloud/) share of three.js: a renderer that shows colors as they are, and controls to
// orbit, pan and zoom.
import * as THREE from 'three';
import { OrbitControls as ThreeOrbitControls } from 'three/addons/controls/OrbitControls.js';

// We give three.js the colors to show on screen (colormaps, the files' colors, the theme's), not physical ones. By
// default, since r152, it reads vertex colors as linear and converts them to sRGB: they'd be washed out.
THREE.ColorManagement.enabled = false;

export const createRenderer = parameters => {
  const renderer = new THREE.WebGLRenderer(parameters);
  renderer.outputColorSpace = THREE.LinearSRGBColorSpace;   // no conversion when writing them either
  return renderer;
};

// Arrows pan; W and S move forward and back, A and D sideways. keyCode: [right, up, back] the scene moves
const KEYS = {
  37: [1, 0, 0], 65: [1, 0, 0],     // left, a
  39: [-1, 0, 0], 68: [-1, 0, 0],   // right, d
  38: [0, 1, 0],                    // up
  40: [0, -1, 0],                   // down
  87: [0, 0, -1],                   // w
  83: [0, 0, 1],                    // s
};

// three.js's OrbitControls, with our keys and speeds. They rely on its private _rotateLeft, _getZoomScale and
// _panOffset: __tests__/threejs.test.js fails when an upgrade renames them.
export class OrbitControls extends ThreeOrbitControls {
  constructor(camera, element) {
    super(camera, element);
    window.addEventListener('keydown', this.onKey);
  }

  dispose() {
    window.removeEventListener('keydown', this.onKey);
    super.dispose();
  }

  // Not listenToKeyEvents(window): it has no W A S D, and stops arrows from scrolling the page
  onKey = event => {
    const move = KEYS[event.keyCode];
    if (!move || !this.enabled || !this.enablePan) return;
    const [right, up, back] = move.map(v => v * this.keyPanSpeed * this.panSpeed);
    const camera = this.object;
    if (back && camera.isPerspectiveCamera) {
      // as many pixels as pan(), at the target's distance
      const height = 2 * camera.position.distanceTo(this.target) * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2);
      const axis = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 2);
      this._panOffset.addScaledVector(axis, back * height / this.domElement.clientHeight);
    }
    this.pan(right, up);
  };

  // A drag across the view turns once around, whatever its aspect ratio
  _rotateLeft(angle) {
    super._rotateLeft(angle * this.domElement.clientHeight / this.domElement.clientWidth);
  }

  // Each step of the wheel zooms by 5%, whatever distance the browser says it scrolled
  _getZoomScale() {
    return 0.95 ** this.zoomSpeed;
  }
}
