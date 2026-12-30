// The pictures users copy and save: one image as its viewer draws it, or everything that shows, as it shows.
//
// Everything: we draw again on one canvas what the page has: the canvases (images, differences, what the app computes, the
// values written on the pixels), at their own resolution, the images' names and the regions' outlines. So it follows
// every mode and layout by itself. What's only there to act on the images is left out (SKIPPED).
import { pixelDensityRatio } from './comparison';

// What we skip, with all it contains: tools, and what follows the pointer
const SKIPPED = '.qiv-crosshair, .qiv-minimap, .qiv-picks, .qiv-chrome, .qiv-guide, .qiv-editor, .qiv-outlines-hovered, .qiv-outline-tip, .qiv-message, .qiv-values-badge, .qiv-spinner';
// Boxes of text: drawn with what they contain
const TEXTS = '.qiv-label, .qiv-outline-label, .qiv-tile-note, .qiv-legend';

const newCanvas = (width, height) => Object.assign(document.createElement('canvas'), { width, height });

export const canvasBlob = canvas => new Promise((resolve, reject) => {
  // throws when an image comes from another origin without CORS headers
  canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error('nothing to copy')), 'image/png');
});

// What a viewer draws. filter: the CSS filter of the display adjustments
export const drawPicture = (source, filter) => {
  if (!source) throw new Error('nothing shows yet');
  const canvas = newCanvas(source.width, source.height);
  const context = canvas.getContext('2d');
  if (filter) context.filter = filter;
  context.drawImage(source, 0, 0);
  return canvas;
};

const px = value => Number.parseFloat(value) || 0;

// clip-path: inset(...), like CSS: 1 to 4 values. The only shape the viewer uses, for the wipe
export const insetOf = clip_path => {
  const values = /^inset\(([^)]*)\)/.exec(clip_path ?? '')?.[1].trim().split(/\s+/).map(px);
  if (!values) return null;
  const [top, right = top, bottom = top, left = right] = values;
  return { top, right, bottom, left };
};

const clipTo = (context, x, y, w, h) => {
  context.beginPath();
  context.rect(x, y, w, h);
  context.clip();
};

// The colors of a legend's bar: linear-gradient(to right, rgb(...), ...), evenly spaced (cssGradient in colormaps.js)
export const gradientColors = background_image => background_image?.startsWith('linear-gradient(to right,') ? background_image.match(/rgba?\([^)]*\)/g) ?? [] : [];

const paintBox = (context, box, style) => {
  const colors = gradientColors(style.backgroundImage);
  if (colors.length > 1) {
    const gradient = context.createLinearGradient(box.x, 0, box.x + box.w, 0);
    colors.forEach((color, i) => gradient.addColorStop(i / (colors.length - 1), color));
    context.fillStyle = gradient;
  } else context.fillStyle = style.backgroundColor;
  context.beginPath();
  if (context.roundRect) context.roundRect(box.x, box.y, box.w, box.h, px(style.borderTopLeftRadius));
  else context.rect(box.x, box.y, box.w, box.h);
  context.fill();
};

// Text that doesn't fit ends with "…", like CSS's text-overflow
export const shortened = (text, width, measure) => {
  if (measure(text) <= width) return text;
  let end = text.length;
  while (end > 0 && measure(`${text.slice(0, end)}…`) > width) end -= 1;
  return `${text.slice(0, end)}…`;
};

// A name with its icon, or the legend of the differences: each piece of text where the browser put it, cut where its box ends
const paintText = (context, element, boxOf) => {
  const style = getComputedStyle(element);
  const box = boxOf(element);
  context.save();
  context.globalAlpha *= Number.parseFloat(style.opacity || '1');
  paintBox(context, box, style);
  clipTo(context, box.x, box.y, box.w, box.h);
  const border = px(style.borderLeftWidth);
  if (border) {
    context.fillStyle = style.borderLeftColor;
    context.fillRect(box.x, box.y, border, box.h);
  }
  for (const child of element.childNodes) {
    if (child.matches?.(SKIPPED)) continue;
    if (child.nodeType === Node.TEXT_NODE) {
      if (!child.data.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(child);
      const at = boxOf(range);
      context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
      context.fillStyle = style.color;
      context.textBaseline = 'middle';
      const spaced = child.data.replace(/\s+/g, ' ');
      // browsers drop the space at the start of a line, not between two elements: its box says
      const text = context.measureText(spaced).width <= at.w + 0.5 ? spaced : spaced.trimStart();
      const cut = style.textOverflow === 'ellipsis' && element.scrollWidth > element.clientWidth;
      context.fillText(cut ? shortened(text, box.x + box.w - at.x, value => context.measureText(value).width) : text, at.x, at.y + at.h / 2 + 0.5);
    } else if (child.matches?.('svg')) {
      const at = boxOf(child);
      context.save();
      context.translate(at.x, at.y);
      context.scale(at.w / 16, at.h / 16);
      context.fillStyle = style.color;
      for (const path of child.querySelectorAll('path')) context.fill(new Path2D(path.getAttribute('d')), 'evenodd');
      context.restore();
    } else if (child.nodeType === Node.ELEMENT_NODE) paintText(context, child, boxOf);
  }
  context.restore();
};

// The regions' outlines: rectangles, in the pixels of their svg
const paintOutlines = (context, svg, boxOf) => {
  const origin = boxOf(svg);
  for (const rect of svg.querySelectorAll('rect')) {
    const style = getComputedStyle(rect);
    const [x, y, w, h] = ['x', 'y', 'width', 'height'].map(name => px(rect.getAttribute(name)));
    const opacity = Number.parseFloat(style.opacity || '1');
    context.save();
    context.beginPath();
    context.rect(origin.x + x, origin.y + y, w, h);
    if (style.fill && style.fill !== 'none') {
      context.globalAlpha = opacity * Number.parseFloat(style.fillOpacity || '1');
      context.fillStyle = style.fill;
      context.fill();
    }
    context.globalAlpha = opacity;
    context.strokeStyle = style.stroke;
    context.lineWidth = px(style.strokeWidth);
    context.setLineDash((style.strokeDasharray || '').split(/[\s,]+/).map(Number.parseFloat).filter(Number.isFinite));
    context.stroke();
    context.restore();
  }
};

// The divider of a wipe: a line, without its handle
const paintDivider = (context, element, boxOf) => {
  const { x, y, w, h } = boxOf(element);
  context.fillStyle = '#fff';
  context.fillRect(x + w / 2 - 1, y, 2, h);
};

const paint = (context, element, boxOf, ratio, filter) => {
  if (element.matches(SKIPPED)) return;
  const style = getComputedStyle(element);
  if (style.display === 'none') return;
  const visible = style.visibility !== 'hidden';
  // the filter of the adjustments is on what contains the images' canvases
  const applied = element.style.filter || filter;
  if (element.matches('canvas')) {
    if (!visible || !element.width || !element.height) return;
    const { x, y } = boxOf(element);
    context.save();
    // pixel for pixel
    context.setTransform(1, 0, 0, 1, 0, 0);
    if (applied) context.filter = applied;
    context.drawImage(element, Math.round(x * ratio), Math.round(y * ratio));
    context.restore();
    return;
  }
  if (element.matches(TEXTS)) return visible ? paintText(context, element, boxOf) : undefined;
  if (element.matches('.qiv-wipe')) return paintDivider(context, element, boxOf);
  if (element.matches('svg')) return visible && element.closest('.qiv-outlines') ? paintOutlines(context, element, boxOf) : undefined;
  context.save();
  const box = boxOf(element);
  const inset = insetOf(style.clipPath);
  if (inset) clipTo(context, box.x + inset.left, box.y + inset.top, Math.max(0, box.w - inset.left - inset.right), Math.max(0, box.h - inset.top - inset.bottom));
  if (style.overflowX !== 'visible' && style.overflowX !== '') clipTo(context, box.x, box.y, box.w, box.h);
  if (visible) paintBox(context, box, style);
  // the order they show in
  const order = child => Number.parseInt(getComputedStyle(child).zIndex, 10) || 0;
  [...element.children].map(child => ({ child, z: order(child) })).sort((a, b) => a.z - b.z)
    .forEach(({ child }) => paint(context, child, boxOf, ratio, applied));
  context.restore();
};

// Elements of the page as one picture, e.g. the images and the names above them: where they are, as they show
export const drawView = (elements, ratio = pixelDensityRatio()) => {
  const rects = elements.map(element => element.getBoundingClientRect());
  const left = Math.min(...rects.map(rect => rect.left));
  const top = Math.min(...rects.map(rect => rect.top));
  const right = Math.max(...rects.map(rect => rect.right));
  const bottom = Math.max(...rects.map(rect => rect.bottom));
  const canvas = newCanvas(Math.max(1, Math.round((right - left) * ratio)), Math.max(1, Math.round((bottom - top) * ratio)));
  const context = canvas.getContext('2d');
  const boxOf = element => {
    const rect = element.getBoundingClientRect();
    return { x: rect.left - left, y: rect.top - top, w: rect.width, h: rect.height };
  };
  // the stage's color, also behind the names
  context.fillStyle = getComputedStyle(elements.at(-1)).backgroundColor;
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  elements.forEach(element => paint(context, element, boxOf, ratio, undefined));
  return canvas;
};
