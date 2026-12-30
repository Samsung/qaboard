// How the bytes are read: as a text people can copy to qaboard.yaml or to a colleague, and field by field
import { Button } from '@blueprintjs/core';

import { COLORS, DTYPES, LayoutError, format_layout, frame_bytes, parse_layout } from './layout';
import { Select, TextField } from './ui';

const COLOR_NAMES = { '': 'One value per pixel', 2: '2 channels', rgb: 'RGB', bgr: 'BGR', rgba: 'RGBA', bgra: 'BGRA', rggb: 'Bayer RGGB', bggr: 'Bayer BGGR', grbg: 'Bayer GRBG', gbrg: 'Bayer GBRG', nv12: 'YUV NV12', nv21: 'YUV NV21', i420: 'YUV I420', yuyv: 'YUV YUYV', uyvy: 'YUV UYVY' };

const whole = (what, least = 0) => text => {
  const value = Number(text);
  if (!Number.isInteger(value) || value < least) throw new LayoutError(`${what} is a whole number${least ? ` of at least ${least}` : ''}`);
  return value;
};
const changed = (layout, patch) => {
  const next = { ...layout, ...patch };
  const colors = COLORS[next.colors];
  if (colors?.yuv && next.dtype !== 'uint8') next.colors = null;
  if (DTYPES[next.dtype].packed && next.channels > 1) Object.assign(next, { channels: 1, colors: null, planar: false });
  if (DTYPES[next.dtype].size === 1 || DTYPES[next.dtype].packed) next.big = false;
  // the length of a row in bytes was for the former width or type
  if (['width', 'dtype', 'channels', 'colors'].some(key => key in patch)) next.stride = null;
  return format_layout(next);
};

export function LayoutForm({ layout, size, is_guess, onChange, image = true }) {
  const set = patch => onChange(changed(layout, patch));
  const colors = layout.colors ?? (layout.channels > 1 ? String(layout.channels) : '');
  const options = Object.entries(COLOR_NAMES);
  if (!(colors in COLOR_NAMES)) options.push([colors, `${colors} channels`]);
  const { size: value_size, packed } = DTYPES[layout.dtype];
  // rows as long as this one, or a bit shorter or longer: what tells is the image, straight or slanted
  const width = layout.width;
  const resize = next => {
    const rows = Math.floor((size - layout.offset) / (frame_bytes({ ...layout, width: next, height: 1, stride: null, colors: COLORS[layout.colors]?.yuv ? null : layout.colors })));
    set({ width: next, height: Math.max(1, Math.min(rows, layout.height && size >= layout.offset + frame_bytes({ ...layout, width: next, stride: null }) ? layout.height : COLORS[layout.colors]?.yuv === 1.5 ? Math.floor(rows / 1.5) : rows)) });
  };
  return <div className="qa-binary-row qa-binary-layout">
    <Select label="Type of the numbers" value={layout.dtype} options={Object.keys(DTYPES).filter(name => image || !DTYPES[name].packed)} onChange={dtype => set({ dtype })}/>
    {value_size > 1 && !packed && <Select label="Byte order" value={layout.big ? 'be' : 'le'} options={[['le', 'little endian'], ['be', 'big endian']]} onChange={order => set({ big: order === 'be' })}/>}
    {image && <>
      <span className="qa-binary-row qa-binary-tight">
        <Button size="small" variant="minimal" icon="minus" aria-label="One pixel narrower" title="One pixel narrower" disabled={!(width > 1)} onClick={() => resize(width - 1)}/>
        <TextField label="Width" width={56} value={width ? String(width) : ''} placeholder="width" parse={whole('The width', 1)} onChange={resize}/>
        <Button size="small" variant="minimal" icon="plus" aria-label="One pixel wider" title="One pixel wider" disabled={!width} onClick={() => resize(width + 1)}/>
        ×
        <TextField label="Height" width={56} value={layout.height ? String(layout.height) : ''} placeholder="height" parse={whole('The height', 1)} onChange={height => set({ height })}/>
      </span>
      <Select label="Colors" value={colors} options={options} onChange={name => set(COLORS[name] ? { colors: name, channels: COLORS[name].channels ?? 1 } : { colors: null, channels: Number(name) || 1 })}/>
    </>}
    <span className="qa-binary-row qa-binary-tight">skip <TextField label="Bytes to skip" width={56} value={String(layout.offset)} parse={whole('The header')} onChange={offset => set({ offset })}/> bytes</span>
    {image && <span className="qa-binary-row qa-binary-tight">
      <Button size="small" variant="minimal" icon="swap-horizontal" active={layout.transpose} aria-pressed={layout.transpose} title="Transpose: the matrix was written column by column" text="Transpose" onClick={() => set({ transpose: !layout.transpose })}/>
      <Button size="small" variant="minimal" icon="swap-vertical" active={layout.flip} aria-pressed={layout.flip} title="Flip: the first row is at the bottom" text="Flip" onClick={() => set({ flip: !layout.flip })}/>
      {layout.channels > 1 && <Button size="small" variant="minimal" active={layout.planar} aria-pressed={layout.planar} title="Planar: all of the first channel, then all of the second..." text="Planar" onClick={() => set({ planar: !layout.planar })}/>}
    </span>}
    <TextField label="Layout, as text" width={230} value={format_layout(layout)} parse={text => format_layout(parse_layout(text))} onChange={onChange}/>
    {is_guess && <span className="qa-binary-muted">a guess</span>}
  </div>;
}
