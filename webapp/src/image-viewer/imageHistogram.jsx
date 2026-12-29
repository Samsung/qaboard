// The histogram of the values of the images shown
import { useEffect, useEffectEvent, useRef, useState } from 'react';

import { CHANNEL_COLORS as CFA_COLORS } from './cfa';
import { dragRange, rangeDrag } from './histogram';
import { binsToRange, rangeToBins } from './imageAnalysis';
import { niceTicks } from './analysis';
import { isLight, ScaleToggles } from './panels';
import { axisOf, binOf, logTicks } from './histogramScale';
import { MARGIN } from './profilePlot';
import { Button } from './ui';
import { formatInteger, formatValue, formatShare } from './valuesFormat';

// What was read: all the view, or strips across it
export const PlanNote = ({ analysis }) => {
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
export const ImageHistogram = ({ state, comparing, shown, range = null, onRangeChange, masks }) => {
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
