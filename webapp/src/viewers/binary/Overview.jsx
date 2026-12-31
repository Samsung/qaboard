// What the file may be and what changed, at a glance. Guesses say why: people know their files better than we do
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@blueprintjs/core';

import { short_size } from './explain';
import { default_channel, default_window, thumbnail } from './image';
import { frame_bytes, read_frame } from './layout';
import { CLASSES, CLASS_NAMES } from './stats';
import { has_structure } from './structure';
import { Side } from './ui';

const LARGEST_PREVIEW = 16 * 1024 * 1024;
const Preview = ({ source, layout }) => {
  const [canvas, setCanvas] = useState(null);
  useEffect(() => {
    if (!source.whole && frame_bytes(layout) > LARGEST_PREVIEW / 4) return undefined;
    if (frame_bytes(layout) > LARGEST_PREVIEW) return undefined;
    let current = true;
    source.read(layout.offset, layout.offset + frame_bytes(layout)).then(bytes => {
      if (!current) return;
      const frame = read_frame(bytes, layout);
      setCanvas(thumbnail(frame, { layout, window: default_window(frame, layout), colormap: 'gray', channel: default_channel(frame, layout) }));
    }, () => {});
    return () => { current = false; };
  }, [source, layout]);
  const mount = useCallback(element => { if (element) element.replaceChildren(...(canvas ? [canvas] : [])); }, [canvas]);
  return canvas && <span className="qa-binary-preview" ref={mount}/>;
};

const DTYPE_WORDS = { uint8: 'bytes', float32: 'floats', float64: 'doubles' };
const title_of = ({ kind, layout, frames, stride, value }) => {
  switch (kind) {
    case 'image': return `${frames > 1 ? `${frames} images` : 'An image'} of ${layout.width}×${layout.height}`;
    case 'numbers': return `An array of ${DTYPE_WORDS[layout.dtype] ?? layout.dtype}`;
    case 'records': return `Records of ${stride} bytes`;
    case 'compressed': return 'Compressed or encrypted data';
    case 'constant': return `Only the byte ${value.toString(16).toUpperCase().padStart(2, '0')}`;
    default: return 'Nothing: the file is empty';
  }
};
const LENS = { image: 'image', numbers: 'numbers', records: 'records' };

const entropy_says = entropy => (entropy > 7.9 ? 'compressed, encrypted, or noise' : entropy > 6.5 ? 'dense: images, floats, or partly compressed' : entropy > 4 ? 'structured: code, tables, text' : 'very regular: many bytes are the same');

const Facts = ({ side, labels, second }) => <div className="qa-binary-facts-table">
  <table className="qa-binary-table">
    <thead>{second && <tr><th aria-label="What"/><th><Side side="first" labels={labels}/></th><th><Side side="second" labels={labels}/></th></tr>}</thead>
    <tbody>
      <tr><th>Size</th>{[side, second].filter(Boolean).map((one, i) => <td key={i} title={`${one.size} bytes`}>{short_size(one.size)}{one.size >= 10_000 && <span className="qa-binary-muted"> ({one.size.toLocaleString('en-US')})</span>}</td>)}</tr>
      <tr><th>Format</th>{[side, second].filter(Boolean).map((one, i) => <td key={i}>{one.format?.name ?? (one.text ? 'Text' : <span className="qa-binary-muted">none we know</span>)}</td>)}</tr>
      <tr><th>Entropy</th>{[side, second].filter(Boolean).map((one, i) => <td key={i}>{one.entropy.toFixed(2)} <span className="qa-binary-muted">bits of 8, {entropy_says(one.entropy)}</span></td>)}</tr>
      <tr><th>Bytes</th>{[side, second].filter(Boolean).map((one, i) => <td key={i}><span className="qa-binary-shares" role="img" aria-label={CLASSES.map((kind, k) => `${Math.round(100 * one.shares[k])}% ${CLASS_NAMES[kind]}`).join(', ')}>
        {CLASSES.map((kind, k) => one.shares[k] > 0 && <i key={kind} className={`qa-binary-share-${kind}`} style={{ width: `${100 * one.shares[k]}%` }} title={`${CLASS_NAMES[kind]}: ${(100 * one.shares[k]).toFixed(1)}%`}/>)}
      </span></td>)}</tr>
    </tbody>
  </table>
</div>;

const GOOD = new Set(['identical', 'header', 'metadata', 'rounding']);
export function Verdict({ explained, found, onChanges }) {
  if (!explained) return null;
  return <div className={`qa-binary-verdict qa-binary-verdict-${explained.kind === 'identical' ? 'same' : GOOD.has(explained.kind) ? 'small' : explained.kind === 'unknown' ? 'unknown' : 'changed'}`} data-kind={explained.kind}>
    <strong>{explained.text}</strong>
    {explained.details.length > 0 && <ul>{explained.details.map(detail => <li key={detail}>{detail}</li>)}</ul>}
    {found?.count > 0 && <Button size="small" variant="minimal" icon="numerical" text="Show the first change" onClick={() => onChanges(found.regions[0])}/>}
  </div>;
}

export function Overview({ analysis, explained, labels, onOpen, onGo }) {
  const { first, second, found } = analysis;
  return <div className="qa-binary-lens">
    <Verdict explained={explained} found={found} onChanges={({ first: at, length }) => onGo(Math.min(first.size - 1, at), length)}/>
    {first.format && <div className="qa-binary-guesses"><div className="qa-binary-guess"><div>
      <strong>{first.format.name}</strong>
      <div className="qa-binary-muted">Its first bytes say so</div>
      <div className="qa-binary-row">
        {has_structure(first.format) && <Button size="small" icon="list" text="What’s in it" onClick={() => onOpen({ lens: 'structure' })}/>}
        <Button size="small" variant="minimal" text="Texts" onClick={() => onOpen({ lens: 'strings' })}/>
      </div>
    </div></div></div>}
    {first.guesses.length > 0 && <div className="qa-binary-guesses">
      {first.guesses.map(guess => <div key={`${guess.kind} ${guess.text}`} className="qa-binary-guess" data-kind={guess.kind}>
        {guess.kind === 'image' && <Preview source={first.source} layout={guess.layout}/>}
        <div>
          <strong>{title_of(guess)}</strong> <span className={`qa-binary-sure qa-binary-sure-${guess.sure}`} title={`Confidence: ${Math.round(100 * guess.confidence)}%`}>{guess.sure}</span>
          {guess.text && <div><code>{guess.text}</code></div>}
          <ul>{guess.why.map(why => <li key={why}>{why}</li>)}</ul>
          {LENS[guess.kind] && <Button size="small" text={guess.kind === 'image' ? 'Look at it' : guess.kind === 'records' ? 'As a table' : 'Its values'} onClick={() => onOpen({ lens: LENS[guess.kind], layout: guess.kind === 'records' ? undefined : guess.text })}/>}
        </div>
      </div>)}
    </div>}
    {!first.format && !first.guesses.length && !first.text && <div className="qa-binary-empty">Nothing we recognize. The map and the bytes may tell you more, or read it as an image or an array of your own type.</div>}
    {first.text && <div className="qa-binary-empty">The file looks like text.</div>}
    <Facts side={first} second={second} labels={labels}/>
  </div>;
}
