// An array of C structs, as a table: the struct is the code's, or guessed from the bytes
import { useEffect, useMemo, useState } from 'react';
import { Button } from '@blueprintjs/core';

import { hex, short_number, short_size } from './explain';
import { Line } from './plots';
import { parse_struct, read_field } from './struct';
import { Side, TextField } from './ui';

const PAGE = 100;
const TREND = 2000;

const cell = value => (Array.isArray(value) ? value.slice(0, 16).map(short_number).join(' ') + (value.length > 16 ? ' …' : '') : typeof value === 'string' ? value : value === null ? '' : short_number(value));
const same = (a, b) => (Array.isArray(a) ? Array.isArray(b) && a.every((v, i) => Object.is(v, b[i])) : Object.is(a, b));

export function RecordsLens({ analysis, struct_text, records, onStruct, onOffset, labels, onGo }) {
  const { first, second } = analysis;
  const [page, setPage] = useState(0);
  const { text, skip, guess } = records;
  const struct = useMemo(() => { try { return parse_struct(text); } catch (error) { return { error: error.message }; } }, [text]);
  const count = struct.error ? 0 : Math.floor((first.size - skip) / struct.size);
  const at_page = Math.min(page, Math.max(0, Math.ceil(count / PAGE) - 1));
  const [from, to] = [skip + at_page * PAGE * (struct.size ?? 1), skip + (at_page + 1) * PAGE * (struct.size ?? 1)];
  const [read, setRead] = useState({});
  useEffect(() => {
    let current = true;
    const trend = [skip, skip + Math.min(TREND * (struct.size ?? 1), 1024 * 1024)];
    Promise.all([first.source, second?.source].flatMap(source => [source?.read(from, to), source?.read(...trend)])).then(
      ([a, trend_a, b, trend_b]) => current && setRead({ from, size: struct.size, a, b, trend_a, trend_b }), error => current && setRead({ error }));
    return () => { current = false; };
  }, [first.source, second?.source, from, to, skip, struct.size]);
  const trends = useMemo(() => {
    if (struct.error || !read.trend_a || read.size !== struct.size) return [];
    return struct.fields.map(field => {
      if (field.type === 'char' || field.count > 1) return null;
      const values = bytes => bytes && Array.from({ length: Math.floor(bytes.length / struct.size) }, (_, i) => Number(read_field(bytes, i * struct.size, field)));
      return [{ side: 'first', values: values(read.trend_a) }, ...(read.trend_b ? [{ side: 'second', values: values(read.trend_b) }] : [])];
    });
  }, [struct, read]);
  const ready = read.a && read.from === from && read.size === struct.size;
  const left = struct.error ? 0 : (first.size - skip) % struct.size;
  return <div className="qa-binary-lens">
    <div className="qa-binary-columns">
      <div>
        <TextField multiline label="The C struct of a record" width={330} value={text} parse={value => { parse_struct(value); return value; }} onChange={onStruct}/>
        <div className="qa-binary-muted">Paste your struct, then Ctrl+Enter. {struct_text ? <Button size="small" variant="minimal" text="Back to the guess" onClick={() => onStruct(null)}/> : guess ? 'This one is a guess.' : ''}</div>
      </div>
      <div className="qa-binary-facts">
        {struct.error ? <span className="qa-binary-wrong" role="alert">{struct.error}</span> : <>
          <span>{short_size(struct.size)} each</span>
          <span>{count.toLocaleString('en-US')} records</span>
          <span className={left ? 'qa-binary-wrong' : 'qa-binary-muted'}>{left ? `${short_size(left)} left at the end: the struct or the header may be wrong` : 'they fill the file'}</span>
        </>}
        <span className="qa-binary-row qa-binary-tight">skip <TextField label="Bytes to skip" width={56} value={String(skip)} parse={value => { const n = Number(value); if (!Number.isInteger(n) || n < 0) throw new Error('A whole number of bytes'); return n; }} onChange={onOffset}/> bytes</span>
        {second && <span className="qa-binary-row"><Side side="first" labels={labels}/><Side side="second" labels={labels}/></span>}
      </div>
    </div>
    {read.error && <div className="qa-binary-wrong" role="alert">{read.error.message}</div>}
    {ready && count > 0 && <>
      <div className="qa-binary-scroll">
        <table className="qa-binary-table qa-binary-records">
          <thead>
            <tr><th>#</th><th>at</th>{struct.fields.map(({ name, type, count: n }) => <th key={name} title={`${type}${n > 1 ? `[${n}]` : ''}`}>{name}</th>)}</tr>
            <tr aria-hidden="true"><td colSpan={2}>{' '}</td>{struct.fields.map(({ name }, i) => <td key={name}>{trends[i] ? <Line width={96} height={26} sides={trends[i]}/> : ' '}</td>)}</tr>
          </thead>
          <tbody>{Array.from({ length: Math.min(PAGE, count - at_page * PAGE) }, (_, i) => {
            const at = i * struct.size;
            return <tr key={i}>
              <td className="qa-binary-muted">{at_page * PAGE + i}</td>
              <td><button type="button" className="qa-binary-link" onClick={() => onGo(from + at, struct.size)}>{hex(from + at)}</button></td>
              {struct.fields.map(field => {
                const value = read_field(read.a, at, field), was = read.b ? read_field(read.b, at, field) : undefined;
                const differs = was !== undefined && !same(value, was);
                return <td key={field.name} className={differs ? 'qa-binary-row-differs' : undefined} title={differs ? `${labels.second}: ${was === null ? 'none' : cell(was)}` : undefined}>{cell(value)}{differs && was !== null && <div className="qa-binary-was">{cell(was)}</div>}</td>;
              })}
            </tr>;
          })}</tbody>
        </table>
      </div>
      {count > PAGE && <div className="qa-binary-row">
        <Button size="small" variant="minimal" icon="chevron-left" aria-label="Previous records" disabled={!at_page} onClick={() => setPage(at_page - 1)}/>
        <span>{at_page * PAGE} to {Math.min(count, (at_page + 1) * PAGE) - 1}</span>
        <Button size="small" variant="minimal" icon="chevron-right" aria-label="Next records" disabled={(at_page + 1) * PAGE >= count} onClick={() => setPage(at_page + 1)}/>
      </div>}
    </>}
  </div>;
}
