// Editable regions, with everything an app can give the viewer: labels next to the region and on the keys 1-4, undo, a clipboard, ticks, a list that
// points at regions and is pointed at. The app's side is as small as it can be: QA-Board's is src/inputs/useAnnotationEditor.js.
// ?edit&regions=300: as many, on a 24-megapixel image. &theme=dark, &compare: next to a reference, &plain: only what onRegionCreate, onRegionChange and
// onRegionDelete give
import { memo, Profiler, useCallback, useEffect, useRef, useState } from 'react';

import { ImageViewer } from '../index';

const PARAMS = new URLSearchParams(window.location.search);
const COUNT = Number(PARAMS.get('regions')) || 0;
const LABELS = { cyclist: '#e5484d', car: '#30a46c', person: '#4c90f0', sign: '#f76b15' };
const NAMES = Object.keys(LABELS);
const random = seed => () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

const FEW = [
  { id: 1, x: 0, y: 213, w: 120, h: 107, label: 'car', description: 'Half out of the image' },
  { id: 2, x: 1040, y: 960, w: 800, h: 280, label: 'sign', imageWidth: 1920, imageHeight: 1280, layer: { label: 'isp/defects', owner: 'yours' } },
  { id: 3, x: 300, y: 60, w: 220, h: 120, label: 'person', readOnly: true, layer: { label: 'truth/people', owner: 'by Bob' } },
  // stacked, tiny, against the edges
  { id: 4, x: 620, y: 60, w: 240, h: 200, label: 'car' },
  { id: 5, x: 660, y: 100, w: 120, h: 100, label: 'person' },
  { id: 6, x: 690, y: 120, w: 40, h: 40, label: 'sign' },
  { id: 7, x: 420, y: 330, w: 6, h: 6, label: '' },
  { id: 8, x: 952, y: 632, w: 8, h: 8, label: 'sign' },
  { id: 9, x: 200, y: 330, w: 90, h: 70, label: 'cyclist', ticked: true },
];
const many = count => {
  const next = random(11);
  return Array.from({ length: count }, (_, i) => {
    const w = 40 + next() * 260, h = 40 + next() * 220;
    return { id: i + 1, x: Math.round(next() * (6000 - w)), y: Math.round(next() * (4000 - h)), w: Math.round(w), h: Math.round(h), label: NAMES[i % 4], ticked: i % 25 === 0 };
  });
};
const largeImage = () => new Promise(resolve => {
  const canvas = Object.assign(document.createElement('canvas'), { width: 6000, height: 4000 });
  const context = canvas.getContext('2d');
  const sky = context.createLinearGradient(0, 0, 0, 4000);
  sky.addColorStop(0, '#8fb4d9');
  sky.addColorStop(0.45, '#e8e2d0');
  sky.addColorStop(0.5, '#4a4d52');
  sky.addColorStop(1, '#24262a');
  context.fillStyle = sky;
  context.fillRect(0, 0, 6000, 4000);
  const next = random(5);
  for (let i = 0; i < 900; i++) {
    context.fillStyle = `hsl(${next() * 360} 35% ${20 + next() * 60}%)`;
    context.fillRect(next() * 6000, next() * 4000, 20 + next() * 220, 20 + next() * 200);
  }
  canvas.toBlob(blob => resolve(URL.createObjectURL(blob)), 'image/jpeg', 0.9);
});

// What shows next to the region: its label, or the field to change it
const LabelBox = ({ region, editing, onEdit, onLabel, onDelete }) => {
  const input = useRef(null);
  useEffect(() => { if (editing) { input.current?.focus(); input.current?.select(); } }, [editing]);
  const style = { display: 'flex', gap: 4, padding: 4, borderRadius: 4, background: '#252a31', color: '#fff', fontSize: 12, boxShadow: '0 4px 12px rgb(0 0 0 / 45%)' };
  if (region.readOnly) return <div style={style}>{region.label} (read-only)</div>;
  if (!editing) return <div style={style}><button onClick={onEdit}>{region.label || 'Label…'}</button><button onClick={onDelete} aria-label="Delete the region">✕</button></div>;
  return <div style={style}>
    <input ref={input} aria-label="Label" defaultValue={region.label} placeholder="Label" onBlur={event => onLabel(event.target.value)} onKeyDown={event => {
      if (event.key === 'Enter' || event.key === 'Escape') event.target.blur();
    }} />
  </div>;
};

const Row = memo(({ id, text, color, onHover, onPick }) => <li style={{ background: color }}>
  <button onMouseEnter={() => onHover(id)} onMouseLeave={() => onHover(null)} onClick={() => onPick(id)}>{text}</button>
</li>);
Row.displayName = 'Row';
const List = memo(({ regions, selected, hovered, onHover, onPick }) => <ul style={{ flex: 1, maxHeight: 700, margin: 0, padding: 0, overflow: 'auto', fontSize: 12, listStyle: 'none' }}>
  {regions.map(r => <Row
    key={r.id} id={r.id} text={`${r.ticked ? '✓ ' : ''}${r.label || 'No label'} ${r.w}×${r.h}`} onHover={onHover} onPick={onPick}
    color={r.id === selected ? '#2d72d244' : r.id === hovered ? '#8883' : undefined}
  />)}
</ul>);
List.displayName = 'List';

let last_id = 1000;
export const Editable = ({ image, theme = PARAMS.get('theme') ?? undefined }) => {
  const [shown_image, setImage] = useState(COUNT ? null : image);
  useEffect(() => { if (COUNT) largeImage().then(setImage); }, []);
  // what undo goes back to, and redo forward to
  const [{ regions, past, future }, setHistory] = useState(() => ({ regions: (COUNT ? many(COUNT) : FEW).map(r => ({ color: LABELS[r.label], ...r })), past: [], future: [] }));
  const change = update => setHistory(h => ({ regions: update(h.regions), past: [...h.past, h.regions], future: [] }));
  const patch = update => setHistory(h => ({ ...h, regions: update(h.regions) }));
  const undo = () => setHistory(h => h.past.length ? { regions: h.past.at(-1), past: h.past.slice(0, -1), future: [h.regions, ...h.future] } : h);
  const redo = () => setHistory(h => h.future.length ? { regions: h.future[0], past: [...h.past, h.regions], future: h.future.slice(1) } : h);
  const [selected, setSelected] = useState(null);
  const [hovered, setHovered] = useState(null);
  const [editing, setEditing] = useState(null);
  const [drawing, setDrawing] = useState(false);
  const [next_label, setNextLabel] = useState(null);
  const [focus, setFocus] = useState(null);
  const [log, setLog] = useState([]);
  const say = text => setLog(lines => [text, ...lines].slice(0, 6));
  const clipboard = useRef(null);
  const add = (rect, label, open) => {
    const id = `new-${last_id += 1}`;
    change(rs => [...rs, { id, ...rect, label, color: LABELS[label] ?? '#8e4ec6' }]);
    setSelected(id);
    setEditing(open ? id : null);
    say(`created ${id}: ${JSON.stringify(rect)}`);
    // the server gives it its id, a moment later
    const saved = last_id;
    setTimeout(() => {
      patch(rs => rs.map(r => r.id === id ? { ...r, id: saved } : r));
      for (const set of [setSelected, setEditing]) set(current => current === id ? saved : current);
    }, 500);
    return id;
  };
  const label = (id, text) => {
    if (regions.find(r => r.id === id)?.label !== text) change(rs => rs.map(r => r.id === id ? { ...r, label: text, color: LABELS[text] ?? '#8e4ec6' } : r));
    setEditing(null);
  };
  const remove = id => {
    change(rs => rs.filter(r => r.id !== id));
    setSelected(null);
    say(`deleted ${id}`);
  };
  const select = id => {
    setSelected(id);
    setEditing(null);
  };
  const pick = useCallback(id => {
    setSelected(id);
    setEditing(null);
    setFocus({ id });
  }, []);
  const actions = useRef(null);
  useEffect(() => { actions.current = { label, remove }; });
  const renderSelected = useCallback(region => <LabelBox
    region={region} editing={editing === region.id} onEdit={() => setEditing(region.id)}
    onLabel={text => actions.current.label(region.id, text)} onDelete={() => actions.current.remove(region.id)}
  />, [editing]);
  const all = PARAMS.has('plain') ? {} : {
    hoveredRegion: hovered,
    onRegionHover: setHovered,
    drawingLabel: next_label ? { text: next_label, color: LABELS[next_label] } : null,
    onRegionDuplicate: (id, rect) => {
      const { imageWidth, imageHeight, label: text } = regions.find(r => r.id === id);
      return add({ ...rect, imageWidth, imageHeight }, text, false);
    },
    onRegionCopy: id => { clipboard.current = regions.find(r => r.id === id); say(`copied ${id}`); },
    onRegionPaste: () => {
      if (!clipboard.current) return false;
      const { x, y, w, h, imageWidth, imageHeight, label: text } = clipboard.current;
      add({ x: x + 20, y: y + 20, w, h, imageWidth, imageHeight }, text, false);
      return true;
    },
    onRegionToggle: id => patch(rs => rs.map(r => r.id === id ? { ...r, ticked: !r.ticked } : r)),
    onRegionEdit: setEditing,
    onRegionLabelKey: digit => {
      const name = NAMES[digit - 1];
      if (!name) return false;
      if (selected !== null) label(selected, name);
      else setNextLabel(current => current === name ? null : name);
      return true;
    },
    onUndo: undo,
    onRedo: redo,
    canUndo: past.length > 0,
    canRedo: future.length > 0,
    renderSelectedRegion: renderSelected,
    focusRegion: focus,
  };
  const color = theme === 'dark' ? '#fff' : '#000';
  if (!shown_image) return null;
  return <div style={{ display: 'flex', gap: 12, color }}>
    <div style={{ flex: '0 1 1000px', minWidth: 0 }}>
      <Profiler id="viewer" onRender={(id, phase, duration) => { (window.renders ??= []).push(duration); }}>
        <ImageViewer
          className="playground-editable"
          image={{ url: shown_image, label: 'chart' }}
          reference={PARAMS.has('compare') ? { url: shown_image, label: 'reference' } : null}
          editableRegions={regions}
          selectedRegion={selected}
          onRegionSelect={select}
          drawing={drawing}
          keepDrawing
          onDrawingChange={setDrawing}
          onRegionCreate={rect => add(rect, next_label ?? '', !next_label)}
          onRegionChange={(id, rect, { reason }) => {
            change(rs => rs.map(r => r.id === id ? { ...r, ...rect } : r));
            say(`${reason} ${id}: ${JSON.stringify(rect)}`);
          }}
          onRegionDelete={remove}
          {...all}
          theme={theme}
        />
      </Profiler>
      <pre data-testid="log" style={{ fontSize: 12 }}>{log.join('\n')}</pre>
    </div>
    <List regions={regions} selected={selected} hovered={hovered} onHover={setHovered} onPick={pick} />
  </div>;
};
