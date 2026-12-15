// Draws one slice of a volume in a canvas: its values through the colormap, the label maps over it (filled and
// outlined), the crosshair. The geometry and the colors are in slices.js.
import { contours, label_css, pane_transform, PLANES, render_labels, render_slice } from './slices';

// What each pane drew last: moving the crosshair in a slice, or along the other slices, draws the same voxels again
const drawn = new WeakMap();
const memo = (store, name, deps, make) => {
  const last = store[name];
  if (last && last.deps.length === deps.length && last.deps.every((dep, i) => dep === deps[i])) return last.value;
  const value = make(last?.value);
  store[name] = { deps, value };
  return value;
};
// A slice's colors, as a canvas of its size
const slice_canvas = (reused, width, height, fill) => {
  const canvas = reused ?? document.createElement('canvas');
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  const context = canvas.getContext('2d');
  const image = context.createImageData(width, height);
  fill(image.data);
  context.putImageData(image, 0, 0);
  return canvas;
};

const same_grid = (a, b) => a.dims.every((n, i) => n === b.dims[i]);

// scene: { volume, plane, position, view: { zoom, center }, levels: [low, high], lut, background,
//   labels, fill (0 to 1), outlines: [{ labels, color, dash }] (color: a CSS color, or undefined for each label's) }
export const draw_pane = (canvas, { width, height }, scene) => {
  const ratio = globalThis.devicePixelRatio || 1;
  const [w, h] = [Math.round(width * ratio), Math.round(height * ratio)];
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const context = canvas.getContext('2d');
  if (!context) return;
  const { volume, plane, position, view, levels, lut, background, labels, fill, outlines = [] } = scene;
  const { u, v, axis } = PLANES[plane];
  const index = position[axis];
  if (!drawn.has(canvas)) drawn.set(canvas, {});
  const store = drawn.get(canvas);
  const transform = pane_transform(volume, plane, { width, height }, view);
  const { left, top, scale_u, scale_v } = transform;
  const [nu, nv] = [volume.dims[u], volume.dims[v]];

  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.fillStyle = background;
  context.fillRect(0, 0, width, height);

  // voxels are smooth until they are large enough to be looked at one by one
  context.imageSmoothingEnabled = Math.min(scale_u, scale_v) * ratio < 8;
  context.imageSmoothingQuality = 'high';
  const values = memo(store, 'values', [volume, plane, index, levels[0], levels[1], lut], reused => slice_canvas(reused, nu, nv, rgba => render_slice(volume, plane, position, levels, lut, rgba)));
  context.drawImage(values, left, top, nu * scale_u, nv * scale_v);

  if (labels && fill > 0 && same_grid(labels, volume)) {
    context.imageSmoothingEnabled = false;
    context.globalAlpha = fill;
    const filled = memo(store, 'labels', [labels, plane, index], reused => slice_canvas(reused, nu, nv, rgba => render_labels(labels, plane, position, rgba)));
    context.drawImage(filled, left, top, nu * scale_u, nv * scale_v);
    context.globalAlpha = 1;
  }

  context.lineCap = 'square';
  outlines.forEach(({ labels: map, color, dash, width: line_width = 1.5 }, k) => {
    if (!map || !same_grid(map, volume)) return;
    context.lineWidth = line_width;
    context.setLineDash(dash ?? []);
    const paths = memo(store, `outlines-${k}`, [map, plane, index, !!color], () => {
      const found = contours(map, plane, position);
      return color ? new Map([[0, [...found.values()].flat()]]) : found;
    });
    const draw = (segments, style) => {
      context.beginPath();
      for (let i = 0; i < segments.length; i += 4) {
        context.moveTo(left + segments[i] * scale_u, top + segments[i + 1] * scale_v);
        context.lineTo(left + segments[i + 2] * scale_u, top + segments[i + 3] * scale_v);
      }
      context.strokeStyle = style;
      context.stroke();
    };
    if (color) draw(paths.get(0), color);
    else for (const [label, segments] of paths) draw(segments, label_css(label));
  });
  context.setLineDash([]);

  // the crosshair, open around the voxel it points at
  const x = left + (position[u] + 0.5) * scale_u;
  const y = top + (position[v] + 0.5) * scale_v;
  const gap = Math.max(6, Math.max(scale_u, scale_v));
  const lines = () => {
    context.beginPath();
    context.moveTo(0, y); context.lineTo(x - gap, y);
    context.moveTo(x + gap, y); context.lineTo(width, y);
    context.moveTo(x, 0); context.lineTo(x, y - gap);
    context.moveTo(x, y + gap); context.lineTo(x, height);
    context.stroke();
  };
  context.lineCap = 'butt';
  context.lineWidth = 3;
  context.strokeStyle = 'rgba(0, 0, 0, 0.35)';
  lines();
  context.lineWidth = 1;
  context.strokeStyle = 'rgba(255, 255, 255, 0.85)';
  lines();
  return transform;
};
