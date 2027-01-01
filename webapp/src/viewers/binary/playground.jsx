// A page with the binary viewer alone, on generated files: npm start, then open /binary-viewer.html
// Drop one or two files of yours on it, or ?new=<url>&ref=<url> (e.g. files in webapp/public/). ?dark for the dark theme,
// ?case= one of the names below
import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Classes } from '@blueprintjs/core';
import 'normalize.css';
import '@blueprintjs/core/lib/css/blueprint.css';
import '../../App.css';
import '../images/image-viewer-theme.css';

import { BinaryReport } from './BinaryReport';
import { bytes_source, file_source, ranged_source } from './source';

const params = new URLSearchParams(window.location.search);
if (params.has('dark')) document.documentElement.classList.add(Classes.DARK);

const W = 640, H = 480;
const noise = i => { const x = Math.sin(i * 12.9898) * 43758.5453; return x - Math.floor(x); };
const scene = (x, y) => 0.15 + 0.5 * (y / H) + 0.25 * Math.exp(-((x - 200) ** 2 + (y - 180) ** 2) / 6000) + ((x - 440) ** 2 + (y - 300) ** 2 < 5000 ? 0.25 : 0) + (x > 300 && x < 360 && y > 80 && y < 420 ? -0.12 : 0);
const pixels = (Type, scale, change = v => v) => Type.from({ length: W * H }, (_, i) => change(scale * scene(i % W, Math.floor(i / W)) + scale * 0.01 * noise(i), i));
const bytes_of = array => new Uint8Array(array.buffer);
const joined = (...parts) => { const all = new Uint8Array(parts.reduce((n, { length }) => n + length, 0)); let at = 0; for (const part of parts) { all.set(part, at); at += part.length; } return all; };
const records = change => {
  const view = new DataView(new ArrayBuffer(24 * 4000));
  for (let i = 0; i < 4000; i++) {
    const at = i * 24;
    view.setBigUint64(at, BigInt(1_700_000_000_000_000 + i * 10_000), true);
    view.setFloat32(at + 8, Math.sin(i / 90) * 4, true);
    view.setFloat32(at + 12, Math.cos(i / 90) * 4 + (change && i > 2000 ? 0.1 : 0), true);
    view.setUint16(at + 16, i % 7, true);
    view.setUint16(at + 18, 900 + 40 * noise(i), true);
    view.setUint32(at + 20, i, true);
  }
  return new Uint8Array(view.buffer);
};
const u16 = pixels(Uint16Array, 1023);
const CASES = {
  image: ['frame.bin', () => bytes_of(pixels(Uint16Array, 1023, (v, i) => (i % W > 420 && i > 200 * W ? v * 0.93 : v))), () => bytes_of(u16)],
  floats: ['depth.dat', () => bytes_of(pixels(Float32Array, 8, v => v * (1 + 1e-7))), () => bytes_of(pixels(Float32Array, 8))],
  inserted: ['log.bin', () => { const all = records(); return joined(all.subarray(0, 40_000), new TextEncoder().encode('inserted in the middle'), all.subarray(40_000)); }, () => records()],
  records: ['imu.bin', () => records(true), () => records()],
  bigendian: ['frame.bin', () => { const all = bytes_of(u16).slice(); for (let i = 0; i < all.length; i += 2) [all[i], all[i + 1]] = [all[i + 1], all[i]]; return all; }, () => bytes_of(u16)],
};
// a file of 6 GB nobody has: made as it's read
const huge = change => ranged_source({
  size: 6e9,
  fetch_range: async (from, to) => {
    const bytes = new Uint8Array(to - from);
    for (let i = 0; i < bytes.length; i++) { const at = from + i; bytes[i] = 128 + 100 * Math.sin((at % 4096) / 300) + (change && at > 3e9 ? 8 : 0) + 6 * noise(at % 99991); }
    return bytes;
  },
});
const fetched = async url => bytes_source(new Uint8Array(await (await fetch(url)).arrayBuffer()));

const Page = ({ start }) => {
  const [files, setFiles] = useState(start);
  const drop = event => {
    event.preventDefault();
    const [a, b] = event.dataTransfer.files;
    if (a) setFiles({ key: `${a.name}${a.size}`, path: a.name, first: file_source(a), second: b ? file_source(b) : null });
  };
  // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- a development page
  return <main style={{ padding: 16, minHeight: '100vh', boxSizing: 'border-box' }} onDragOver={event => event.preventDefault()} onDrop={drop}>
    <nav style={{ marginBottom: 12 }}>{[...Object.keys(CASES), 'huge'].map(name => <a key={name} style={{ marginRight: 12 }} href={`?case=${name}${params.has('dark') ? '&dark' : ''}`}>{name}</a>)}</nav>
    <BinaryReport key={files.key} {...files} initial={Object.fromEntries(['lens', 'layout', 'struct', 'at'].filter(key => params.has(key)).map(key => [key, params.get(key)]))}/>
  </main>;
};

const name = params.get('case') ?? 'image';
const start = params.has('new') ? { path: params.get('name') ?? params.get('new'), first: await fetched(params.get('new')), second: params.has('ref') ? await fetched(params.get('ref')) : null }
  : name === 'huge' ? { path: 'recording.bin', first: huge(true), second: huge(false) }
  : { path: CASES[name][0], first: bytes_source(CASES[name][1]()), second: params.has('alone') ? null : bytes_source(CASES[name][2]()) };
createRoot(document.getElementById('root')).render(<StrictMode><Page start={start}/></StrictMode>);
