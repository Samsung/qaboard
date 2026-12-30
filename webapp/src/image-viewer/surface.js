// What regions are edited over (regionEditor.jsx): an image, or a video's frame. The editor doesn't know which: it draws in its own
// element, over the picture, and only asks this. Everything is in CSS pixels of that element, from its top-left corner.
// {
//   subscribe(listener) => unsubscribe    the picture moved: panned, zoomed, resized. Best called in the frame that draws it: then the
//                                         regions don't lag behind
//   getTransform() => { origin: { x, y }, scale } | null
//                                         where the picture's pixel (0, 0) is, and how many CSS pixels a pixel of it takes. Now, also between
//                                         two calls to the listeners. null: no picture yet
//   zoomAt(clientX, clientY, direction)   a notch of the wheel, 1: in, -1: out. What's under the pointer stays there
//   panBy(dx, dy)                         moves the picture by that much, at once, like people who drag it: panBy(10, 0) moves it to the right.
//                                         It stops where it would when dragged
//   pinch?(clientX, clientY, factor)      two fingers: zooms by that factor, at once. Without it, zoomAt gets notches
// }

// A pane of the image viewer (`controller`: comparison.js)
export const imageSurface = (controller, pane = 'a') => ({
  subscribe: listener => controller.onPaneDraw(controller.geometry(pane), listener),
  getTransform: () => controller.imageTransform(controller.geometry(pane)),
  zoomAt: (clientX, clientY, direction) => controller.zoomAt(pane, clientX, clientY, direction),
  panBy: (dx, dy) => controller.panByPixels(pane, dx, dy),
  pinch: (clientX, clientY, factor) => controller.pinchAt(pane, clientX, clientY, factor),
});
