// The landing page's showcase of the viewers: a tab per kind of output, and in each, a picture per thing you can do.
// Every tab's text is in the page, only the picture shown is loaded; clips load and play when in view (see Clip).
// Every claim is checked against the web app's code: see website/STYLE.md#claims.
import React, {useState, type ReactElement, type ReactNode} from 'react';
import clsx from 'clsx';
import Link from '@docusaurus/Link';
import Shot from '@site/src/components/Shot';
import Clip from '@site/src/components/Clip';
import Fit from './Fit';
import {useTabs} from './useTabs';
import styles from './Viewers.module.css';

// `media`: what shows when the point is picked, the first one's at first
type Point = {term: string; text: ReactNode; media: ReactElement<{id: string}>};
type Viewer = {
  name: string;
  icon: ReactNode;
  title: string;
  lead: ReactNode;
  points: Point[];
  link: string;
  linkLabel: string;
};

// 24x24 line icons, drawn with currentColor
const icon = (paths: ReactNode) => (
  <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    {paths}
  </svg>
);

const VIEWERS: Viewer[] = [
  {
    name: 'Images',
    icon: icon(
      <>
        <rect x="3" y="4" width="18" height="16" rx="2" />
        <circle cx="9" cy="10" r="2" />
        <path d="m21 16-5-5-9 9" />
      </>,
    ),
    title: 'Down to the pixel, in both images at once',
    lead: 'Zoom in on one image and the other follows. What differs is a click away.',
    points: [
      {
        term: 'Wipe, flip, difference',
        text: 'Side by side, one over the other, or only what changed: perceptual, ΔE 2000, absolute or signed. Or a blind test, to pick the better one without bias.',
        media: <Clip id="commit/image-compare-modes" caption="" />,
      },
      {
        term: '113 megapixels',
        text: 'From a whole test wall to single pixels: only the tiles on screen load.',
        media: <Clip id="commit/deep-zoom" caption="" />,
      },
      {
        term: 'Detections and labels',
        text: 'What the new model found, what the last one found, and the ground truth, as layers on the same image.',
        media: <Shot id="commit/image-layers" caption="" />,
      },
      {
        term: 'Profiles and statistics',
        text: 'Histograms, SNR, and the values along a row or a column, for the part you look at.',
        media: <Shot id="commit/image-profiles" caption="" />,
      },
      {
        term: 'Raw sensor data',
        text: 'The file’s own values, 16-bit or float included, per channel of the color filter array.',
        media: <Shot id="commit/image-raw-values" caption="" />,
      },
      {
        term: 'Every stage of the pipeline',
        text: 'A slider goes from the raw mosaic to the final image, on the same crop: find the stage that broke it.',
        media: <Clip id="landing/every-stage" caption="" />,
      },
    ],
    link: '/docs/user-guide/image-viewer',
    linkLabel: 'The image viewer',
  },
  {
    name: 'Videos',
    icon: icon(
      <>
        <rect x="3" y="5" width="18" height="14" rx="2" />
        <path d="M10 9.5v5l4.5-2.5z" />
      </>,
    ),
    title: 'The same frame, on both sides',
    lead: 'New and reference play in sync. Pause, step frame by frame, zoom, wipe or diff them like images.',
    points: [
      {
        term: 'Compare while it plays',
        text: 'A wipe over moving video, then the difference of the frame you stopped on.',
        media: <Clip id="commit/video-compare" caption="" />,
      },
      {
        term: 'Jump to where they differ',
        text: 'The server compares every decoded frame. The timeline shows how much each one differs, and a key goes to the next peak.',
        media: <Shot id="commit/video-differences" caption="" />,
      },
      {
        term: 'What’s in the files',
        text: 'Codec, pixel format, chroma subsampling, color range, keyframes and dropped frames, with what differs highlighted.',
        media: <Shot id="commit/video-properties" caption="" />,
      },
    ],
    link: '/docs/user-guide/video-viewer',
    linkLabel: 'The video viewer',
  },
  {
    name: 'Robotics and 3D',
    icon: icon(
      <>
        <path d="m12 3 8 4.5v9L12 21l-8-4.5v-9z" />
        <path d="m12 12 8-4.5M12 12v9m0-9L4 7.5" />
      </>,
    ),
    title: 'See the moment the robot got lost',
    lead: 'A firmware change accepts false loop closures, and the map the robot builds twists away from the real walls.',
    points: [
      {
        term: 'Replay both recordings',
        text: 'MCAP files with ROS 2 or Foxglove messages, or Rerun’s: 3D, cameras and plots, at the same time and from the same viewpoint. The real walls are in green.',
        media: <Shot id="commit/recording" caption="" />,
      },
      {
        term: 'Trajectories, axis by axis',
        text: 'Position and orientation over time, and the path in 3D, with the ground truth: find when it drifts.',
        media: <Shot id="commit/trajectory-6dof" caption="" />,
      },
      {
        term: 'What the robot saw then',
        text: 'The depth camera next to the path so far, in sync with the reference’s, frame by frame.',
        media: <Clip id="commit/video-sync" caption="" />,
      },
      {
        term: 'How far off the map is',
        text: 'Point clouds on the same axes. Color them by their distance to the ground truth to read the error.',
        media: <Shot id="commit/pointcloud" caption="" />,
      },
    ],
    link: '/docs/use-cases/robotics-3d',
    linkLabel: 'The robotics use case',
  },
  {
    name: 'LLM conversations',
    icon: icon(
      <>
        <path d="M4 5h11v8H9l-3 3v-3H4z" />
        <path d="M18 9h2v8h-2v3l-3-3h-4v-1" />
      </>,
    ),
    title: 'Where the agent took another path',
    lead: 'To save tokens, a change shortened the tools’ descriptions and turned off a confirmation check. The assistant then reboots a robot without asking.',
    points: [
      {
        term: 'Turn by turn, against the reference',
        text: 'Messages and tool calls aligned with the reference’s: go straight to the first difference. The prompt and the tools’ definitions open when they changed.',
        media: <Shot id="commit/transcript" caption="" />,
      },
      {
        term: 'Your own report per task',
        text: 'Each check, passed or failed and why, as a page your code writes.',
        media: <Shot id="commit/agent-report" caption="" />,
      },
    ],
    link: '/docs/use-cases/agent-evals',
    linkLabel: 'The agent evals use case',
  },
  {
    name: 'Performance',
    icon: icon(<path d="M12 3c.6 3.2 4.8 5.2 4.8 10a4.8 4.8 0 0 1-9.6 0c0-2.4 1.3-3.9 2.4-5 .2 1.5.9 2.5 1.8 3 .2-2.7-.4-5.4.6-8z" />),
    title: 'Which function made it slow',
    lead: 'A shared cache saves CPU, and requests start to queue behind its lock. The files your profiler and your benchmarks already write show it.',
    points: [
      {
        term: 'Flame graph diffs',
        text: 'Red takes a bigger share, blue a smaller one, orange is new. A table ranks the functions.',
        media: <Shot id="commit/flame-top-functions" caption="" />,
      },
      {
        term: 'The latency tail',
        text: 'Percentiles out to the far tail, with the reference’s on the same axes.',
        media: <Shot id="commit/latency-cdf" caption="" />,
      },
      {
        term: 'Benchmarks, without the noise',
        text: 'pytest-benchmark, Google Benchmark, Criterion, JMH, k6...: a change within the measured spread stays gray.',
        media: <Shot id="commit/benchmarks" caption="" />,
      },
    ],
    link: '/docs/user-guide/other-viewers#flame-graphs',
    linkLabel: 'Flame graphs and benchmarks',
  },
  {
    name: 'Plots and tests',
    icon: icon(
      <>
        <path d="M4 4v16h16" />
        <path d="m7.5 15 3.5-4.5 3 3 5-6.5" />
      </>,
    ),
    title: 'Your plots and reports, compared',
    lead: 'Save the plot you already draw or the report your tests already write. QA-Board adds the reference’s.',
    points: [
      {
        term: 'Plots, overlaid',
        text: 'The reference’s curves on the same axes, dashed: here precision and recall, per class.',
        media: <Shot id="commit/plotly-overlay" caption="" />,
      },
      {
        term: 'Test reports',
        text: 'What started failing, what got fixed, and what quietly disappeared. JUnit, go test, TRX, CTRF, TAP, Allure.',
        media: <Shot id="commit/junit-viewer" caption="" />,
      },
      {
        term: 'What a training logged',
        text: 'Its images, sounds, tables and histograms at each step, on one timeline.',
        media: <Shot id="runs/logged-media" caption="" />,
      },
    ],
    link: '/docs/user-guide/other-viewers',
    linkLabel: 'All the other viewers',
  },
];

// The viewers without a picture here: [what people call it, where it's explained]
const MORE: [string, string][] = [
  ['Sounds', 'audio'],
  ['Medical and microscopy volumes', 'volumes'],
  ['Simulation and weather fields', 'fields'],
  ['CSV files and tables', 'csv'],
  ['Circuit simulations, S-parameters', 'signals'],
  ['A robot’s events', 'events'],
  ['Binary files', 'binary-files'],
  ['HTML reports', 'html-reports'],
  ['Text and logs', 'text'],
];

function Panel({viewer, active}: {viewer: Viewer; active: boolean}) {
  const [picked, setPicked] = useState(0);
  return (
    <>
      <div className={styles.text}>
        <h3 className={styles.title}>{viewer.title}</h3>
        <p className={styles.lead}>{viewer.lead}</p>
        <ul className={styles.points}>
          {viewer.points.map(({term, text}, index) => (
            <li key={term} className={clsx(index === picked && styles.picked)}>
              <button type="button" aria-pressed={index === picked} onClick={() => setPicked(index)}>
                {term}
              </button>
              <span>{text}</span>
            </li>
          ))}
        </ul>
        <Link to={viewer.link}>{viewer.linkLabel} →</Link>
      </div>
      {/* Only the picture shown is in the page: the others load when picked */}
      {active && (
        <div className={styles.media} key={picked}>
          <Fit>{viewer.points[picked].media}</Fit>
        </div>
      )}
    </>
  );
}

export default function Viewers() {
  const {selected, tabListProps, tabProps, panelProps} = useTabs(VIEWERS.length, 'Viewers');
  return (
    <div>
      <div className={styles.tabs} {...tabListProps}>
        {VIEWERS.map((v, index) => (
          <button key={v.name} {...tabProps(index)} className={clsx(styles.tab, index === selected && styles.tabSelected)}>
            {v.icon}
            <span>{v.name}</span>
          </button>
        ))}
      </div>
      {VIEWERS.map((viewer, index) => (
        <div key={viewer.name} className={styles.panel} {...panelProps(index)}>
          <Panel viewer={viewer} active={index === selected} />
        </div>
      ))}
      <div className={styles.more}>
        <span id="more-viewers">It also opens</span>
        <ul aria-labelledby="more-viewers">
          {MORE.map(([label, anchor]) => (
            <li key={anchor}>
              <Link to={`/docs/user-guide/other-viewers#${anchor}`}>{label}</Link>
            </li>
          ))}
        </ul>
      </div>
      <Link to="/docs/get-started/playground" className={styles.tryIt}>Try the viewers in your browser, with your files too →</Link>
    </div>
  );
}
