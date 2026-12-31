// What the format says is in the file, and files found inside it
import { useEffect, useMemo, useState } from 'react';
import { Button } from '@blueprintjs/core';

import { hex, short_size } from './explain';
import { find_inside } from './signatures';
import { compare_structures, has_structure, read_structure, unpack_node } from './structure';
import { Choice, Mark } from './ui';

const same_bytes = (first, second) => (node, was) => {
  const [a, b] = [first.peek(node.at, node.at + node.size), second.peek(was.at, was.at + was.size)];
  if (!a || !b) return null;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
};
const flatten = (nodes, open, depth = 0, path = '') => nodes.flatMap((node, i) => {
  const key = `${path}/${i}`;
  const is_open = open[key] ?? depth < 1;
  return [{ node, depth, key, is_open }, ...(node.children?.length && is_open ? flatten(node.children, open, depth + 1, key) : [])];
});

export function StructureLens({ analysis, onGo, onLayout, onLookInside }) {
  const { first, second, whole } = analysis;
  const [state, setState] = useState({});
  const [open, setOpen] = useState({});
  const [query, setQuery] = useState('');
  const [only_chosen, setOnly] = useState(null);
  const [working, setWorking] = useState(null);
  useEffect(() => {
    let current = true;
    const same_format = second && second.format?.name === first.format?.name;
    Promise.all([read_structure(first.source, first.format), same_format ? read_structure(second.source, second.format) : null]).then(
      ([a, b]) => current && setState({ of: first, nodes: a && b ? compare_structures(a, b, same_bytes(first.source, second.source)) : a, compared: !!(a && b) }),
      error => current && setState({ of: first, error }));
    return () => { current = false; };
  }, [first, second, whole]);
  const inside = useMemo(() => find_inside(first.parts), [first]);
  const ready = state.of === first;
  const changes = ready && state.compared ? state.nodes.filter(({ change }) => change && change !== 'same').length : 0;
  const only = only_chosen ?? (changes > 0 && state.nodes.length > 40);
  const needle = query.toLowerCase();
  const rows = ready && state.nodes ? flatten(state.nodes.filter(node => (!only || (node.change && node.change !== 'same')) && (!needle || node.name.toLowerCase().includes(needle) || node.children?.some(({ name, value }) => `${name} ${value}`.toLowerCase().includes(needle)))), open) : [];
  const look_inside = async (node, key) => {
    setWorking({ key });
    try {
      const [a, b] = await Promise.all([node.change === 'removed' ? null : unpack_node(first.source, node), node.was && second ? unpack_node(second.source, node.was) : null]);
      setWorking(null);
      onLookInside(node.name, a ?? new Uint8Array(0), b);
    } catch (error) {
      setWorking({ key, error: error.message });
    }
  };
  const has_changes = ready && state.compared;
  return <div className="qa-binary-lens">
    {first.format && !has_structure(first.format) && <div className="qa-binary-empty">It’s a {first.format.name} file. This viewer doesn’t list what’s in these.</div>}
    {has_structure(first.format) && !ready && <div className="qa-binary-empty" aria-busy="true">Reading…</div>}
    {ready && state.error && <div className="qa-binary-wrong" role="alert">Its structure can’t be read: {state.error.message}</div>}
    {ready && state.nodes && <>
      <div className="qa-binary-row">
        <strong>{first.format.name}</strong>
        {state.nodes.length > 15 && <input className="qa-binary-input" type="search" aria-label="Filter by name" placeholder="Filter" value={query} onChange={event => setQuery(event.target.value)}/>}
        {has_changes && <Choice label="Which parts" value={only} onChange={setOnly} options={[[false, `All (${state.nodes.length.toLocaleString('en-US')})`], [true, `Changed (${changes.toLocaleString('en-US')})`]]}/>}
        {has_changes && !whole && <span className="qa-binary-muted">Parts that weren’t read aren’t compared: read the whole files for that</span>}
        {second && second.format?.name !== first.format?.name && <span className="qa-binary-wrong">The reference is {second.format ? `a ${second.format.name} file` : 'not such a file'}</span>}
      </div>
      <div className="qa-binary-scroll"><table className="qa-binary-table qa-binary-tree">
        <thead><tr><th>Part</th>{has_changes && <th>Change</th>}<th>At</th><th>Size</th><th>Content</th></tr></thead>
        <tbody>{rows.slice(0, 1000).map(({ node, depth, key, is_open }) => <tr key={key} className={node.change === 'same' ? 'qa-binary-same' : undefined}>
          <td style={{ paddingLeft: 8 + 16 * depth }}>
            {node.children?.length ? <Button size="small" variant="minimal" icon={is_open ? 'chevron-down' : 'chevron-right'} aria-label={is_open ? 'Close' : 'Open'} aria-expanded={is_open} onClick={() => setOpen({ ...open, [key]: !is_open })}/> : null}
            <span className="qa-binary-name">{node.name}</span>
          </td>
          {has_changes && <td><Mark change={node.change}/></td>}
          <td>{node.at !== undefined && (node.change === 'removed' ? hex(node.at) : <button type="button" className="qa-binary-link" title="Show its bytes" onClick={() => onGo(node.at, node.size)}>{hex(node.at)}</button>)}</td>
          <td title={node.size === undefined ? undefined : `${node.size} bytes`}>{node.size !== undefined && short_size(node.size)}{node.was && node.change !== 'removed' && node.was.size !== node.size && node.size !== undefined && <span className="qa-binary-was"> was {short_size(node.was.size)}</span>}</td>
          <td>
            {node.cut && <span className="qa-binary-wrong">cut: the file ends before </span>}
            <span className="qa-binary-value">{node.value}</span>
            {node.change === 'changed' && node.was?.value !== node.value && <div className="qa-binary-was">{node.was?.value}</div>}
            {node.layout && node.change !== 'removed' && <Button size="small" variant="minimal" icon="eye-open" text="Look at the numbers" onClick={() => onLayout(node.layout)}/>}
            {node.packed && node.size > 0 && <Button size="small" variant="minimal" icon="zoom-in" text="Look inside" loading={working?.key === key && !working.error} onClick={() => look_inside(node, key)}/>}
            {working?.key === key && working.error && <span className="qa-binary-wrong">{working.error}</span>}
          </td>
        </tr>)}</tbody>
      </table></div>
      {rows.length > 1000 && <div className="qa-binary-muted">The first 1,000 parts: filter to see others</div>}
    </>}
    {inside.length > 0 && <>
      <strong>Files inside</strong>
      <div className="qa-binary-muted">Found by the bytes they start with{whole ? '' : ', in what we read'}. Some may be coincidences.</div>
      <div className="qa-binary-scroll"><table className="qa-binary-table"><tbody>{inside.map(({ at, name }) => <tr key={at}>
        <td><button type="button" className="qa-binary-link" onClick={() => onGo(at, 16)}>{hex(at, 6)}</button></td><td>{name}</td>
        <td><Button size="small" variant="minimal" icon="zoom-in" text="Look inside" onClick={async () => onLookInside(`${name} at ${hex(at)}`, (await first.source.read(at, Math.min(first.size, at + 64 * 1024 * 1024))).slice(), null)}/></td>
      </tr>)}</tbody></table></div>
    </>}
    {!first.format && !inside.length && <div className="qa-binary-empty">No format we know, and no file we recognize inside{whole ? '' : ' what we read'}.</div>}
  </div>;
}
