// The whole file in a strip: what kind of bytes, how disordered they are, and where the files differ. Click to go there.
import { useCallback, useRef, useState } from 'react';

import { CLASS_NAMES } from './stats';
import { hex, short_size } from './explain';
import { PALETTES, block_color } from './map';
import { Canvas, useDark, useWidth } from './ui';

const KINDS = 18, DISORDER = 26, CHANGES = 8;
export function MapStrip({ profile, size, compared, cursor, visible, onGo }) {
  const [ref, width] = useWidth();
  const own = useRef(null);
  const dark = useDark(own);
  const [hover, setHover] = useState(null);
  const palette = PALETTES[dark ? 'dark' : 'light'];
  const draw = useCallback((context, w) => {
    const { step, blocks } = profile;
    const per_pixel = size / w;
    context.fillStyle = `rgb(${palette.unread})`;
    context.fillRect(0, 0, w, KINDS + DISORDER);
    // pixel by pixel: the blocks under each
    for (let x = 0; x < w; x++) {
      const [from, to] = [Math.floor(x * per_pixel / step), Math.max(Math.floor(x * per_pixel / step) + 1, Math.floor((x + 1) * per_pixel / step))];
      let entropy = 0, differs = 0, n = 0, block = null;
      for (let i = from; i < to && i < blocks.length; i++) {
        if (!blocks[i]) continue;
        n++;
        block ??= blocks[i];
        entropy = Math.max(entropy, blocks[i].entropy);
        differs = Math.max(differs, blocks[i].differs);
      }
      if (!n) continue;
      context.fillStyle = `rgb(${block_color(block, 'kind', palette)})`;
      context.fillRect(x, 0, 1, KINDS);
      context.fillStyle = dark ? '#5f6b7c' : '#abb3bf';
      context.fillRect(x, KINDS + DISORDER - Math.max(1, entropy * (DISORDER - 2)), 1, Math.max(1, entropy * (DISORDER - 2)));
      if (compared) {
        context.fillStyle = `rgb(${block_color({ ...block, differs }, 'difference', palette)})`;
        context.fillRect(x, KINDS + DISORDER, 1, CHANGES);
      }
    }
  }, [profile, size, compared, palette, dark]);
  const height = KINDS + DISORDER + (compared ? CHANGES : 0);
  const address_at = event => {
    const box = event.currentTarget.getBoundingClientRect();
    return Math.min(size - 1, Math.max(0, Math.floor((event.clientX - box.left) / box.width * size)));
  };
  const block = hover !== null ? profile.blocks[Math.floor(hover / profile.step)] : null;
  const names = Object.values(CLASS_NAMES);
  return <div className="qa-binary-strip" ref={own}>
    <div
      ref={ref} className="qa-binary-strip-canvas" role="slider" tabIndex={0} aria-label="Map of the file: go to an address" aria-valuemin={0} aria-valuemax={size - 1} aria-valuenow={cursor ?? 0} aria-valuetext={hex(cursor ?? 0)}
      onPointerMove={event => { setHover(address_at(event)); if (event.buttons === 1) onGo(address_at(event)); }}
      onPointerLeave={() => setHover(null)}
      onPointerDown={event => { event.currentTarget.setPointerCapture?.(event.pointerId); onGo(address_at(event)); }}
      onKeyDown={event => {
        const step = { ArrowRight: 1, ArrowLeft: -1, PageDown: 10, PageUp: -10 }[event.key];
        if (!step) return;
        event.preventDefault();
        onGo(Math.min(size - 1, Math.max(0, (cursor ?? 0) + Math.round(step * size / 100))));
      }}
    >
      <Canvas width={Math.floor(width)} height={height} draw={draw}/>
      {visible && <span className="qa-binary-strip-view" style={{ left: `${100 * visible[0] / size}%`, width: `max(3px, ${100 * (visible[1] - visible[0]) / size}%)` }}/>}
      {cursor !== null && cursor !== undefined && <span className="qa-binary-strip-cursor" style={{ left: `${100 * cursor / size}%` }}/>}
    </div>
    <div className="qa-binary-strip-legend">
      {hover === null
        ? <>{Object.entries(CLASS_NAMES).map(([kind, name]) => <span key={kind}><i style={{ background: `rgb(${palette[kind]})` }}/>{name}</span>)}<span className="qa-binary-muted">bars: entropy</span>{compared && <span><i style={{ background: `rgb(${palette.differs})` }}/>differs</span>}</>
        : <span><code>{hex(hover, 8)}</code> {short_size(hover)} in{block ? `: mostly ${names[block.kind]}, entropy ${Math.round(100 * block.entropy)}%${compared ? `, ${block.differs ? `${Math.max(1, Math.round(100 * block.differs))}% differs` : 'the same'}` : ''}` : ': not read yet'}</span>}
    </div>
  </div>;
}
