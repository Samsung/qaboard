// The whole file in a square, and which bytes follow which: textures that tell code from tables, images and compressed data
import { useCallback, useMemo, useRef, useState } from 'react';

import { hex, short_size } from './explain';
import { PALETTES, block_color, hilbert, hilbert_at } from './map';
import { pairs_of } from './stats';
import { colormap } from '../../image-viewer/colormaps';
import { Canvas, Choice, Side, useDark, useWidth } from './ui';

const Square = ({ profile, size, lens, shape, side_px, palette, onGo, label }) => {
  const { step, blocks } = profile;
  let side = 1;
  while (side * side < blocks.length) side *= 2;
  const rows = Math.max(1, Math.ceil(blocks.length / side));
  // a curve fills a square of a power of 2; rows only take the height they need
  const place = useCallback(index => (shape === 'curve' ? hilbert(side, index) : [index % side, Math.floor(index / side)]), [shape, side]);
  const draw = useCallback((context, width) => {
    const ramp = colormap('inferno');
    const cell = width / side;
    blocks.forEach((block, index) => {
      const [x, y] = place(index);
      context.fillStyle = `rgb(${block_color(block, lens, palette, ramp)})`;
      context.fillRect(Math.floor(x * cell), Math.floor(y * cell), Math.ceil(cell), Math.ceil(cell));
    });
  }, [blocks, side, lens, palette, place]);
  const [hover, setHover] = useState(null);
  const address_at = event => {
    const box = event.currentTarget.getBoundingClientRect();
    const [x, y] = [Math.min(side - 1, Math.floor((event.clientX - box.left) / side_px * side)), Math.min(side - 1, Math.floor((event.clientY - box.top) / side_px * side))];
    const index = shape === 'curve' ? hilbert_at(side, x, y) : y * side + x;
    return index >= 0 && index < blocks.length ? index * step : null;
  };
  const block = hover !== null ? blocks[hover / step] : null;
  return <figure>
    <figcaption>{label}</figcaption>
    <Canvas
      width={side_px} height={shape === 'curve' ? side_px : Math.ceil(rows * side_px / side)} draw={draw} role="img" aria-label="Map of the file" className="qa-binary-map"
      onPointerMove={event => setHover(address_at(event))} onPointerLeave={() => setHover(null)}
      onClick={event => { const at = address_at(event); if (at !== null) onGo(at, Math.min(step, size - at)); }}
    />
    <div className="qa-binary-muted">{hover === null ? `${short_size(step)} per cell` : `${hex(hover, 6)}: ${block ? `entropy ${Math.round(100 * block.entropy)}%, mean ${Math.round(block.mean)}` : 'not read'}`}</div>
  </figure>;
};

const Pairs = ({ parts, side_px, label }) => {
  const pairs = useMemo(() => pairs_of(parts), [parts]);
  const draw = useCallback((context, width) => {
    const ramp = colormap('inferno');
    let most = 0;
    for (const n of pairs) if (n > most) most = n;
    const canvas = document.createElement('canvas');
    canvas.width = 256;
    canvas.height = 256;
    const small = canvas.getContext('2d');
    const image = small.createImageData(256, 256);
    for (let i = 0; i < 65536; i++) {
      const at = 3 * Math.round(255 * Math.log1p(pairs[i]) / Math.log1p(most || 1));
      image.data.set([ramp[at], ramp[at + 1], ramp[at + 2], 255], 4 * i);
    }
    small.putImageData(image, 0, 0);
    context.imageSmoothingEnabled = false;
    context.drawImage(canvas, 0, 0, width, width);
  }, [pairs]);
  return <figure>
    <figcaption>{label}</figcaption>
    <Canvas width={side_px} height={side_px} draw={draw} role="img" aria-label="How often each byte follows each other"/>
    <div className="qa-binary-muted">Down: a byte, 00 to FF. Across: the next one</div>
  </figure>;
};

export function MapLens({ analysis, labels, onGo }) {
  const { first, second } = analysis;
  const [ref, width] = useWidth();
  const own = useRef(null);
  const palette = PALETTES[useDark(own) ? 'dark' : 'light'];
  const [lens, setLens] = useState(second ? 'difference' : 'kind');
  const [shape, setShape] = useState('curve');
  const columns = width > 900 ? 3 : width > 560 ? 2 : 1;
  const side_px = Math.min(420, Math.floor((width - 16 * (columns - 1)) / columns));
  return <div className="qa-binary-lens" ref={own}>
    <div className="qa-binary-row">
      <Choice label="Color by" value={lens} onChange={setLens} options={[['kind', 'Kind of bytes'], ['entropy', 'Entropy'], ['value', 'Value'], ...(second ? [['difference', 'Difference']] : [])]}/>
      <Choice label="Order" value={shape} onChange={setShape} options={[['curve', 'Curve', 'A Hilbert curve: bytes close in the file are close on the map'], ['rows', 'Rows', 'Row by row']]}/>
    </div>
    <div className="qa-binary-columns" ref={ref}>
      <Square profile={first.profile} size={first.size} lens={lens} shape={shape} side_px={side_px} palette={palette} onGo={onGo} label={<Side side="first" labels={labels}/>}/>
      {second && lens !== 'difference' && <Square profile={second.profile} size={second.size} lens={lens} shape={shape} side_px={side_px} palette={palette} onGo={at => onGo(Math.min(at, first.size - 1))} label={<Side side="second" labels={labels}/>}/>}
      <Pairs parts={first.parts} side_px={side_px} label={<>Pairs of bytes, <Side side="first" labels={labels}/></>}/>
      {second && <Pairs parts={second.parts} side_px={side_px} label={<>Pairs of bytes, <Side side="second" labels={labels}/></>}/>}
    </div>
  </div>;
}
