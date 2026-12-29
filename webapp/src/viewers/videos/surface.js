// The picture of a video, for what edits boxes over it: the image viewer's RegionEditor (image-viewer/surface.js says what a
// surface is). The zoom and pan are VideoCompare's state (viewTransform.js), that says when they change.
import { transformOf } from './viewTransform';

export const videoSurface = () => {
  const listeners = new Set();
  let transform = null;
  let actions = {};
  return {
    subscribe: listener => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getTransform: () => transform,
    zoomAt: (client_x, client_y, direction) => actions.zoomBy?.(client_x, client_y, direction > 0 ? 1.2 : 1 / 1.2),
    panBy: (dx, dy) => actions.panBy?.(dx, dy),
    pinch: (client_x, client_y, factor) => actions.zoomBy?.(client_x, client_y, factor),
    // after each render of the viewer. media: the video's size, null until it's known
    update: (view, pane, media, next_actions) => {
      actions = next_actions;
      const t = media?.width ? transformOf(view, pane, media) : null;
      const next = t && { origin: { x: t.x, y: t.y }, scale: t.width * t.scale / media.width };
      if (transform && next && transform.scale === next.scale && transform.origin.x === next.origin.x && transform.origin.y === next.origin.y) return;
      if (!transform && !next) return;
      transform = next;
      listeners.forEach(listener => listener());
    },
  };
};
