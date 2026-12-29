// The analysis panel on the image's own values: what the sensor is (its CFA, bit depth, black level, and where we
// know them from), and the statistics, profiles and histograms of its channels: R, Gr, Gb, B, or their sub-pixels.
import { useState } from 'react';

import { BLOCKS, CFA_PATTERNS, blockName, cellAt, cellNames, describeCfa, normalizeCfa } from './cfa';
import { Button, Popover, Segmented, Select, Spinner } from './ui';

// --- Where we know things from ---

const SOURCES = {
  user: { label: 'yours', title: 'You set it' },
  metadata: { label: 'metadata', title: "From the image's metadata" },
  pixels: { label: 'guessed', title: 'Guessed from the pixels' },
  mode: { label: 'type', title: "From the type of the image's values" },
  values: { label: 'values', title: 'From the values' },
  default: { label: 'default', title: "Unknown: a default, set it if it's wrong" },
};
const SourceTag = ({ source, detail }) => source ? <span className={`qiv-source qiv-source-${source}`} title={`${SOURCES[source]?.title ?? source}${detail ? `: ${detail}` : ''}`}>{SOURCES[source]?.label ?? source}</span> : null;

// --- The CFA, drawn ---

export const FILLS = { R: '#ef6b6f', Gr: '#46b97f', Gb: '#2fb7a5', B: '#5b7ff0' };

// The CFA's period from the file's first pixel: cells in their colors, labelled, sub-pixels numbered. With `levels`,
// the brighter sub-pixels (e.g. long exposures) are marked.
export const CfaDiagram = ({ cfa, grouping = 'cfa', levels = null, size = 96, labels = true }) => {
  const { block } = cfa;
  const period = 2 * block;
  const s = Math.max(4, Math.min(24, Math.floor(size / period)));
  const names = cellNames(cfa.pattern);
  const bright = new Set(levels?.bright ?? []);
  const pixels = [];
  for (let py = 0; py < period; py++)
    for (let px = 0; px < period; px++) {
      const name = names[cellAt(cfa, px, py)];
      const sub = ((py + cfa.offset.y) % block) * block + ((px + cfa.offset.x) % block);
      pixels.push({ px, py, name, sub, dim: bright.size > 0 && !bright.has(sub) });
    }
  const width = period * s;
  // the cells' edges
  const edges = [];
  for (let k = 0; k <= period; k++) {
    if ((k + cfa.offset.x) % block === 0) edges.push(`M${k * s} 0V${width}`);
    if ((k + cfa.offset.y) % block === 0) edges.push(`M0 ${k * s}H${width}`);
  }
  // a label per cell, at its center (cells cut by the period's edge are labelled where they're largest)
  const cell_labels = [];
  if (labels) {
    for (let cy = 0; cy < 2; cy++)
      for (let cx = 0; cx < 2; cx++) {
        const x0 = cx * block - cfa.offset.x;
        const y0 = cy * block - cfa.offset.y;
        const visible = ([start]) => [Math.max(0, start), Math.min(period, start + block)];
        const [vx0, vx1] = visible([x0 < 0 ? x0 + period : x0]);
        const [vy0, vy1] = visible([y0 < 0 ? y0 + period : y0]);
        const name = names[cellAt(cfa, Math.max(0, x0 < 0 ? x0 + period : x0), Math.max(0, y0 < 0 ? y0 + period : y0))];
        cell_labels.push({ key: `${cx}${cy}`, name, x: (vx0 + vx1) / 2 * s, y: (vy0 + vy1) / 2 * s, room: Math.min(vx1 - vx0, vy1 - vy0) * s });
      }
  }
  const numbered = grouping === 'sub' && block > 1 && s >= 13;
  return <svg className="qiv-cfa" width={width + 2} height={width + 2} viewBox={`-1 -1 ${width + 2} ${width + 2}`} role="img" aria-label={`${describeCfa(cfa)}, from the file's first pixel`}>
    {pixels.map(({ px, py, name, dim }) => <rect key={`${px},${py}`} x={px * s} y={py * s} width={s} height={s} fill={FILLS[name]} opacity={dim ? 0.55 : 1} />)}
    {s >= 6 && <path d={Array.from({ length: period + 1 }, (_, k) => `M${k * s} 0V${width}M0 ${k * s}H${width}`).join('')} className="qiv-cfa-grid" />}
    <path d={edges.join('')} className="qiv-cfa-edges" />
    {numbered && pixels.map(({ px, py, sub, dim }) => <text key={`n${px},${py}`} x={px * s + s / 2} y={py * s + s / 2} className="qiv-cfa-sub" opacity={dim ? 0.7 : 1}>{sub + 1}</text>)}
    {!numbered && cell_labels.filter(l => l.room >= 11).map(l => <text key={l.key} x={l.x} y={l.y} className="qiv-cfa-label" style={{ fontSize: Math.min(15, Math.max(8, l.room * 0.42)) }}>{l.name}</text>)}
    {bright.size > 0 && pixels.filter(p => !p.dim).map(({ px, py }) => <circle key={`b${px},${py}`} cx={px * s + s - 3.5} cy={py * s + 3.5} r={1.8} className="qiv-cfa-bright" />)}
    {/* the file's first pixel */}
    <path d={`M0 0h${Math.min(7, s)}L0 ${Math.min(7, s)}z`} className="qiv-cfa-origin" />
  </svg>;
};

// A pattern, as a 2x2 square, for its button
const PatternIcon = ({ pattern }) => {
  const names = cellNames(pattern);
  return <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
    {names.map((name, cell) => <rect key={cell} x={(cell % 2) * 11} y={Math.floor(cell / 2) * 11} width="11" height="11" fill={FILLS[name]} />)}
    <path d="M11 0V22M0 11H22" className="qiv-cfa-edges" />
  </svg>;
};

const swapRedBlue = pattern => [...pattern].map(c => c === 'R' ? 'B' : c === 'B' ? 'R' : c).join('');

// --- Setting the sensor ---

const KINDS = [
  { value: 'auto', label: 'Automatic', title: 'From the metadata, else the pixels' },
  { value: 'mosaic', label: 'Mosaic', title: 'One channel per pixel, through a color filter array (raw)' },
  { value: 'mono', label: 'One channel', title: 'No color filter array: monochrome, or a single channel' },
];

const NumberField = ({ label, value, placeholder, onChange, min = 0, max, step = 1, title, width = 64, name }) => {
  const [draft, setDraft] = useState(null);
  const shown = draft ?? (value ?? '');
  const commit = text => {
    setDraft(null);
    if (text === '' || text === null) return onChange(null);
    const number = Number(text);
    if (Number.isFinite(number)) onChange(Math.max(min, max !== undefined ? Math.min(max, number) : number));
  };
  return <label className="qiv-number" title={title}>
    <span>{label}</span>
    <input
      type="number"
      aria-label={name ?? label}
      value={shown}
      placeholder={placeholder}
      min={min}
      max={max}
      step={step}
      style={{ width }}
      onChange={event => setDraft(event.target.value)}
      onBlur={event => commit(event.target.value)}
      onKeyDown={event => {
        event.stopPropagation();
        if (event.key === 'Enter') commit(event.currentTarget.value);
        if (event.key === 'Escape') setDraft(null);
      }}
    />
  </label>;
};

// Where the CFA was guessed: the patch at the center of the view, when users asked (or the analysis started)
const patchText = patch => `x ${patch.x}–${patch.x + patch.w - 1}, y ${patch.y}–${patch.y + patch.h - 1}`;

// What the pixels say, in the editor: the guess, where it's from, and whether it's used
const GuessResult = ({ sensor, busy }) => {
  const { guess, patch, sources } = sensor;
  if (busy) return <span className="qiv-guess-result"><Spinner size={12} label="Guessing" /> <span className="qiv-muted">Reading the pixels at the center of the view…</span></span>;
  if (!guess || !patch) return <span className="qiv-muted">Not guessed</span>;
  const used = sensor.kind === 'mosaic' && sources.cfa === 'pixels';
  return <span className="qiv-guess-result">
    {guess.mosaic ? <>
      <CfaDiagram cfa={guess.cfa} size={24} labels={false} />
      <strong>{describeCfa(guess.cfa)}</strong>
      {!guess.exact && <span className="qiv-muted">{confidenceText[guess.confidence]}</span>}
    </> : <span>No clear mosaic{guess.repeating ? ` (a pattern repeats every ${2 * guess.repeating} pixels)` : ''}</span>}
    <span className="qiv-muted">· {patchText(patch)}</span>
    {guess.mosaic && <span className={used ? 'qiv-source qiv-source-pixels' : 'qiv-muted'}>{used ? 'in use' : 'not used'}</span>}
  </span>;
};

const SensorEditor = ({ analysis, setting, onChange, onGuessAgain, busy = false }) => {
  const { sensor } = analysis;
  const change = patch => onChange({ ...setting, ...patch });
  // the pixels' guess, from the center of the view now: it wins over the metadata until users go back to automatic
  const guessFromView = () => {
    onGuessAgain();
    onChange({ grouping: setting.grouping, blackLevel: setting.blackLevel, cfaFrom: 'pixels' });
  };
  const cfa = sensor.cfa ?? normalizeCfa({ pattern: 'GRBG', block: 1 });
  const rgb = sensor.kind === 'rgb';
  const metadata_black = sensor.meta?.blackLevel;
  return <div className="qiv-sensor-editor">
    <div className="qiv-panel-title">The sensor</div>
    {rgb ? <div className="qiv-hint">The image has color values (RGB): no color filter array to set.</div> : <>
      <div className="qiv-field">
        <span className="qiv-field-label">Values</span>
        <Segmented label="What the values are" options={KINDS} value={setting.kind} onChange={kind => change({ kind })} />
      </div>
      {sensor.kind === 'mosaic' && <>
        <div className="qiv-field">
          <span className="qiv-field-label">Pattern</span>
          <span className="qiv-patterns" role="radiogroup" aria-label="Pattern">
            {CFA_PATTERNS.map(pattern => <button
              key={pattern}
              type="button"
              role="radio"
              aria-checked={cfa.pattern === pattern}
              className={`qiv-pattern ${cfa.pattern === pattern ? 'qiv-active' : ''}`}
              title={`${pattern}: ${cellNames(pattern).join(' ')} from the top left cell`}
              onClick={() => change({ pattern, block: cfa.block, offset: cfa.offset })}
            >
              <PatternIcon pattern={pattern} />
              <span>{pattern}</span>
            </button>)}
          </span>
          <Button icon="exchange" text="Swap R and B" className="qiv-small" title="Red and blue can't be told apart from a single channel: swap them" onClick={() => change({ pattern: swapRedBlue(cfa.pattern), block: cfa.block, offset: cfa.offset })} />
        </div>
        <div className="qiv-field">
          <span className="qiv-field-label">Cells</span>
          <Segmented
            label="Cell size"
            options={BLOCKS.slice(0, 4).map(block => ({ value: String(block), label: `${block}×${block}`, title: blockName(block) }))}
            value={cfa.block <= 4 ? String(cfa.block) : ''}
            onChange={value => change({ block: Number(value), pattern: cfa.pattern, offset: { x: 0, y: 0 } })}
          />
          <Select
            label="Larger cells"
            value={cfa.block > 4 ? String(cfa.block) : ''}
            options={[{ value: '', label: 'Larger…' }, ...BLOCKS.slice(4).map(block => ({ value: String(block), label: `${block}×${block}` }))]}
            onChange={value => value && change({ block: Number(value), pattern: cfa.pattern, offset: { x: 0, y: 0 } })}
          />
          <span className="qiv-muted">{blockName(cfa.block)}</span>
        </div>
        {cfa.block > 1 && <div className="qiv-field">
          <span className="qiv-field-label">Offset</span>
          <NumberField label="x" value={cfa.offset.x} min={0} max={cfa.block - 1} width={48} title="Where the cells start: the column of the file's first pixel in its cell" onChange={x => change({ offset: { x: x ?? 0, y: cfa.offset.y }, pattern: cfa.pattern, block: cfa.block })} />
          <NumberField label="y" value={cfa.offset.y} min={0} max={cfa.block - 1} width={48} title="Where the cells start: the row of the file's first pixel in its cell" onChange={y => change({ offset: { x: cfa.offset.x, y: y ?? 0 }, pattern: cfa.pattern, block: cfa.block })} />
          <span className="qiv-muted">of the file's first pixel in its cell</span>
        </div>}
      </>}
    </>}
    <div className="qiv-field">
      <span className="qiv-field-label">Black level</span>
      <NumberField
        label=""
        name="Black level"
        value={setting.blackLevel}
        placeholder={metadata_black ? String(metadata_black) : 'none'}
        width={88}
        step="any"
        title="The value of black: the statistics subtract it (signal, SNR, ratios) and count the values at or under it"
        onChange={blackLevel => change({ blackLevel })}
      />
      <span className="qiv-muted">{setting.blackLevel !== null ? 'yours' : metadata_black ? 'from the metadata' : 'unknown: the statistics use 0'}</span>
    </div>
    {!rgb && <div className="qiv-field">
      <span className="qiv-field-label">The pixels</span>
      <GuessResult sensor={sensor} busy={busy} />
    </div>}
    <div className="qiv-sensor-editor-actions">
      {!rgb && <Button
        icon="refresh"
        text="Guess from the view"
        className="qiv-small"
        title="Guess the CFA from the 256×256 pixels at the center of the view, and use it, also over the metadata: zoom on a detailed, not saturated area first"
        onClick={guessFromView}
      />}
      <Button icon="reset" text="Back to automatic" className="qiv-small" title="Forget what you set: the metadata, else the pixels" onClick={() => onChange({ grouping: setting.grouping })} />
    </div>
    <div className="qiv-hint">It applies to both images{analysis.remembered ? `, and is remembered ${analysis.remembered}` : ''}.</div>
  </div>;
};

// --- The sensor's card ---

const confidenceText = { high: 'confident', medium: 'fairly confident', low: 'not sure' };

const GuessScores = ({ guess }) => {
  if (!guess?.scores?.length) return null;
  const max = Math.max(...guess.scores.map(s => s.score), 1e-9);
  const chosen = guess.mosaic ? guess.cfa.block : null;
  return <div className="qiv-guess-scores" aria-label="How much each cell size explains the pattern of the pixels">
    {guess.scores.map(({ block, score }) => <span key={block} className={`qiv-guess-score ${block === chosen ? 'qiv-active' : ''}`} title={`Cells of ${block}×${block} (${blockName(block)}): explain ${(100 * score).toFixed(1)}% of the variations`}>
      <i style={{ height: `${Math.max(2, 100 * score / max)}%` }} />
      <span>{block}</span>
    </span>)}
  </div>;
};

const MetadataFields = ({ meta }) => {
  const fields = Object.entries(meta?.fields ?? {});
  if (!fields.length) return null;
  return <table className="qiv-meta-fields">
    <tbody>{fields.map(([name, value]) => <tr key={name}><td className="qiv-mono">{name}</td><td className="qiv-mono">{JSON.stringify(value)}</td></tr>)}</tbody>
  </table>;
};

export const SENSOR_TITLE = 'Set the CFA, cell size, offset and black level';
// unfolded: its settings are next to it, not behind a button
export const SensorCard = ({ state, setting, onSettingChange, names, comparing, remembered = null, unfolded = false }) => {
  const analysis = state.results?.a;
  if (!analysis) return <div className="qiv-sensor qiv-sensor-empty">
    {state.status === 'error' ? <span className="qiv-danger-text">{state.error}</span> : <><Spinner size={12} label="Reading the image's values" /> <span className="qiv-muted">Reading the image's values…</span></>}
  </div>;
  const { sensor } = analysis;
  const { guess, meta, check, levels, cfa, kind, sources } = sensor;
  const other = comparing ? state.results?.b?.sensor : null;
  const differs = other && (other.kind !== kind || describeCfa(other.cfa ?? { pattern: '', block: 0 }) !== describeCfa(cfa ?? { pattern: '', block: 0 }));
  const meta_source = meta?.source;
  // what the other image's metadata knows, and we only guessed: the same sensor, likely
  const adopt_cfa = other?.sources.cfa === 'metadata' && kind === 'mosaic' && sources.cfa === 'pixels' && other.kind === 'mosaic' && describeCfa(other.cfa) !== describeCfa(cfa);
  const adopt_black = other?.sources.black === 'metadata' && sensor.black === null;
  const adopt = adopt_cfa || adopt_black ? () => onSettingChange({
    ...setting,
    ...(adopt_cfa ? { pattern: other.cfa.pattern, block: other.cfa.block, offset: other.cfa.offset } : {}),
    ...(adopt_black ? { blackLevel: other.black } : {}),
  }) : null;
  const editor = <SensorEditor analysis={{ ...analysis, remembered }} setting={setting} onChange={onSettingChange} onGuessAgain={state.guessAgain} busy={state.status === 'loading'} />;
  const title = kind === 'mosaic' ? describeCfa(cfa) : kind === 'rgb' ? 'Color values (RGB)' : 'One channel';
  const card = <div className="qiv-sensor-wrap">
    <div className="qiv-sensor">
      {kind === 'mosaic' ? <CfaDiagram cfa={cfa} grouping={setting.grouping} levels={levels} size={84} />
        : <span className={`qiv-sensor-swatch qiv-sensor-swatch-${kind}`} aria-hidden="true" />}
      <div className="qiv-sensor-main">
        <div className="qiv-sensor-title">
          <strong>{title}</strong>
          <SourceTag source={kind === 'mosaic' ? sources.cfa : sources.kind} detail={(kind === 'mosaic' ? sources.cfa : sources.kind) === 'metadata' ? meta_source : undefined} />
          {check && <span className={`qiv-check ${check.agree === true ? 'qiv-check-ok' : check.agree === false ? 'qiv-check-warn' : ''}`}>{check.agree === true ? '✓ ' : check.agree === false ? '⚠ ' : ''}{check.text}</span>}
        </div>
        <div className="qiv-sensor-facts">
          <span>{sensor.bits ? `${sensor.bits}-bit` : 'Bit depth unknown'}{sensor.mode ? <span className="qiv-muted"> ({sensor.mode})</span> : null} <SourceTag source={sources.bits} detail={sources.bits === 'metadata' ? meta_source : sources.bits === 'pixels' ? `the largest value near the center of the view, ${sensor.max}, fits in ${sensor.bits} bits` : undefined} /></span>
          {sensor.white !== null && <span>white <span className="qiv-mono">{sensor.white}</span></span>}
          <span>black <span className="qiv-mono">{sensor.black ?? '–'}</span> {sensor.black !== null ? <SourceTag source={sources.black} detail={sources.black === 'metadata' ? meta_source : undefined} /> : <span className="qiv-muted">(unknown: set it)</span>}</span>
          {meta?.crop && <span className="qiv-muted" title={`The file was cut from a ${meta.crop.fullWidth}×${meta.crop.fullHeight} image, at (${meta.crop.x}, ${meta.crop.y}). The pattern is the file's.`}>crop of {meta.crop.fullWidth}×{meta.crop.fullHeight} at ({meta.crop.x}, {meta.crop.y})</span>}
        </div>
        <div className="qiv-sensor-notes">
          {kind === 'mosaic' && sources.cfa === 'pixels' && guess && (guess.exact
            ? <span key={`guess ${guess.id}`} className="qiv-flash">Read from the colors of the pixels at {patchText(sensor.patch)}: each has one channel.</span>
            : <span key={`guess ${guess.id}`} className="qiv-flash">Guessed from the {sensor.patch.w}×{sensor.patch.h} pixels at {patchText(sensor.patch)} ({confidenceText[guess.confidence]}){setting.cfaFrom === 'pixels' ? ', as you asked' : ''}. Red and blue can't be told apart from one channel: <button type="button" className="qiv-link" onClick={() => onSettingChange({ ...setting, pattern: swapRedBlue(cfa.pattern), block: cfa.block, offset: cfa.offset })}>swap them</button> if they're the other way.</span>)}
          {check?.metadata && <span>The metadata says {describeCfa(check.metadata)}: <button type="button" className="qiv-link" onClick={() => onSettingChange({ grouping: setting.grouping, blackLevel: setting.blackLevel })}>use it</button>.</span>}
          {sensor.guessFailed && <span key={`failed ${guess?.id}`} className="qiv-flash qiv-warning-text">No clear mosaic in the pixels at {patchText(sensor.patch)}, so {sources.cfa === 'metadata' ? "the metadata's CFA stays" : sources.cfa === 'user' ? 'yours stays' : 'nothing changed'}: zoom on a detailed, not saturated area, and guess from the view again.</span>}
          {kind === 'mosaic' && sources.cfa === 'default' && <span>No mosaic found in the pixels here, and no metadata: set the pattern.</span>}
          {kind === 'mono' && sources.kind === 'pixels' && <span>{guess?.repeating ? `A pattern repeats every ${2 * guess.repeating} pixels, but not like a color filter array.` : 'No color filter array found in the pixels'}: set one if it's a raw image.</span>}
          {levels?.bright?.length > 0 && <span className="qiv-levels-note">Sub-pixels {levels.bright.map(s => s + 1).join(', ')} are ×{levels.ratio.toFixed(1)} brighter than the others: other exposures (long, short)? Group by sub-pixels to compare them.</span>}
          {other && <span className="qiv-sensor-other">
            <span className={differs ? 'qiv-warning-text' : ''}>{names.b}: {other.kind === 'mosaic' ? describeCfa(other.cfa) : other.kind === 'rgb' ? 'color values' : 'one channel'}</span>
            <SourceTag source={other.kind === 'mosaic' ? other.sources.cfa : other.sources.kind} detail={other.meta?.source} />
            {other.bits && <span>· {other.bits}-bit <SourceTag source={other.sources.bits} detail={other.meta?.source} /></span>}
            <span>· black {other.black ?? '–'} {other.black !== null && <SourceTag source={other.sources.black} detail={other.meta?.source} />}</span>
            {other.check?.agree === false && <span className="qiv-check qiv-check-warn">⚠ {other.check.text}</span>}
            {differs && !adopt && <span className="qiv-muted">: analyzed as such</span>}
            {adopt && <button type="button" className="qiv-link" onClick={adopt}>use its {[adopt_cfa && other.cfa.pattern, adopt_black && `black level ${other.black}`].filter(Boolean).join(' and ')}</button>}
          </span>}
        </div>
      </div>
      {!unfolded && <Popover align="end" button={props => <Button {...props} icon="properties" text="Sensor" title={SENSOR_TITLE} />}>
        {() => editor}
      </Popover>}
    </div>
    {(guess?.scores?.length > 0 || meta?.fields) && <details className="qiv-sensor-details">
      <summary>How we know</summary>
      <div className="qiv-sensor-details-body">
        {guess?.scores?.length > 0 && <div>
          <div className="qiv-detail-title">The pixels</div>
          <GuessScores guess={guess} />
          <div className="qiv-hint">How much of the pattern of the pixels each cell size explains, once the scene is removed (the mean over a period has all colors). Multiples of the right size explain it too: we take the smallest. The greens are the diagonal whose cells are most alike, period by period: both see the green of the scene.</div>
        </div>}
        {meta?.fields && <div>
          <div className="qiv-detail-title">The metadata{meta_source ? <span className="qiv-muted"> ({meta_source})</span> : null}</div>
          <MetadataFields meta={meta} />
        </div>}
      </div>
    </details>}
  </div>;
  return unfolded ? <div className="qiv-sensor-box">{editor}{card}</div> : card;
};
