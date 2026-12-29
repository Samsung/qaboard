// A page with the recording viewer alone: npm start, then open /recording-viewer.html
// It opens the fixtures' recordings (tests/fixtures/recordings/, written by make.py there): a robot whose odometry
// drifts, against the reference's. ?dark for the dark theme, ?single without a reference, ?new=<url>&ref=<url> for
// your own files (e.g. files in webapp/public/), ?height=700, ?time=end (or start, or seconds), ?camera=above,
// ?new_label=&ref_label=.
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { Classes } from '@blueprintjs/core';
import "normalize.css";
import "@blueprintjs/core/lib/css/blueprint.css";
import "../../App.css";

import { RecordingViewer } from './RecordingViewer';
import fixture_new from '../../../../tests/fixtures/recordings/new.mcap?url';
import fixture_ref from '../../../../tests/fixtures/recordings/reference.mcap?url';
import { side_color } from '../../design/sideColors';

const params = new URLSearchParams(window.location.search);
if (params.has('dark')) {
  document.documentElement.classList.add(Classes.DARK);
  document.body.style.background = '#1c2127';
}
const absolute = url => new URL(url, window.location.href).href;
const src = absolute(params.get('new') ?? fixture_new);
const src_ref = params.has('single') ? undefined : absolute(params.get('ref') ?? fixture_ref);
const labels = {
  new: params.get('new_label') ?? 'odometry/imu-fusion', reference: params.get('ref_label') ?? 'main',
  colors: { new: side_color(0), reference: side_color(1) },
};
const time = params.get('time') ?? undefined;

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <div style={{ padding: 16 }}>
      <RecordingViewer src={src} src_ref={src_ref} labels={labels} height={parseInt(params.get('height') ?? '560', 10)} time={time} camera={params.get('camera') ?? undefined}/>
    </div>
  </StrictMode>
);
