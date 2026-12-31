// The numbers as an image, in the image viewer: its modes, zoom, and the values on the pixels
import { useEffect, useState, useSyncExternalStore } from 'react';
import { Button } from '@blueprintjs/core';

import { ImageViewer } from '../../image-viewer';
import { hex, short_number, short_size } from './explain';
import { COLORMAPS, default_channel, default_window, difference_tile, is_mosaic, region_values, tile_loader } from './image';
import { COLORS, count_frames, frame_bytes, other_order, pixel_offset, read_frame } from './layout';
import { LayoutForm } from './LayoutForm';
import { Choice, Select, TextField } from './ui';

const LARGE = 64 * 1024 * 1024;
const MOST_PIXELS = 200_000_000;

const load_frame = async (source, layout, frame) => {
  const bytes = frame_bytes(layout);
  const from = layout.offset + frame * bytes;
  return read_frame(await source.read(from, from + bytes), layout);
};

// The same colors for the same values in both
const shared_window = (first, second, layout) => {
  const [a, b] = [first, second].map(one => one && default_window(one, layout));
  return b ? [Math.min(a[0], b[0]), Math.max(a[1], b[1])] : a;
};

// { first, second, layout, auto, reach, error, loading }. The last frames stay while the next are read
const useFrames = (first, second, layout_text, layout, swapped, frame, enabled) => {
  const [state, setState] = useState({});
  const key = `${layout_text} ${frame} ${swapped}`;
  useEffect(() => {
    if (!enabled) return undefined;
    let current = true;
    const has_second = second && second.size >= layout.offset + (frame + 1) * frame_bytes(layout);
    Promise.all([load_frame(first, layout, frame), has_second ? load_frame(second, other_order(layout, swapped), frame) : null]).then(
      ([a, b]) => current && setState({ key, source: first, layout, first: a, second: b, auto: shared_window(a, b, layout), reach: b ? largest_difference(a, b) : 0 }),
      error => current && setState({ key, source: first, error }));
    return () => { current = false; };
  }, [first, second, key, layout, swapped, frame, enabled]);
  return { ...state, loading: enabled && (state.key !== key || state.source !== first) };
};

const largest_difference = (a, b) => {
  const n = Math.min(a.data.length, b.data.length);
  let largest = 0;
  for (let i = 0; i < n; i++) {
    const d = Math.abs(a.data[i] - b.data[i]);
    if (d > largest && d < Infinity) largest = d;
  }
  return largest;
};

const Readout = ({ controller, comparing, frames, layout, frame, onGo }) => {
  // It reads the image viewer as it renders: nothing to memoize
  'use no memo';
  const pointer = useSyncExternalStore(controller.subscribePointer, controller.getPointer);
  const [last, setLast] = useState(null);
  const point = pointer?.point ?? null;
  if (point && point !== last) setLast(point);
  const pixel = last && controller.imagePixel('a', last);
  if (!pixel) return <span className="qa-binary-muted">Point at a pixel to read it</span>;
  const values = ({ data, width, height, channels }) => (pixel.x < width && pixel.y < height ? Array.from({ length: channels }, (_, c) => short_number(data[(pixel.y * width + pixel.x) * channels + c])).join(', ') : 'none');
  const at = pixel_offset(layout, pixel.x, pixel.y, { frame });
  return <span className="qa-binary-row qa-binary-readout">
    <span className="qa-binary-muted">x {pixel.x} y {pixel.y}</span>
    <span style={{ color: 'var(--binary-first-text)' }}>{values(frames.first)}</span>
    {comparing && frames.second && <span style={{ color: 'var(--binary-second-text)' }}>{values(frames.second)}</span>}
    <Button size="small" variant="minimal" text={hex(at, 6)} title="Show its bytes" onClick={() => onGo(at)}/>
  </span>;
};

export function ImageLens({ first, second, layout, is_guess, swapped, onLayout, labels, onGo, height, view, onView, sync_key }) {
  const text = JSON.stringify(layout);
  const [accepted, setAccepted] = useState(null);
  const [channel_chosen, setChannel] = useState(null);
  const [window_chosen, setWindow] = useState(null);
  const [mode, setMode] = useState('side-by-side');
  const has_size = !!(layout?.width && layout.height);
  const bytes = has_size ? frame_bytes(layout) : 0;
  const count = has_size ? count_frames(layout, first.size) : 0;
  const frame = Math.min(Math.max(0, count - 1), Math.max(0, Number(view.frame) || 0));
  const too_large = has_size && layout.width * layout.height > MOST_PIXELS;
  const asks = !first.whole && bytes > LARGE && accepted !== text;
  const frames = useFrames(first, second, text, layout, swapped, frame, has_size && !too_large && !asks);
  const colormap = COLORMAPS.includes(view.colormap) ? view.colormap : 'gray';
  // what's on screen, with the layout it was read with
  const shown = frames.first && frames.source === first ? frames : null;
  const channel = shown && channel_chosen !== null && (channel_chosen === 'color' ? shown.first.channels >= 3 || is_mosaic(shown.layout) : channel_chosen < shown.first.channels) ? channel_chosen : shown ? default_channel(shown.first, shown.layout) : 0;
  const range = window_chosen ?? shown?.auto ?? [0, 1];
  const reach = shown?.reach ?? 0;

  const form = <LayoutForm layout={layout ?? { dtype: 'uint8', big: false, offset: 0, width: null, height: null, channels: 1 }} size={first.size} is_guess={is_guess} onChange={onLayout}/>;
  if (!has_size) return <div className="qa-binary-lens">{form}<div className="qa-binary-empty">Which size is the image? Give its width and height, or type a layout like <code>uint16 640x480</code>.</div></div>;
  if (too_large) return <div className="qa-binary-lens">{form}<div className="qa-binary-empty">{(layout.width * layout.height / 1e6).toFixed(0)} million pixels are too many for a page. Try smaller frames: give a height.</div></div>;
  if (asks) return <div className="qa-binary-lens">{form}<div className="qa-binary-empty">One image has {short_size(bytes)}{second ? ', in each file' : ''}. <Button size="small" icon="download" text={`Read ${short_size(bytes * (second ? 2 : 1))}`} onClick={() => setAccepted(text)}/></div></div>;
  if (frames.error && !frames.loading) return <div className="qa-binary-lens">{form}<div className="qa-binary-wrong" role="alert">The image can&apos;t be read: {frames.error.message}</div></div>;

  const options = shown && { layout: shown.layout, window: range, colormap, channel };
  const key = shown && JSON.stringify([shown.key, range, colormap, channel, first.size]);
  const image = (one, side) => ({
    key, tiles: { width: one.width, height: one.height, load: tile_loader(one, options) },
    frame: one, label: labels[side], color: labels.colors?.[side]?.hex, textColor: labels.colors?.[side]?.text,
  });
  const same_size = shown?.second && shown.second.width === shown.first.width && shown.second.height === shown.first.height;
  const channels = shown?.first.channels ?? 1;
  const names = shown && COLORS[shown.layout.colors]?.yuv ? ['Y', 'U', 'V'] : { rgb: ['R', 'G', 'B'], rgba: ['R', 'G', 'B', 'A'], bgr: ['B', 'G', 'R'], bgra: ['B', 'G', 'R', 'A'] }[shown?.layout.colors] ?? Array.from({ length: channels }, (_, i) => String(i));
  const has_colors = shown && (channels >= 3 || is_mosaic(shown.layout));
  const number = value => { const n = Number(value); if (!Number.isFinite(n)) throw new Error('A number'); return n; };
  return <div className="qa-binary-lens">
    {form}
    <div className="qa-binary-row">
      {count > 1 && <label className="qa-binary-row">Image <input type="range" min={0} max={count - 1} value={frame} aria-label="Which image of the file" onChange={event => onView({ frame: Number(event.target.value) })}/> <span className="qa-binary-muted">{frame + 1} of {count.toLocaleString('en-US')}</span></label>}
      {(has_colors || channels > 1) && <Choice label="Channel" value={channel} onChange={setChannel} options={[...(has_colors ? [['color', is_mosaic(shown.layout) ? 'Colors' : 'All', is_mosaic(shown.layout) ? 'The mosaic’s colors, with a simple white balance' : 'All the channels']] : []), ...(is_mosaic(shown.layout) ? [[0, 'Mosaic', 'The values as they are']] : names.map((name, i) => [i, name]))]}/>}
      <span className="qa-binary-row qa-binary-tight">From <TextField label="Value shown as black" width={64} value={short_number(range[0])} parse={number} onChange={low => setWindow([low, range[1]])}/> to <TextField label="Value shown as white" width={64} value={short_number(range[1])} parse={number} onChange={high => setWindow([range[0], high])}/></span>
      {window_chosen && <Button size="small" variant="minimal" text="Auto" title="The range chosen from the values again" onClick={() => setWindow(null)}/>}
      {channel !== 'color' && <Select label="Colormap" value={colormap} options={COLORMAPS} onChange={name => onView({ colormap: name })}/>}
      {swapped && other_order(layout, true) !== layout && <span className="qa-binary-muted">{labels.second} is read as {layout.big ? 'little' : 'big'} endian</span>}
      {count === 0 && <span className="qa-binary-wrong">The file ends before the image does: it needs {short_size(layout.offset + bytes)}</span>}
      {second && shown && !shown.second && <span className="qa-binary-wrong">The reference has no such image: it is shorter</span>}
    </div>
    {!shown ? <div className="qa-binary-empty" aria-busy="true" style={{ minHeight: 200 }}>Reading the image…</div> : <ImageViewer
      className="qaboard-image-viewer"
      style={{ width: '100%' }}
      image={image(shown.first, 'first')}
      reference={shown.second ? image(shown.second, 'second') : null}
      quietToolbar
      mode={mode}
      onModeChange={setMode}
      syncKey={sync_key ?? null}
      maxHeight={height ? () => height : value => Math.max(300, value - 340)}
      getPixels={async (one, region) => region_values(one.frame, region)}
      numeric={{
        refused: shown.second && !same_size ? 'The images have different sizes' : null,
        differenceKey: String(reach),
        getDifferenceTile: async (a, b, tile) => difference_tile(a.frame, b.frame, { channel }, reach || 1, tile),
        renderHeader: props => <div className="qa-binary-row qa-binary-image-header">
          <Readout controller={props.controller} comparing={props.comparing} frames={shown} layout={shown.layout} frame={frame} onGo={onGo}/>
          {shown.second && same_size && <span className="qa-binary-muted qa-binary-push">{reach ? `Largest difference: ${short_number(reach)}` : 'The same values'}</span>}
        </div>,
      }}
    />}
  </div>;
}
