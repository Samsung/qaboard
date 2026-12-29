// The pipeline's blocks in the order they run, one per row: name, streams read, streams written. People follow the data
// without a graph, from three marks (simulation.css):
// - "from": the outputs that feed the block selected, always shown
// - "to": an output of the block selected and the inputs that read it, while the pointer is on one of them
// - "hover": both ends of a stream of another block, while the pointer is on it
// On the left, a column to choose the block after which runs stop, like a breakpoint, and those they bypass. The rows of
// those that don't run are shaded.
import { useEffect, useMemo, useRef, useState } from "react";

import { PixelSign } from "./PixelIcons";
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

/** `blocks`: from blocks_of_run(). `onStop(block or null)`, when runs can stop after a block. `onBypass(block, on)` */
export const BlockList = ({ blocks, has_streams, selected, onSelect, edited_blocks, onStop, onBypass }) => {
  const has_bypass = blocks.some(block => block.bypass);
  const has_signs = !!onStop || has_bypass;
  const rows = useMemo(() => rows_from(blocks), [blocks]);
  const { feeds, missing } = useMemo(() => connections(blocks, selected), [blocks, selected]);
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
  const streams_of = (index, side, streams) => (streams ?? []).map(stream => {
    const end = { index, side, name: stream.name };
    return <Stream key={stream.name} stream={stream} link={link_of(end)} onHover={on => setHovered(on ? end : null)} onSelect={() => onSelect(index)}/>;
  });
  const body = useRef(null);
  useEffect(() => {
    const button = body.current?.querySelector('.qa-sim-name[aria-pressed="true"]');
    button?.closest('tr').scrollIntoView?.({ block: 'nearest' });
    // the arrows move the focus with the selection, only from the list
    if (document.activeElement?.matches('.qa-sim-name') && body.current?.contains(document.activeElement)) button?.focus({ preventScroll: true });
  }, [selected]);

  const onKeyDown = event => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    onSelect(Math.min(blocks.length - 1, Math.max(0, selected + step)));
  };

  return <table className="qa-sim-blocks" aria-label="Blocks">
    <thead><tr>
      {has_signs && <th scope="col" className="qa-sim-gutter" aria-label="Stop, bypass">
        {onStop && <span className="qa-sim-sign" data-sign="stop" title="Where the run stops"><PixelSign name="stop"/></span>}
        {has_bypass && <span className="qa-sim-sign" data-sign="bypass" title="Blocks that the run skips"><PixelSign name="bypass"/></span>}
      </th>}
      <th scope="col" className="qa-sim-number">#</th>
      <th scope="col">Block</th>
      {has_streams && <><th scope="col">Streams in</th><th scope="col">Streams out</th></>}
    </tr></thead>
    <tbody ref={body}>
      {rows.map(row => {
        const indent = { paddingLeft: 6 + 14 * row.depth };
        if (row.group) return <tr key={row.id} data-group><td colSpan={(has_streams ? 4 : 2) + (has_signs ? 1 : 0)} style={{ paddingLeft: (has_signs ? 78 : 34) + 14 * row.depth }}>{row.group}</td></tr>;
        const { block, index } = row;
        const is_selected = index === selected;
        return <tr
          key={block.id}
          data-block={block.id}
          data-off={why_shaded(block) ? true : undefined}
          data-stop={block.stops || undefined}
          data-selected={is_selected || undefined}
        >
          {has_signs && <td className="qa-sim-gutter">
            {onStop && <Switch sign="stop" on={block.stops} is_selected={is_selected} label={`Stop after ${block.name}`} title={block.stops ? 'Runs stop here: click to run all the blocks' : `Stop after ${block.name}`} onClick={() => onStop(block.stops ? null : block)}/>}
            {block.bypass && <Switch sign="bypass" on={block.bypassed} is_selected={is_selected} label={`Bypass ${block.name}`} title={block.bypassed ? 'Bypassed: click to run it again' : `Bypass ${block.name}: runs skip it`} onClick={() => onBypass(block, !block.bypassed)}/>}
          </td>}
          <td className="qa-sim-number">{index + 1}</td>
          <td style={indent}>
            {/* it covers the row (simulation.css): a click anywhere selects the block */}
            <button type="button" className="qa-sim-name" aria-pressed={is_selected} title={why_shaded(block)} onClick={() => onSelect(index)} onKeyDown={onKeyDown}>{block.name}</button>
            {edited_blocks.has(block.id) && <span className="qa-sim-edited" role="img" aria-label="Changed" title="You changed its parameters"/>}
          </td>
          {has_streams && <>
            <td>{streams_of(index, 'in', block.inputs)}</td>
            <td>{streams_of(index, 'out', block.outputs)}</td>
          </>}
        </tr>;
      })}
    </tbody>
  </table>;
};
