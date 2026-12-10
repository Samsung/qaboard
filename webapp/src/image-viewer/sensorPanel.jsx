// The analysis panel on the image's own values: what the sensor is (its CFA, bit depth, black level, and where we
// know them from), and the statistics, profiles and histograms of its channels: R, Gr, Gb, B, or their sub-pixels.
import { useEffect, useEffectEvent, useRef, useState } from 'react';

import { BLOCKS, CFA_PATTERNS, CHANNEL_COLORS as CFA_COLORS, GROUPINGS, blockName, cellAt, cellNames, channelRatios, describeCfa, normalizeCfa } from './cfa';
import { dragRange, rangeDrag } from './histogram';
import { analyzeImage, binsToRange, forgetGuess, rangeToBins } from './imageAnalysis';
import { niceTicks } from './analysis';
import { isLight, ScaleToggles } from './panels';
import { axisOf, binOf, logTicks } from './histogramScale';
import { MARGIN, ProfilePlot } from './profilePlot';
import { imageKey } from './sources';
import { Button, Popover, Segmented, Select, Spinner } from './ui';

// --- Reading and analyzing the view ---

const roundRegion = region => region && {
  x: Math.max(0, Math.floor(region.x)),
  y: Math.max(0, Math.floor(region.y)),
  w: Math.max(1, Math.round(region.w)),
  h: Math.max(1, Math.round(region.h)),
};
const sameRegion = (a, b) => !!a && !!b && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;

// The region in view, once it stopped moving for `still` ms. The viewers can draw on every frame without moving, e.g.
// while tiles load or fail: waiting for the draws to stop could wait forever.
export const watchStillRegion = (controller, onRegion, { still = 400, every = 100 } = {}) => {
  let seen;
  let check = null;
  let timer = null;
  const update = () => {
    if (check !== null) return;
    check = setTimeout(() => {
      check = null;
      const next = roundRegion(controller.visibleRegion());
      if (seen !== undefined && (seen === next || sameRegion(seen, next))) return;
      seen = next;
      clearTimeout(timer);
      timer = setTimeout(() => onRegion(next), still);
    }, every);
  };
  update();
  const stop = controller.onDraw(update);
  return () => {
    stop();
    clearTimeout(check);
    clearTimeout(timer);
  };
};

// The analysis of the images' values over the view, once it stops moving: { status, progress, results: { a, b }, error }
export const useImageAnalysis = ({ controller, images, comparing, sizes, getPixels, getImageAnalysis, setting, active }) => {
  const [region, setRegion] = useState(null);
  useEffect(() => {
    if (!active) return;
    return watchStillRegion(controller, next => setRegion(previous => sameRegion(previous, next) ? previous : next));
  }, [controller, active]);

  const [state, setState] = useState({ status: 'idle' });
  const [version, setVersion] = useState(0);
  const key_a = images.a ? imageKey(images.a) : '';
  const key_b = comparing && images.b ? imageKey(images.b) : '';
  const key = JSON.stringify([region, setting, key_a, key_b, version]);
  const run = useEffectEvent(signal => {
    const names = comparing && images.b ? ['a', 'b'] : ['a'];
    const progress = Object.fromEntries(names.map(name => [name, [0, 1]]));
    setState(previous => ({ ...previous, status: 'loading', progress: 0 }));
    // the other image's region: the same place, in its own pixels
    const regionOf = name => {
      if (name === 'a' || !sizes.a?.width || !sizes[name]?.width) return region;
      const sx = sizes[name].width / sizes.a.width;
      const sy = sizes[name].height / sizes.a.height;
      return roundRegion({ x: region.x * sx, y: region.y * sy, w: region.w * sx, h: region.h * sy });
    };
    Promise.all(names.map(name => analyzeImage(getPixels, images[name], regionOf(name), sizes[name], setting, {
      signal,
      getImageAnalysis,
      onProgress: (done, total) => {
        progress[name] = [done, total];
        const [d, t] = Object.values(progress).reduce(([d, t], [a, b]) => [d + a, t + b], [0, 0]);
        setState(previous => ({ ...previous, progress: d / t }));
      },
    }))).then(results => {
      if (signal.aborted) return;
      setState({ status: 'ready', results: { a: results[0], b: results[1] ?? null } });
    }, error => {
      if (signal.aborted || error?.name === 'AbortError') return;
      setState({ status: 'error', error: error?.message ?? String(error) });
    });
  });
  // `key` says what to analyze
  const ready = active && !!region && !!getPixels && !!images.a;
  useEffect(() => {
    if (!ready) return;
    const abort = new AbortController();
    // oxlint-disable-next-line react/set-state-in-effect -- it starts the analysis, which says how it goes
    run(abort.signal);
    return () => abort.abort();
  }, [ready, key]);
  const guessAgain = () => {
    forgetGuess(images.a);
    if (images.b) forgetGuess(images.b);
    setVersion(v => v + 1);
  };
  return { ...state, guessAgain, region };
};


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

const formatInteger = n => Math.round(n).toLocaleString('en-US');


// --- The CFA, drawn ---

const FILLS = { R: '#ef6b6f', Gr: '#46b97f', Gb: '#2fb7a5', B: '#5b7ff0' };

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

export const SensorCard = ({ state, setting, onSettingChange, names, comparing, remembered = null }) => {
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
  const title = kind === 'mosaic' ? describeCfa(cfa) : kind === 'rgb' ? 'Color values (RGB)' : 'One channel';
  return <div className="qiv-sensor-wrap">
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
      <Popover align="end" button={props => <Button {...props} icon="properties" text="Sensor" title="Set the CFA, cell size, offset and black level" />}>
        {() => <SensorEditor analysis={{ ...analysis, remembered }} setting={setting} onChange={onSettingChange} onGuessAgain={state.guessAgain} busy={state.status === 'loading'} />}
      </Popover>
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
};


// --- Values ---

// Values as the image has them: integers as integers, floats with a few digits
const formatValue = (value, integers, digits = 2) => {
  if (value === null || value === undefined || Number.isNaN(value)) return '–';
  if (value === Infinity) return '∞';
  if (integers && Number.isInteger(value)) return String(value);
  const abs = Math.abs(value);
  if (!integers && abs !== 0 && (abs < 0.01 || abs >= 1e6)) return value.toExponential(2);
  return value.toFixed(integers ? digits : abs < 10 ? 4 : 2);
};
const formatShare = share => {
  if (share === null || share === undefined) return '–';
  if (share === 0) return '0%';
  const percent = 100 * share;
  if (percent < 0.01) return '<0.01%';
  return `${percent < 10 ? percent.toFixed(2) : percent.toFixed(1)}%`;
};

const IMAGE_STATS = [
  { key: 'mean', label: 'Mean', title: 'Average value', digits: 2 },
  { key: 'signal', label: '− black', title: 'The mean without the black level: the signal', digits: 2, needs: 'black' },
  { key: 'std', label: 'Std dev', title: 'Standard deviation: noise, on a flat area', digits: 2 },
  { key: 'snr', label: 'SNR', title: 'Signal to noise ratio: 20·log10((mean − black) / std dev), in dB. Meaningful on flat areas', snr: true },
  { key: 'min', label: 'Min', digits: 0 },
  { key: 'p1', label: 'P1', title: '1st percentile', digits: 0 },
  { key: 'median', label: 'Median', digits: 0 },
  { key: 'p99', label: 'P99', title: '99th percentile', digits: 0 },
  { key: 'max', label: 'Max', digits: 0 },
  { key: 'low', label: '≤ black', title: 'The share of values at or under the black level', share: true, needs: 'black' },
  { key: 'high', label: '≥ white', title: 'Saturated: the share of values at or over the white level', share: true, needs: 'white' },
];

const statCell = (stat, value, integers) => {
  if (stat.share) return formatShare(value);
  if (stat.snr) return value === null || value === undefined ? '–' : value === Infinity ? '∞' : `${value.toFixed(1)} dB`;
  return formatValue(value, integers, stat.digits);
};
const deltaCell = (stat, a, b, integers) => {
  if (a === null || b === null || a === undefined || b === undefined || !Number.isFinite(a) || !Number.isFinite(b)) return '–';
  const delta = stat.share ? 100 * (a - b) : a - b;
  if (delta === 0) return '0';
  const text = stat.share ? `${Math.abs(delta).toFixed(2)} pt` : stat.snr ? `${Math.abs(delta).toFixed(1)} dB` : formatValue(Math.abs(delta), integers, stat.digits);
  return `${delta > 0 ? '+' : '−'}${text}`;
};

const tsv = rows => [
  ['Channel', 'Image', ...IMAGE_STATS.map(s => s.label)].join('\t'),
  ...rows.map(({ channel, image, stats }) => [channel, image, ...IMAGE_STATS.map(s => {
    const v = stats?.[s.key];
    if (v === null || v === undefined) return '';
    if (v === Infinity) return 'inf';
    return s.share ? `${(100 * v).toFixed(4)}%` : Number(v.toFixed(4));
  })].join('\t')),
].join('\n');

// The sub-pixels of each color, as their cells: the mean of each, relative to the cell's
const SubPixelMaps = ({ analysis }) => {
  const { channels, stats, sensor } = analysis;
  const block = sensor.cfa?.block ?? 1;
  if (block < 2) return null;
  return <div className="qiv-subpixel-maps">
    {['R', 'Gr', 'Gb', 'B'].map(cell => {
      const subs = channels.map((channel, i) => ({ channel, stats: stats[i] })).filter(({ channel }) => channel.cell === cell);
      const signals = subs.map(({ stats }) => stats?.signal ?? NaN);
      const mean = signals.reduce((a, b) => a + b, 0) / signals.length;
      const s = Math.max(16, Math.min(44, Math.floor(176 / block)));
      return <figure key={cell} className="qiv-subpixel-map">
        <svg width={block * s} height={block * s} role="img" aria-label={`The ${cell} sub-pixels: their means`}>
          {subs.map(({ channel, stats }, i) => {
            const level = mean > 0 ? signals[i] / mean : 1;
            return <g key={channel.key}>
              <rect x={channel.sub.x * s} y={channel.sub.y * s} width={s} height={s} fill={FILLS[cell]} opacity={Math.max(0.2, Math.min(1, 0.6 * level))} />
              <title>{`${channel.name}: mean ${formatValue(stats?.mean, analysis.integers)}, ×${level.toFixed(2)} the ${cell} cell's`}</title>
              {s >= 30 && <text x={channel.sub.x * s + s / 2} y={channel.sub.y * s + s / 2} className="qiv-cfa-sub qiv-subpixel-level">{level.toFixed(2)}</text>}
            </g>;
          })}
          <rect x="0.5" y="0.5" width={block * s - 1} height={block * s - 1} className="qiv-subpixel-frame" />
        </svg>
        <figcaption>{cell}</figcaption>
      </figure>;
    })}
    <span className="qiv-hint">Each sub-pixel's mean over its cell's (without the black level): 1 when they're alike.</span>
  </div>;
};

const Ratios = ({ analysis, name }) => {
  const ratios = channelRatios(analysis.channels, analysis.stats);
  if (!ratios.length) return null;
  return <span className="qiv-ratios">
    {name && <span className="qiv-muted">{name}</span>}
    {ratios.map(r => <span key={r.key} className="qiv-ratio" title={r.title}><span className="qiv-muted">{r.key}</span> <span className="qiv-mono">{r.value.toFixed(3)}</span></span>)}
  </span>;
};

const ImageStats = ({ state, names, comparing, shown }) => {
  const { a, b } = state.results;
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  const integers = a.integers && (!b || b.integers);
  const has = { black: a.sensor.black !== null || b?.sensor.black != null, white: a.sensor.white !== null || b?.sensor.white != null };
  const columns = IMAGE_STATS.filter(stat => !stat.needs || has[stat.needs]);
  const both = comparing && b && b.channels.map(c => c.key).join() === a.channels.map(c => c.key).join();
  const rows = [];
  a.channels.forEach((channel, i) => {
    if (!shown(channel)) return;
    rows.push({ channel, image: names.a, stats: a.stats[i], first: true });
    if (both) {
      rows.push({ channel, image: names.b, stats: b.stats[i] });
      rows.push({ channel, image: 'Δ', delta: [a.stats[i], b.stats[i]] });
    }
  });
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(tsv(rows.filter(r => !r.delta).map(r => ({ channel: r.channel.name, image: r.image, stats: r.stats }))));
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return <div className="qiv-stats">
    <div className="qiv-image-stats-top">
      <Ratios analysis={a} name={both ? names.a : null} />
      {both && <Ratios analysis={b} name={names.b} />}
    </div>
    {a.grouping === 'sub' && <SubPixelMaps analysis={a} />}
    <div className="qiv-stats-scroll">
      <table className="qiv-stats-table">
        <thead>
          <tr>
            <th className="qiv-stats-channel" scope="col">Channel</th>
            {both && <th scope="col" className="qiv-stats-image">Image</th>}
            {columns.map(stat => <th key={stat.key} scope="col" title={stat.title}>{stat.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => <tr key={i} className={`${row.first ? 'qiv-stats-group' : ''} ${row.delta ? 'qiv-stats-delta' : ''}`}>
            {row.first && <th scope="row" rowSpan={both ? 3 : 1} className="qiv-stats-channel">
              <span className="qiv-histogram-channel-name" style={{ color: row.channel.color ?? undefined }}>{row.channel.name}</span>
              {row.first && row.stats && <span className="qiv-muted qiv-stats-count" title="Pixels counted">{formatInteger(row.stats.count)}</span>}
            </th>}
            {both && <td className="qiv-stats-image" title={row.delta ? `${names.a} − ${names.b}` : undefined}>{row.image}</td>}
            {columns.map(stat => <td key={stat.key} className="qiv-mono">
              {row.delta ? deltaCell(stat, row.delta[0]?.[stat.key], row.delta[1]?.[stat.key], integers) : statCell(stat, row.stats?.[stat.key], integers)}
            </td>)}
          </tr>)}
        </tbody>
      </table>
    </div>
    <div className="qiv-histogram-footer">
      <PlanNote analysis={a} />
      <span className="qiv-stats-actions">
        <Button icon={copied ? 'tick' : 'clipboard'} text={copied ? 'Copied' : 'Copy'} className="qiv-small" title="Copy the table, to paste in a spreadsheet (tab-separated values)" onClick={copy} />
      </span>
    </div>
  </div>;
};

// What was read: all the view, or strips across it
const PlanNote = ({ analysis }) => {
  const { plan } = analysis;
  const { region } = plan;
  return <span className="qiv-muted">
    Image values of the view, <span className="qiv-mono">x {region.x}–{region.x + region.w - 1}, y {region.y}–{region.y + region.h - 1}</span>:{' '}
    {plan.server
      ? <span title="Computed where the image is, over all its pixels in view: nothing is sampled">all {formatInteger(region.w * region.h)} pixels</span>
      : plan.sampled
      ? <span title="Large views are read in strips across them, evenly spaced: full-width strips for the statistics and the columns, full-height strips for the rows. Zoom in to read all the pixels.">sampled, {formatInteger(plan.rows)} of {formatInteger(region.h)} rows and {formatInteger(plan.columns)} of {formatInteger(region.w)} columns</span>
      : <>all {formatInteger(region.w * region.h)} pixels</>}
  </span>;
};

const profile_settings = { band: 'std', scale: 'fit' };
const BANDS = [
  { value: 'std', label: 'Band: ±1 std dev' },
  { value: 'minmax', label: 'Band: min–max' },
  { value: 'none', label: 'No band' },
];

const ImageProfiles = ({ state, comparing, names, shown, marker, onGuideChange }) => {
  const { a, b } = state.results;
  const [settings, setSettings] = useState(() => ({ ...profile_settings }));
  const change = patch => {
    Object.assign(profile_settings, patch);
    setSettings(previous => ({ ...previous, ...patch }));
  };
  useEffect(() => () => onGuideChange(null), [onGuideChange]);
  const both = comparing && b && b.channels.map(c => c.key).join() === a.channels.map(c => c.key).join();
  const series = [{ columns: a.columns, rows: a.rows }, ...(both ? [{ columns: b.columns, rows: b.rows, dashed: true }] : [])];
  const lines = a.channels.map(channel => ({ name: channel.name, color: channel.color, shown: shown(channel) }));
  const { sensor } = a;
  const max = sensor.white ?? a.range[1];
  const references = [
    ...(sensor.black !== null ? [{ value: sensor.black, label: `black ${sensor.black}` }] : []),
    ...(sensor.white !== null ? [{ value: sensor.white, label: `white ${sensor.white}` }] : []),
  ];
  const period = sensor.kind === 'mosaic' ? 2 * sensor.cfa.block : 1;
  const per = period > 1 ? `, by ${period} pixels (a period of the CFA)` : '';
  const digits = a.integers ? 1 : 3;
  return <div className="qiv-profiles">
    <div className="qiv-profiles-settings">
      <Select value={settings.band} options={BANDS} onChange={band => change({ band })} label="Band" title="Around the average: how much the values vary across each column or row" />
      <Select value={settings.scale} options={[{ value: 'fit', label: 'Values: fit' }, { value: 'full', label: `Values: 0–${formatValue(max, a.integers, 0)}` }]} onChange={scale => change({ scale })} label="Values axis" />
    </div>
    <div className="qiv-profiles-plots">
      <ProfilePlot title="Columns" detail={`average of each column${per}`} axis="x" series={series} lines={lines} band={settings.band} scale={settings.scale} max={max} references={references} digits={digits} marker={marker?.x ?? null} onGuideChange={onGuideChange} />
      <ProfilePlot title="Rows" detail={`average of each row${per}`} axis="y" series={series} lines={lines} band={settings.band} scale={settings.scale} max={max} references={references} digits={digits} marker={marker?.y ?? null} onGuideChange={onGuideChange} />
    </div>
    <div className="qiv-histogram-footer">
      <PlanNote analysis={a} />
      {!both && comparing && b && <span className="qiv-muted">{names.b} has other channels: not plotted</span>}
    </div>
  </div>;
};

// The histograms of the channels' values. Each bin is as high as its share of the values per width on the axis (the
// same as its share when bins are as wide; log bins and the histograms of two images, binned differently, compare).
// The highest bin is at the top, but those of the extreme values (often clipped): they'd squash the rest. On a log
// counts axis, LOG_Y_DECADES decades under it. With each, every curve has its own highest bin at the top.
const LOG_Y_DECADES = 5;
const drawHistograms = (element, analyses, shown, { scale, logY, each = false }) => {
  const ratio = window.devicePixelRatio || 1;
  const width = element.clientWidth;
  const height = element.clientHeight;
  element.width = Math.round(width * ratio);
  element.height = Math.round(height * ratio);
  const context = element.getContext('2d');
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  const plot_width = width - MARGIN.left - MARGIN.right;
  const plot_height = height - MARGIN.top - MARGIN.bottom;
  if (plot_width <= 0 || plot_height <= 0) return;
  const style = getComputedStyle(element);
  const text = style.color;
  const dark = isLight(text);
  const [first] = analyses;
  const axis = histogramAxis(analyses, scale);
  const densities = analyses.map(analysis => {
    const { edges, counts } = histogramOf(analysis, scale);
    const widths = Array.from({ length: edges.length - 1 }, (_, k) => Math.max(1e-12, axis.at(edges[k + 1]) - axis.at(edges[k])));
    return counts.map((bins, c) => {
      const total = analysis.stats[c]?.count || 1;
      return Float64Array.from(bins, (n, k) => n / total / widths[k]);
    });
  });
  const highest = density => {
    let m = 0;
    const skip = density.length > 2 ? 1 : 0;
    for (let k = skip; k < density.length - skip; k++) m = Math.max(m, density[k]);
    return m;
  };
  let shared = 0;
  densities.forEach((channels, s) => channels.forEach((density, c) => {
    if (shown(analyses[s].channels[c])) shared = Math.max(shared, highest(density));
  }));
  const height_of = (d, max) => {
    if (!max || !(d > 0)) return 0;
    if (!logY) return Math.min(1, d / max);
    return Math.min(1, Math.max(0, (Math.log10(d / max) + LOG_Y_DECADES) / LOG_Y_DECADES));
  };
  const X = v => MARGIN.left + axis.at(v) * plot_width;
  const Y = u => MARGIN.top + (1 - u) * plot_height;
  const snap = v => Math.round(v * ratio) / ratio + 0.5 / ratio;
  context.font = `10.5px ${style.getPropertyValue('--qiv-mono').trim() || 'monospace'}`;
  context.strokeStyle = style.getPropertyValue('--qiv-border').trim() || 'rgba(128,128,128,0.3)';
  context.fillStyle = text;
  context.globalAlpha = 0.65;
  context.textAlign = 'center';
  context.textBaseline = 'top';
  context.beginPath();
  for (const tick of histogramTicks(axis, first.integers, plot_width)) {
    const x = snap(X(tick));
    context.moveTo(x, MARGIN.top);
    context.lineTo(x, MARGIN.top + plot_height);
    context.fillText(formatTick(tick), Math.min(width - MARGIN.right - 10, Math.max(MARGIN.left + 10, x)), MARGIN.top + plot_height + 5);
  }
  // the decades of a log counts axis
  if (logY)
    for (let k = 1; k < LOG_Y_DECADES; k++) {
      const y = snap(Y(1 - k / LOG_Y_DECADES));
      context.moveTo(MARGIN.left, y);
      context.lineTo(MARGIN.left + plot_width, y);
    }
  context.stroke();
  if (logY) {
    context.textAlign = 'right';
    context.textBaseline = 'middle';
    for (let k = 0; k < LOG_Y_DECADES; k += 2) context.fillText(k ? `10⁻${'⁰¹²³⁴⁵⁶⁷⁸⁹'[k]}` : '1', MARGIN.left - 4, Y(1 - k / LOG_Y_DECADES));
  }
  context.globalAlpha = 1;
  // black and white
  context.setLineDash([3, 3]);
  context.strokeStyle = text;
  context.globalAlpha = 0.55;
  context.textAlign = 'left';
  context.textBaseline = 'top';
  for (const [value, label] of [[first.sensor.black, 'black'], [first.sensor.white, 'white']]) {
    if (value === null || value < axis.lo || value > axis.hi) continue;
    const x = snap(X(value));
    context.beginPath();
    context.moveTo(x, MARGIN.top);
    context.lineTo(x, MARGIN.top + plot_height);
    context.stroke();
    // under the scales' buttons, in the top right corner
    context.fillText(label, Math.min(x + 3, width - MARGIN.right - 30), MARGIN.top + 24);
  }
  context.setLineDash([]);
  context.globalAlpha = 1;
  context.save();
  context.beginPath();
  context.rect(MARGIN.left, MARGIN.top - 2, plot_width, plot_height + 2);
  context.clip();
  analyses.forEach((analysis, s) => {
    const { edges } = histogramOf(analysis, scale);
    densities[s].forEach((density, c) => {
      const channel = analysis.channels[c];
      if (!shown(channel)) return;
      const color = channel.color ?? text;
      const max = each ? highest(density) || shared : shared;
      // steps: each bin as wide as its values
      context.beginPath();
      context.moveTo(X(edges[0]), Y(0));
      for (let k = 0; k < density.length; k++) {
        const y = Y(height_of(density[k], max));
        context.lineTo(X(edges[k]), y);
        context.lineTo(X(edges[k + 1]), y);
      }
      context.lineTo(X(edges[edges.length - 1]), Y(0));
      if (s === 0) {
        context.globalAlpha = dark ? 0.14 : 0.1;
        context.fillStyle = color;
        context.fill();
        context.globalAlpha = 1;
      }
      context.strokeStyle = color;
      context.lineWidth = 1.25;
      context.setLineDash(s ? [4, 3] : []);
      context.stroke();
    });
  });
  context.restore();
};

// The bins of a histogram: log ones, when there are and they're asked for
const histogramOf = (analysis, scale) => analysis.histograms[scale] ?? analysis.histograms.linear;

// The values axis of the histograms of one or two images: from the lowest of their values to the highest
const histogramAxis = (analyses, scale) => {
  const histograms = analyses.map(analysis => histogramOf(analysis, scale));
  const lo = Math.min(...histograms.map(h => h.edges[0]));
  const hi = Math.max(...histograms.map(h => h.edges[h.edges.length - 1]));
  return axisOf({ edges: [lo, hi], c: histograms[0].c });
};

const histogramTicks = (axis, integers, plot_width) => axis.log
  ? logTicks(axis.lo, axis.hi, axis.c ?? 1, Math.max(3, Math.floor(plot_width / 45)))
  : niceTicks(axis.lo, integers ? axis.hi - 1 : axis.hi, Math.max(2, Math.floor(plot_width / 80)));

// 65536, 0.0001, 1e-6
const formatTick = v => {
  if (v === 0) return '0';
  const magnitude = Math.abs(v);
  if (magnitude >= 1e6 || magnitude < 1e-4) return v.toExponential(0).replace('e+', 'e');
  return String(Number(v.toPrecision(4)));
};

// How users like the axes of the histogram of image values, for the next viewers of the page
const histogram_settings = { logX: false, logY: false, each: false, expanded: false };

// The histograms of the image values. Users drag on it to highlight a range of values on the images, of the channels
// shown: range is { lo, hi } in the image's values (both included), or null.
const ImageHistogram = ({ state, comparing, shown, range = null, onRangeChange, masks }) => {
  const { a, b } = state.results;
  const canvas = useRef(null);
  const plot = useRef(null);
  const drag = useRef(null);
  const [settings, setSettings] = useState(() => ({ ...histogram_settings }));
  const change = patch => {
    Object.assign(histogram_settings, patch);
    setSettings(previous => ({ ...previous, ...patch }));
  };
  const [hover, setHover] = useState(null);
  const both = comparing && b && b.channels.map(c => c.key).join() === a.channels.map(c => c.key).join();
  const analyses = both ? [a, b] : [a];
  // no log values axis with negative values
  const log_available = analyses.every(analysis => !!analysis.histograms.log);
  const scale = settings.logX && log_available ? 'log' : 'linear';
  const draw = useEffectEvent(() => {
    if (canvas.current) drawHistograms(canvas.current, analyses, shown, { scale, logY: settings.logY, each: settings.each });
  });
  useEffect(() => {
    draw();
  });
  useEffect(() => {
    const element = canvas.current;
    if (!element || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => draw());
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const { edges } = histogramOf(a, scale);
  const axis = histogramAxis(analyses, scale);
  const [lo, hi] = a.range;
  const bins = edges.length - 1;
  // the range's bins: { lo, hi }
  const selected = range ? (([k0, k1]) => ({ lo: k0, hi: k1 }))(rangeToBins(a, range, scale)) : null;
  const binAt = event => {
    const rect = plot.current.getBoundingClientRect();
    const plot_width = rect.width - MARGIN.left - MARGIN.right;
    const fraction = (event.clientX - rect.left - MARGIN.left) / plot_width;
    return {
      bin: Math.min(bins - 1, Math.max(0, binOf(edges, axis.valueAt(Math.min(1, Math.max(0, fraction)))))),
      inside: fraction >= 0 && fraction <= 1,
      slack: Math.max(1, Math.round(bins * 5 / Math.max(1, plot_width))),
    };
  };
  const changeBins = binRange => onRangeChange(binsToRange(a, binRange.lo, binRange.hi, scale));
  const CURSORS = { new: 'crosshair', move: 'grab', lo: 'ew-resize', hi: 'ew-resize' };
  const onPointerDown = event => {
    if (event.button !== 0) return;
    const { bin, slack } = binAt(event);
    const kind = rangeDrag(selected, bin, slack);
    drag.current = { kind, start: { range: selected, value: bin }, x: event.clientX, moved: false };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    event.currentTarget.style.cursor = kind === 'move' ? 'grabbing' : CURSORS[kind];
  };
  const onPointerMove = event => {
    const { bin, inside, slack } = binAt(event);
    setHover(inside ? bin : null);
    const current = drag.current;
    if (!current) {
      event.currentTarget.style.cursor = CURSORS[rangeDrag(selected, bin, slack)];
      return;
    }
    if (!current.moved && Math.abs(event.clientX - current.x) < 3) return;
    current.moved = true;
    changeBins(dragRange(current.kind, current.start, bin, bins - 1));
  };
  const onPointerUp = () => {
    const current = drag.current;
    drag.current = null;
    // a click clears the range
    if (current && !current.moved && (current.kind === 'new' || current.kind === 'move')) onRangeChange(null);
  };
  const onKeyDown = event => {
    if (event.key === 'Escape' && range) {
      event.preventDefault();
      onRangeChange(null);
      return;
    }
    const step = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!step || !selected) return;
    event.preventDefault();
    event.stopPropagation();
    changeBins(dragRange('move', { range: selected, value: 0 }, step * (event.shiftKey ? 16 : 1), bins - 1));
  };
  const binText = k => {
    const from = edges[k];
    const to = edges[k + 1];
    if (a.integers) return to - from <= 1 ? String(from) : `${formatValue(from, true, 0)}–${formatValue(to - 1, true, 0)}`;
    return `${formatValue(from, false, 0)}–${formatValue(to, false, 0)}`;
  };
  // the share of a channel's values in a bin, and how many: of the other image, in its bin of the same values (it may
  // be binned differently)
  const shareOf = (analysis, c, k) => {
    const histogram = histogramOf(analysis, scale);
    const bin = analysis === a ? k : binOf(histogram.edges, (edges[k] + edges[k + 1]) / 2);
    const count = histogram.counts[c][bin];
    return `${formatShare(count / (analysis.stats[c]?.count || 1))} (${formatInteger(count)})`;
  };
  const position = v => `calc(${MARGIN.left}px + (100% - ${MARGIN.left + MARGIN.right}px) * ${axis.at(v)})`;
  const shown_names = [];
  for (const channel of a.channels) {
    const key = channel.cell ?? channel.key;
    if (shown(channel) && !shown_names.some(n => n.key === key)) shown_names.push({ key, color: channel.cell ? CFA_COLORS[channel.cell] : channel.color });
  }
  const share = mask => mask?.total ? formatShare(mask.selected / mask.total) : '–';
  return <div className="qiv-image-histogram">
    <div
      ref={plot}
      className={`qiv-profile-plot qiv-image-histogram-plot ${settings.expanded ? 'qiv-expanded' : ''}`}
      role="slider"
      tabIndex={0}
      aria-label="Histograms of the image values. Drag to highlight a range of values on the images: the arrows move it, Escape clears it"
      aria-valuemin={lo}
      aria-valuemax={hi}
      aria-valuenow={range?.lo ?? lo}
      aria-valuetext={range ? `${formatValue(range.lo, a.integers, 2)} to ${formatValue(range.hi, a.integers, 2)}` : 'no range'}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => { drag.current = null; }}
      onPointerLeave={() => setHover(null)}
      onDoubleClick={() => onRangeChange(null)}
      onKeyDown={onKeyDown}
    >
      <canvas ref={canvas} aria-hidden="true" />
      {selected && <div className="qiv-image-histogram-area" style={{ left: MARGIN.left, right: MARGIN.right, top: MARGIN.top, bottom: MARGIN.bottom }}>
        <div className="qiv-histogram-range" style={{ left: `${100 * axis.at(edges[selected.lo])}%`, width: `${100 * (axis.at(edges[selected.hi + 1]) - axis.at(edges[selected.lo]))}%` }} />
      </div>}
      {hover !== null && <div className="qiv-histogram-cursor qiv-profile-cursor" style={{ left: position(axis.valueAt((axis.at(edges[hover]) + axis.at(edges[hover + 1])) / 2)) }} />}
      <ScaleToggles
        logX={scale === 'log'}
        logY={settings.logY}
        each={settings.each}
        expanded={settings.expanded}
        onChange={change}
        logXUnavailable={log_available ? null : 'The values go below 0: no log scale for them'}
      />
    </div>
    <div className="qiv-histogram-readout qiv-mono qiv-profile-readout">
      {hover !== null ? <>
        <span>{binText(hover)}</span>
        {a.channels.map((channel, c) => shown(channel) && <span key={channel.key}>
          <span style={{ color: channel.color ?? undefined }}>{channel.name}</span> {shareOf(a, c, hover)}{both ? ` / ${shareOf(b, c, hover)}` : ''}
        </span>)}
      </> : <span className="qiv-muted">Hover to read the share of each channel's values, and how many</span>}
    </div>
    <div className="qiv-histogram-footer">
      {range ? <span className="qiv-histogram-summary">
        <span>
          Highlighted: {shown_names.map(({ key, color }) => <span key={key} className="qiv-histogram-channel-name" style={{ color: color ?? undefined }}>{key}</span>)}{' '}
          in <span className="qiv-mono">{formatValue(range.lo, a.integers, 2)}–{formatValue(range.hi, a.integers, 2)}</span>
        </span>
        {masks?.a && <span className="qiv-muted" title={masks.a.sampled ? 'Of the pixels read: on large views, only the strips read are highlighted. Zoom in to highlight all the pixels' : undefined}>
          {share(masks.a)} of {masks.a.sampled ? 'the pixels read' : 'the view'}{masks.b ? `, ${share(masks.b)} of the other image` : ''}
        </span>}
        <Button icon="cross" title="Stop highlighting (Esc, or click the histogram)" className="qiv-small" onClick={() => onRangeChange(null)} />
      </span> : <span className="qiv-muted">Drag to highlight a range of values on the images</span>}
      <PlanNote analysis={a} />
    </div>
  </div>;
};

// The channels' buttons, on image values: click one to show it alone, shift+click to show or hide it
export const ImageChannelButtons = ({ analysis, hidden, onChange }) => {
  if (!analysis) return null;
  const groups = [];
  for (const channel of analysis.channels) {
    const key = channel.cell ?? channel.key;
    if (!groups.some(g => g.key === key)) groups.push({ key, color: channel.cell ? CFA_COLORS[channel.cell] : channel.color });
  }
  if (groups.length < 2) return null;
  const keys = groups.map(g => g.key);
  const toggle = (key, adding) => {
    if (!adding) {
      const alone = keys.every(k => hidden.has(k) === (k !== key));
      return onChange(alone ? new Set() : new Set(keys.filter(k => k !== key)));
    }
    const next = new Set(hidden);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    if (next.size < keys.length) onChange(next);
  };
  return <span className="qiv-histogram-channels">
    {groups.map(({ key, color }) => <button
      key={key}
      type="button"
      className={`qiv-histogram-channel ${hidden.has(key) ? 'qiv-off' : ''}`}
      style={{ '--qiv-channel': color ?? 'currentColor' }}
      aria-pressed={!hidden.has(key)}
      title={`${key}: click to show it alone, shift+click to show or hide it`}
      onClick={event => toggle(key, event.shiftKey)}
    >
      <i className="qiv-histogram-swatch" />{key}
    </button>)}
  </span>;
};

export const GroupingPicker = ({ analysis, value, onChange }) => {
  if (analysis?.sensor.kind !== 'mosaic') return null;
  const options = GROUPINGS.filter(g => g.value !== 'sub' || analysis.sensor.cfa.block > 1);
  return <Segmented className="qiv-analysis-views qiv-grouping" label="Channels" options={options} value={options.some(o => o.value === value) ? value : 'cfa'} onChange={onChange} />;
};

// The view of the analysis panel, on the image's values
export const ImageValuesView = ({ view, state, names, comparing, hidden, marker, onGuideChange, range, onRangeChange, masks }) => {
  if (!state.results?.a) return state.status === 'error' ? null : <div className="qiv-image-loading"><Spinner size={14} label="Reading the image's values" /></div>;
  const shown = channel => !hidden.has(channel.cell ?? channel.key);
  const loading = state.status === 'loading';
  return <div className={`qiv-image-values ${loading ? 'qiv-loading' : ''}`}>
    {loading && <div className="qiv-progress" role="progressbar" aria-label="Reading the image's values" aria-valuenow={Math.round(100 * (state.progress ?? 0))}><i style={{ width: `${100 * (state.progress ?? 0)}%` }} /></div>}
    {state.status === 'error' && <div className="qiv-message qiv-danger-text">{state.error}</div>}
    {view === 'histogram' && <ImageHistogram state={state} comparing={comparing} shown={shown} range={range} onRangeChange={onRangeChange} masks={masks} />}
    {view === 'profiles' && <ImageProfiles state={state} comparing={comparing} names={names} shown={shown} marker={marker} onGuideChange={onGuideChange} />}
    {view === 'stats' && <ImageStats state={state} comparing={comparing} names={names} shown={shown} />}
  </div>;
};
