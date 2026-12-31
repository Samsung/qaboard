// The bytes themselves, next to the reference's. Only what's on screen is read, and rendered.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@blueprintjs/core';

import { useReceived } from './analysis';
import { hex, short_size } from './explain';
import { PER_ROW } from './hexrows';
import { read_one } from './layout';
import { find_next, pattern_of } from './search';
import { CLASSES, CLASS_OF } from './stats';
import { to_second } from './diff';
import { Choice, Side, useWidth } from './ui';

const ROW = 19;
// Browsers have no taller elements than a few tens of millions of pixels: past that, the scrollbar goes faster than the rows
const TALLEST = 8_000_000;
const printable = byte => (byte >= 32 && byte < 127 ? String.fromCharCode(byte) : '·');

const Bytes = ({ address, bytes, other, skip, length, cursor, range, side, onPick, digits }) => {
  const cells = [], letters = [];
  for (let i = 0; i < PER_ROW; i++) {
    const at = i - skip;
    const inside = address !== null && at >= 0 && at < length;
    const byte = inside ? bytes?.[at] : undefined;
    const differs = byte !== undefined && other && other[at] !== byte;
    const here = inside ? address + at : null;
    const name = `${byte === undefined ? '' : `qa-binary-${CLASSES[CLASS_OF[byte]]}`}${differs ? ' qa-binary-differs' : ''}${here !== null && here === cursor ? ' qa-binary-here' : ''}${here !== null && range && here >= range[0] && here < range[1] ? ' qa-binary-in-range' : ''}`;
    cells.push(<span key={i} data-at={here ?? undefined} className={`qa-binary-byte ${i === 8 ? 'qa-binary-gap ' : ''}${name}`}>{!inside ? '  ' : byte === undefined ? '··' : hex(byte, 2)}</span>);
    letters.push(<span key={i} data-at={here ?? undefined} className={name}>{!inside ? ' ' : byte === undefined ? ' ' : printable(byte)}</span>);
  }
  return <span className="qa-binary-bytes" data-side={side} onPointerDown={onPick}>
    <span className="qa-binary-address">{address === null ? ' '.repeat(digits) : hex(address - (address % PER_ROW ? 0 : 0), digits)}</span>
    <span className="qa-binary-cells">{cells}</span>
    <span className="qa-binary-letters">{letters}</span>
  </span>;
};

const TYPES = ['uint8', 'int8', 'uint16', 'int16', 'uint32', 'int32', 'uint64', 'int64', 'float16', 'float32', 'float64'];
const shown = value => (value === null ? '' : typeof value === 'number' && !Number.isInteger(value) ? String(Number(value.toPrecision(9))) : String(value));
const date_of = bytes => {
  if (!bytes || bytes.length < 4) return null;
  const seconds = read_one(bytes, 0, 'uint32');
  if (seconds > 946684800 && seconds < 2524608000) return new Date(seconds * 1000).toISOString().replace('.000Z', 'Z');
  const long = bytes.length >= 8 ? Number(read_one(bytes, 0, 'uint64')) : 0;
  for (const per_second of [1e3, 1e6, 1e9]) if (long / per_second > 946684800 && long / per_second < 2524608000) return new Date(long / per_second * 1000).toISOString();
  return null;
};
// The bytes at the cursor read as each type, in both files
const Inspector = ({ address, first, second, address_ref, labels }) => {
  const [big, setBig] = useState(false);
  const bytes = first.peek(address, address + 8), theirs = second && address_ref !== null ? second.peek(address_ref, address_ref + 8) : null;
  const date = date_of(bytes), date_ref = date_of(theirs);
  return <div className="qa-binary-inspector" aria-label="The value at the cursor">
    <div className="qa-binary-row"><code>{hex(address, 8)}</code> <span className="qa-binary-muted">{address.toLocaleString('en-US')}</span>
      <Choice label="Byte order" value={big} onChange={setBig} options={[[false, 'Little', 'Little endian: x86, ARM'], [true, 'Big', 'Big endian: network order']]}/></div>
    <table>
      {second && <thead><tr><th aria-label="What"/><th><Side side="first" labels={labels}/></th><th><Side side="second" labels={labels}/></th></tr></thead>}
      <tbody>
        {TYPES.map(type => {
          const [ours, was] = [bytes && read_one(bytes, 0, type, big), theirs && read_one(theirs, 0, type, big)].map(shown);
          return <tr key={type} className={second && ours !== was ? 'qa-binary-row-differs' : undefined}><th>{type}</th><td>{ours}</td>{second && <td>{was}</td>}</tr>;
        })}
        <tr><th>bits</th><td>{bytes?.length ? bytes[0].toString(2).padStart(8, '0') : ''}</td>{second && <td>{theirs?.length ? theirs[0].toString(2).padStart(8, '0') : ''}</td>}</tr>
        {(date || date_ref) && <tr><th>date</th><td>{date}</td>{second && <td>{date_ref}</td>}</tr>}
      </tbody>
    </table>
  </div>;
};

const copy = async text => { try { await navigator.clipboard.writeText(text); return true; } catch { return false; } };

/** cursor: an address of the first file. range: [from, to], what another lens pointed at */
export function HexLens({ first, second, rows, alignment, found, labels, cursor, range, onCursor, onVisible, height = 480 }) {
  useReceived(first);
  useReceived(second);
  const [ref, width] = useWidth();
  const scroller = useRef(null);
  const [top, setTop] = useState(() => Math.max(0, rows.index_of(range?.[0] ?? cursor ?? 0) - 3));
  const [query, setQuery] = useState('');
  const [message, setMessage] = useState(null);
  const [last_cursor, setLastCursor] = useState(cursor);
  const [selected, setSelected] = useState(null);
  const visible = Math.max(4, Math.floor(height / ROW));
  const last = Math.max(0, rows.count - visible + 1);
  const clamp = row => Math.min(last, Math.max(0, Math.round(row)));
  // two files need the room of two
  const both = !!second && width > 1000;
  const [side, setSide] = useState('first');

  // the cursor was moved from elsewhere: bring it in view
  if (cursor !== last_cursor) {
    setLastCursor(cursor);
    const row = rows.index_of(cursor ?? 0);
    if (row < top || row >= top + visible - 1) setTop(clamp(row - Math.floor(visible / 3)));
  }
  const tall = Math.min(TALLEST, rows.count * ROW);
  const scaled = rows.count * ROW > TALLEST;
  const position = scaled ? top / Math.max(1, last) * (tall - height) : top * ROW;
  useEffect(() => {
    const element = scroller.current;
    if (element && Math.abs(element.scrollTop - position) >= ROW / 2) element.scrollTop = position;
  }, [position]);
  const onScroll = event => {
    const at = event.currentTarget.scrollTop;
    if (Math.abs(at - position) < ROW / 2) return;
    setTop(clamp(scaled ? at / Math.max(1, tall - height) * last : at / ROW));
  };
  // where a pixel of the scrollbar is thousands of rows, the wheel still moves by a few
  useEffect(() => {
    const element = scroller.current;
    if (!element || !scaled) return undefined;
    const wheel = event => {
      event.preventDefault();
      setTop(was => Math.min(last, Math.max(0, was + Math.sign(event.deltaY) * Math.max(1, Math.round(Math.abs(event.deltaY) / ROW)))));
    };
    element.addEventListener('wheel', wheel, { passive: false });
    return () => element.removeEventListener('wheel', wheel);
  }, [scaled, last]);

  const shown_rows = [];
  for (let i = top; i < Math.min(rows.count, top + visible); i++) shown_rows.push({ index: i, ...rows.row(i) });
  // what's on screen, and a bit around it
  const [need_from, need_to] = [rows.row(top), rows.row(Math.min(rows.count - 1, top + visible))];
  const spans = ['first', 'second'].map(name => {
    const from = need_from?.[name] ?? shown_rows.find(row => row[name] !== null)?.[name] ?? null;
    const end = need_to?.[name] ?? shown_rows.findLast(row => row[name] !== null)?.[name] ?? null;
    return from === null || end === null ? null : [Math.max(0, from), end + PER_ROW];
  });
  const [from_a, to_a] = spans[0] ?? [], [from_b, to_b] = spans[1] ?? [];
  const [failure, setFailure] = useState(null);
  useEffect(() => {
    let current = true;
    // people who scroll fast don't need all the pages they go over
    const timer = setTimeout(() => {
      Promise.all([from_a !== undefined && first.read(from_a, to_a), second && from_b !== undefined && second.read(from_b, to_b)])
        .then(() => current && setFailure(null), error => current && setFailure(error.message));
    }, 60);
    return () => { current = false; clearTimeout(timer); };
  }, [first, second, from_a, to_a, from_b, to_b]);
  useEffect(() => { if (from_a !== undefined) onVisible?.([from_a, Math.min(first.size, to_a)]); }, [from_a, to_a, first, onVisible]);

  const address = cursor ?? 0;
  const address_ref = second ? (alignment ? to_second(alignment.parts, address) : address) : null;
  const pick = useCallback(event => {
    const at = event.target.dataset?.at;
    if (at === undefined) return;
    const in_first = event.currentTarget.dataset.side === 'first';
    const row = Number(event.currentTarget.parentElement.dataset.row);
    // the reference's address is shown as the new file's at the same place
    const place = in_first ? Number(at) : (() => { const r = rows.row(row); return r.first === null ? null : r.first + Number(at) - r.second; })();
    if (place === null) return;
    if (event.shiftKey) setSelected([Math.min(address, place), Math.max(address, place) + 1]);
    else setSelected(null);
    if (!event.shiftKey) { setLastCursor(place); onCursor(place); }
  }, [rows, address, onCursor]);

  const go = next => { setSelected(null); setLastCursor(next); onCursor(next); setTop(clamp(rows.index_of(next) - Math.floor(visible / 3))); };
  const next_change = direction => {
    const regions = found?.regions ?? [];
    const target = direction > 0 ? regions.find(region => region.first > address) ?? regions[0] : regions.findLast(region => region.first < address) ?? regions.at(-1);
    if (target) go(Math.min(first.size - 1, target.first));
  };
  const search = async back => {
    const pattern = pattern_of(query);
    if (!pattern) return;
    // an address: 0x1F40 or @8000
    setMessage('Looking…');
    try {
      const { at, stopped } = await find_next(first, pattern.bytes, address, { back, most: 64 * 1024 * 1024 });
      setMessage(at === null ? (stopped ? 'Not in the next 64 MB: read the whole file to look further' : `Not found, as ${pattern.as}`) : null);
      if (at !== null) { go(at); setSelected([at, at + pattern.bytes.length]); }
    } catch (error) {
      setMessage(error.message);
    }
  };
  const submit = event => {
    event.preventDefault();
    const place = /^(?:@|0x|\+)([0-9a-f]+)$/i.exec(query.trim());
    if (place) {
      const at = parseInt(place[1], query.trim().startsWith('@') || query.trim().startsWith('+') ? 10 : 16);
      if (at < first.size) { setMessage(null); go(at); } else setMessage('Past the end of the file');
    } else search(event.nativeEvent.submitter?.dataset.back === '1');
  };
  const onKeyDown = event => {
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: PER_ROW, ArrowUp: -PER_ROW, PageDown: PER_ROW * (visible - 2), PageUp: -PER_ROW * (visible - 2) }[event.key];
    const target = event.key === 'Home' ? (event.ctrlKey ? 0 : address - address % PER_ROW) : event.key === 'End' ? (event.ctrlKey ? first.size - 1 : address - address % PER_ROW + PER_ROW - 1) : step ? address + step : null;
    if (target !== null) { event.preventDefault(); onCursor(Math.min(first.size - 1, Math.max(0, target))); return; }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === 'n' && found) { event.preventDefault(); next_change(1); }
    if (event.key === 'p' && found) { event.preventDefault(); next_change(-1); }
  };
  const marked = selected ?? range ?? null;
  const digits = Math.max(6, hex(Math.max(first.size, second?.size ?? 0)).length);
  const kept = marked && marked[1] - marked[0] <= 65536 ? first.peek(...marked) : null;
  return <div className="qa-binary-hex" ref={ref}>
    <form className="qa-binary-row" onSubmit={submit}>
      <input className="qa-binary-input qa-binary-search" aria-label="Find bytes, text or a number, or go to an address" placeholder="Find: text, DE AD ?? EF, float32 1.5, or go to 0x1F40" value={query} onChange={event => { setQuery(event.target.value); setMessage(null); }}/>
      <Button size="small" variant="minimal" type="submit" icon="arrow-down" aria-label="Find next" title="Find next (Enter)"/>
      <Button size="small" variant="minimal" type="submit" data-back="1" icon="arrow-up" aria-label="Find previous" title="Find previous"/>
      {message && <span className="qa-binary-muted" role="status">{message}</span>}
      {found?.count > 0 && <span className="qa-binary-row qa-binary-push">
        <span className="qa-binary-muted">{found.count.toLocaleString('en-US')} {found.count === 1 ? 'change' : 'changes'}</span>
        <Button size="small" variant="minimal" icon="chevron-up" text="Previous" title="Previous change (p)" onClick={() => next_change(-1)}/>
        <Button size="small" variant="minimal" icon="chevron-down" text="Next" title="Next change (n)" onClick={() => next_change(1)}/>
      </span>}
      {second && !both && <Choice label="Which file" value={side} onChange={setSide} options={[['first', labels.first], ['second', labels.second]]}/>}
      {marked && <span className="qa-binary-row"><span className="qa-binary-muted">{short_size(marked[1] - marked[0])} selected</span>
        <Button size="small" variant="minimal" icon="duplicate" text="Copy as hex" disabled={!kept} onClick={() => copy(Array.from(kept, byte => hex(byte, 2)).join(' '))}/></span>}
    </form>
    {failure && <div className="qa-binary-wrong" role="alert">Those bytes can't be read: {failure}</div>}
    <div className="qa-binary-hex-main">
      {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions, jsx-a11y/no-noninteractive-tabindex -- it's read with the arrow keys, like a text */}
      <div className="qa-binary-hex-rows" role="group" tabIndex={0} aria-label="Bytes" ref={scroller} style={{ height, flexBasis: both ? 1060 : 560 }} onScroll={onScroll} onKeyDown={onKeyDown}>
        <div style={{ height: tall, position: 'relative' }}>
          <div className="qa-binary-hex-page" style={{ top: Math.min(position, Math.max(0, tall - height)) }}>
            {shown_rows.map(row => {
              const ours = row.first === null ? null : first.peek(row.first, row.first + row.length);
              const theirs = !second || row.second === null ? null : second.peek(row.second, row.second + row.length);
              const common = { skip: row.skip, length: row.length, onPick: pick, digits };
              return <div key={row.index} data-row={row.index} className={`qa-binary-hex-row qa-binary-hex-${row.kind}`} style={{ height: ROW }}>
                {(both || !second || side === 'first') && <Bytes {...common} side="first" address={row.first} bytes={ours} other={second ? (row.kind === 'both' ? theirs : []) : null} cursor={cursor} range={marked}/>}
                {second && (both || side === 'second') && <Bytes {...common} side="second" address={row.second} bytes={theirs} other={row.kind === 'both' ? ours : []} cursor={address_ref} range={null}/>}
              </div>;
            })}
          </div>
        </div>
      </div>
      <Inspector address={address} address_ref={address_ref} first={first} second={second} labels={labels}/>
    </div>
  </div>;
}
