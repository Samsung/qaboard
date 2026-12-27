// The pipeline's blocks in the order they run, one per row: name, streams read, streams written. Selecting one lights up
// the outputs that feed it, so people follow the data without a graph.
import { useEffect, useMemo, useRef } from "react";

import { connections, rows_from } from "./chain";

const Stream = ({ stream, link }) => <span className="qa-sim-stream" data-link={link} title={link === 'missing' ? 'No block before this one writes it' : undefined}>
  {stream.name}{stream.type && ` (${stream.type})`}
</span>;

export const BlockList = ({ blocks, has_streams, selected, onSelect, edited_blocks }) => {
  const rows = useMemo(() => rows_from(blocks), [blocks]);
  const { feeds, missing, used } = useMemo(() => connections(blocks, selected), [blocks, selected]);
  const body = useRef(null);
  useEffect(() => {
    const button = body.current?.querySelector('button[aria-pressed="true"]');
    button?.closest('tr').scrollIntoView?.({ block: 'nearest' });
    // the arrows move the focus with the selection, only from the list
    if (body.current?.contains(document.activeElement)) button?.focus({ preventScroll: true });
  }, [selected]);

  const onKeyDown = event => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    onSelect(Math.min(blocks.length - 1, Math.max(0, selected + step)));
  };

  return <table className="qa-sim-blocks" aria-label="Blocks">
    <thead><tr>
      <th scope="col">#</th>
      <th scope="col">Block</th>
      {has_streams && <><th scope="col">Streams in</th><th scope="col">Streams out</th></>}
    </tr></thead>
    <tbody ref={body}>
      {rows.map(row => {
        const indent = { paddingLeft: 6 + 14 * row.depth };
        if (row.group) return <tr key={row.id} data-group><td colSpan={has_streams ? 4 : 2} style={{ paddingLeft: 34 + 14 * row.depth }}>{row.group}</td></tr>;
        const { block, index } = row;
        const is_selected = index === selected;
        const given = feeds.get(index);
        return <tr
          key={block.id}
          data-block={block.id}
          data-feeds={given ? true : undefined}
          data-off={block.enabled ? undefined : true}
          data-selected={is_selected || undefined}
        >
          <td>{index + 1}</td>
          <td style={indent}>
            {/* it covers the row (simulation.css): a click anywhere selects the block */}
            <button type="button" className="qa-sim-name" aria-pressed={is_selected} title={block.enabled ? undefined : 'This block is off'} onClick={() => onSelect(index)} onKeyDown={onKeyDown}>{block.name}</button>
            {edited_blocks.has(block.id) && <span className="qa-sim-edited" role="img" aria-label="Changed" title="You changed its parameters"/>}
          </td>
          {has_streams && <>
            <td>{(block.inputs ?? []).map(stream => <Stream key={stream.name} stream={stream} link={is_selected ? (missing.has(stream.name) ? 'missing' : 'input') : undefined}/>)}</td>
            <td>{(block.outputs ?? []).map(stream => <Stream key={stream.name} stream={stream} link={given?.has(stream.name) ? 'feeds' : is_selected && used.has(stream.name) ? 'used' : undefined}/>)}</td>
          </>}
        </tr>;
      })}
    </tbody>
  </table>;
};
