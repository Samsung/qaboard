// The viewer's panels: the values under the pointer, histograms, adjustments, regions of interest, legends.
import { Fragment, useEffect, useEffectEvent, useRef, useState, useSyncExternalStore } from 'react';

import { ADJUSTMENT_SLIDERS, CHANNELS, DEFAULT_ADJUSTMENTS, FALSE_COLORS, changedAdjustments, normalizeAdjustments } from './adjustments';
import { cssGradient } from './colormaps';
import { AGGREGATIONS, DEFAULT_AGGREGATION, DIFF_METHODS, diffAt, diffLegend, formatDiffValue, normalizeDiff } from './metrics';
import { CHANNELS as HISTOGRAM_CHANNELS, LABELLED_TICKS, TICKS, channelMax, dragRange, formatCount, formatShare, histogram, histogramMax, rangeDrag, toggleChannel, valueAt } from './histogram';
import { formatSize, sizesDiffer } from './grid';
import { NO_FILTERS, filterChoices, hiddenText, layerRegions, layerSections, shownState } from './layers';
import { formatNumber, formatSigned, subtractValues } from './pixels';
import { clipRegion } from './regions';
import { imageKey, thumbnailUrl } from './sources';
import { Button, Icon, MenuDivider, MenuItem, Popover, Segmented, Select, Spinner } from './ui';


// --- Values under the pointer ---

// Users mix them up: we say which is which
export const IMAGE_VALUES = "The image's own values: what the file contains (raw, 16-bit, float...), read by the server";
export const DISPLAY_VALUES = 'The displayed values: the 8-bit color on your screen, after the image server converted the image for display';

// The image's own value of the pixel, from the tiles. null without getPixels.
export const useImageValue = (tiles, image, size, pixel) => {
  // The tiles change outside React: the compiler would keep the first value it read
  'use no memo';
  // the values arrive by tiles
  useSyncExternalStore(tiles.subscribe, tiles.getVersion);
  const key = imageKey(image);
  const x = pixel?.x;
  const y = pixel?.y;
  useEffect(() => {
    if (key && x !== undefined) tiles.requestLatest(image, size, x, y);
    // oxlint-disable-next-line react/exhaustive-deps
  }, [tiles, key, size?.width, size?.height, x, y]);
  if (!tiles.getPixels || !image || x === undefined) return null;
  const value = tiles.get(image, x, y);
  return { value, mode: tiles.mode(image), error: value === null ? tiles.error(image) : null };
};

export const Values = ({ values, base, signed = false }) => <span className="qiv-values">
  {values.map(v => v === null ? '–' : signed ? formatSigned(v) : formatNumber(v, base)).join(' ')}
</span>;

// Gray: one value instead of three
const gray = values => values.length === 3 && values[1] === values[0] && values[2] === values[0] ? values.slice(0, 1) : values;

export const Chip = ({ children, title }) => <span className="qiv-chip" title={title}>{children}</span>;

const same_values = (display, value) => !!value && !!display && (
  value.length === 1 ? display[0] === value[0] && display[1] === value[0] && display[2] === value[0]
    : value.length >= 3 && [0, 1, 2].every(c => display[c] === value[c]));

// 8-bit images, that screens show as they are: their displayed values differ only when zoomed out (blended with their
// neighbors), the swatch shows them
const SCREEN_MODES = ['L', 'LA', 'RGB', 'RGBA', 'RGBX'];

export const ImageValues = ({ label, pixel, display, image, base, intent }) => {
  const screen = !!image?.value && SCREEN_MODES.includes(image.mode);
  return <span className="qiv-readout-image">
    <span className={`qiv-readout-label qiv-${intent}`}>{label}</span>{' '}
    {display && <span className="qiv-swatch" style={{ background: `rgb(${display[0]},${display[1]},${display[2]})` }} title="The displayed color" />}
    {screen && <span title={`${IMAGE_VALUES}. Here: ${image.mode}, 8-bit, as displayed once zoomed in`}><Values values={image.value} base={base} />{' '}</span>}
    {image && !screen && <span title={`${IMAGE_VALUES}${image.mode ? `. Here: ${image.mode}` : ''}`}>
      <Chip>image</Chip>{' '}
      {image.value ? <Values values={image.value} base={base} />
        : image.value === undefined ? <span className="qiv-muted">…</span>
        : <span className="qiv-warning-text" title={image.error ?? "Can't read the image's values"}>unavailable</span>}
      {image.mode && <span className="qiv-muted"> {image.mode}</span>}{' '}
    </span>}
    {display && !screen && !same_values(display, image?.value) && <span title={DISPLAY_VALUES}>
      <Chip>display</Chip> <Values values={display.slice(0, 3)} base={base} />{' '}
    </span>}
    {!display && pixel === null && <span className="qiv-muted">outside</span>}
  </span>;
};

// The pixel under the pointer, in the order the images show (order: ['a', 'b'] or ['b', 'a']), named by `names`, e.g.
// A and B during a blind test (neutral: no colors that tell new from reference).
// fields: the images' size, for apps that show the values apart from the images (`outside`): each has its name and its field
// labeled: the tiles' labels already say the images' sizes, the line doesn't repeat them
export const Readout = ({ controller, tiles, images, comparing, names, order, neutral, diff, base, onToggleBase, sizes, labeled = false, fields = null, pinHint = 'click a pixel to pin it', hint }) => {
  // It reads the viewers (what's under the pointer, the colors drawn) as it renders: nothing to memoize
  'use no memo';
  const pointer = useSyncExternalStore(controller.subscribePointer, controller.getPointer);
  // the displayed values change as tiles load
  const [, redraw] = useState(0);
  useEffect(() => controller.onDraw(() => redraw(n => n + 1)), [controller]);
  // The values stay once the pointer leaves the image, e.g. to switch them to hexadecimal. Users pin a pixel by clicking
  // it: its values stay while the mouse moves over the images, e.g. to select them
  const [last, setLast] = useState(null);
  // (in fields, also the pointer over the page's other images of the same input)
  const hovering = pointer && (fields !== null || !pointer.remote) ? pointer.point : null;
  if (hovering && hovering !== last) setLast(hovering);
  const point = hovering ?? last;
  const pixel = {
    a: point ? controller.imagePixel('a', point) : null,
    b: point && comparing ? controller.imagePixel('b', point) : null,
  };
  const display = {
    a: pixel.a && controller.displayPixel('a', point),
    b: pixel.b && controller.displayPixel('b', point),
  };
  const value = {
    a: useImageValue(tiles, images.a, sizes.a, pixel.a),
    b: useImageValue(tiles, comparing ? images.b : null, sizes.b, pixel.b),
  };
  const shown = comparing ? order : ['a'];
  const [first, second] = order;
  const intent = name => neutral ? 'neutral' : name === 'a' ? 'primary' : 'warning';

  if (fields === null && !point) {
    // Until a pixel is hovered: the sizes when they tell something (one image, or sizes that differ). The gestures are in the tooltips and the shortcuts, but on touch screens, which have no tooltips.
    const show_sizes = !labeled && (!comparing || sizesDiffer(sizes.a, sizes.b));
    return <div className="qiv-readout qiv-muted">
      {show_sizes && <span>{shown.map(name => comparing ? `${names[name]} ${formatSize(sizes[name]) ?? '…'}` : formatSize(sizes[name]) ?? '…').join(' · ')}</span>}
      {hint && <span className="qiv-readout-hint">{hint}</span>}
    </div>;
  }
  const { method } = normalizeDiff(diff);
  // the second subtracted from the first, as shown
  const delta = display[first] && display[second] ? diffAt(diff, display[first], display[second]) : null;
  // the difference of the images' values, for images of the same size
  const same_size = sizes.a?.width === sizes.b?.width && sizes.a?.height === sizes.b?.height;
  const value_first = value[first]?.value;
  const value_second = value[second]?.value;
  const image_delta = same_size ? subtractValues(value_first, value_second) : null;
  // e.g. a gray (raw) image and an RGB one: gray is compared with each color
  const channels = value_first && value_second && value_first.length !== value_second.length ? [value_first.length, value_second.length] : null;
  const coordinates = pixel[first] ?? pixel[second];
  const moved = pixel[first] && pixel[second] && (pixel[second].x !== pixel[first].x || pixel[second].y !== pixel[first].y);
  const pinned = !!pointer?.pinned;
  if (fields !== null) {
    const text = (values, signed) => values ? <Values values={gray(values)} base={base} signed={signed} /> : '–';
    const of_image = name => value[name]?.value;
    // (`data-field`: for apps with little room, that show marks instead of names)
    const field = (label, content, title, id = label.toLowerCase()) => <div key={label} title={title} data-field={id}><dt>{label}</dt><dd>{content}</dd></div>;
    return <div className={`qiv-readout-row ${pinned ? 'qiv-pinned' : ''}`}>
      {pinned && <PinnedTag onUnpin={() => controller.unpin()} />}
      <dl className="qiv-fields" data-pointed={!!coordinates || undefined} data-color={shown.some(name => gray(of_image(name) ?? display[name]?.slice(0, 3) ?? []).length > 1) || undefined}>
        {field('Pixel', coordinates ? `x ${coordinates.x}, y ${coordinates.y}` : '–', `The pixel under the pointer: ${pinHint}`)}
        {shown.map(name => field(names[name] ?? name, text(of_image(name) ?? display[name]?.slice(0, 3)), `${names[name] ?? name}: ${of_image(name) ? IMAGE_VALUES : DISPLAY_VALUES}`, name))}
        {comparing && field('Change', text(image_delta ?? delta?.delta, true), `${names[first]} − ${names[second]}`)}
        {field('Size', fields, 'The size of the image, in pixels')}
      </dl>
      <BaseToggle base={base} onToggle={onToggleBase} />
    </div>;
  }
  return <div className={`qiv-readout-row ${pinned ? 'qiv-pinned' : ''}`}>
    {pinned && <PinnedTag onUnpin={() => controller.unpin()} />}
    <div
      className={`qiv-readout qiv-readout-values ${hovering ? '' : 'qiv-stale'}`}
      title={pinned ? 'The pixel you pinned: select its values to copy them' : `The pixel under the pointer: ${pinHint}, to keep its values and select them`}
    >
    {coordinates && <span className="qiv-coordinates">x {coordinates.x} y {coordinates.y} </span>}
    {moved && <span className="qiv-coordinates qiv-muted">({names[second]} x {pixel[second].x} y {pixel[second].y}) </span>}
    {shown.map(name => <ImageValues key={name} label={names[name]} intent={intent(name)} pixel={pixel[name]} display={display[name]} image={value[name]} base={base} />)}
    {delta && <span className="qiv-readout-image" title={`${names[first]} − ${names[second]}`}>
      <span className="qiv-readout-label">Δ</span>{' '}
      {image_delta
        ? <span title={channels ? `${IMAGE_VALUES}. The images have ${channels[0]} and ${channels[1]} channels: gray is compared with each color channel` : IMAGE_VALUES}>
          <Chip>image</Chip> <Values values={image_delta} signed />{channels && <span className="qiv-muted"> ({channels[0]} vs {channels[1]} channels)</span>}
        </span>
        : <>
          {same_size && channels && <span className="qiv-warning-text" title={`The images' own values can't be compared: they have ${channels[0]} and ${channels[1]} channels`}>
            <Chip>image</Chip> {channels[0]} vs {channels[1]} channels{' '}
          </span>}
          <span title={DISPLAY_VALUES}><Chip>display</Chip> <Values values={delta.delta} signed /></span>
        </>}
      {formatDiffValue(method, delta.value) && <span className="qiv-diff-value" title={`${DIFF_METHODS[method].title}, on the displayed colors`}>
        {' '}{method === 'perceptual' ? 'perceptual ' : ''}{formatDiffValue(method, delta.value)}
      </span>}
    </span>}
    </div>
    <BaseToggle base={base} onToggle={onToggleBase} />
  </div>;
};

// Starts the values' line while a pixel is pinned: a click follows the pointer again
export const PinnedTag = ({ onUnpin, what = 'image' }) => <button
  type="button"
  className="qiv-pin-chip"
  onClick={onUnpin}
  title={`These values stay while you move the mouse away, e.g. to select them or switch modes. Click here, press Esc, click the pixel again, or leave the ${what} viewer and come back, to follow the pointer again`}
>
  <Icon icon="pin" size={12} />Pinned<span className="qiv-pin-chip-action"> · follow the pointer</span><span className="qiv-pin-chip-x" aria-hidden="true">×</span>
</button>;

// Ends the values' line: decimal or hexadecimal
export const BaseToggle = ({ base, onToggle }) => <button type="button" className="qiv-base-toggle" onClick={onToggle} title={`Show the values in ${base === 10 ? 'hexadecimal' : 'decimal'}`}>
  {base === 10 ? 'dec' : 'hex'}
</button>;


// Which values are written on the pixels
export const ValuesPanel = ({ source, available, unavailable, onChange }) => {
  const options = [
    { value: 'image', label: 'Image values', description: `${IMAGE_VALUES}.`, disabled: !available },
    { value: 'display', label: 'Displayed values', description: `${DISPLAY_VALUES}.` },
    { value: 'off', label: 'Off' },
  ];
  return <div className="qiv-panel qiv-values-panel" role="radiogroup" aria-label="Values written on the pixels">
    <div className="qiv-panel-title"><span>Values written on the pixels</span></div>
    {options.map(option => <label key={option.value} className={`qiv-option ${option.disabled ? 'qiv-disabled' : ''}`}>
      <input type="radio" name="qiv-values" value={option.value} checked={source === option.value} disabled={option.disabled} onChange={() => onChange(option.value)} />
      <span>
        <strong>{option.label}</strong>
        {option.description && <span className="qiv-option-description">{option.description}</span>}
        {option.disabled && <span className="qiv-option-description">{unavailable ?? 'Not available for these images.'}</span>}
      </span>
    </label>)}
    <div className="qiv-hint">They show once you zoom in enough. Both also show for the pixel under the pointer, with the images. <kbd>p</kbd> shows or hides them.</div>
  </div>;
};

// What the values on the pixels are, when they show
// Quiet: the image's own values are what users expect, so only their format shows (e.g. I;16), and nothing for 8-bit
// images; a spinner while they load. The displayed values written instead of them say so.
const EIGHT_BIT = ['L', 'LA', 'RGB', 'RGBA', 'RGBX'];
export const ValuesBadge = ({ drawn }) => {
  if (!drawn) return null;
  const image = drawn.source === 'image';
  const text = !image ? 'displayed values, 8-bit' : drawn.mode && !EIGHT_BIT.includes(drawn.mode) ? drawn.mode : null;
  if (!text && !drawn.loading) return null;
  return <div className={`qiv-values-badge ${image ? 'qiv-values-badge-quiet' : ''}`} title={image ? IMAGE_VALUES : DISPLAY_VALUES}>
    {text}
    {drawn.loading && <Spinner size={10} label="Loading the values" />}
  </div>;
};


// --- Histograms ---

export const CHANNEL_COLORS = ['#e5484d', '#30a46c', '#3e63dd', 'currentColor'];
export const CHANNEL_TITLES = ['Red', 'Green', 'Blue', 'Luma (brightness)'];
// The fills blend like colored light on dark themes (red and green make yellow, all make white), like inks on light ones
const LIGHT_FILLS = [[255, 45, 45], [40, 215, 70], [45, 95, 255]];
const INK_FILLS = [[255, 150, 150], [150, 230, 160], [160, 180, 255]];
const PAD_TOP = 6;

// The histograms of what the viewers display, or null when we can't read their pixels
export const readHistograms = (controller, comparing, highlight) => {
  try {
    return [['a', false], ...(comparing ? [['b', true]] : [])]
      .map(([name, dashed]) => ({ ...histogram(controller.canvas(name) ?? { width: 0, height: 0 }, highlight), name, dashed }));
  } catch {
    return null;
  }
};

const fill_canvas = typeof document !== 'undefined' ? document.createElement('canvas') : null;
export const isLight = color => {
  const [r = 0, g = 0, b = 0] = (color.match(/[\d.]+/g) ?? []).map(Number);
  return 0.299 * r + 0.587 * g + 0.114 * b > 128;
};

// On a log counts axis, the histograms show this many decades under their highest bin
const LOG_DECADES = 5;
const heightOf = (share, max, logY) => {
  if (!logY) return Math.min(1, share / max);
  if (!(share > 0)) return 0;
  return Math.min(1, Math.max(0, (Math.log10(share / max) + LOG_DECADES) / LOG_DECADES));
};

// A channel's curve, through the middle of the bins, from the left to the right: closed, it's the area under it
const trace = (context, bins, total, max, width, height, closed, logY = false) => {
  const y = i => height - heightOf(bins[i] / (total || 1), max, logY) * (height - PAD_TOP);
  context.beginPath();
  context.moveTo(0, y(0));
  for (let i = 0; i < 256; i++) context.lineTo((i + 0.5) / 256 * width, y(i));
  context.lineTo(width, y(255));
  if (!closed) return;
  context.lineTo(width, height);
  context.lineTo(0, height);
  context.closePath();
};

// each: every curve to its own highest bin, rather than all to the highest
const drawHistograms = (element, series, channels, { logY = false, each = false } = {}) => {
  const ratio = window.devicePixelRatio || 1;
  const width = element.clientWidth;
  const height = element.clientHeight;
  element.width = Math.round(width * ratio);
  element.height = Math.round(height * ratio);
  const context = element.getContext('2d');
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  const style = getComputedStyle(element);
  const text_color = style.color;
  // the text is light on dark themes
  const dark = isLight(text_color);

  // the quarters
  context.strokeStyle = style.getPropertyValue('--qiv-border') || 'rgba(128, 128, 128, 0.3)';
  context.lineWidth = 1;
  context.beginPath();
  for (const value of [64, 128, 192]) {
    const x = Math.round(value / 256 * width * ratio) / ratio + 0.5 / ratio;
    context.moveTo(x, 0);
    context.lineTo(x, height);
  }
  // the decades of a log counts axis
  if (logY)
    for (let k = 1; k < LOG_DECADES; k++) {
      const y = Math.round((PAD_TOP + k / LOG_DECADES * (height - PAD_TOP)) * ratio) / ratio + 0.5 / ratio;
      context.moveTo(0, y);
      context.lineTo(width, y);
    }
  context.stroke();

  const shared = histogramMax(series, channels);
  if (!shared) return;
  // the scale of a curve
  const maxOf = (s, c) => each ? channelMax(s.bins[c], s.total) || shared : shared;
  const [first] = series;
  const rgb = [0, 1, 2].filter(c => channels[c]);
  if (rgb.length > 0) {
    // the colors blend where the channels overlap, then fade towards the bottom
    fill_canvas.width = element.width;
    fill_canvas.height = element.height;
    const fill = fill_canvas.getContext('2d');
    fill.setTransform(ratio, 0, 0, ratio, 0, 0);
    const fade = fill.createLinearGradient(0, PAD_TOP, 0, height);
    if (dark) {
      fill.globalCompositeOperation = 'lighter';
      for (const c of rgb) {
        fill.fillStyle = `rgb(${LIGHT_FILLS[c].join()})`;
        trace(fill, first.bins[c], first.total, maxOf(first, c), width, height, true, logY);
        fill.fill();
      }
      fade.addColorStop(0, 'rgba(0, 0, 0, 0.9)');
      fade.addColorStop(1, 'rgba(0, 0, 0, 0.45)');
      fill.globalCompositeOperation = 'destination-in';
    } else {
      fill.fillStyle = '#fff';
      fill.fillRect(0, 0, width, height);
      fill.globalCompositeOperation = 'multiply';
      for (const c of rgb) {
        fill.fillStyle = `rgb(${INK_FILLS[c].join()})`;
        trace(fill, first.bins[c], first.total, maxOf(first, c), width, height, true, logY);
        fill.fill();
      }
      fade.addColorStop(0, 'rgba(255, 255, 255, 0)');
      fade.addColorStop(1, 'rgba(255, 255, 255, 0.5)');
      fill.globalCompositeOperation = 'source-over';
    }
    fill.fillStyle = fade;
    fill.fillRect(0, 0, width, height);
    context.globalCompositeOperation = dark ? 'source-over' : 'multiply';
    context.drawImage(fill_canvas, 0, 0, width, height);
    context.globalCompositeOperation = 'source-over';
  } else if (channels[3]) {
    const fade = context.createLinearGradient(0, PAD_TOP, 0, height);
    fade.addColorStop(0, text_color.replace(/rgba?\(([^,]+),([^,]+),([^,)]+).*/, 'rgba($1,$2,$3,0.35)'));
    fade.addColorStop(1, text_color.replace(/rgba?\(([^,]+),([^,]+),([^,)]+).*/, 'rgba($1,$2,$3,0.08)'));
    context.fillStyle = fade;
    trace(context, first.bins[3], first.total, maxOf(first, 3), width, height, true, logY);
    context.fill();
  }

  // the outlines, of the reference dashed
  context.lineJoin = 'round';
  for (const s of series) {
    s.bins.forEach((bins, c) => {
      if (!channels[c]) return;
      trace(context, bins, s.total, maxOf(s, c), width, height, false, logY);
      context.strokeStyle = c === 3 ? text_color : CHANNEL_COLORS[c];
      context.globalAlpha = c === 3 ? 0.85 : 1;
      context.lineWidth = c === 3 ? 1.5 : 1.25;
      context.setLineDash(s.dashed ? [4, 3] : []);
      context.stroke();
    });
  }
  context.globalAlpha = 1;
  context.setLineDash([]);
};

// The channels' buttons: click one to show it alone, shift+click to show or hide it
export const ChannelButtons = ({ channels, onChange, hint }) => {
  const shown = channels.filter(Boolean).length;
  return <span className="qiv-histogram-channels">
    {HISTOGRAM_CHANNELS.map((name, c) => <button
      key={name}
      type="button"
      className={`qiv-histogram-channel ${channels[c] ? '' : 'qiv-off'}`}
      style={{ '--qiv-channel': CHANNEL_COLORS[c] }}
      aria-pressed={channels[c]}
      title={`${CHANNEL_TITLES[c]}: click to show it alone${channels[c] && shown === 1 ? ' (now: click to show all)' : ''}, shift+click to show or hide it.${hint ? ` ${hint}` : ''}`}
      onClick={event => onChange(toggleChannel(channels, c, event.shiftKey))}
    >
      <i className="qiv-histogram-swatch" />{name}
    </button>)}
  </span>;
};

// The scales of a histogram's axes: log values (x), log counts (y), each curve to its own highest bin; and a button
// to make it taller. On the plot, in its top right corner: they don't start a drag. A button shows when its prop isn't
// undefined.
export const ScaleToggles = ({ logX, logY, each, expanded, onChange, logXUnavailable = null }) => <span className="qiv-scale-toggles" role="group" aria-label="Scales of the axes">
  {logX !== undefined && <ScaleToggle
    on={!!logX}
    disabled={!!logXUnavailable}
    title={logXUnavailable ?? (logX ? 'Values on a linear scale' : 'Values on a log scale: the dark values spread out, e.g. in HDR or linear images')}
    onClick={() => onChange({ logX: !logX })}
  >log x</ScaleToggle>}
  <ScaleToggle
    on={!!logY}
    title={logY ? 'Counts on a linear scale' : 'Counts on a log scale: rare values show, e.g. hot pixels or a few clipped ones'}
    onClick={() => onChange({ logY: !logY })}
  >log y</ScaleToggle>
  {each !== undefined && <ScaleToggle
    on={!!each}
    title={each
      ? 'All the curves on one scale: their heights compare'
      : "Each curve to its own highest bin: compare their shapes, e.g. a channel or an image with fewer pixels in view. Their heights don't compare then"}
    onClick={() => onChange({ each: !each })}
  >fit each</ScaleToggle>}
  {expanded !== undefined && <ScaleToggle
    on={!!expanded}
    label={expanded ? 'Shorter histogram' : 'Taller histogram'}
    title={expanded ? 'Back to the usual height' : 'Make the histogram taller, to read it better'}
    onClick={() => onChange({ expanded: !expanded })}
  ><Icon icon={expanded ? 'minimize' : 'maximize'} size={10} /></ScaleToggle>}
</span>;

const stopPropagation = event => event.stopPropagation();
const ScaleToggle = ({ on, disabled = false, label, title, onClick, children }) => <button
  type="button"
  className={`qiv-scale-toggle ${on ? 'qiv-active' : ''}`}
  aria-pressed={on}
  aria-label={label}
  disabled={disabled}
  title={title}
  onClick={onClick}
  onPointerDown={stopPropagation}
  onPointerMove={stopPropagation}
  onDoubleClick={stopPropagation}
  onKeyDown={stopPropagation}
>{children}</button>;

// Which image is drawn how: solid lines for the first, dashed for the other
export const LineLegend = ({ names, comparing }) => <>
  <span className="qiv-muted" title={`${names.a}: solid lines`}><svg width="16" height="8" aria-hidden="true"><path d="M0 4H16" stroke="currentColor" strokeWidth="1.5" /></svg> {names.a}</span>
  {comparing && <span className="qiv-muted" title={`${names.b}: dashed lines`}><svg width="16" height="8" aria-hidden="true"><path d="M0 4H16" stroke="currentColor" strokeWidth="1.5" strokeDasharray="4 3" /></svg> {names.b}</span>}
</>;

const ChannelNames = ({ channels }) => HISTOGRAM_CHANNELS.map((name, c) => channels[c] && <span key={name} className="qiv-histogram-channel-name" style={{ color: CHANNEL_COLORS[c] }}>{name}</span>);

// How users like the histogram of the displayed values, for the next viewers of the page. Its values are 8-bit and
// gamma-encoded already: no log scale for them (the histogram of the image values has one).
const display_histogram = { logY: false, each: false, expanded: false };

// What the viewers display, by value, per channel. Users drag on it to highlight a range of values on the images.
// channels: those shown, [r, g, b, y]. range: { lo, hi } or null. The highlighted pixels have the channels shown in the range.
// With onChannelsChange, it has its own header (the analysis panel has its own, AnalysisPanel in analysisPanel.jsx).
export const Histogram = ({ controller, comparing, names, channels, onChannelsChange, title = 'Histogram of the view', range, onRangeChange }) => {
  const canvas = useRef(null);
  const plot = useRef(null);
  const [error, setError] = useState(null);
  // [{ name, bins, total, selected }]
  const [stats, setStats] = useState(null);
  const [hover, setHover] = useState(null);
  const [plot_width, setPlotWidth] = useState(0);
  const timer = useRef(null);
  const range_timer = useRef(null);
  const drag = useRef(null);
  const [settings, setSettings] = useState(() => ({ ...display_histogram }));
  const changeScale = patch => {
    Object.assign(display_histogram, patch);
    setSettings(previous => ({ ...previous, ...patch }));
  };

  const draw = useEffectEvent(() => {
    const element = canvas.current;
    if (!element) return;
    const series = readHistograms(controller, comparing, range ? { ...range, channels } : null);
    setError(series ? null : "The image server doesn't allow reading the pixels (CORS)");
    if (!series) return;
    setStats(series.map(({ name, bins, total, selected }) => ({ name, bins, total, selected })));
    drawHistograms(element, series, channels, { logY: settings.logY, each: settings.each });
  });
  useEffect(() => controller.onDraw(() => {
    if (timer.current) return;
    timer.current = setTimeout(() => {
      timer.current = null;
      draw();
    }, 250);
  }), [controller]);
  // again with other channels, and to count the pixels highlighted, at most every 100ms while users drag
  const channels_key = channels.join();
  const range_key = range ? `${range.lo}-${range.hi}` : '';
  useEffect(() => {
    if (range_timer.current) return;
    range_timer.current = setTimeout(() => {
      range_timer.current = null;
      draw();
    }, 0);
  }, [comparing, channels_key, settings.logY, settings.each]);
  useEffect(() => {
    if (range_timer.current) return;
    range_timer.current = setTimeout(() => {
      range_timer.current = null;
      draw();
    }, 100);
  }, [range_key]);
  useEffect(() => {
    const element = plot.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      setPlotWidth(element.clientWidth);
      draw();
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
      clearTimeout(timer.current);
      clearTimeout(range_timer.current);
      timer.current = range_timer.current = null;
    };
  }, []);

  const valueOf = event => {
    const rect = plot.current.getBoundingClientRect();
    return { value: valueAt((event.clientX - rect.left) / rect.width), slack: Math.max(1, Math.round(256 * 5 / rect.width)) };
  };
  const CURSORS = { new: 'crosshair', move: 'grab', lo: 'ew-resize', hi: 'ew-resize' };
  const onPointerDown = event => {
    if (event.button !== 0) return;
    const { value, slack } = valueOf(event);
    const kind = rangeDrag(range, value, slack);
    drag.current = { kind, start: { range, value }, x: event.clientX, moved: false };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    event.currentTarget.style.cursor = kind === 'move' ? 'grabbing' : CURSORS[kind];
  };
  const onPointerMove = event => {
    const { value, slack } = valueOf(event);
    setHover(value);
    const current = drag.current;
    if (!current) {
      event.currentTarget.style.cursor = CURSORS[rangeDrag(range, value, slack)];
      return;
    }
    if (!current.moved && Math.abs(event.clientX - current.x) < 3) return;
    current.moved = true;
    onRangeChange(dragRange(current.kind, current.start, value));
  };
  const onPointerUp = () => {
    const current = drag.current;
    drag.current = null;
    // a click clears the range
    if (current && !current.moved && (current.kind === 'new' || current.kind === 'move')) onRangeChange(null);
  };
  const onKeyDown = event => {
    if (event.key === 'Escape' && range) {
      event.preventDefault();
      onRangeChange(null);
      return;
    }
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step || !range) return;
    event.preventDefault();
    event.stopPropagation();
    const shift = step * (event.shiftKey ? 16 : 1);
    onRangeChange(dragRange('move', { range, value: 0 }, shift));
  };

  const [first, second] = stats ?? [];
  // the share of a bin, and its count: of the screen's pixels, the displayed values are counted on what's drawn
  const share = (s, c, value) => `${formatShare(s.bins[c][value], s.total)} (${formatCount(s.bins[c][value])})`;
  const percent = x => `${100 * x / 256}%`;
  const shown = channels.filter(Boolean).length;
  // the ticks' labels the range's hide
  const hidden = value => !!range && !!plot_width && [range.lo, range.hi + 1].some(edge => Math.abs(edge - value) / 256 * plot_width < 30);
  return <div className={`qiv-histogram ${onChannelsChange ? 'qiv-histogram-alone' : ''}`}>
    {onChannelsChange && <div className="qiv-histogram-header">
      <span>{title}</span>
      <span className="qiv-histogram-legend">
        <ChannelButtons channels={channels} onChange={onChannelsChange} hint="The range you drag applies to the channels shown." />
        <LineLegend names={names} comparing={comparing} />
      </span>
    </div>}
    <div
      ref={plot}
      className={`qiv-histogram-plot ${settings.expanded ? 'qiv-expanded' : ''}`}
      role="slider"
      tabIndex={0}
      aria-label="Histograms of the displayed images. Drag to highlight a range of values on the images: the arrows move it, Escape clears it"
      aria-valuemin={0}
      aria-valuemax={255}
      aria-valuenow={range?.lo ?? 0}
      aria-valuetext={range ? `${range.lo} to ${range.hi}` : 'no range'}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => { drag.current = null; }}
      onPointerLeave={() => setHover(null)}
      onDoubleClick={() => onRangeChange(null)}
      onKeyDown={onKeyDown}
    >
      <canvas ref={canvas} aria-hidden="true" />
      {range && <div className="qiv-histogram-range" style={{ left: percent(range.lo), width: percent(range.hi - range.lo + 1) }} />}
      {hover !== null && <div className="qiv-histogram-cursor" style={{ left: percent(hover + 0.5) }} />}
      {error && <div className="qiv-message qiv-histogram-message">{error}</div>}
      <ScaleToggles logY={settings.logY} each={settings.each} expanded={settings.expanded} onChange={changeScale} />
    </div>
    <div className="qiv-histogram-axis qiv-muted" aria-hidden="true">
      {TICKS.map(value => <span
        key={value}
        className={`qiv-histogram-tick ${LABELLED_TICKS.includes(value) ? 'qiv-labelled' : ''} ${value === 0 ? 'qiv-first' : value === 255 ? 'qiv-last' : ''} ${hidden(value === 255 ? 256 : value) ? 'qiv-hidden' : ''}`}
        style={{ left: percent(value === 255 ? 256 : value) }}
      >
        {LABELLED_TICKS.includes(value) ? value : null}
      </span>)}
      {range && [range.lo, range.hi].filter((value, i) => i === 0 || value !== range.lo).map((value, i) => <span
        key={i}
        className={`qiv-histogram-tick qiv-labelled qiv-histogram-range-tick ${i ? 'qiv-hi' : 'qiv-lo'}`}
        style={{ left: percent(i ? value + 1 : value) }}
      >
        {value}
      </span>)}
    </div>
    <div className="qiv-histogram-footer">
      {range ? <span className="qiv-histogram-summary">
        <span>Highlighted: <ChannelNames channels={channels} /> {shown > 1 ? 'all ' : ''}in <span className="qiv-mono">{range.lo}–{range.hi}</span></span>
        {first && <span className="qiv-muted">{formatShare(first.selected, first.total)}{comparing ? ` of ${names.a}` : ' of the view'}</span>}
        {second && <span className="qiv-muted">{formatShare(second.selected, second.total)} of {names.b}</span>}
        <Button icon="cross" title="Stop highlighting (Esc, or click the histogram)" className="qiv-small" onClick={() => onRangeChange(null)} />
      </span> : <span className="qiv-muted">Drag to highlight a range of values on the images</span>}
      <span className="qiv-histogram-readout qiv-mono" title="The share of the pixels drawn at a value, and how many: counted on the screen, at its resolution">
        {hover !== null && first ? <>
          <span>{hover}</span>
          {HISTOGRAM_CHANNELS.map((name, c) => channels[c] && <span key={name}>
            <span style={{ color: CHANNEL_COLORS[c] }}>{name}</span> {share(first, c, hover)}{second ? ` / ${share(second, c, hover)}` : ''}
          </span>)}
        </> : <span className="qiv-muted">displayed values, 8-bit</span>}
      </span>
    </div>
  </div>;
};


// --- Difference ---

// The values offered, with the one shown: a link or a run's view can ask for another (gain: 3), the menu says it
const settingValues = (method, shown) => method.values.includes(shown) ? method.values : [...method.values, shown].sort((a, b) => a - b);

// aggregations: the app computes the differences of the images' own values (getDiffTile), and can keep the largest of
// the pixels under a point, their RMS or their mean: offered where the method shows them ("Absolute")
export const DiffSettings = ({ diff, onChange, aggregations = false }) => {
  const normalized = normalizeDiff(diff);
  const method = DIFF_METHODS[normalized.method];
  const log = normalized.scale === 'log';
  const aggregation = normalized.aggregation ?? DEFAULT_AGGREGATION;
  // the choices the other methods don't show stay for when users come back to one that does ("Any change" has no scale)
  const keep = { ...(diff?.scale === 'log' ? { scale: 'log' } : {}), ...(normalized.aggregation ? { aggregation } : {}) };
  return <span className="qiv-group">
    <Select
      label="How to compute the difference"
      title={method.description}
      value={normalized.method}
      options={Object.entries(DIFF_METHODS).map(([value, m]) => ({ value, label: m.label }))}
      onChange={value => onChange({ ...normalizeDiff({ method: value }), ...keep })}
    />
    {method.setting && <Select
      label={method.setting === 'gain' ? 'Amplification' : 'Difference shown in the last color'}
      title={method.setting === 'gain' ? 'Amplify the difference' : 'Saturate the colors at this difference'}
      value={normalized[method.setting]}
      options={settingValues(method, normalized[method.setting]).map(value => ({ value, label: method.format(value) }))}
      onChange={value => onChange({ ...normalized, [method.setting]: Number(value) })}
    />}
    {method.setting && <Button
      text="Log"
      title={log ? 'Log scale: small differences get more of the colors. Click for the linear scale' : 'Linear scale. Click for a log scale: small differences get more of the colors, e.g. to see noise next to large differences'}
      active={log}
      aria-pressed={log}
      onClick={() => onChange({ ...normalized, scale: log ? undefined : 'log' })}
    />}
    {aggregations && normalized.method === 'absolute' && <Select
      label="Zoomed out, what a point shows of the pixels under it"
      title={`${AGGREGATIONS[aggregation].title}. ${AGGREGATIONS[aggregation].description} At 1:1 or closer, they are the same.`}
      value={aggregation}
      options={Object.entries(AGGREGATIONS).map(([value, a]) => ({ value, label: `Zoomed out: ${a.label === 'RMS' ? a.label : a.label.toLowerCase()}` }))}
      onChange={value => onChange({ ...normalized, aggregation: value })}
    />}
  </span>;
};

// The difference compares the displayed values, 8-bit: images with more (16-bit, float, raw) change by less than a
// displayed step, and the difference doesn't show it. Which of `compared` ([{ image, size, name }]) are such images,
// once we know: we read a tile of each (it stays for the values under the pointer). [] without getPixels.
export const useEightBitDisplay = (tiles, compared) => {
  // The tiles change outside React: the compiler would keep the first value it read
  'use no memo';
  useSyncExternalStore(tiles?.subscribe ?? noSubscription, tiles?.getVersion ?? noVersion);
  const usable = tiles?.getPixels ? compared.filter(entry => entry.image && entry.size?.width) : [];
  const keys = usable.map(entry => `${imageKey(entry.image)}@${entry.size.width}x${entry.size.height}`).join('|');
  useEffect(() => {
    for (const { image, size } of usable)
      if (!tiles.info(image)) tiles.request(image, size, { x0: 0, y0: 0, x1: 1, y1: 1 });
    // oxlint-disable-next-line react/exhaustive-deps
  }, [tiles, keys]);
  return usable.map(entry => ({ ...entry, info: tiles.info(entry.image) })).filter(entry => entry.info?.keepsChanges === false);
};
const noSubscription = () => () => {};
const noVersion = () => 0;

// What the difference shows from the images' own values, by method
const CLOSE_COLORS = "Where the colors shown are the same, or too close to show, but the values differ: the faintest color.";
const VALUES_SHOWN = {
  exact: "In red, every pixel whose values differ, even by less than a displayed step.",
  absolute: "The differences of the images' own values, amplified: even those smaller than a displayed step.",
  signed: "Where the brightness shown is the same but the values differ: the faintest color.",
  perceptual: CLOSE_COLORS,
  deltaE: CLOSE_COLORS,
};

// names: of the images, first then second as they show, e.g. ['new', 'reference']
// compared: the images compared, to say when their small changes don't show ([{ image, size, name }], see useEightBitDisplay)
// values: what users see of the app's difference of the images' own values ({ status, error }: DiffValuesLayer), or null
// versus: the name of what both images are compared with (their target): the legend of which is further from it
// values: what shows of the images' own values, from the app ({ status, error }). While they load, a spinner; once
// they show, nothing (the legend's tooltip says it); a warning only when they're missing.
export const DiffLegend = ({ diff, names = ['new', 'reference'], tiles = null, compared = [], values = null, versus = null }) => {
  const legend = diffLegend(diff, { versus: !!versus });
  const { method, aggregation = DEFAULT_AGGREGATION } = normalizeDiff(diff);
  const deeper = useEightBitDisplay(tiles, compared);
  const what = deeper.map(entry => `${entry.name}${entry.info.mode ? ` (${entry.info.mode})` : ''}`).join(' and ');
  const status = values?.status ?? 'off';
  const failed = status === 'failed' ? ` The server couldn't compare the images' own values: ${values.error}` : '';
  const zoomed_out = method === 'absolute' ? `${AGGREGATIONS[aggregation].title}.` : 'Zoomed out, a point that covers pixels whose values differ shows it.';
  const from_values = status === 'shown' && !versus ? ` ${VALUES_SHOWN[method]} ${zoomed_out}` : '';
  return <div className="qiv-legend" title={`${DIFF_METHODS[method].description}${legend.log ? ' On a log scale: small differences get more of the colors.' : ''}${from_values}`}>
    {status === 'loading' && !versus && <Spinner size={10} label="Comparing the images' own values" title="The server compares the images' own values. Meanwhile, the difference is of the displayed colors." />}
    {status === 'shown' && !versus && values.error && <span className="qiv-warning-text qiv-legend-warning" title={`The server couldn't compare the images' own values everywhere: there, the difference is of the displayed colors. ${values.error}`}>
      <Icon icon="warning-sign" size={12} /> parts from the display
    </span>}
    {status === 'failed' && !versus && deeper.length === 0 && <span className="qiv-warning-text qiv-legend-warning" title={`The server couldn't compare the images' own values: the difference is of the displayed colors. Zoomed out, small differences can average away. ${values.error ?? ''}`}>
      <Icon icon="warning-sign" size={12} /> from the display
    </span>}
    {(status === 'off' || status === 'failed') && deeper.length > 0 && <span
      className="qiv-warning-text qiv-legend-warning"
      title={`The difference compares the displayed values, in 8 bits. ${what} ${deeper.length > 1 ? 'have' : 'has'} more: changes smaller than a displayed step (1/256 of the range) don't show, not even in "Any change". Hover a pixel for the difference of the image values.${failed}`}
    ><Icon icon="warning-sign" size={12} /> 8-bit display</span>}
    <span className="qiv-legend-name">{DIFF_METHODS[method].label}{legend.log ? ', log' : ''}{method === 'absolute' && status === 'shown' && aggregation !== DEFAULT_AGGREGATION && !versus ? `, ${AGGREGATIONS[aggregation].label}` : ''}</span>
    {legend.colormap && <>
      <span>{legend.from}</span>
      <span className="qiv-legend-bar" style={{ background: cssGradient(legend.colormap, { reverse: legend.reverse, skip: legend.skip }) }} />
      <span>{legend.to}</span>
    </>}
    {versus && <span className="qiv-muted qiv-legend-note" title={`Red: ${names[0]} is further from ${versus} than ${names[1]} is. Blue: it is closer.`}>red: {names[0]} further · blue: closer</span>}
    {!versus && method === 'absolute' && <span className="qiv-legend-note">black: identical · {legend.to}: full color</span>}
    {!versus && method === 'signed' && <span className="qiv-muted qiv-legend-note">red: {names[0]} brighter · blue: darker</span>}
    {!versus && method === 'exact' && <span><span className="qiv-swatch" style={{ background: 'rgb(230,30,30)' }} /> differs</span>}
  </div>;
};


// --- Adjustments ---

// values: what users see of the tone applied by the app to the images' own values ({ status, error }), or null
const LEVELS_NOTES = {
  loading: { className: 'qiv-muted', text: "Applying them to the images' own values…" },
  shown: { className: 'qiv-muted', text: "Applied to the images' own values: no 8-bit steps." },
  failed: { className: 'qiv-warning-text', text: 'Applied to the 8 bits displayed: the server could not apply them to the images\' own values.' },
};
export const AdjustmentsPanel = ({ adjustments, onChange, values = null }) => {
  const normalized = normalizeAdjustments(adjustments);
  const set = (name, value) => onChange({ ...normalized, [name]: value });
  return <div className="qiv-panel qiv-adjustments">
    <div className="qiv-panel-title">
      <span>Adjust the display</span>
      <Button text="Reset" icon="reset" disabled={changedAdjustments(normalized).length === 0} onClick={() => onChange(DEFAULT_ADJUSTMENTS)} />
    </div>
    {ADJUSTMENT_SLIDERS.map(slider => {
      const changed = normalized[slider.name] !== DEFAULT_ADJUSTMENTS[slider.name];
      // double-clicking is a shortcut: the Reset button does it with the keyboard
      // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
      return <label key={slider.name} className={`qiv-slider ${changed ? 'qiv-changed' : ''}`} onDoubleClick={() => set(slider.name, DEFAULT_ADJUSTMENTS[slider.name])} title="Double-click to reset">
        <span className="qiv-slider-label">{slider.label}</span>
        <input
          type="range"
          min={slider.min}
          max={slider.max}
          step={slider.step}
          value={normalized[slider.name]}
          onChange={event => set(slider.name, Number(event.target.value))}
        />
        <span className="qiv-slider-value">{slider.format(normalized[slider.name])}</span>
      </label>;
    })}
    <div className="qiv-field">
      <span className="qiv-slider-label">Channel</span>
      <Segmented
        label="Channel"
        value={normalized.channel}
        options={CHANNELS}
        onChange={value => set('channel', value)}
      />
    </div>
    <div className="qiv-field">
      <span className="qiv-slider-label">False colors</span>
      <Select
        label="False colors"
        value={normalized.falseColor ?? ''}
        options={[{ value: '', label: 'Off' }, ...FALSE_COLORS.map(name => ({ value: name, label: name[0].toUpperCase() + name.slice(1) }))]}
        onChange={value => set('falseColor', value || null)}
      />
      <label className="qiv-checkbox">
        <input type="checkbox" checked={normalized.invert} onChange={event => set('invert', event.target.checked)} /> Invert
      </label>
    </div>
    <div className="qiv-hint">Only the display changes: the pixel values, the difference and the histograms are the images'.</div>
    {values && LEVELS_NOTES[values.status] && <div
      className={`qiv-hint ${LEVELS_NOTES[values.status].className}`}
      title={values.error ?? undefined}
      role="status"
    >{LEVELS_NOTES[values.status].text}</div>}
  </div>;
};


// --- Regions of interest ---

// The sets by section, e.g. "Annotations", then the regions of interest
const REGIONS_SECTION = 'Regions of interest';

// actions: the app's, e.g. finding the regions of other images too: [{ id, label, icon?, title?, onClick }]
// The sets of regions users pick one of: `none` leaves it
const RegionSetItems = ({ sets, selected, onSelect, close, title = section => section }) => {
  const sections = [...new Set(sets.map(set => set.section ?? REGIONS_SECTION))];
  return sections.map(section => <Fragment key={section}>
    <MenuDivider title={title(section)} />
    {sets.filter(set => (set.section ?? REGIONS_SECTION) === section).map(set => <MenuItem
      key={set.id}
      text={set.label}
      title={set.error ?? set.description}
      active={selected === set.id}
      icon={selected === set.id ? 'tick' : undefined}
      label={set.loading ? <Spinner size={12} /> : set.error && !set.load ? <Icon icon="warning-sign" size={12} /> : set.regions ? `${set.regions.length}` : set.load ? 'find' : ''}
      onClick={() => { onSelect(set.id); close(); }}
    />)}
  </Fragment>);
};

const MenuActions = ({ actions, onCopy, close }) => <>
  {actions.length > 0 && <MenuDivider />}
  {actions.map(action => <MenuItem
    key={action.id}
    text={action.label}
    title={action.title}
    icon={action.icon}
    onClick={() => { action.onClick(); close(); }}
  />)}
  {onCopy && <MenuDivider />}
  {onCopy && <MenuItem text="Copy the view as a region" icon="clipboard" onClick={() => { onCopy(); close(); }} />}
</>;

export const RegionsMenu = ({ sets, selected, actions = [], onSelect, onCopy, close }) => <div className="qiv-menu" role="menu">
  <MenuItem text="Full image" icon="zoom-to-fit" active={!selected} onClick={() => { onSelect(null); close(); }} />
  <RegionSetItems sets={sets} selected={selected} onSelect={onSelect} close={close} />
  <MenuActions actions={actions} onCopy={onCopy} close={close} />
</div>;

// A line of the color and style of a layer's outlines
// without a color, its regions have several
export const LayerSwatch = ({ color = 'var(--qiv-text-muted)', line = 'solid' }) => <span className={`qiv-layer-swatch qiv-line-${line}`} style={{ borderColor: color }} aria-hidden="true" />;

const Check = ({ state, onChange, children, title, className = '' }) => {
  const input = useRef(null);
  useEffect(() => { input.current.indeterminate = state === 'some'; }, [state]);
  return <label className={`qiv-menu-item qiv-layer ${className}`} title={title}>
    <input ref={input} type="checkbox" checked={state === 'all'} onChange={() => onChange(state !== 'all')} />
    {children}
  </label>;
};

// "8 of 11" with filters that hide some
const countText = (total, left) => left === total ? `${total}` : `${left} of ${total}`;

const LayerItem = ({ layer, shown, filters, onChange }) => <Check
  state={shown.includes(layer.id) ? 'all' : 'none'}
  onChange={value => onChange(value, { layer: layer.id })}
  title={layer.error ?? layer.description}
  className={layer.regions?.length ? '' : 'qiv-layer-empty'}
>
  <LayerSwatch color={layer.color} line={layer.line} />
  <span className="qiv-menu-text">{layer.label}{layer.owner && <span className="qiv-muted"> {layer.owner}</span>}</span>{' '}
  <span className="qiv-menu-label">{layer.loading ? <Spinner size={12} /> : layer.error ? <Icon icon="warning-sign" size={12} /> : countText(layer.regions?.length ?? 0, layerRegions([layer], [layer.id], filters).length)}</span>
</Check>;

// The labels and the scores to show, in all the layers
const MAX_LABELS = 24;
const LayerFilters = ({ layers, shown, filters, onChange }) => {
  const { labels, scored } = filterChoices(layers, shown, filters);
  if (labels.length === 0 && !scored) return null;
  const { hiddenLabels, minScore } = filters;
  const toggle = label => onChange({ ...filters, hiddenLabels: hiddenLabels.includes(label) ? hiddenLabels.filter(l => l !== label) : [...hiddenLabels, label] });
  // the hidden ones first when there are too many: to find them back
  const listed = labels.length > MAX_LABELS ? [...labels].sort((a, b) => hiddenLabels.includes(b.label) - hiddenLabels.includes(a.label)).slice(0, MAX_LABELS) : labels;
  return <>
    <MenuDivider title="In all the layers" />
    {labels.length > 0 && <div className="qiv-layer-labels" role="group" aria-label="Labels">
      {listed.map(({ label, count }) => {
        const hidden = hiddenLabels.includes(label);
        return <button
          key={label} type="button" className="qiv-layer-label" aria-pressed={!hidden}
          title={`${hidden ? 'Show' : 'Hide'} the regions labeled ${label}`} onClick={() => toggle(label)}
        >{label} <span className="qiv-muted">{count}</span></button>;
      })}
      {labels.length > listed.length && <span className="qiv-muted">+{labels.length - listed.length}</span>}
    </div>}
    {scored && <label className={`qiv-slider ${minScore > 0 ? 'qiv-changed' : ''}`} title="Those without a score always show">
      <span className="qiv-slider-label">Score from</span>
      <input type="range" min={0} max={1} step={0.05} value={minScore} onChange={event => onChange({ ...filters, minScore: Number(event.target.value) })} />
      <span className="qiv-slider-value">{minScore.toFixed(2)}</span>
    </label>}
  </>;
};

// What users hid of what they'd look for on the image, and a click to show it
export const HiddenRegions = ({ hidden, onShow }) => <div className="qiv-hidden-regions" role="status">
  <Icon icon="eye-off" size={12} /> <span>Hidden: {hidden.map(hiddenText).join(' · ')}</span> <Button text="Show" title="Show everything you hid" onClick={onShow} />
</div>;

// The layers, each on or off, alone or with its group; then the searches, one at a time. It stays open while users check layers.
export const LayersMenu = ({ layers, shown, groupsKept, onChange, onReset, resetText = 'Back to the default', filters = NO_FILTERS, onFiltersChange, sets = [], selected = null, actions = [], onSelect, onCopy, close }) => <div className="qiv-menu qiv-layers-menu" role="group" aria-label="Layers">
  {layerSections(layers, groupsKept).map(({ section, items }) => <Fragment key={section}>
    <MenuDivider title={section} />
    {items.map(item => item.layer ? <LayerItem key={item.layer.id} layer={item.layer} shown={shown} filters={filters} onChange={onChange} /> : <div key={`group ${item.group}`} role="group" aria-label={item.group}>
      <Check state={shownState(item.layers, shown)} onChange={value => onChange(value, { group: item.group })} title={`All the layers of ${item.group}, those added later too`}>
        <span className="qiv-menu-text">{item.group}</span>
      </Check>
      <div className="qiv-layer-group">{item.layers.map(layer => <LayerItem key={layer.id} layer={layer} shown={shown} filters={filters} onChange={onChange} />)}</div>
    </div>)}
  </Fragment>)}
  {onFiltersChange && <LayerFilters layers={layers} shown={shown} filters={filters} onChange={onFiltersChange} />}
  {onReset && <MenuItem text={resetText} icon="undo" onClick={onReset} />}
  {selected && <><MenuDivider /><MenuItem text="Close the search" icon="cross" onClick={() => { onSelect(null); close(); }} /></>}
  <RegionSetItems sets={sets} selected={selected} onSelect={onSelect} close={close} title={section => section === REGIONS_SECTION ? 'Find regions' : section} />
  <MenuActions actions={actions} onCopy={onCopy} close={close} />
</div>;

// What a region says about itself, e.g. an annotation: { layer?, description?, detail?, tags?, fields?, href?, hrefLabel? }
export const RegionDetails = ({ region }) => {
  const fields = Object.entries(region.fields ?? {});
  if (!region.layer && !region.description && !region.detail && !region.tags?.length && fields.length === 0 && !region.href) return null;
  return <div className="qiv-region-details">
    <span className="qiv-region-details-label">
      {region.color && <span className="qiv-swatch" style={{ background: region.color }} />}
      {region.label}
    </span>
    {fields.map(([name, value]) => <span key={name} className="qiv-region-field"><span className="qiv-muted">{name}</span> {typeof value === 'number' ? formatNumber(value) : String(value)}</span>)}
    {region.tags?.map(tag => <span key={tag} className="qiv-chip">{tag}</span>)}
    {(region.layer || region.detail) && <span className="qiv-muted">{[region.layer?.label, region.layer?.owner, region.detail].filter(Boolean).join(' · ')}</span>}
    {region.href && <a href={region.href} target="_blank" rel="noopener noreferrer" className="qiv-region-link"><Icon icon="link" size={12} /> {region.hrefLabel ?? 'Open'}</a>}
    {region.description && <p className="qiv-region-description">{region.description}</p>}
  </div>;
};

// The regions on a page of their own, for apps that have room for it: the sets on the left, the regions of the one shown
export const RegionsPage = ({ icon, title, menu, strip, hint }) => <div className="qiv-analysis qiv-regions-page">
  <span className="qiv-analysis-views"><Button icon={icon} text={title} active /></span>
  <div className="qiv-regions-sets">{menu}</div>
  <div className="qiv-regions-shown">{strip ?? <span className="qiv-muted">{hint}</span>}</div>
</div>;

// Regions listed at a time, around the one shown: images can have hundreds, and pages a hundred viewers
const MAX_LISTED = 40;

// The regions users step through: a set's, or the layers' (`layers`: { all: how many show }), whose names are between them.
// index: the region shown, null: all of them, on the whole image (layers, and sets with `overview`)
export const RegionsStrip = ({ set, layers = false, index, image, size, onSelect, onRetry, outlines, onOutlinesChange, thumbnailHeight = 40 }) => {
  const regions = set.regions ?? [];
  const strip = useRef(null);
  const first = Math.max(0, Math.min((index ?? 0) - MAX_LISTED / 2, regions.length - MAX_LISTED));
  const listed = regions.slice(first, first + MAX_LISTED);
  // the active region in view, in the strip only: scrollIntoView would scroll the page too, to the viewer, when a
  // page of viewers loads
  useEffect(() => {
    const list = strip.current;
    const active = list?.querySelector('.qiv-active');
    if (!active) return;
    const box = list.getBoundingClientRect();
    const item = active.getBoundingClientRect();
    if (item.left < box.left) list.scrollLeft -= box.left - item.left;
    else if (item.right > box.right) list.scrollLeft += item.right - box.right;
  }, [index]);
  const step = delta => onSelect(index === null ? (delta > 0 ? 0 : regions.length - 1) : (index + delta + regions.length) % regions.length);
  const active = index !== null ? regions[index] : null;
  return <>
  <div className="qiv-regions">
    {!layers && <span className="qiv-regions-title" title={set.description}>{set.label}</span>}
    {set.settings}
    {set.loading && <span className="qiv-muted"><Spinner size={12} /> Finding regions…</span>}
    {set.error && <span className="qiv-error">{set.error} {set.load && <Button text="Retry" onClick={onRetry} />}</span>}
    {!set.loading && !set.error && regions.length === 0 && <span className="qiv-muted">
      {set.regions ? set.empty ?? 'No regions' : set.load ? <Button text="Find regions" onClick={onRetry} /> : null}
    </span>}
    {regions.length > 0 && onOutlinesChange && <Button
      icon={outlines ? 'eye-open' : 'eye-off'}
      title={`${outlines ? 'Hide' : 'Show'} the outlines of the regions on the images (o)`}
      active={outlines}
      aria-pressed={outlines}
      onClick={() => onOutlinesChange(!outlines)}
    />}
    {(layers || set.overview) && regions.length > 0 && <Button
      text="All"
      title={`All the ${regions.length} regions, on the whole image`}
      className={index === null ? 'qiv-active' : ''}
      onClick={() => onSelect(null)}
    />}
    {regions.length > 1 && <Button icon="chevron-left" title="Previous region ([)" onClick={() => step(-1)} />}
    <div className="qiv-regions-list" ref={strip}>
      {first > 0 && <span className="qiv-muted qiv-regions-more">{first} before</span>}
      {listed.map((region, n) => {
        const i = first + n;
        const clipped = size?.width ? clipRegion(region, size) : region;
        // Without the size, we can't tell which regions are outside: the image server refuses those
        const url = clipped && thumbnailUrl(image, clipped, thumbnailHeight);
        const thumbnail = size?.width ? url : null;
        const name = region.label ?? `Region ${i + 1}`;
        const starts = region.layer && (n === 0 || listed[n - 1].layer !== region.layer);
        return <Fragment key={i}>
          {starts && <span className="qiv-regions-layer" title={region.layer.description}>
            <LayerSwatch color={region.layer.color} line={region.layer.line} />{region.layer.label} <span className="qiv-muted">{countText(region.layer.regions.length, region.layer_shown)}</span>
          </span>}
          <button
            type="button"
            className={`qiv-region ${i === index ? 'qiv-active' : ''}`}
            disabled={!clipped}
            aria-current={i === index || undefined}
            title={clipped ? [`${name}: x ${Math.round(clipped.x)} y ${Math.round(clipped.y)} w ${Math.round(clipped.w)} h ${Math.round(clipped.h)}`, region.layer?.label, region.description].filter(Boolean).join('\n') : `Outside the image: ${name}`}
            onClick={() => onSelect(i)}
          >
            {/* an image server that can't: no broken image */}
            {thumbnail && <img src={thumbnail} alt="" height={thumbnailHeight} loading="lazy" onError={event => { event.currentTarget.style.display = 'none'; }} />}
            {url && !thumbnail && <span className="qiv-region-pending" />}
            <span>
              {region.color && <span className="qiv-swatch" style={{ background: region.color }} />}
              {region.label ?? i + 1}
            </span>
          </button>
        </Fragment>;
      })}
      {first + listed.length < regions.length && <span className="qiv-muted qiv-regions-more">{regions.length - first - listed.length} more</span>}
    </div>
    {regions.length > 1 && <Button icon="chevron-right" title="Next region (])" onClick={() => step(1)} />}
  </div>
  {active && <RegionDetails region={active} />}
  </>;
};


// --- Keyboard shortcuts ---

export const SHORTCUTS = [
  ['1 2 3 4', 'Side by side / wipe / single / difference (4 again: with the images on its sides, or alone)'],
  ['t', 'Toggle: the other image in single mode, else swap the sides (or the order of the difference). With more than two images: flip through them one at a time, in place (Shift+t: the previous one); the anchor stays'],
  ['Shift+1 … 9', 'With more than two images: that image alone'],
  ['+ − 0', 'Zoom in / out / fit'],
  ['Wheel, pinch', 'Zoom'],
  ['Drag', 'Pan (drag the divider to wipe)'],
  ['Click', 'Pin the pixel: its values stay while you move the mouse away, to select them or switch modes (Shift+click in single mode). Esc, or leaving the viewer and coming back, follows the pointer again'],
  ['Double-click', 'Zoom in'],
  ['p', 'Show / hide the pixel values when zoomed in'],
  ['a', 'Show / hide the analysis of the view: histogram, row and column profiles, statistics'],
  ['c', 'Compare with the image picked last in the vs menu, or without it again'],
  ['h', 'Blind test: the images in a random order, called A and B. h again reveals them, then ends it'],
  ['[ ]', 'Previous / next region: of the layers shown, or of the search'],
  ['o', 'Show / hide the outlines of the regions on the images'],
  ['f', 'Full screen, Esc or f again to leave'],
];
// Only where regions can be edited (editableRegions, onRegionCreate)
// [keys, what they do, the callback they need (a prop of Shortcuts)]
export const EDITING_SHORTCUTS = [
  ['r', 'Draw regions: drag, or click twice. r or Esc stops. Ctrl+drag draws one at any time', 'drawing'],
  ['Shift, Alt', 'While drawing or resizing: keep it square, or its proportions; around its center', 'drawing'],
  ['Space', 'Held while drawing: move the rectangle. Else: drag to pan, like the middle button'],
  ['Click', 'Select a region; again: the next one under it'],
  ['← ↑ → ↓', 'Move it by a pixel, Shift: by 10, Alt: resize it. Delete deletes it, Esc unselects it'],
  ['[ ]', 'Previous / next region'],
  ['Enter', 'Edit its label (or double-click it)', 'edit'],
  ['1 … 9', 'Its label; when none is selected, the label of the next ones', 'labels'],
  ['z', 'Zoom to it, then back to the whole image'],
  ['Ctrl+D', 'Duplicate it (or Alt+drag)', 'copy'],
  ['Ctrl+C, Ctrl+V', 'Copy it, paste it', 'clipboard'],
  ['Shift+click', 'Tick a region', 'toggle'],
  ['Ctrl+Z', 'Undo the last change of a region', 'undo'],
  ['Ctrl+Shift+Z', 'Do it again (or Ctrl+Y)', 'redo'],
];

// `editing`: whether regions can be edited (drawn, moved): their shortcuts are listed only then, those of the callbacks the app gives
export const Shortcuts = ({ editing = false, drawing = editing, ...given } = {}) => {
  const list = rows => rows.map(([keys, action]) => <tr key={keys}><td><kbd>{keys}</kbd></td><td>{action}</td></tr>);
  return <table className="qiv-shortcuts">
    {editing && <tbody>
      <tr><th colSpan={2}>Regions</th></tr>
      {list(EDITING_SHORTCUTS.filter(([, , needs]) => !needs || { drawing, ...given }[needs]))}
      <tr><th colSpan={2}>Images</th></tr>
    </tbody>}
    <tbody>{list(SHORTCUTS)}</tbody>
  </table>;
};

export { Popover };
