// The pipeline's blocks in the order they run, one per row: name, streams read, streams written. People follow the data
// without a graph, from three marks (simulation.css):
// - "from": the outputs that feed the block selected, always shown
// - "to": an output of the block selected and the inputs that read it, while the pointer is on one of them
// - "hover": both ends of a stream of another block, while the pointer is on it
// On the left, signs in columns: the block after which runs stop, like a breakpoint, those they bypass, and the + and - of
// sub-chains. The rows of those that don't run are shaded.
import { useEffect, useMemo, useRef, useState } from "react";

import { PixelSign, Star } from "./PixelIcons";
import { connections, end_key, rows_from, stream_ends } from "./chain";

// (a button, over the one that covers the row: it takes the pointer, and a click selects the block too)
const Stream = ({ stream, link, onHover, onSelect }) => <button
  type="button"
  tabIndex={-1}
  className="qa-sim-stream"
  data-link={link}
  title={link === 'missing' ? 'No block before this one writes it' : undefined}
  onClick={onSelect}
  onPointerEnter={() => onHover(true)}
  onPointerLeave={() => onHover(false)}
>
  {stream.name}{stream.type && ` (${stream.type})`}
</button>;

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

// What makes the columns as wide as they need to be with all the sub-chains open, and closed, in a row that doesn't show:
// they don't move when people open or close one
const Widths = ({ rows, signs, has_streams }) => {
  const streams_of = side => rows.map(row => <div key={row.id}>
    {((row.group ? row : row.block)[side] ?? []).map(stream => <span key={stream.name} className="qa-sim-stream">{stream.name}{stream.type && ` (${stream.type})`}</span>)}
  </div>);
  return <tfoot className="qa-sim-widths" aria-hidden><tr>
    {signs > 0 && <td className="qa-sim-gutter">{null}</td>}
    <td className="qa-sim-block" colSpan={2}>{rows.map(row => <div key={row.id} style={{ '--depth': row.depth }}>
      <span className="qa-sim-number">{row.number}</span>
      <span>{row.group ?? row.block.name}</span>
      <span className="qa-sim-star"/>
    </div>)}</td>
    {has_streams && <><td>{streams_of('inputs')}</td><td>{streams_of('outputs')}</td></>}
  </tr></tfoot>;
};

/** `blocks`: from blocks_of_run(). `selected`: an index, -1 for none, `onSelect(index or null)`. `onStop(block or null)`, when runs can stop after a block. `onBypass(blocks, on)` */
export const BlockList = ({ blocks, has_streams, selected, onSelect, edited_blocks, onStop, onBypass }) => {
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
    const pointed = ends?.has(end_key(end));
    if (pointed && ends.has(end_key({ index: selected, side: 'out', name: end.name }))) return 'to';
    if (end.side === 'out' && feeds.get(end.index)?.has(end.name)) return 'from';
    if (end.side === 'in' && end.index === selected) return missing.has(end.name) ? 'missing' : 'input';
    return pointed ? 'hover' : undefined;
  };
  // (the streams of a sub-chain say which of its blocks reads or writes them)
  const streams_of = (index, side, streams) => (streams ?? []).map(stream => {
    const end = { index: stream.index ?? index, side, name: stream.name };
    return <Stream key={stream.name} stream={stream} link={link_of(end)} onHover={on => setHovered(on ? end : null)} onSelect={() => onSelect(end.index)}/>;
  });
  const body = useRef(null);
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
        <button type="button" className="qa-sim-name" title={off || undefined} onClick={on.onClick} onKeyDown={onKeyDown} {...on.button}>{name}</button>
        {/* (its room is always there: the columns don't move when people change something) */}
        <span className="qa-sim-star">{edited && <span role="img" aria-label="Changed" title="You changed its parameters"><Star/></span>}</span>
      </div></td>
      {has_streams && <>
        <td>{streams_of(index, 'in', inputs)}</td>
        <td>{streams_of(index, 'out', outputs)}</td>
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

  return <table className="qa-sim-blocks" aria-label="Blocks" style={{ '--signs': signs }}>
    <thead><tr>
      {signs > 0 && <th scope="col" className="qa-sim-gutter" aria-label="Stop, bypass, open or close"><div>
        {onStop && <span className="qa-sim-sign" data-sign="stop" title="Where the run stops"><PixelSign name="stop"/></span>}
        {has_bypass && <span className="qa-sim-sign" data-sign="bypass" title="Blocks that the run skips"><PixelSign name="bypass"/></span>}
        {has_chains && <span className="qa-sim-sign" data-sign="fold" title="Sub-chains: open or close them"><PixelSign name="plus"/></span>}
      </div></th>}
      <th scope="col" className="qa-sim-number">#</th>
      <th scope="col">Block</th>
      {has_streams && <><th scope="col" title="The streams it reads">In</th><th scope="col" title="The streams it writes">Out</th></>}
    </tr></thead>
    <tbody ref={body}>{shown.map((row, i) => (row.group ? group_row : block_row)({ ...row, is_last: row.depth > 0 && !(shown[i + 1]?.depth >= row.depth) }))}</tbody>
    {has_chains && <Widths {...{ rows, signs, has_streams }}/>}
  </table>;
};
