// A page with the image viewer alone, with generated images: npm start, then open /image-viewer.html
// ?images=5 for more images than two: the tiles compared with an anchor
import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { centeredRect, ImageViewer } from '../index';

// A test chart: gradients, color patches, fine lines and text. The reference differs in a few places.
const draw = (canvas, reference) => {
  const { width, height } = canvas;
  const context = canvas.getContext('2d');
  const gradient = context.createLinearGradient(0, 0, width, 0);
  gradient.addColorStop(0, '#000');
  gradient.addColorStop(1, '#fff');
  context.fillStyle = gradient;
  context.fillRect(0, 0, width, height / 3);
  const colors = ['#e5484d', '#30a46c', '#3e63dd', '#ffc53d', '#8e4ec6', '#12a594', '#f76b15', '#6e56cf'];
  colors.forEach((color, i) => {
    context.fillStyle = color;
    context.fillRect(i * width / colors.length, height / 3, width / colors.length, height / 3);
  });
  context.fillStyle = '#ddd';
  context.fillRect(0, 2 * height / 3, width, height / 3);
  context.strokeStyle = '#222';
  for (let x = 0; x < width / 2; x += 4) {
    context.beginPath();
    context.moveTo(x + 0.5, 2 * height / 3);
    context.lineTo(x + 0.5, height);
    context.stroke();
  }
  context.fillStyle = '#111';
  context.font = `${Math.round(height / 10)}px sans-serif`;
  context.fillText('QA-Board', width * 0.55, height * 0.88);
  if (reference) {
    // a slightly different color, a blur, a shifted line
    context.fillStyle = '#e8524d';
    context.fillRect(0, height / 3, width / colors.length / 2, height / 6);
    context.filter = 'blur(2px)';
    context.drawImage(canvas, width * 0.55, height * 0.75, width * 0.4, height * 0.2, width * 0.55, height * 0.75, width * 0.4, height * 0.2);
    context.filter = 'none';
    context.fillStyle = '#ddd';
    context.fillRect(40, 2 * height / 3, 4, height / 3);
  }
};

const makeImage = (width, height, reference, tweak) => new Promise(resolve => {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  draw(canvas, reference);
  tweak?.(canvas.getContext('2d'), width, height);
  canvas.toBlob(blob => resolve(URL.createObjectURL(blob)), 'image/png');
});

// The image's values: what we drew, but as 10-bit values, like a raw image. The viewer asks by tiles of 64x64.
const decoded = new Map();
const decode = url => {
  if (!decoded.has(url)) decoded.set(url, (async () => {
    const img = new Image();
    img.src = url;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    context.drawImage(img, 0, 0);
    return context;
  })());
  return decoded.get(url);
};
const getPixels = async (image, { x, y, w, h }) => {
  const rgba = (await decode(image.url)).getImageData(x, y, w, h).data;
  const data = new Uint16Array(w * h * 3);
  for (let i = 0; i < w * h; i++)
    for (let c = 0; c < 3; c++) data[3 * i + c] = rgba[4 * i + c] * 4;
  return { data, width: w, height: h, channels: 3, mode: 'RGB;10' };
};

// Raw images: the chart through a Tetra (Quad Bayer) GRBG color filter, 10-bit, with a black level and noise, shown in
// gray as a raw viewer would. The new image has no metadata (the viewer guesses its CFA), the reference has some.
const RAW_GAINS = { R: 0.5, G: 1, B: 0.7 };
// ?raw=300x400 makes them of that size
const RAW_SIZE = /^(\d+)x(\d+)$/.exec(new URLSearchParams(window.location.search).get('raw') ?? '');
const makeRaw = (url, { black = 64, seed = 1, metadata = null } = {}) => new Promise(resolve => {
  const img = new Image();
  img.addEventListener('load', () => {
    const [w, h] = RAW_SIZE ? [Number(RAW_SIZE[1]), Number(RAW_SIZE[2])] : [img.naturalWidth, img.naturalHeight];
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const context = canvas.getContext('2d', { willReadFrequently: true });
    context.drawImage(img, 0, 0, w, h);
    const rgba = context.getImageData(0, 0, w, h).data;
    const values = new Uint16Array(w * h);
    const gray = context.createImageData(w, h);
    let random = seed;
    for (let y = 0; y < h; y++)
      for (let x = 0; x < w; x++) {
        const cell = 2 * (Math.floor(y / 2) % 2) + (Math.floor(x / 2) % 2);
        const color = 'GRBG'[cell];
        const c = 'RGB'.indexOf(color);
        random = (random * 16807) % 2147483647;
        const noise = ((random / 2147483647) - 0.5) * 12;
        const v = Math.max(0, Math.min(1023, Math.round(black + rgba[4 * (y * w + x) + c] * 3.4 * RAW_GAINS[color] + noise)));
        values[y * w + x] = v;
        const i = 4 * (y * w + x);
        gray.data[i] = gray.data[i + 1] = gray.data[i + 2] = v >> 2;
        gray.data[i + 3] = 255;
      }
    context.putImageData(gray, 0, 0);
    canvas.toBlob(blob => resolve({ url: URL.createObjectURL(blob), values, width: w, height: h, metadata }), 'image/png');
  });
  img.src = url;
});
const raws = new Map();
const getRawPixels = async (image, { x, y, w, h }) => {
  const raw = raws.get(image.url);
  const width = Math.min(w, raw.width - x);
  const height = Math.min(h, raw.height - y);
  const data = new Uint16Array(width * height);
  for (let j = 0; j < height; j++) data.set(raw.values.subarray((y + j) * raw.width + x, (y + j) * raw.width + x + width), j * width);
  // a server would be a bit slower
  await new Promise(resolve => setTimeout(resolve, 20));
  return { data, width, height, channels: 1, mode: 'I;16', sensor: raw.metadata ?? undefined };
};

// What a server computes from the images' values (backend/backend/api/value_tiles.py), faked from the values above:
// the display adjustments' tone (getLevelsTile), the difference of two images (getDiffTile). Slow, like one.
// read(image): { values (channels per pixel), width, height, channels }, displayed as values * 255 / max.
const TILE = 256;
const CHANNEL_ROWS = { r: [1, 0, 0], g: [0, 1, 0], b: [0, 0, 1], luma: [0.299, 0.587, 0.114] };
const DIFF_MIN = 255 / 65535 / 2;
const latency = signal => new Promise((resolve, reject) => {
  const timer = setTimeout(resolve, 150 + 350 * Math.random());
  signal?.addEventListener('abort', () => {
    clearTimeout(timer);
    reject(new DOMException('Aborted', 'AbortError'));
  });
});
// The cells of a tile: reduce(the RGB display values of the image's pixels in a cell, one channel at a time)
const cellsOf = (image, max, { scale, x: tx, y: ty }, reduce) => {
  const { values, width, height, channels } = image;
  const x0 = tx * TILE * scale;
  const y0 = ty * TILE * scale;
  const w = Math.ceil((Math.min(width, x0 + TILE * scale) - x0) / scale);
  const h = Math.ceil((Math.min(height, y0 + TILE * scale) - y0) / scale);
  const cells = new Float32Array(w * h * 3);
  const pixels = [];
  for (let j = 0; j < h; j++)
    for (let i = 0; i < w; i++)
      for (let c = 0; c < 3; c++) {
        pixels.length = 0;
        for (let y = y0 + j * scale; y < Math.min(height, y0 + (j + 1) * scale); y++)
          for (let x = x0 + i * scale; x < Math.min(width, x0 + (i + 1) * scale); x++)
            pixels.push(values[(y * width + x) * channels + Math.min(c, channels - 1)] * 255 / max);
        cells[3 * (j * w + i) + c] = reduce(pixels);
      }
  return { cells, w, h };
};
const mean = pixels => pixels.reduce((sum, v) => sum + v, 0) / pixels.length;
const AGGREGATE = { max: pixels => Math.max(...pixels), mean, rms: pixels => Math.sqrt(mean(pixels.map(v => v * v))) };
const fakeServer = (read, max) => ({
  getLevelsTile: async (image, { scale, x, y, tone }, { signal }) => {
    await latency(signal);
    const { cells, w, h } = cellsOf(await read(image), max, { scale, x, y }, mean);
    const { channel, exposure, gamma, brightness, contrast } = tone;
    const pixels = new ImageData(w, h);
    for (let p = 0; p < w * h; p++) {
      let rgb = [0, 1, 2].map(c => cells[3 * p + c] / 255);
      if (channel !== 'rgb') rgb = Array(3).fill(rgb.reduce((sum, v, c) => sum + v * CHANNEL_ROWS[channel][c], 0));
      rgb = rgb.map(v => Math.min(1, v * 2 ** exposure));
      if (gamma !== 1) rgb = rgb.map(v => v ** (1 / gamma));
      rgb = rgb.map(v => v * contrast + 0.5 - 0.5 * contrast + brightness / 255);
      rgb.forEach((v, c) => { pixels.data[4 * p + c] = Math.round(255 * Math.min(1, Math.max(0, v))); });
      pixels.data[4 * p + 3] = 255;
    }
    return createImageBitmap(pixels);
  },
  getDiffTile: async (first, second, { scale, x, y, aggregation = 'max' }, { signal }) => {
    await latency(signal);
    const [a, b] = await Promise.all([read(first), read(second)]);
    // the differences of the pixels, then in each cell the largest, their RMS or their mean
    const values = new Float32Array(a.width * a.height * 3);
    for (let p = 0; p < a.width * a.height; p++)
      for (let c = 0; c < 3; c++)
        values[3 * p + c] = Math.abs(a.values[p * a.channels + Math.min(c, a.channels - 1)] - b.values[p * b.channels + Math.min(c, b.channels - 1)]);
    const { cells, w, h } = cellsOf({ values, width: a.width, height: a.height, channels: 3 }, max, { scale, x, y }, AGGREGATE[aggregation]);
    const codes = Uint8Array.from(cells, d => d === 0 ? 0 : Math.min(255, 1 + Math.round(14 * Math.log2(Math.max(d, DIFF_MIN) / DIFF_MIN))));
    return { width: w, height: h, codes };
  },
});
const once = read => {
  const results = new Map();
  return image => {
    if (!results.has(image.url)) results.set(image.url, read(image));
    return results.get(image.url);
  };
};
const readChart = once(async image => {
  const context = await decode(image.url);
  const { width, height } = context.canvas;
  const rgba = context.getImageData(0, 0, width, height).data;
  return { values: Uint16Array.from({ length: width * height * 3 }, (_, i) => rgba[4 * Math.floor(i / 3) + i % 3] * 4), width, height, channels: 3 };
});
const readRaw = async image => ({ ...raws.get(image.url), channels: 1 });
// ?server=0: without them
const SERVER = new URLSearchParams(window.location.search).get('server') !== '0';
const chartServer = SERVER ? fakeServer(readChart, 1020) : {};
const rawServer = SERVER ? fakeServer(readRaw, 1023) : {};

// ?images=5 compares that many images (3 to 9): versions of the chart that differ more and more, one identical to
// the reference, and with ?loading one that never comes. ?compact shows them in one row, like a contact sheet.
const PARAMS = new URLSearchParams(window.location.search);
const MANY = Math.min(9, Math.max(0, Number(PARAMS.get('images')) || 0));
const VERSIONS = [
  ['v1.2', context => { context.filter = 'sepia(0.25)'; context.drawImage(context.canvas, 0, 0); context.filter = 'none'; }],
  ['tuning #7', (context, width, height) => { context.filter = 'blur(1.5px)'; context.drawImage(context.canvas, 0, 0); context.filter = 'none'; context.fillStyle = '#30a46c'; context.fillRect(width * 0.7, height * 0.4, width * 0.1, height * 0.1); }],
  ['release', null],
  ['v1.0', context => { context.filter = 'contrast(1.15)'; context.drawImage(context.canvas, 0, 0); context.filter = 'none'; }],
  ['v0.9', context => { context.filter = 'brightness(0.9)'; context.drawImage(context.canvas, 0, 0); context.filter = 'none'; }],
  ['v0.8', context => { context.filter = 'saturate(0.6)'; context.drawImage(context.canvas, 0, 0); context.filter = 'none'; }],
  ['v0.7', context => { context.filter = 'hue-rotate(20deg)'; context.drawImage(context.canvas, 0, 0); context.filter = 'none'; }],
];

const Many = ({ a, b, gt }) => {
  const [more, setMore] = useState(null);
  const [mode, setMode] = useState(PARAMS.get('mode') ?? 'side-by-side');
  useEffect(() => {
    Promise.all(VERSIONS.slice(0, MANY - 2).map(([label, tweak]) => makeImage(960, 640, true, tweak ?? undefined).then(url => ({ url, label })))).then(setMore);
  }, []);
  if (!more) return null;
  return <ImageViewer
    image={{ url: a, label: 'new' }}
    reference={{ url: b, label: 'ref' }}
    more={PARAMS.has('loading') ? [...more, { label: 'nightly', loading: true }] : more}
    compareWith={[{ id: 'gt/chart.png', image: gt, group: 'Suggested', detail: 'Same name, in gt/' }]}
    defaultCompared={PARAMS.get('compared')}
    defaultComparedAs={PARAMS.get('as') ?? undefined}
    mode={mode}
    onModeChange={setMode}
    compact={PARAMS.has('compact')}
    getPixels={getPixels}
    regionSets={[{ id: 'presets', label: 'Presets', regions: [{ x: 0, y: 213, w: 120, h: 107, label: 'Red patch' }, { x: 520, y: 480, w: 400, h: 140, label: 'Text' }] }]}
    style={{ maxWidth: 1400 }}
  />;
};

// Layers: 5 boxes of ground truth, a detector's 7, and its reference's, on a dark and a light image. ?layers, ?layers=gt,new&boxes=200&viewers=100
const random = seed => () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
const Layers = ({ image }) => {
  const [shown, setShown] = useState((PARAMS.get('layers') || 'gt,new').split(','));
  const next = random(7), count = Number(PARAMS.get('boxes') ?? 7), labels = ['car', 'person', 'bike'];
  const truth = [[60, 60, 200, 130, 'car', 'Half hidden by the tree:\nthe detector shouldn\'t miss it'], [300, 90, 90, 200, 'person'], [420, 100, 100, 190, 'person'], [560, 380, 220, 140, 'car', 'Far, but large enough'], [120, 420, 120, 110, 'bike']];
  const boxes = (shift, color) => Array.from({ length: count }, (_, i) => {
    const [x, y, w, h, label] = truth[i] ?? [next() * 860, next() * 560, 30 + next() * 90, 30 + next() * 70, labels[i % 3]];
    return { x: x + shift, y: y + shift / 2, w: w - shift, h: h + shift / 3, label: `${label} 0.${95 - i % 60}`, labelColor: ['#4c90f0', '#fbb360', '#72ca9b'][labels.indexOf(label)], color };
  });
  const layers = [
    { id: 'gt', label: 'truth/objects', owner: 'by Bob', section: 'Annotations', group: 'truth/', color: '#72ca9b', line: 'dotted', regions: truth.map(([x, y, w, h, label, description], i) => ({ x, y, w, h, label, description, color: i === 3 ? '#fbd065' : undefined })) },
    { id: 'hard', label: 'truth/hard', owner: 'by Alice', section: 'Annotations', group: 'truth/', color: '#ff9980', line: 'dotted', regions: [{ x: 280, y: 70, w: 260, h: 240, label: 'crowd', description: 'Two people, often merged in one box' }] },
    { id: 'new', label: 'Boxes of new', color: '#2d72d2', regions: boxes(8) },
    { id: 'reference', label: 'Boxes of reference', color: '#9752fe', line: 'dashed', regions: boxes(-14).slice(0, Math.max(5, count - 2)) },
  ];
  return <ImageViewer image={image} layers={layers} shownLayers={shown} onShownLayersChange={setShown} syncKey="layers" regionSets={[{ id: 'charts', label: 'Charts', regions: [{ x: 520, y: 480, w: 400, h: 140, label: 'Text' }] }]} style={{ maxWidth: 1000 }} />;
};
const flat = (color, ink) => {
  const canvas = Object.assign(document.createElement('canvas'), { width: 960, height: 640 });
  const context = canvas.getContext('2d');
  context.fillStyle = color;
  context.fillRect(0, 0, 960, 640);
  context.fillStyle = ink;
  for (let i = 0; i < 60; i++) context.fillRect((i * 97) % 960, (i * 53) % 640, 12, 60);
  return canvas.toDataURL();
};

const DARK = flat('#0b0f16', '#1d2836'), LIGHT = flat('#f4f4ee', '#d9d9d0');

// Editable regions: draw (r), select, move, resize, nudge with the arrows, delete. Some are in the pixels of an image
// twice as large (like annotations of a full-size input shown downscaled), one is read-only.
const EDIT_COLORS = ['#e5484d', '#30a46c', '#3e63dd', '#f76b15', '#8e4ec6'];
const Editable = ({ image, theme }) => {
  const [regions, setRegions] = useState([
    { id: 1, x: 0, y: 213, w: 120, h: 107, label: 'Red patch', color: EDIT_COLORS[0] },
    { id: 2, x: 1040, y: 960, w: 800, h: 280, label: 'Text (of a 1920×1280 image)', color: EDIT_COLORS[1], imageWidth: 1920, imageHeight: 1280 },
    { id: 3, x: 300, y: 60, w: 220, h: 120, label: 'Read-only', color: EDIT_COLORS[2], readOnly: true },
  ]);
  const [selected, setSelected] = useState(null);
  const [drawing, setDrawing] = useState(false);
  const [size, setSize] = useState(null);
  const [log, setLog] = useState([]);
  const say = text => setLog(lines => [text, ...lines].slice(0, 6));
  const next_id = () => Math.max(0, ...regions.map(r => r.id)) + 1;
  const add = rect => {
    const id = next_id();
    setRegions(rs => [...rs, { id, ...rect, label: `#${id}`, color: EDIT_COLORS[id % EDIT_COLORS.length] }]);
    setSelected(id);
    say(`created #${id}: ${JSON.stringify(rect)}`);
  };
  const region = regions.find(r => r.id === selected);
  const color = theme === 'dark' ? '#fff' : '#000';
  return <>
    <h4 style={{ color }}>Editable regions: r draws, click selects, drag moves, handles resize, arrows nudge, Delete deletes</h4>
    <p style={{ color }}>
      <button onClick={() => setDrawing(!drawing)} aria-pressed={drawing}>{drawing ? 'Drawing…' : 'Draw (r)'}</button>{' '}
      <button disabled={!size} onClick={() => add({ ...centeredRect(size), imageWidth: size.width, imageHeight: size.height })}>Add rectangle</button>{' '}
      {region && <span>Selected <b>{region.label}</b>: {region.x}, {region.y}, {region.w}×{region.h}{region.imageWidth ? ` (of ${region.imageWidth}×${region.imageHeight})` : ''}</span>}
    </p>
    <ImageViewer
      className="playground-editable"
      image={{ url: image, label: 'chart' }}
      editableRegions={regions}
      selectedRegion={selected}
      onRegionSelect={setSelected}
      drawing={drawing}
      onDrawingChange={setDrawing}
      onRegionCreate={add}
      onRegionChange={(id, rect, { reason }) => {
        setRegions(rs => rs.map(r => r.id === id ? { ...r, ...rect } : r));
        say(`${reason} #${id}: ${JSON.stringify(rect)}`);
      }}
      onRegionDelete={id => {
        setRegions(rs => rs.filter(r => r.id !== id));
        setSelected(null);
        say(`deleted #${id}`);
      }}
      onImageSize={setSize}
      theme={theme}
      style={{ maxWidth: 1000 }}
    />
    <pre style={{ color, fontSize: 12 }}>{log.join('\n')}</pre>
  </>;
};

// ?mode=difference&compared=input.png&as=target&diff={"method":"deltaE","scale":"log"}: how the first viewer opens
const jsonParam = name => {
  try {
    return JSON.parse(PARAMS.get(name));
  } catch {
    return undefined;
  }
};

const App = () => {
  const [images, setImages] = useState(null);
  const [mode, setMode] = useState(PARAMS.get('mode') ?? 'side-by-side');
  const [theme, setTheme] = useState('light');
  useEffect(() => {
    Promise.all([
      makeImage(960, 640, false),
      makeImage(960, 640, true),
      // other files of the run, to compare with: a ground truth, the input
      makeImage(960, 640, false, (context, width, height) => {
        context.fillStyle = '#3e63dd';
        context.fillRect(width * 0.3, height * 0.05, width * 0.2, height * 0.2);
      }),
      makeImage(960, 640, false, context => {
        context.filter = 'blur(3px) grayscale(1)';
        context.drawImage(context.canvas, 0, 0);
      }),
    ]).then(async ([a, b, gt, input]) => {
      const raw_a = await makeRaw(a, { black: 64, seed: 3 });
      const raw_b = await makeRaw(b, {
        black: 64,
        seed: 5,
        metadata: { cfa: { pattern: 'GRBG', block: 2 }, bitDepth: 10, whiteLevel: 1023, blackLevel: 64, source: 'the playground', fields: { pattern: 'GRBG', samplePerPixel: '2x2', imageType: 'UI10', pedestal: 64 } },
      });
      raws.set(raw_a.url, raw_a);
      raws.set(raw_b.url, raw_b);
      setImages({ a, b, gt, input, raw_a: raw_a.url, raw_b: raw_b.url });
    });
  }, []);
  if (!images) return null;
  if (MANY > 2) return <div style={{ padding: 16, fontFamily: 'system-ui, sans-serif' }}><Many a={images.a} b={images.b} gt={images.gt} /></div>;
  if (PARAMS.has('layers')) return <div style={{ padding: 16, fontFamily: 'system-ui, sans-serif' }}>
    {Array.from({ length: Number(PARAMS.get('viewers') ?? 2) }, (_, i) => <Layers key={i} image={i % 2 ? LIGHT : DARK} />)}
  </div>;
  // ?edit: the editable regions alone
  if (PARAMS.has('edit')) return <div style={{ padding: 16, fontFamily: 'system-ui, sans-serif' }}><Editable image={images.a} theme={theme} /></div>;
  const regions = [{ id: 'presets', label: 'Presets', regions: [
    { x: 0, y: 213, w: 120, h: 107, label: 'Red patch' },
    { x: 0, y: 427, w: 80, h: 60, label: 'Lines' },
    { x: 520, y: 480, w: 400, h: 140, label: 'Text' },
  ] }, {
    // like annotations from another app: the whole image with the regions outlined, details on the region picked
    id: 'annotations', label: 'Annotations', section: 'Annotations', overview: true, announce: true, noun: 'annotations',
    regions: [
      { x: 30, y: 230, w: 60, h: 60, label: 'Color shift', color: '#e5484d', tags: ['chart'], fields: { Importance: 'High', score: 2.63 }, detail: 'Workspace 12', href: '#', hrefLabel: 'Open in the app' },
      { x: 540, y: 500, w: 160, h: 60, label: 'Ringing edge', color: '#30a46c', fields: { Importance: 'Low' }, detail: 'Workspace 12' },
      { x: 300, y: 60, w: 220, h: 120, label: 'Noise', fields: { Importance: 'Medium' }, detail: 'Workspace 3' },
    ],
  }];
  return <div style={{ padding: 16, fontFamily: 'system-ui, sans-serif', background: theme === 'dark' ? '#252a31' : '#fff', minHeight: '100vh' }}>
    <p>
      <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>{theme} theme</button>
    </p>
    <ImageViewer
      image={{ url: images.a, label: 'new', name: 'chart.png' }}
      reference={{ url: images.b, label: 'reference', name: 'chart.png', detail: 'The same file in the reference run' }}
      compareWith={[
        { id: 'gt/chart.png', image: images.gt, group: 'Suggested', detail: 'Same name, in gt/' },
        { id: 'input.png', image: images.input, group: 'Suggested' },
        ...[{ id: 'new', label: 'new', color: '#2d72d2' }, { id: 'reference', label: 'reference', color: '#9752fe' }].flatMap(source =>
          Array.from({ length: 30 }, (_, i) => ({ id: `${source.id}/debug/stage_${i + 1}.png`, label: `debug/stage_${i + 1}.png`, image: images.input, source, group: `Other files of ${source.label}` }))),
      ]}
      compareScopes={[
        { value: 'all', label: 'All runs', title: 'Every run compares with its own file of that name', phrase: 'in every run' },
        { value: 'run', label: 'This run', title: 'Only this run: the others keep what they compare with', phrase: 'in this run only' },
      ]}
      defaultCompared={PARAMS.get('compared')}
      defaultComparedAs={PARAMS.get('as') ?? undefined}
      defaultDiff={jsonParam('diff') ?? undefined}
      mode={mode}
      onModeChange={setMode}
      syncKey="chart"
      regionSets={regions}
      getPixels={getPixels}
      {...chartServer}
      theme={theme}
      style={{ maxWidth: 1200 }}
    />
    <h4 style={{ color: theme === 'dark' ? '#fff' : '#000' }}>Raw images: Tetra GRBG, 10-bit (the new one without metadata)</h4>
    <ImageViewer
      className="playground-raw"
      image={{ url: images.raw_a, label: 'new' }}
      reference={{ url: images.raw_b, label: 'reference' }}
      getPixels={getRawPixels}
      {...rawServer}
      defaultAnalysisValues="image"
      theme={theme}
      style={{ maxWidth: 1200 }}
    />
    <h4 style={{ color: theme === 'dark' ? '#fff' : '#000' }}>Synced with the viewer above</h4>
    <ImageViewer image={images.b} syncKey="chart" theme={theme} style={{ maxWidth: 600 }} />
    <Editable image={images.a} theme={theme} />
  </div>;
};

createRoot(document.getElementById('root')).render(<StrictMode><App /></StrictMode>);
