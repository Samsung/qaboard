// The pipeline's blocks in the order they run, one per row: name, streams read, streams written. People follow the data
// without a graph, from two marks (simulation.css):
// - `data-link="from"`: the outputs that feed the block selected, always shown
// - `data-pointed`: both ends of the stream under the pointer, in any row
// Rows are thin, one line each with what fits in it, or show everything (`is_thin`), like the cells of a spreadsheet.
// On the left, signs in columns: the block after which runs stop, like a breakpoint, those they bypass, and the + and - of
// sub-chains. The rows of those that don't run are shaded.
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";

import { PixelSign, Star } from "./PixelIcons";
import { connections, end_key, rows_from, stream_ends } from "./chain";

const name_of = ({ name, type }) => type ? `${name} (${type})` : name;

// (a button, over the one that covers the row: it takes the pointer, and a click selects the block too)
const Stream = ({ stream, link, is_pointed, is_long, shown, onHover, onSelect }) => <button
  type="button"
  tabIndex={-1}
  className="qa-sim-stream"
  data-link={link}
  data-pointed={is_pointed || undefined}
  data-long={is_long || undefined}
  aria-label={name_of(stream)}
  title={link === 'missing' ? 'No block before this one writes it' : name_of(stream)}
  onClick={onSelect}
  onPointerEnter={() => onHover(true)}
  onPointerLeave={() => onHover(false)}
>
  {shown}
</button>;

// On a thin row, what stands for the streams that don't fit: marked like them
const More = ({ streams, is_from, is_pointed, onSelect }) => {
  const names = streams.map(name_of).join(', ');
  return <button type="button" tabIndex={-1} className="qa-sim-stream qa-sim-more" data-link={is_from ? 'from' : undefined} data-pointed={is_pointed || undefined} title={names} aria-label={`${streams.length} more: ${names}`} onClick={onSelect}>+{streams.length}</button>;
};

// (over the button that covers the row, like Stream. With Tab, only those of the block selected)
const Switch = ({ sign, on, label, title, is_selected, onClick }) => <button
  type="button"
  tabIndex={is_selected ? undefined : -1}
  className="qa-sim-switch"
  data-sign={sign}
  aria-pressed={on}
  aria-label={label}
  title={title}
  onClick={onClick}
><PixelSign name={sign}/></button>;

const why_shaded = block => !block.enabled ? 'This block is off' : block.bypassed ? "Runs skip this block: what it reads goes through it" : block.after_stop ? 'Runs stop before this block' : undefined;

const streams_in = (row, side) => (row.group ? row : row.block)[side] ?? [];

// The streams of a cell are in columns, like a matrix, the same in all the rows. How many columns to have room for: one
// line for up to 3 streams, then lines of 3, or of 4 when there are many
const wanted_columns = most => most <= 3 ? Math.max(1, most) : most <= 12 ? 3 : 4;
// (around the streams of a cell, and at the end of the last one, for the scrollbar)
const around = 12;
const scrollbar = 11;
// (between two streams, and what a stream has around its name, less in narrow windows: simulation.css)
const gap = 3;
const frame = 14;
const tight_frame = 8;
// A name wider than this is on a line of its own: it doesn't make all the columns wide
const widest_column = 110;

// ("+8", on a thin row)
const more_width = 30;
// (on a thin row names are cut rather than left out: columns can be this narrow)
const thin_column = 56;

/** The width of a side's columns, from its names' `widths` ({name: px}), and of its longest name */
export const column_of = widths => {
  const all = Object.values(widths);
  const short = all.filter(width => width <= widest_column);
  const longest = Math.max(0, ...all);
  return { column: short.length ? Math.max(...short) : longest, longest };
};

/** Thin rows: how many streams each shows, at least one, when the longest has `most`, and if some need a "+8" */
export const thin_row = (room, column, most) => {
  const fit = Math.max(1, Math.floor(room / column) || 1);
  return most <= fit ? { shown: fit, has_more: false } : { shown: Math.max(1, Math.floor((room - more_width) / column)), has_more: true };
};

/** A name cut in its middle to fit: names often differ by their end (level_0, level_1) */
export const cut_middle = (name, width, measure) => {
  if (measure(name) <= width) return name;
  let end = Math.min(7, Math.floor(name.length / 3));
  let start = name.length - end;
  const cut = () => `${name.slice(0, start)}…${name.slice(name.length - end)}`;
  while (start + end > 2 && measure(cut()) > width) {
    // (the start gives way first, but keeps as much as the end when there's little room)
    if (start > Math.max(2, end)) start -= 1;
    else if (end > 1) end -= 1;
    else start -= 1;
  }
  return cut();
};
let context;
const text_width = font => {
  context ??= document.createElement('canvas').getContext('2d');
  if (!context) return () => 0;
  context.font = font;
  return text => context.measureText(text).width;
};

// What makes the columns as wide as they need to be with all the sub-chains open, and closed, in a row that doesn't show:
// they don't move when people open or close one. It also measures the names of each side, and the room they have (`measured`)
const Widths = ({ rows, signs, has_streams, measured }) => {
  const streams_of = side => <div className="qa-sim-longest" data-side={side} ref={measured}>
    {[...new Set(rows.flatMap(row => streams_in(row, side).map(name_of)))].map(name => <span key={name} className="qa-sim-stream">{name}</span>)}
  </div>;
  const room_of = side => <div data-room={side} ref={measured}/>;
  return <tfoot className="qa-sim-widths" aria-hidden><tr>
    {signs > 0 && <td className="qa-sim-gutter">{null}</td>}
    <td className="qa-sim-block" colSpan={2}>{rows.map(row => <div key={row.id ?? row.block.id} style={{ '--depth': row.depth }}>
      <span className="qa-sim-number">{row.number}</span>
      <span className="qa-sim-name">{row.group ?? row.block.name}</span>
      <span className="qa-sim-star"/>
    </div>)}</td>
    {has_streams && <><td>{streams_of('inputs')}{room_of('inputs')}</td><td data-side="outputs">{streams_of('outputs')}{room_of('outputs')}</td></>}
  </tr></tfoot>;
};

/** `blocks`: from blocks_of_run(). `selected`: an index, -1 for none, `onSelect(index or null)`. `onStop(block or null)`, when runs can stop after a block. `onBypass(blocks, on)`.
 * `onNeed(px)`: how wide the list would like to be. `is_thin`: one line for each row, else all the names, whole, on two lines if need be */
export const BlockList = ({ blocks, has_streams, selected, onSelect, edited_blocks, onStop, onBypass, onNeed, is_thin }) => {
  const has_bypass = blocks.some(block => block.bypass);
  const rows = useMemo(() => rows_from(blocks), [blocks]);
  const has_chains = rows.some(row => row.group);
  const signs = [!!onStop, has_bypass, has_chains].filter(Boolean).length;
  const { feeds, missing } = useMemo(() => connections(blocks, selected), [blocks, selected]);
  // the sub-chains people closed, by id. A closed one stands for its blocks: it's selected with them
  const [closed, setClosed] = useState(() => new Set());
  const toggle = id => setClosed(closed => new Set(closed.has(id) ? [...closed].filter(other => other !== id) : [...closed, id]));
  const shown = rows.filter(row => !row.parents.some(id => closed.has(id)));
  const in_view = new Set(shown.map(row => row.index));
  // the stream under the pointer: {index, side, name}
  const [hovered, setHovered] = useState(null);
  const ends = useMemo(() => hovered ? stream_ends(blocks, hovered) : null, [blocks, hovered]);
  const link_of = end => {
    if (end.side === 'out' && feeds.get(end.index)?.has(end.name)) return 'from';
    if (end.side === 'in' && end.index === selected) return missing.has(end.name) ? 'missing' : 'input';
    return undefined;
  };
  // (the streams of a sub-chain say which of its blocks reads or writes them)
  const streams_of = (index, side, streams) => {
    if (!streams?.length) return <div className="qa-sim-streams"/>;
    const part = side === 'in' ? 'inputs' : 'outputs';
    const { column } = columns[part];
    const ends_of = streams.map(stream => ({ index: stream.index ?? index, side, name: stream.name }));
    const is_pointed = end => !!hovered && (ends.has(end_key(end)) || end_key(end) === end_key(hovered));
    const row = is_thin ? thin_row(rooms[part], Math.min(column, thin_column), most_of(part)) : null;
    // (one that has them all doesn't need the "+8")
    const fits_all = row && streams.length <= Math.floor(rooms[part] / Math.min(column, thin_column));
    const count = row ? (fits_all && streams.length > row.shown ? streams.length : row.shown) : streams.length;
    const rest = streams.slice(count);
    // (with room for one only, it has the line when nothing else needs it)
    const for_more = row?.has_more && !(fits_all && count > row.shown) && (rest.length > 0 || count > 1) ? more_width : 0;
    const room = row && (rooms[part] - for_more) / count - gap - (is_tight ? tight_frame : frame);
    return <div className="qa-sim-streams" style={row ? { gridTemplateColumns: `repeat(${count}, minmax(0, 1fr))${for_more ? ` ${more_width}px` : ''}` } : undefined}>
      {streams.slice(0, count).map((stream, i) => {
        const end = ends_of[i];
        const name = name_of(stream);
        return <Stream
          key={stream.name}
          stream={stream}
          is_long={!row && widths[part][name] > column}
          shown={row && Number.isFinite(room) ? cut_middle(name, room, text_width(font)) : name}
          link={link_of(end)}
          is_pointed={is_pointed(end)}
          onHover={on => setHovered(on ? end : null)}
          onSelect={() => onSelect(end.index)}
        />;
      })}
      {rest.length > 0 && <More streams={rest} is_from={ends_of.slice(count).some(end => link_of(end) === 'from')} is_pointed={ends_of.slice(count).some(is_pointed)} onSelect={() => onSelect(ends_of[count].index)}/>}
    </div>;
  };
  const body = useRef(null);
  const table = useRef(null);
  // by side: the names' widths, and the room of a line
  const [widths, setWidths] = useState({ inputs: {}, outputs: {} });
  const [rooms, setRooms] = useState({ inputs: Infinity, outputs: Infinity });
  const [font, setFont] = useState('');
  const columns = { inputs: column_of(widths.inputs), outputs: column_of(widths.outputs) };
  const most_of = side => Math.max(0, ...rows.map(row => streams_in(row, side).length));
  const is_tight = ['inputs', 'outputs'].some(side => columns[side].column > rooms[side]);
  const [observer] = useState(() => typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(entries => {
    for (const { target } of entries) {
      const { side, room } = target.dataset;
      if (room) setRooms(rooms => ({ ...rooms, [room]: target.offsetWidth }));
      else if (target.children.length > 0) {
        const its_widths = Object.fromEntries([...target.children].map(child => [child.textContent, child.offsetWidth + gap]));
        setWidths(widths => ({ ...widths, [side]: its_widths }));
        setFont(getComputedStyle(target.children[0]).font);
      }
    }
  }));
  const measured = element => {
    if (!element || !observer) return undefined;
    observer.observe(element);
    return () => observer.unobserve(element);
  };
  const need_of = side => around + Math.max(is_thin ? 0 : columns[side].longest, wanted_columns(most_of(side)) * columns[side].column);
  const [need_in, need_out] = has_streams ? [need_of('inputs'), need_of('outputs') + scrollbar] : [0, 0];
  const askRoom = useEffectEvent(() => {
    const first = table.current.querySelector('th:nth-last-child(2)');
    if (has_streams && columns.inputs.column + columns.outputs.column > 0) onNeed?.(Math.ceil(first.offsetLeft + need_in + need_out));
  });
  useEffect(() => askRoom(), [need_in, need_out, rows]);
  useEffect(() => {
    const button = body.current?.querySelector('.qa-sim-name[aria-pressed="true"]');
    button?.closest('tr').scrollIntoView?.({ block: 'nearest' });
    // the arrows move the focus with the selection, only from the list
    if (document.activeElement?.matches('.qa-sim-name') && body.current?.contains(document.activeElement)) button?.focus({ preventScroll: true });
  }, [selected]);

  const onKeyDown = event => {
    if (event.key === 'Escape' && blocks[selected]) {
      event.currentTarget.blur();
      return onSelect(null);
    }
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    // over the blocks in closed sub-chains
    for (let index = selected + step; blocks[index]; index += step) if (in_view.has(index)) return onSelect(index);
  };

  const row_of = ({ id, name, depth, number, is_last, is_selected, off, stops, bypassed, can_bypass, edited, fold, inputs, outputs, index, ...on }) => {
    return <tr key={id} {...on.row} data-depth={depth} data-last={is_last || undefined} data-off={off ? true : undefined} data-stop={stops || undefined} data-selected={is_selected || undefined}>
      {signs > 0 && <td className="qa-sim-gutter"><div>
        {onStop && <Switch sign="stop" on={stops} is_selected={is_selected} label={`Stop after ${name}`} title={stops ? 'Runs stop here: click to run all the blocks' : `Stop after ${name}`} onClick={on.onStop}/>}
        {can_bypass && <Switch sign="bypass" on={bypassed} is_selected={is_selected} label={`Bypass ${name}`} title={bypassed ? 'Bypassed: click to run it again' : `Bypass ${name}: runs skip it`} onClick={on.onBypass}/>}
        {/* (the row's button is over it: it opens and closes the sub-chain) */}
        {fold && <span className="qa-sim-sign" data-sign="fold"><PixelSign name={fold}/></span>}
      </div></td>}
      {/* (one cell for both columns, so that the blocks of a sub-chain step in whole: number, line and name) */}
      <td className="qa-sim-block" colSpan={2} style={{ '--depth': depth }}><div>
        <span className="qa-sim-number">{number}</span>
        {/* it covers the row (simulation.css): a click anywhere selects the block, or opens and closes the sub-chain */}
        <button type="button" className="qa-sim-name" title={off || (is_thin ? name : undefined)} onClick={on.onClick} onKeyDown={onKeyDown} {...on.button}>{name}</button>
        {/* (its room is always there: the columns don't move when people change something) */}
        <span className="qa-sim-star">{edited && <span role="img" aria-label="Changed" title="You changed its parameters"><Star/></span>}</span>
      </div></td>
      {has_streams && <>
        <td>{streams_of(index, 'in', inputs)}</td>
        <td data-side="outputs">{streams_of(index, 'out', outputs)}</td>
      </>}
    </tr>;
  };
  const block_row = ({ block, index, depth, number, is_last }) => row_of({
    id: block.id, name: block.name, depth, number, is_last, index, is_selected: index === selected,
    off: why_shaded(block), stops: block.stops, bypassed: block.bypassed, can_bypass: !!block.bypass, edited: edited_blocks.has(block.id),
    inputs: block.inputs, outputs: block.outputs,
    row: { 'data-block': block.id },
    button: { 'aria-pressed': index === selected },
    // a click on the block selected leaves none selected, but not the second click of a double click
    onClick: event => { if (index !== selected) onSelect(index); else if (event.detail < 2) onSelect(null); },
    onStop: () => onStop(block.stops ? null : block),
    onBypass: () => onBypass([block], !block.bypassed),
  });
  // a sub-chain. Open, its blocks say the rest; closed, it stands for them
  const group_row = ({ group, id, depth, number, is_last, members, inputs, outputs }) => {
    const is_closed = closed.has(id);
    const its_blocks = members.map(index => blocks[index]);
    const can_skip = its_blocks.filter(block => block.bypass);
    const bypassed = can_skip.length > 0 && can_skip.every(block => block.bypassed);
    const stops = its_blocks.some(block => block.stops) && (is_closed || its_blocks.at(-1).stops);
    return row_of({
      id, name: group, depth, number, is_last, is_selected: is_closed && members.includes(selected),
      off: its_blocks.every(why_shaded) ? why_shaded(its_blocks[0]) : undefined,
      stops: is_closed && stops, bypassed, can_bypass: can_skip.length > 0, edited: is_closed && its_blocks.some(block => edited_blocks.has(block.id)),
      fold: is_closed ? 'plus' : 'minus', inputs: is_closed ? inputs : null, outputs: is_closed ? outputs : null,
      row: { 'data-group': id },
      button: { 'aria-expanded': !is_closed },
      onClick: () => toggle(id),
      onStop: () => onStop(stops ? null : its_blocks.at(-1)),
      onBypass: () => onBypass(can_skip, !bypassed),
    });
  };

  return <table className="qa-sim-blocks" aria-label="Blocks" data-tight={is_tight || undefined} data-thin={is_thin || undefined} ref={table} style={{ '--signs': signs, '--in': `${columns.inputs.column}px`, '--out': `${columns.outputs.column}px`, '--in-part': `${100 * need_in / (need_in + need_out || 1)}%` }}>
    <thead><tr>
      {signs > 0 && <th scope="col" className="qa-sim-gutter" aria-label="Stop, bypass, open or close"><div>
        {onStop && <span className="qa-sim-sign" data-sign="stop" title="Where the run stops"><PixelSign name="stop"/></span>}
        {has_bypass && <span className="qa-sim-sign" data-sign="bypass" title="Blocks that the run skips"><PixelSign name="bypass"/></span>}
        {has_chains && <span className="qa-sim-sign" data-sign="fold" title="Sub-chains: open or close them"><PixelSign name="plus"/></span>}
      </div></th>}
      <th scope="col" className="qa-sim-number">#</th>
      <th scope="col">Block</th>
      {has_streams && <><th scope="col" className="qa-sim-in" title="The streams it reads">In</th><th scope="col" className="qa-sim-out" title="The streams it writes">Out</th></>}
    </tr></thead>
    <tbody ref={body}>{shown.map((row, i) => (row.group ? group_row : block_row)({ ...row, is_last: row.depth > 0 && !(shown[i + 1]?.depth >= row.depth) }))}</tbody>
    <Widths {...{ rows, signs, has_streams, measured }}/>
  </table>;
};
