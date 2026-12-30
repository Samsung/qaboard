// An app for the playgrounds: it keeps the regions of a file, their labels, the clipboard and undo, as QA-Board's annotations
// do (docs/design/annotations-editor.md). Not in the build.
import { useState } from 'react';

const LABELS = [['Siren', '#d33d17'], ['Speech', '#2d72d2'], ['Wind', '#238551'], ['Horn', '#9d3f9d'], ['Silence', '#5f6b7c']]
  .map(([text, color]) => ({ text, color }));
const colorOf = label => LABELS.find(({ text }) => text === label)?.color;
let last_id = 100;

// count: overlapping intervals, the same each time
export const manyRegions = (count, duration, extra = () => ({})) => Array.from({ length: count }, (_, i) => {
  const start = (i * 0.618034 % 1) * duration * 0.95;
  const length = duration * [0.004, 0.02, 0.06, 0.15, 0.3][i * 7 % 5];
  const { text, color } = LABELS[i % LABELS.length];
  const [a, b] = [start, Math.min(duration, start + length)].map(t => Math.round(t * 1e6) / 1e6);
  return { id: i + 1, start: a, end: b, label: i % 6 === 5 ? undefined : text, color: i % 6 === 5 ? undefined : color, readOnly: i % 9 === 8, ticked: i % 4 === 0, ...extra(i) };
});

// Returns [the props of a viewer, what to show around it]
export const useDemoApp = (initial, { readOnly = false } = {}) => {
  const [history, setHistory] = useState({ regions: initial, before: [], after: [] });
  const [selected, setSelected] = useState(null);
  const [hovered, setHovered] = useState(null);
  const [drawing, setDrawing] = useState(false);
  const [next_label, setNextLabel] = useState(null);
  const [clipboard, setClipboard] = useState(null);
  const [focus, setFocus] = useState(null);
  const [log, setLog] = useState([]);
  const { regions } = history;
  const said = (...what) => setLog(log => [what.map(part => typeof part === 'string' ? part : JSON.stringify(part)).join(' '), ...log].slice(0, 6));
  const save = change => setHistory(({ regions, before }) => ({ regions: change(regions), before: [...before, regions], after: [] }));
  const add = region => {
    const id = ++last_id;
    save(regions => [...regions, { ...region, id }]);
    setSelected(id);
    return id;
  };
  const byId = id => regions.find(region => region.id === id);
  const setLabel = (id, label) => save(regions => regions.map(region => region.id === id ? { ...region, label, color: colorOf(label) } : region));

  const props = readOnly ? {
    editableRegions: regions.map(region => ({ ...region, readOnly: true })),
    selectedRegion: selected, onRegionSelect: setSelected, hoveredRegion: hovered, onRegionHover: setHovered, focusRegion: focus,
  } : {
    editableRegions: regions,
    selectedRegion: selected, onRegionSelect: setSelected,
    hoveredRegion: hovered, onRegionHover: setHovered,
    drawing, onDrawingChange: setDrawing, drawingLabel: next_label,
    onRegionCreate: region => { said('create', region); return add({ ...region, label: next_label?.text, color: next_label?.color }); },
    onRegionChange: (id, changes, { reason }) => {
      said(reason, String(id), changes);
      save(regions => regions.map(region => region.id === id ? { ...region, ...changes } : region));
    },
    onRegionDelete: id => { said('delete', String(id)); save(regions => regions.filter(region => region.id !== id)); setSelected(null); },
    onRegionDuplicate: (id, to) => { said('duplicate', String(id), to); return add({ ...byId(id), readOnly: false, ...to }); },
    onRegionCopy: id => { said('copy', String(id)); setClipboard(byId(id)); },
    onRegionPaste: ({ time }) => {
      if (!clipboard) return false;
      add({ ...clipboard, readOnly: false, ...(clipboard.end !== undefined ? { start: time, end: time + clipboard.end - clipboard.start } : {}) });
      return true;
    },
    onRegionToggle: id => save(regions => regions.map(region => region.id === id ? { ...region, ticked: !region.ticked } : region)),
    onRegionEdit: () => document.getElementById('demo-label')?.focus(),
    onRegionLabelKey: key => {
      const label = LABELS[key - 1];
      if (!label) return false;
      if (byId(selected)) setLabel(selected, label.text);
      else setNextLabel(next_label === label ? null : label);
      return true;
    },
    onUndo: () => setHistory(({ regions, before, after }) => before.length ? { regions: before.at(-1), before: before.slice(0, -1), after: [regions, ...after] } : { regions, before, after }),
    onRedo: () => setHistory(({ regions, before, after }) => after.length ? { regions: after[0], before: [...before, regions], after: after.slice(1) } : { regions, before, after }),
    renderSelectedRegion: region => <form
      key={region.id}
      style={{ padding: 6, borderRadius: 4, background: 'var(--qa-surface, #fff)', boxShadow: '0 0 0 1px var(--qa-border, #ccc), 0 4px 12px rgba(0, 0, 0, 0.25)' }}
      onSubmit={event => { event.preventDefault(); setLabel(region.id, event.currentTarget.elements.label.value); event.currentTarget.elements.label.blur(); }}
    >
      <input id="demo-label" name="label" aria-label="Label" placeholder="Label" defaultValue={region.label ?? ''} style={{ width: 140 }}/>
    </form>,
    focusRegion: focus,
  };
  const around = <div style={{ display: 'flex', gap: 24, marginTop: 12, fontSize: 12 }}>
    <ul aria-label="Annotations" style={{ margin: 0, padding: 0, listStyle: 'none', maxHeight: 160, overflow: 'auto' }}>
      {regions.map(region => <li key={region.id}>
        <button
          type="button" onMouseEnter={() => setHovered(region.id)} onMouseLeave={() => setHovered(null)}
          onClick={() => { setSelected(region.id); setFocus({ id: region.id, nonce: Math.random() }); }}
          style={{ font: 'inherit', color: 'inherit', border: 0, background: region.id === hovered ? 'rgba(143, 153, 168, 0.3)' : 'none', fontWeight: region.id === selected ? 700 : 400 }}
        >#{region.id} {region.label ?? 'No label'} {region.start !== undefined ? `${region.start}–${region.end}` : 'whole file'} {region.w ? `${region.w}×${region.h} at (${region.x}, ${region.y})` : ''}</button>
      </li>)}
    </ul>
    <div>
      {!readOnly && <label><input type="checkbox" checked={drawing} onChange={event => setDrawing(event.target.checked)}/> Draw</label>}
      <pre aria-label="Calls" style={{ margin: 0 }}>{log.join('\n')}</pre>
    </div>
  </div>;
  return [props, around];
};
