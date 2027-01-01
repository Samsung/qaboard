// "What you can do with it": a topic per job, to pick what interests you. On wide screens, the list is on the left and the
// open topic on the right; on phones, each topic opens under its name (buttons with aria-expanded, not tabs).
// Every topic's text is in the page, the others `hidden`: search engines and AI assistants read them all. Only the open
// topic's media is loaded. Every claim is in the page its links go to: see website/STYLE.md#claims.
import React, {useId, useState, type ReactElement, type ReactNode} from 'react';
import clsx from 'clsx';
import Link from '@docusaurus/Link';
import Shot from '@site/src/components/Shot';
import Clip from '@site/src/components/Clip';
import StatusBadge from '@site/src/components/StatusBadge';
import Fit from './Fit';
import styles from './Topics.module.css';

type Topic = {
  name: string;
  title: string;
  text: ReactNode;
  links: [label: string, to: string][];   // the first one is the page to start with
  media: ReactElement<{id: string}>;
  experimental?: boolean;
};

const TOPICS: Topic[] = [
  {
    name: 'Metrics',
    title: 'See which inputs got better, and which got worse',
    text: 'An average hides the one case that matters. QA-Board compares metric by metric and input by input, puts first what broke or missed its target, and opens the outputs next to the table when you click a row.',
    links: [
      ['Metrics', '/docs/user-guide/metrics'],
      ['Several references at once', '/docs/user-guide/comparing-results#several-references'],
      ['BD-rate, NDCG, AP: your field’s scores', '/docs/scoring'],
    ],
    media: <Shot id="commit/run-pane" caption="" />,
  },
  {
    name: 'File diffs',
    title: 'Know exactly which files changed',
    text: 'Only the output files that changed, each diffed with the reference’s: register dumps, configurations, images, binary files. For a refactoring or a hardware model, fail the CI as soon as one byte differs.',
    links: [
      ['Output files', '/docs/user-guide/files'],
      ['Bit accuracy', '/docs/bit-accuracy'],
      ['Binary files', '/docs/user-guide/other-viewers#binary-files'],
    ],
    media: <Clip id="commit/bit-accuracy-diff" caption="" />,
  },
  {
    name: 'Quality gate',
    title: 'Stop a regression before it’s merged',
    text: 'Write how much each metric may move, for all inputs or for one. The CI job fails when a change goes over, and the pull request gets a comment with what broke and a link to see why.',
    links: [
      ['The quality gate', '/docs/quality-gate'],
      ['On pull requests', '/docs/quality-gate-pull-requests'],
      ['Recipes: noise, safety, drift', '/docs/quality-gate#recipes'],
    ],
    media: <Shot id="ci/pr-comment" caption="" />,
    experimental: true,
  },
  {
    name: 'Tuning',
    title: 'Find better parameters, and see what each one does',
    text: 'Start a grid or an automated search from the browser. Then read which parameters matter, see the trade-offs, and move a slider to watch the output change in place.',
    links: [
      ['Tuning, step by step', '/docs/user-guide/tuning'],
      ['Automated tuning', '/docs/user-guide/automated-tuning'],
      ['See what a parameter does', '/docs/user-guide/tuning#by-parameters'],
    ],
    media: <Clip id="tuning/by-parameters" caption="" />,
  },
  {
    name: 'Trends',
    title: 'Find the commit that changed it',
    text: 'Follow a metric, a test or a benchmark commit after commit. Hover the jump to see the commit that caused it, with its outputs before and after.',
    links: [
      ['Trends', '/docs/user-guide/trends'],
      ['Find a regression', '/docs/user-guide/trends#find-a-regression'],
      ['Milestones and releases', '/docs/user-guide/milestones'],
    ],
    media: <Clip id="history/find-regression" caption="" />,
  },
  {
    name: 'Test data',
    title: 'Turn the hard cases into a test set',
    text: 'Every input your runs used is there to browse, with nothing to register. Filter by metadata, mark what matters on an image, a sound or a video, save a versioned collection, and test every commit on it.',
    links: [
      ['Work with your data', '/docs/user-guide/data'],
      ['Mark regions', '/docs/user-guide/annotations'],
      ['Collections', '/docs/user-guide/inputs-and-collections'],
    ],
    media: <Shot id="inputs/annotate" caption="" />,
  },
  {
    name: 'Trainings',
    title: 'Compare trainings, then what the model does',
    text: (
      <>
        Log from your training loop with <code>qaboard.start_run()</code>. Compare curves, seeds and checkpoints whatever
        their commit, then evaluate the best one on your test set like any other change.
      </>
    ),
    links: [
      ['Deep learning', '/docs/deep-learning'],
      ['The Runs page', '/docs/user-guide/runs'],
      ['Coming from W&B or MLflow', '/docs/coming-from-other-tools'],
    ],
    media: <Shot id="runs/experiments" caption="" />,
  },
  {
    name: 'Coding agents',
    title: 'Check what agents change, with the same evidence',
    text: 'Here an agent was asked to get the CI green, and removed the failing tests. Agents read the same comparisons as people, from the command line or over MCP (experimental), and a person decides what ships.',
    links: [
      ['With a coding agent', '/docs/agents'],
      ['The MCP server', '/docs/mcp'],
      ['The whole story', '/docs/use-cases/software-quality'],
    ],
    media: <Shot id="commit/deleted-tests" caption="" />,
  },
  {
    name: 'Clusters and CI',
    title: 'Run hundreds of inputs where your compute is',
    text: 'The same command runs a batch on your computer, on LSF, Slurm or Kubernetes, or in CI. Logs are live, and when LSF kills a run, its log says why and what to change.',
    links: [
      ['Pick a runner', '/docs/runners'],
      ['Run in CI', '/docs/ci-integration'],
      ['Pipelines', '/docs/pipelines'],
    ],
    media: <Shot id="logs/lsf-hints" caption="" />,
  },
  {
    name: 'Many teams, one server',
    title: 'Run it for the whole company',
    text: 'Projects have owners, members and roles. See what takes space and whose it is, set quotas, delete old outputs automatically, and keep an audit log of who changed what.',
    links: [
      ['Set up a server', '/docs/deploy'],
      ['Who sees which project', '/docs/backend-admin/project-access'],
      ['Storage and quotas', '/docs/user-guide/storage-usage'],
    ],
    media: <Shot id="storage/batches" caption="" />,
  },
];

export default function Topics() {
  // One is open; on phones, a second tap closes it (null). Wide screens always have one open
  const [open, setOpen] = useState<number | null>(0);
  const id = useId();
  return (
    <div className={styles.topics} style={{'--qb-topics': TOPICS.length} as React.CSSProperties}>
      {TOPICS.map((topic, index) => {
        const selected = index === open;
        const [[label, to], ...more] = topic.links;
        return (
          <React.Fragment key={topic.name}>
            <h3 className={styles.heading}>
              <button
                type="button"
                id={`${id}-${index}`}
                className={clsx(styles.topic, selected && styles.selected)}
                aria-expanded={selected}
                aria-controls={`${id}-panel-${index}`}
                onClick={() => setOpen(selected && window.matchMedia('(max-width: 996px)').matches ? null : index)}>
                <span>{topic.name}</span>
                <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                  <path d="m9 5 7 7-7 7" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            </h3>
            <div className={styles.panel} id={`${id}-panel-${index}`} role="region" aria-labelledby={`${id}-${index}`} hidden={!selected}>
              <p className={styles.title}>
                {topic.title} {topic.experimental && <StatusBadge status="experimental" />}
              </p>
              <p className={styles.text}>{topic.text}</p>
              <ul className={styles.links}>
                <li><Link to={to}>{label} →</Link></li>
                {more.map(([label, to]) => <li key={to}><Link to={to}>{label}</Link></li>)}
              </ul>
              {selected && <Fit>{topic.media}</Fit>}
            </div>
          </React.Fragment>
        );
      })}
    </div>
  );
}
