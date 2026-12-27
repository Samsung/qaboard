// Figures of every kind the viewer compares, for the playground and the tests: gallery[name](result) is the figure of a
// result (0: the new run's, 1: the reference's, 2...). The same each time.
const range = (n, f = i => i) => Array.from({ length: n }, (_, i) => f(i));
const random = seed => () => {
  seed = (seed * 16807) % 2147483647;
  return seed / 2147483647;
};
const gaussian = rand => Math.sqrt(-2 * Math.log(rand() || 1e-9)) * Math.cos(2 * Math.PI * rand());
const samples = (n, seed, mean, sigma) => {
  const rand = random(seed);
  return range(n, () => Number((mean + sigma * gaussian(rand)).toFixed(3)));
};
const text = title => ({ text: title });
const steps = range(60);
const loss = (r, k = 1) => steps.map(i => Number((k * (Math.exp(-i / (14 + 6 * r)) + 0.08 + 0.05 * r + 0.015 * Math.sin(i * (1.3 + r)))).toFixed(4)));
const base = (title, more) => ({ title: text(title), height: 360, margin: { l: 60, r: 20, t: 50, b: 50 }, ...more });
// what Plotly.py saves with each figure
const template = { layout: { colorway: ['#636efa', '#EF553B', '#00cc96', '#ab63fa', '#FFA15A', '#19d3f3'], hovermode: 'closest', plot_bgcolor: '#E5ECF6', xaxis: { gridcolor: 'white' }, yaxis: { gridcolor: 'white' } } };
const grid = (titles, columns = 2) => {
  const layout = { annotations: [] };
  const rows = Math.ceil(titles.length / columns);
  titles.forEach((title, i) => {
    const n = i === 0 ? '' : i + 1;
    const [c, r] = [i % columns, Math.floor(i / columns)];
    const x = [c / columns + 0.03, (c + 1) / columns - 0.03];
    const y = [1 - (r + 1) / rows + 0.08, 1 - r / rows - 0.06];
    layout[`xaxis${n}`] = { domain: x, anchor: `y${n}` };
    layout[`yaxis${n}`] = { domain: y, anchor: `x${n}` };
    layout.annotations.push({ text: title, x: (x[0] + x[1]) / 2, y: y[1], xref: 'paper', yref: 'paper', xanchor: 'center', yanchor: 'bottom', showarrow: false });
  });
  return layout;
};
const on = i => ({ xaxis: `x${i === 0 ? '' : i + 1}`, yaxis: `y${i === 0 ? '' : i + 1}` });

const matrix = (r, n = 8) => range(n, i => range(n, j => Number((i === j ? 0.9 - 0.12 * r - 0.03 * i : 0.02 * ((i * 3 + j * 5 + r) % 7)).toFixed(3))));

export const gallery = {
  'one curve': r => ({ data: [{ type: 'scatter', mode: 'lines', x: steps, y: loss(r) }], layout: base(`Loss, best ${(0.08 + 0.05 * r).toFixed(2)}`) }),
  'one curve with its color': r => ({ data: [{ type: 'scatter', mode: 'lines', name: 'Position error', x: steps, y: loss(r), line: { color: '#c87619' } }], layout: base('Position error', { shapes: [{ type: 'line', yref: 'paper', x0: 20 + 9 * r, x1: 20 + 9 * r, y0: 0, y1: 1, line: { color: '#238551', width: 1.5 } }] }) }),
  'curves with colors, dynamic names, the same SLO': r => ({
    data: [
      ...['#2d72d2', '#cd4246', '#238551'].map((color, k) => ({ type: 'scatter', mode: 'lines', name: `${['person', 'car', 'dog'][k]} (AP ${(0.7 - 0.1 * r - 0.1 * k).toFixed(2)})`, x: steps, y: loss(r * (k === 1 ? 0 : 1), 1 + k), line: { color } })),
      { type: 'scatter', mode: 'lines', name: 'SLO', x: [0, 59], y: [0.5, 0.5], line: { color: '#8f99a8', width: 1, dash: 'dot' } },
    ],
    layout: base('Precision and recall'),
  }),
  'curves without colors, one more in the reference': r => ({ data: [...(r ? ['warmup'] : []), 'train', 'validation'].map((name, k) => ({ type: 'scatter', mode: 'lines+markers', name, x: steps.slice(0, 20), y: loss(r, name.length / 5).slice(0, 20 - k) })), layout: base('Training') }),
  'subplots, moved in the reference': r => {
    const titles = r ? ['Learning rate', 'Loss', 'Accuracy'] : ['Loss', 'Accuracy', 'Memory', 'Learning rate'];
    return { data: titles.map((title, i) => ({ type: 'scatter', mode: 'lines', x: steps, y: loss(r, title.length), showlegend: false, ...on(i) })), layout: base('Subplots', { height: 460, ...grid(titles) }) };
  },
  'Plotly Express facets': r => ({
    data: range(2).flatMap(f => ['A', 'B'].map((name, k) => ({ type: 'scatter', mode: 'markers', name, legendgroup: name, showlegend: f === 0, x: samples(40, 7 + f + k, 3, 1), y: samples(40, 17 + f + k + r, 3 + r / 2, 1), marker: { color: template.layout.colorway[k], symbol: 'circle' }, hovertemplate: `group=${name}<br>x=%{x}<br>y=%{y}<extra></extra>`, ...on(f) }))),
    layout: base('Facets', { template, ...grid(['day', 'night']) }),
  }),
  'two y axes': r => ({
    data: [
      { type: 'scatter', mode: 'lines', name: 'Queue', x: steps, y: loss(r, 40), yaxis: 'y2', fill: 'tozeroy', line: { color: '#8f99a8', width: 1 } },
      { type: 'scatter', mode: 'lines', name: 'p50', x: steps, y: loss(r, 3), line: { color: '#2d72d2' } },
      { type: 'scatter', mode: 'lines', name: 'p99', x: steps, y: loss(r, 9), line: { color: '#c87619' } },
    ],
    layout: base('Latency', { yaxis: { title: text('ms') }, yaxis2: { title: text('Queue'), overlaying: 'y', side: 'right', showgrid: false } }),
  }),
  'grouped bars': r => ({ data: ['p50', 'p99'].map((name, k) => ({ type: 'bar', name, x: ['read', 'write', 'scan', ...(r ? ['old'] : ['new'])], y: range(4, i => 3 + i + 4 * k + r * (i % 2 ? 1 : -1)) })), layout: base('Latency per operation') }),
  'stacked bars': r => ({ data: ['queue', 'batch', 'compute'].map((name, k) => ({ type: 'bar', name, x: ['p50', 'p90', 'p99'], y: range(3, i => (1 + i) * (1 + k) * (r ? 0.7 : 1)), marker: { color: ['#8f99a8', '#c87619', '#2d72d2'][k] } })), layout: base('Where the time goes', { barmode: 'stack' }) }),
  'a color per bar': r => ({ data: [{ type: 'bar', name: 'ΔE', x: ['skin', 'sky', 'grass', 'red'], y: range(4, i => 2 + ((i * 7 + r * 3) % 5)), marker: { color: ['rgb(194,150,130)', 'rgb(98,122,157)', 'rgb(87,108,67)', 'rgb(175,54,60)'] } }], layout: base('Color errors') }),
  'bars as a histogram': r => ({ data: [{ type: 'bar', name: 'Requests', x: range(40, i => 1.2 ** i), y: range(40, i => Math.exp(-((i - 18 - 4 * r) ** 2) / 40)), marker: { color: '#2d72d2' } }], layout: base('Latency histogram', { xaxis: { type: 'log', title: text('ms') }, bargap: 0.05 }) }),
  'histogram of samples': r => ({ data: [{ type: 'histogram', x: samples(800, 5 + r, 10 + r, 2) }], layout: base('Errors') }),
  'boxes': r => ({ data: ['bike', 'car', 'truck'].map((name, k) => ({ type: 'box', name, y: samples(80, 3 + k + 10 * r, 5 + k + r, 1) })), layout: base('Error per class') }),
  'violins': r => ({ data: ['bike', 'car'].map((name, k) => ({ type: 'violin', name, y: samples(120, 3 + k + 10 * r, 5 + k + r, 1), meanline: { visible: true } })), layout: base('Error per class') }),
  'points colored by a value': r => ({ data: [{ type: 'scatter', mode: 'markers', x: samples(120, 1 + r, 5, 2), y: samples(120, 9 + r, 5 + r, 2), marker: { size: 9, color: samples(120, 4 + r, 5 + 2 * r, 2), colorscale: 'Viridis', showscale: true } }], layout: base('Depth of the points') }),
  'stacked areas': r => ({ data: ['cpu', 'gpu', 'io'].map((name, k) => ({ type: 'scatter', mode: 'lines', name, x: steps, y: loss(r, 1 + k), stackgroup: 'one' })), layout: base('Time') }),
  'a band around a mean': r => ({
    data: [
      { type: 'scatter', mode: 'lines', name: 'low', showlegend: false, x: steps, y: loss(r).map(v => v * 0.8), line: { width: 0, color: '#2d72d2' } },
      { type: 'scatter', mode: 'lines', name: 'spread', x: steps, y: loss(r).map(v => v * 1.2), fill: 'tonexty', fillcolor: 'rgba(45,114,210,0.25)', line: { width: 0, color: '#2d72d2' } },
      { type: 'scatter', mode: 'lines', name: 'mean', x: steps, y: loss(r), line: { color: '#2d72d2' } },
    ],
    layout: base('Loss over 5 seeds'),
  }),
  'dates': r => ({ data: [{ type: 'scatter', mode: 'lines', name: 'Throughput', x: steps.map(i => new Date(Date.UTC(2026, 0, 1 + i)).toISOString().slice(0, 10)), y: loss(r, 100) }], layout: base('Throughput') }),
  'radar': r => ({ data: [{ type: 'scatterpolar', name: 'Score', fill: 'toself', theta: ['noise', 'detail', 'color', 'halo', 'speed', 'noise'], r: [4, 3 + r, 5 - r, 2 + r, 4, 4] }], layout: base('Scores') }),
  '3D trajectory': r => ({ data: [{ type: 'scatter3d', mode: 'lines', name: 'path', x: steps.map(i => Math.cos(i / 6)), y: steps.map(i => Math.sin(i / 6) * (1 + 0.15 * r)), z: steps, line: { width: 5 } }], layout: base('Trajectory') }),
  'numbers': r => ({ data: [{ type: 'indicator', mode: 'number', value: 31.4 - r, title: text('PSNR'), domain: { x: [0, 0.5], y: [0, 1] } }, { type: 'indicator', mode: 'gauge+number', value: 12 + 3 * r, title: text('ms'), domain: { x: [0.55, 1], y: [0, 1] } }], layout: base('Numbers', { height: 260 }) }),
  'table': r => ({ data: [{ type: 'table', header: { values: ['stage', 'ms', 'MB'] }, cells: { values: [['decode', 'denoise', 'encode'], [2.1, 8.4 + r, 3], [10, 220, 40 + 8 * r]] } }], layout: base('Stages', { height: 240 }) }),
  'heatmap': r => ({ data: [{ type: 'heatmap', z: matrix(r), colorscale: 'Blues', hovertemplate: '%{y} as %{x}: %{z}<extra></extra>' }], layout: base('Confusions', { yaxis: { autorange: 'reversed' } }) }),
  'curves and a heatmap': r => ({ data: [{ type: 'scatter', mode: 'lines', x: steps, y: loss(r), showlegend: false }, { type: 'heatmap', z: matrix(r), showscale: false, ...on(1) }], layout: base('Report', grid(['Loss', 'Confusions'])) }),
  'pie': r => ({ data: [{ type: 'pie', labels: ['a', 'b', 'c'], values: [3, 2 + r, 1] }], layout: base('Shares') }),
  'many curves': r => ({ data: range(14, k => ({ type: 'scatter', mode: 'lines', name: `class ${String.fromCharCode(97 + k)}`, x: steps, y: loss(r, 1 + k / 4) })), layout: base('Per class') }),
};
