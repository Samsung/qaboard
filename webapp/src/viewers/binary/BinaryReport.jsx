// Any binary file next to its reference: what it may be, what changed and why, through lenses that share where people look.
//
//   <BinaryReport first={source} second={source or null} path="out.bin" labels={{ first: 'new', second: 'reference' }}/>
//
// identical: we know they are, from their hashes, and `second` isn't needed.
// `first` and `second` are sources (source.js): they read ranges, so a file of gigabytes opens at once. Files are read whole
// when they are small, or when people say so. view: { lens, layout, struct, skip, at, frame, colormap }, all optional, and
// onView(patch) tells what people change, for links.
import { useMemo, useState } from 'react';
import { Button, ProgressBar } from '@blueprintjs/core';

import { can_read_whole, sampled_size, useAnalysis, useReading, useReceived } from './analysis';
import { in_place } from './diff';
import { short_size } from './explain';
import { HexLens } from './HexLens';
import { hex_rows } from './hexrows';
import { ImageLens } from './ImageLens';
import { parse_layout } from './layout';
import { MapLens } from './MapLens';
import { MapStrip } from './MapStrip';
import { NumbersLens } from './NumbersLens';
import { Overview, Verdict } from './Overview';
import { RecordsLens } from './RecordsLens';
import { LARGEST_WHOLE, bytes_source } from './source';
import { StringsLens } from './StringsLens';
import { StructureLens } from './StructureLens';
import './binary.css';

export const LENSES = [
  ['overview', 'Overview', 'What it may be, and what changed'],
  ['image', 'Image', 'The numbers as an image'],
  ['hex', 'Bytes', 'Each byte, next to the reference’s'],
  ['numbers', 'Numbers', 'An array of numbers: statistics, histogram, curve'],
  ['records', 'Records', 'An array of C structs, as a table'],
  ['strings', 'Texts', 'The texts in the file'],
  ['structure', 'Structure', 'Sections, entries and files inside'],
  ['map', 'Map', 'The whole file in a square'],
];
const NAMES = LENSES.map(([id]) => id);
// Images are what people come to see: a likely one opens by itself
export const default_lens = ({ first }, layout_given) => {
  if (layout_given?.width) return 'image';
  if (layout_given) return 'numbers';
  return first.guesses.find(({ kind }) => kind !== 'numbers')?.kind === 'image' && first.guesses.some(({ kind, confidence }) => kind === 'image' && confidence >= 0.65) ? 'image' : 'overview';
};

const Reading = ({ analysis, first, second, asked, onWhole }) => {
  useReceived(first);
  const { whole, progress, error } = analysis;
  if (whole) return null;
  const total = first.size + (second?.size ?? 0);
  if (asked && !error) return <span className="qa-binary-reading"><span>Reading {short_size(total)}</span><ProgressBar className="qa-binary-progress" value={progress ?? 0} animate={false}/></span>;
  return <span className="qa-binary-reading">
    <span className="qa-binary-muted">Read {short_size(sampled_size(first, second))} of {short_size(total)}</span>
    {can_read_whole(first, second)
      ? <Button size="small" icon="download" text={`Read ${second ? 'the whole files' : 'the whole file'} (${short_size(total)})`} onClick={onWhole}/>
      : <span className="qa-binary-muted" title={`Files over ${short_size(first.largest_whole ?? LARGEST_WHOLE)} aren’t read whole here. The lenses read where you look`}>too large to read whole</span>}
    {error && <span className="qa-binary-wrong" role="alert">{error.message}</span>}
  </span>;
};

const IDENTICAL = { kind: 'identical', text: 'The files are identical', details: [] };
function Report({ first, second, path, path_ref, labels, view, onView, height, fallback, toolbar, sync_key, identical }) {
  const [asked, setAsked] = useState(false);
  const [visible, setVisible] = useState(null);
  const [range, setRange] = useState(null);
  // a file inside: what's looked at in its place
  const [inside, setInside] = useState(null);
  const analysis = useAnalysis(first, second, { whole: asked, path, path_ref });
  const { layout, chosen, explained: compared, records } = useReading(analysis, view);
  // their hashes say so, without reading the reference
  const explained = identical ? IDENTICAL : compared;
  const { alignment } = analysis;
  const rows = useMemo(() => hex_rows(alignment?.parts ?? in_place(first.size, second?.size ?? first.size)), [alignment, first, second]);
  if (analysis.status === 'error') return <div className="qa-binary-wrong" role="alert">{path} can’t be read: {analysis.error.message}</div>;
  if (analysis.status === 'reading') return <div className="qa-binary-empty" aria-busy="true" style={{ minHeight: 160 }}>
    <span>Reading {short_size(sampled_size(first, second))}{sampled_size(first, second) < first.size ? ` of ${short_size(first.size)}` : ''}…</span>
  </div>;
  if (analysis.first.text && !view.lens && !view.layout && fallback && (!analysis.second || analysis.second.text)) return fallback;
  if (inside) return <div className="qa-binary-inside">
    <div className="qa-binary-row"><Button size="small" variant="minimal" icon="arrow-left" text={path.split('/').at(-1)} title="Back to the file" onClick={() => setInside(null)}/> <strong>{inside.name}</strong></div>
    <BinaryReport first={inside.first} second={inside.second} path={inside.name} labels={labels} height={height}/>
  </div>;

  const lens = NAMES.includes(view.lens) ? view.lens : default_lens(analysis, chosen);
  // the cursor stays in the file
  const cursor = Math.min(Math.max(0, first.size - 1), Math.max(0, Number(view.at) || 0));
  const go = (at, length) => { setRange(length > 1 ? [at, at + length] : null); onView({ lens: 'hex', at }); };
  const set_layout = text => onView({ layout: text });
  const is_guess = !chosen;
  const common = { analysis, labels, onGo: go };
  // tabs for what can't be there would only be in the way
  const tabs = LENSES.filter(([id]) => id !== 'structure' || analysis.first.format || lens === 'structure' || analysis.first.entropy > 0);
  const viewer_height = height ? Math.max(200, height - 170) : undefined;
  let bad_layout = null;
  if (view.layout && !chosen) try { parse_layout(view.layout); } catch (error) { bad_layout = error.message; }
  return <>
    <div className="qa-binary-toolbar">
      <div className="qa-binary-tabs" role="tablist" aria-label="Lenses">
        {tabs.map(([id, name, title]) => <button key={id} type="button" role="tab" aria-selected={lens === id} className="qa-binary-tab" title={title} onClick={() => onView({ lens: id })}>{name}</button>)}
      </div>
      <Reading analysis={analysis} first={first} second={second} asked={asked} onWhole={() => setAsked(true)}/>
      {toolbar}
    </div>
    {bad_layout && <div className="qa-binary-wrong" role="alert">The layout “{view.layout}” isn’t understood: {bad_layout}</div>}
    {lens !== 'overview' && explained && <Verdict explained={{ ...explained, details: [] }}/>}
    {first.size > 0 && !['image', 'map'].includes(lens) && <MapStrip profile={analysis.first.profile} size={first.size} compared={!!second} cursor={lens === 'hex' ? cursor : null} visible={lens === 'hex' ? visible : null} onGo={at => go(at)}/>}
    {lens === 'overview' && <Overview {...common} explained={explained} onOpen={onView}/>}
    {lens === 'image' && <ImageLens first={first} second={second} layout={layout} is_guess={is_guess} swapped={explained?.kind === 'byteswapped'} onLayout={set_layout} labels={labels} onGo={at => go(at)} height={viewer_height} view={view} onView={onView} sync_key={sync_key}/>}
    {lens === 'hex' && <HexLens first={first} second={second} rows={rows} alignment={alignment} found={analysis.found} labels={labels} cursor={cursor} range={range} onCursor={at => { setRange(null); onView({ at }); }} onVisible={setVisible} height={viewer_height ?? 460}/>}
    {lens === 'numbers' && <NumbersLens {...common} layout={layout} is_guess={is_guess} swapped={explained?.kind === 'byteswapped'} onLayout={set_layout}/>}
    {lens === 'records' && <RecordsLens {...common} struct_text={view.struct} records={records} onStruct={text => onView({ struct: text })} onOffset={skip => onView({ skip })}/>}
    {lens === 'strings' && <StringsLens {...common}/>}
    {lens === 'structure' && <StructureLens {...common} onLayout={text => onView({ layout: text, lens: /\d+x\d+/.test(text) ? 'image' : 'numbers' })} onLookInside={(name, a, b) => setInside({ name, first: bytes_source(a), second: b && bytes_source(b) })}/>}
    {lens === 'map' && <MapLens {...common}/>}
  </>;
}

const LABELS = { first: 'new', second: 'reference' };
/** fallback: what to show instead of files that are text */
export function BinaryReport({ first, second = null, path, path_ref = path, labels: given, view: controlled, onView, height, fallback, toolbar, sync_key, identical = false, initial = {} }) {
  const labels = { ...LABELS, ...given };
  const [local, setLocal] = useState({ ...initial, ...controlled });
  // the page's link changed: it wins over what people did before
  const given_view = JSON.stringify(controlled ?? {});
  const [last_given, setLastGiven] = useState(given_view);
  if (given_view !== last_given) {
    setLastGiven(given_view);
    setLocal({ ...local, ...controlled });
  }
  // clicks can change two things in a row: each starts from the last
  const change = patch => { setLocal(was => ({ ...was, ...patch })); onView?.(patch); };
  const colors = labels.colors;
  return <div className="qa-binary" style={colors ? { '--binary-first': colors.first?.css, '--binary-second': colors.second?.css } : undefined}>
    <Report first={first} second={second} path={path} path_ref={path_ref} labels={labels} view={local} onView={change} height={height} fallback={fallback} toolbar={toolbar} sync_key={sync_key} identical={identical}/>
  </div>;
}
