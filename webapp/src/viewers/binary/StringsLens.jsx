// The texts in the file, and which ones were added and removed
import { useMemo, useState } from 'react';

import { hex, short_size } from './explain';
import { compare_strings, strings_of } from './strings';
import { Choice, Mark } from './ui';

const SHOWN = 500;
export function StringsLens({ analysis, onGo }) {
  const { first, second, whole } = analysis;
  const [query, setQuery] = useState('');
  const [shortest, setShortest] = useState(6);
  const [only_chosen, setOnly] = useState(null);
  const [most, setMost] = useState(SHOWN);
  const { strings, more, changes } = useMemo(() => {
    const a = strings_of(first.parts, { shortest });
    if (!second) return { strings: a.strings, more: a.more, changes: 0 };
    const b = strings_of(second.parts, { shortest });
    const compared = compare_strings(a.strings, b.strings);
    return { strings: compared, more: a.more || b.more, changes: compared.filter(({ change }) => change).length };
  }, [first, second, shortest]);
  // what changed is what people look for, when something did
  const only = only_chosen ?? changes > 0;
  const needle = query.toLowerCase();
  const kept = strings.filter(({ text, change }) => (!only || change) && (!needle || text.toLowerCase().includes(needle)));
  return <div className="qa-binary-lens">
    <div className="qa-binary-row">
      <input className="qa-binary-input qa-binary-search" type="search" aria-label="Filter the texts" placeholder="Filter" value={query} onChange={event => { setQuery(event.target.value); setMost(SHOWN); }}/>
      {second && <Choice label="Which texts" value={only} onChange={setOnly} options={[[false, 'All'], [true, `Changed (${changes.toLocaleString('en-US')})`]]}/>}
      <label className="qa-binary-row qa-binary-tight">at least <input className="qa-binary-input" type="number" min={3} max={64} style={{ width: 52 }} value={shortest} onChange={event => setShortest(Math.min(64, Math.max(3, Number(event.target.value) || 6)))}/> characters</label>
      <span className="qa-binary-muted">{kept.length.toLocaleString('en-US')}{more ? ' of the first 50,000' : ''} texts{whole ? '' : `, in the ${short_size(first.parts.reduce((sum, { bytes }) => sum + bytes.length, 0))} we read`}</span>
    </div>
    {!kept.length ? <div className="qa-binary-empty">{only && !query ? 'The texts are the same in both files' : 'No texts'}</div> : <div className="qa-binary-scroll">
      <table className="qa-binary-table qa-binary-strings"><tbody>
        {kept.slice(0, most).map(({ at, text, wide, change }) => <tr key={`${at} ${change}`} className={change ? `qa-binary-text-${change}` : undefined}>
          <td>{change === 'removed' ? <span className="qa-binary-muted">{hex(at, 6)}</span> : <button type="button" className="qa-binary-link" onClick={() => onGo(at, text.length * (wide ? 2 : 1))}>{hex(at, 6)}</button>}</td>
          {second && <td><Mark change={change}/></td>}
          <td><code>{text}</code>{wide && <span className="qa-binary-muted"> UTF-16</span>}</td>
        </tr>)}
      </tbody></table>
    </div>}
    {kept.length > most && <button type="button" className="qa-binary-link" onClick={() => setMost(most * 4)}>Show more</button>}
  </div>;
}
