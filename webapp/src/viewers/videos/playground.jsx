// A page with the video viewer alone: npm start, then open /video-viewer.html. It plays the e2e tests' videos
// (e2e/fixtures/: AV1, 320×180, 100 frames at 25 fps; the new one has a box the reference doesn't), with made-up
// server answers: what's in the files, the decoded values and where the videos differ, as VideoViewer.jsx gives them.
// ?single without a reference, ?dark for the dark theme, ?width=600 for a narrow card, ?new=<url>&ref=<url> for your
// own files (e.g. files in webapp/public/), ?offline without the server's answers (as when signed out). ?edit to mark regions
// of the video, ?edit&count=40 for that many, ?readonly to only see them; for your own files, with ?seconds=12&size=1280x720.
// The "vs" menu offers made-up other videos of the run: its input (the reference's file) and a ground truth (the new one's).
import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Classes } from '@blueprintjs/core';
import 'normalize.css';
import '@blueprintjs/core/lib/css/blueprint.css';
import '../../App.css';
import '../images/image-viewer-theme.css';

import { describeWhen } from './loops';
import { VideoCompare } from './VideoCompare';
import { manyRegions, useDemoApp } from '../timeline/demo';
import fixture_new from '../../../e2e/fixtures/video-new.mp4?url';
import fixture_ref from '../../../e2e/fixtures/video-reference.mp4?url';

const params = new URLSearchParams(window.location.search);
if (params.has('dark')) document.documentElement.classList.add(Classes.DARK);
const own = params.has('new');
const offline = params.has('offline') || own;

// What the server reads from the fixtures (backend/backend/videos.py), as in e2e/videos.spec.js
const info = {
  container: 'mov,mp4,m4a,3gp,3g2,mj2', codec: 'av1', profile: 'Main', pix_fmt: 'yuv420p', bit_depth: 8,
  chroma_subsampling: '4:2:0', channels: ['Y', 'Cb', 'Cr'], color_range: 'limited', color_matrix: null,
  width: 320, height: 180, fps: 25, variable_frame_rate: false, duration: 4, frame_count: 100, bit_rate: 22000,
  keyframes: [0, 25, 50, 75], lossless: null, audio: [], times: Array.from({ length: 100 }, (_, i) => i / 25),
};
// Made-up decoded values: a gradient
const getPixels = async (frame, { x, y, w, h }) => {
  const data = new Uint8Array(w * h * 3);
  for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) {
    const k = 3 * (j * w + i);
    data[k] = (x + i + frame.frame) % 256;
    data[k + 1] = (y + j) % 256;
    data[k + 2] = 128;
  }
  return { data, width: w, height: h, channels: 3, mode: 'Y Cb Cr, 8-bit' };
};
// Made-up differences: more and more, with a peak at frame 74, around the box. In the list: every frame, a period, an instant
const frames = Array.from({ length: 100 }, (_, i) => {
  const max = i === 74 ? 141 : 40 + i;
  return {
    time: i / 25, ref: i, type: i % 25 ? 'P' : 'I', ref_type: i % 25 ? 'P' : 'I', psnr: 45 - i / 10, max, changed: 0.03,
    value: max / 255, regions: [{ x: 200, y: 100, w: 80, h: 60, value: max / 255, diff: 1 }],
  };
});

const marks = params.has('edit') || params.has('readonly');
const seconds = Number(params.get('seconds') ?? 4);
const [width, height] = (params.get('size') ?? '320x180').split('x').map(Number);
// some about the whole picture, the others a box
const annotated = manyRegions(Number(params.get('count') ?? 4), seconds, i => i % 3 === 0 ? {}
  : { x: Math.round((i * 0.37 % 0.7) * width), y: Math.round((i * 0.53 % 0.7) * height), w: Math.round(width * 0.25), h: Math.round(height * 0.25) });

const Playground = () => {
  const [marked, around] = useDemoApp(annotated, { readOnly: params.has('readonly') });
  const [state, setState] = useState({ loading: false, frames: null });
  const differences = params.has('single') ? null : {
    frames: state.frames,
    loading: state.loading,
    load: offline ? undefined : () => {
      setState({ loading: true, frames: null });
      setTimeout(() => setState({ loading: false, frames }), 600);
    },
    error: offline ? 'Sign in (in the sidebar) to compare the decoded frames of the videos' : undefined,
    summary: 'Differ in 100 of 100 frames · most at frame 74 (by 141)',
  };
  const box = { x: 200, y: 100, w: 80, h: 60 };
  const regions = state.frames ? [
    { ...box, value: 141 / 255, frame: 74, start: 0, end: 99, color: '#fcffa4' },
    { ...box, x: 40, y: 20, value: 0.3, frame: 40, start: 38, end: 47, color: '#f98e09' },
    { ...box, x: 120, y: 60, value: 0.2, frame: 60, start: 60, end: 60, color: '#bc3754' },
  ].map((region, i) => {
    const name = `#${i + 1} · diff ${Math.round(100 * region.value)}%`;
    return { ...region, name, label: `${name} · ${describeWhen(region, info.times)}` };
  }) : undefined;
  const card_width = params.get('width');
  return <div style={{ padding: 16, maxWidth: 1280, margin: '0 auto', background: 'var(--qa-background)', minHeight: '100vh' }}>
    <h1 className="qa-h3" style={{ marginTop: 0 }}>video.mp4</h1>
    <VideoCompare
      className="qaboard-image-viewer qaboard-video-viewer"
      style={{ width: card_width ? Number(card_width) : '100%', maxWidth: '100%' }}
      video={{ url: params.get('new') ?? fixture_new, label: 'agent/denoiser', color: '#2d72d2', textColor: '#fff', info: offline ? undefined : info }}
      reference={params.has('single') ? null : { url: params.get('ref') ?? fixture_ref, label: 'main', color: '#c87619', textColor: '#fff', info: offline ? undefined : info }}
      quietToolbar
      {...(marks ? marked : {})}
      getPixels={offline ? undefined : getPixels}
      decodedUnavailable={offline ? 'Sign in (in the sidebar) to read the decoded values of the frames' : undefined}
      differences={differences}
      regionSets={params.has('single') ? [] : [{ id: 'auto-video', label: 'Differences, whole video', regions, loading: state.loading, load: differences?.load }]}
      compareWith={[
        { id: 'input', label: 'input', group: 'Suggested', detail: "The run's input: aisle-drive.mp4", video: { url: params.get('ref') ?? fixture_ref, info: offline ? undefined : info } },
        { id: 'gt/video.mp4', group: 'Suggested', detail: 'Same name, in gt/', video: { url: params.get('new') ?? fixture_new, info: offline ? undefined : info } },
      ]}
      compareScopes={[
        { value: 'all', label: 'All runs', title: 'Every run compares with its own file of that name', phrase: 'in every run' },
        { value: 'run', label: 'This run', title: 'Only this run: the others keep what they compare with', phrase: 'in this run only' },
      ]}
    />
    {marks && around}
    <p className="qa-muted" data-dev>Below the viewer: the page scrolls.</p>
  </div>;
};

createRoot(document.getElementById('root')).render(<StrictMode><Playground /></StrictMode>);
