// The "Values" panel: statistics, profiles and histogram of the images shown
import { useEffect, useState } from 'react';

import { CHANNEL_COLORS as CFA_COLORS, GROUPINGS, channelRatios } from './cfa';
import { ProfilePlot } from './profilePlot';
import { Button, Segmented, Select, Spinner } from './ui';
import { PlanNote, ImageHistogram } from './imageHistogram';
import { FILLS } from './sensorPanel';
import { formatShare, formatValue, formatInteger } from './valuesFormat';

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
