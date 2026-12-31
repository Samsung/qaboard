// The landing page (docs/docs-overhaul-plan.md §6). Every claim here is shipped, or labeled: see website/STYLE.md.
// Media ids are literals, so the docs build checks them (plugins/media); unpublished ones show as placeholders.
// Budgets: the hero poster is the LCP element, media have their size before they load (no layout shift), clips only
// load and play when in view, and in the loop and the viewers' tabs, only the selected tab's media is in the page.
// Positioning (website/STYLE.md, "Positioning"): quality tracking for anything teams measure, reviewed by people and
// coding agents alike, proven in production at Samsung.
// Order: who it's for and what they see (hero), proof, where to start (one entry point per docs section), the problem,
// the loop, how to set it up, people and agents, the viewers, your inputs, the details, use cases, production, the stack, then how to
// reach the maintainers, the roadmap and the release notes.
import CodeBlock from '@theme/CodeBlock';
import React, {type ReactNode} from 'react';
import clsx from 'clsx';
import Layout from '@theme/Layout';
import Head from '@docusaurus/Head';
import Link from '@docusaurus/Link';
import useGlobalData from '@docusaurus/useGlobalData';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';
import useBrokenLinks from '@docusaurus/useBrokenLinks';
import Shot from '@site/src/components/Shot';
import Clip from '@site/src/components/Clip';
import StatusBadge from '@site/src/components/StatusBadge';
import Viewers from '@site/src/components/landing/Viewers';
import {useTabs} from '@site/src/components/landing/useTabs';
import styles from './index.module.css';

const GITHUB = 'https://github.com/Samsung/qaboard';

// The maintainers' contact (docusaurus.config.ts customFields.contact): null in the builds for a site's own web app
// (QABOARD_SITE), whose users get help from their site's admins
function useContact(): string | null {
  const {siteConfig} = useDocusaurusContext();
  return (siteConfig.customFields?.contact as string | null | undefined) ?? null;
}

function GitHubIcon() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
      <path
        fill="currentColor"
        d="M12 .3a12 12 0 0 0-3.8 23.4c.6.1.8-.3.8-.6v-2c-3.3.7-4-1.6-4-1.6-.6-1.4-1.4-1.8-1.4-1.8-1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.8 1.3 3.5 1 0-.8.4-1.3.7-1.6-2.7-.3-5.5-1.3-5.5-6 0-1.2.5-2.3 1.3-3.1-.2-.4-.6-1.6 0-3.2 0 0 1-.3 3.4 1.2a11.5 11.5 0 0 1 6 0c2.3-1.5 3.3-1.2 3.3-1.2.6 1.6.2 2.8 0 3.2.9.8 1.3 1.9 1.3 3.2 0 4.6-2.8 5.6-5.5 5.9.5.4.9 1.1.9 2.2v3.3c0 .3.1.7.8.6A12 12 0 0 0 12 .3"
      />
    </svg>
  );
}

// One line to paste to a coding agent: the skill says what to ask the person (which server, which inputs, which targets)
const AGENT_PROMPT = 'Read https://raw.githubusercontent.com/Samsung/qaboard/master/skills/qaboard-integration/SKILL.md and integrate this project with QA-Board.'

function SectionHeader({eyebrow, title, children}: {eyebrow?: string; title: string; children?: ReactNode}) {
  return (
    <div className={styles.sectionHeader}>
      {eyebrow && <p className={styles.eyebrow}>{eyebrow}</p>}
      <h2 className={styles.sectionTitle}>{title}</h2>
      {children && <p className={styles.sectionLead}>{children}</p>}
    </div>
  );
}

// Who it's for: each links to its use case
const AUDIENCES = [
  {label: 'Camera and ISP', to: '/docs/use-cases/image-quality'},
  {label: 'Computer vision and ML', to: '/docs/use-cases/detection-eval'},
  {label: 'Robotics', to: '/docs/use-cases/robotics-3d'},
  {label: 'Embedded', to: '/docs/bit-accuracy'},
  {label: 'Performance', to: '/docs/use-cases/serving-latency'},
  {label: 'Software quality', to: '/docs/use-cases/software-quality'},
  {label: 'LLM agents', to: '/docs/use-cases/agent-evals'},
];

function Hero() {
  const contact = useContact();
  return (
    <header className={styles.hero}>
      <div className={clsx('container', styles.heroInner)}>
        <div className={styles.heroText}>
          <p className={styles.eyebrow}>Quality tracking for people and agents</p>
          <h1 className={styles.heroTitle}>
            Tests tell you it runs. <span className={styles.heroAccent}>QA-Board shows you it&apos;s better.</span>
          </h1>
          <p className={styles.heroLead}>
            Every change runs on your test set, whether a person or a coding agent wrote it. QA-Board puts its outputs
            and metrics next to the reference&apos;s (images, videos, point clouds, plots, flame graphs, benchmarks,
            test reports and logs) so everyone sees what changed, agrees it&apos;s better, and ships it.
          </p>
          <div className={styles.audience}>
            <span className={styles.audienceLabel} id="hero-audience">
              For
            </span>
            <ul aria-labelledby="hero-audience">
              {AUDIENCES.map(({label, to}) => (
                <li key={label}>
                  <Link to={to}>{label}</Link>
                </li>
              ))}
            </ul>
          </div>
          <p className={styles.heroTags}>Open source · self-hosted · git-native</p>
          <div className={styles.ctas}>
            <Link className="button button--primary button--lg" to="/docs/get-started/quickstart">
              Run it locally
            </Link>
            {/* The entry points by job, right below: a plain anchor, the docs' link checker only knows headings */}
            <a className="button button--secondary button--lg" href="#start-here">
              Where to start
            </a>
            <Link className={styles.githubLink} href={GITHUB}>
              <GitHubIcon />
              Star on GitHub
            </Link>
          </div>
          {contact && (
            <p className={styles.heroHelp}>
              Setting it up for your team? See <a href="#start-small">the steps</a>. The maintainers help you get
              started: <a href="#get-in-touch">get in touch</a>.
            </p>
          )}
        </div>
        <div className={styles.heroMedia}>
          <Clip id="landing/hero" priority caption="" />
        </div>
      </div>
    </header>
  );
}

// The numbers are the maintainers', from Samsung's production server
const PROOF = [
  {title: '40M+ runs', text: 'Saved and reviewed in production at Samsung'},
  {title: '~50 projects', text: 'On Samsung’s central quality platform'},
  {title: 'Since 2018', text: 'In daily use by Samsung’s teams'},
  {title: 'Open source', text: 'Apache 2.0, self-hosted: your results stay on your network'},
];

function ProofStrip() {
  return (
    <section className={styles.proof} aria-label="About QA-Board">
      <ul className={clsx('container', styles.proofList)}>
        {PROOF.map(({title, text}) => (
          <li key={title} className={styles.proofItem}>
            <strong>{title}</strong>
            <span>{text}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

type EntryPoint = {audience: string; title: string; text: ReactNode; to: string; linkLabel: string};

// One per docs section (sidebars.ts), in the reader's words: the same jobs as docs/get-started/overview.mdx
const ENTRY_POINTS: EntryPoint[] = [
  {
    audience: 'Look at results',
    title: 'Review what your team produced',
    text: 'Open a commit, compare it with the reference, zoom into its images in sync, find the commit that changed a metric. Nothing to install.',
    to: '/docs/user-guide/overview',
    linkLabel: 'The user guide',
  },
  {
    audience: 'Integrate a project',
    title: 'Send your project’s results',
    text: (
      <>
        Wrap your code with <code>qa</code>, step by step, or log from your training loop. Your integration decides
        what the web app shows: your metrics and targets, the viewer each output needs, batches on your cluster and in
        CI, tuning, a quality gate (experimental).
      </>
    ),
    to: '/docs/introduction',
    linkLabel: 'Project integration',
  },
  {
    audience: 'Coding agents',
    title: 'Let an agent integrate it',
    text: 'Give a coding agent such as Claude Code the integration skill: it wraps your code, declares metrics and visualizations, sets up CI, and checks its work. You review the change.',
    to: '/docs/agents',
    linkLabel: 'Integrate with a coding agent',
  },
  {
    audience: 'Run a server',
    title: 'Set it up for your team',
    text: 'Docker Compose or the Helm chart, on your machines. Add single sign-on, project roles, backups and monitoring when you need them.',
    to: '/docs/deploy',
    linkLabel: 'Admin',
  },
];

function StartHere() {
  // The hero links to it: tell the build's link checker it exists
  useBrokenLinks().collectAnchor('start-here');
  return (
    <section id="start-here" className={styles.section}>
      <div className="container">
        <SectionHeader eyebrow="Where to start" title="What do you want to do?">
          The docs have a section for each job. Trying it first? <Link to="/docs/get-started/quickstart">Run it on
          your computer</Link> with demo projects.
        </SectionHeader>
        <ul className={clsx(styles.cards, styles.cardsFour)}>
          {ENTRY_POINTS.map(({audience, title, text, to, linkLabel}) => (
            <li key={title} className={styles.card}>
              <span className={styles.cardAudience}>{audience}</span>
              <h3 className={styles.cardTitle}>
                <Link to={to} className={styles.cardLink}>
                  {title}
                </Link>
              </h3>
              <p className={styles.cardText}>{text}</p>
              <span className={styles.entryMore} aria-hidden="true">
                {linkLabel} →
              </span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

const PAINS = [
  'Metrics pasted into a spreadsheet, a week after someone ran them.',
  'Screenshots in a chat thread, to argue which version looks better.',
  'A dashboard someone maintains on weekends, for one project.',
  'A coding agent that says its change is better, with nothing to check it against.',
];

function InHouse() {
  return (
    <section className={styles.section}>
      <div className="container">
        <SectionHeader title="You already built half of this">
          Every team that cares about quality ends up with its own tools to look at results. They fit, at first.
        </SectionHeader>
        <ul className={styles.painList}>
          {PAINS.map(pain => (
            <li key={pain} className={styles.pain}>
              {pain}
            </li>
          ))}
        </ul>
        <p className={styles.painAnswer}>
          QA-Board is what those tools become after years of use on dozens of projects: one place where each
          commit&apos;s outputs and metrics sit next to the reference&apos;s, for everyone on the team and for their
          agents.
        </p>
      </div>
    </section>
  );
}

type Step = {name: string; title: string; text: ReactNode; link: string; linkLabel: string; media: ReactNode; experimental?: boolean};

const STEPS: Step[] = [
  {
    name: 'Run',
    title: 'Run your code on your test set',
    text: (
      <>
        Wrap your code with <code>qa</code> and run it on a batch of inputs: on your computer, on a cluster (LSF, Dask,
        Celery, Kubernetes) or in CI on every push.
      </>
    ),
    link: '/docs/get-started/tutorial',
    linkLabel: 'Put your project on QA-Board',
    media: <Clip id="cli/batch" caption="" />,
  },
  {
    name: 'Compare',
    title: 'Compare every commit with a reference',
    text: 'Each commit against the reference branch or a milestone: every metric, run by run, green when it got better and red when it got worse.',
    link: '/docs/user-guide/commit-page',
    linkLabel: 'The commit page',
    media: <Clip id="commit/compare-tour" caption="" />,
  },
  {
    name: 'Look',
    title: 'Look at the outputs themselves',
    text: 'Images and videos side by side, wiped or diffed, zoomed in sync down to the pixel. Point clouds and trajectories, plots overlaid, flame graphs diffed, reports, logs and text.',
    link: '#viewers',
    linkLabel: 'Every viewer, below',
    media: <Clip id="commit/image-diff" caption="" />,
  },
  {
    name: 'Find',
    title: 'Find the commit that changed it',
    text: 'Trends follows a metric across commits, input by input. Hover along the line to see each commit’s outputs.',
    link: '/docs/user-guide/trends',
    linkLabel: 'Trends',
    media: <Clip id="history/find-regression" caption="" />,
  },
  {
    name: 'Tune',
    title: 'Tune parameters from the browser',
    text: 'Start parameter sweeps from the web app, or an automated tuning, then see each parameter’s effect and the trade-offs in the Tuning Analysis view.',
    link: '/docs/tuning-from-the-webapp',
    linkLabel: 'Tuning from the web app',
    media: <Clip id="tuning/launch-to-analysis" caption="" />,
  },
  {
    name: 'Gate',
    title: 'Fail CI when quality regresses',
    text: (
      <>
        <code>qa gate</code> checks a commit against rules on your metrics, for changes made by people or by coding
        agents, and posts its table on the pull request. Experimental: it may change without notice.
      </>
    ),
    link: '/docs/quality-gate',
    linkLabel: 'The quality gate',
    media: <Clip id="cli/gate" caption="" />,
    experimental: true,
  },
];

// In-page links (#viewers) are plain anchors: the docs' link checker only knows the docs' headings
function StepLink({to, children}: {to: string; children: ReactNode}) {
  return to.startsWith('#') ? <a href={to}>{children}</a> : <Link to={to}>{children}</Link>;
}

function Loop() {
  const {selected, tabListProps, tabProps, panelProps} = useTabs(STEPS.length, 'The review loop');
  return (
    <section className={clsx(styles.section, styles.sectionAlt)}>
      <div className="container">
        <SectionHeader eyebrow="The loop" title="Run, compare, look, find, tune, gate">
          The same review loop for anything you measure: camera pipelines, models, servers, embedded code, test
          suites, agents.
        </SectionHeader>
        <div className={styles.loop}>
          <div className={styles.loopTabs} {...tabListProps}>
            {STEPS.map((s, index) => (
              <button key={s.name} {...tabProps(index)} className={clsx(styles.loopTab, index === selected && styles.loopTabSelected)}>
                <span className={styles.loopNumber} aria-hidden="true">
                  {index + 1}
                </span>
                <span className={styles.loopName}>{s.name}</span>
                {s.experimental && <span className={styles.loopExperimental}>Experimental</span>}
              </button>
            ))}
          </div>
          {STEPS.map((step, index) => (
            <div key={step.name} className={styles.loopPanel} {...panelProps(index)}>
              <div className={styles.loopText}>
                <h3 className={styles.loopTitle}>
                  {step.title} {step.experimental && <StatusBadge status="experimental" />}
                </h3>
                <p>{step.text}</p>
                <StepLink to={step.link}>{step.linkLabel} →</StepLink>
              </div>
              {/* Only the selected step's clip is in the page: the others load when picked */}
              {index === selected && <div className={styles.loopMedia}>{step.media}</div>}
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

type RampStep = {when: string; title: string; text: ReactNode; to: string; linkLabel: string};

// Times and sizes are the docs': the quickstart (downloads) and "How it works" (minutes per step)
const RAMP: RampStep[] = [
  {
    when: 'A few commands',
    title: 'A server on your computer',
    text: 'One Compose file, or a kind cluster, starts QA-Board with demo projects to explore. Most of the time goes to downloading about 2 GB of images.',
    to: '/docs/get-started/quickstart',
    linkLabel: 'The quickstart',
  },
  {
    when: 'Minutes per step',
    title: 'Your project, one step at a time',
    text: (
      <>
        <code>qa init</code>, then your inputs, your code, its metrics, its files. Most steps take 5 to 30 minutes,
        and each one shows something new in the web app. Runners and CI come when you want them.
      </>
    ),
    to: '/docs/introduction#steps',
    linkLabel: 'The steps, with what you get',
  },
  {
    when: 'When the team joins',
    title: 'A server for everyone',
    text: 'The same Compose files, or the Helm chart, on your machines. Add single sign-on, project roles, backups and monitoring when you need them.',
    to: '/docs/deploy',
    linkLabel: 'Start a server',
  },
];

function StartSmall() {
  // The hero links to it: tell the build's link checker it exists
  useBrokenLinks().collectAnchor('start-small');
  return (
    <section id="start-small" className={styles.section}>
      <div className="container">
        <SectionHeader eyebrow="Getting started" title="Set it up one step at a time">
          Start with a server on your computer. Add your project next, then your team.
        </SectionHeader>
        <ol className={styles.ramp}>
          {RAMP.map(({when, title, text, to, linkLabel}, index) => (
            <li key={title} className={styles.rampStep}>
              <span className={styles.rampWhen}>
                <span className={styles.loopNumber} aria-hidden="true">
                  {index + 1}
                </span>
                {when}
              </span>
              <h3 className={styles.cardTitle}>{title}</h3>
              <p className={styles.cardText}>{text}</p>
              <Link to={to}>{linkLabel} →</Link>
            </li>
          ))}
        </ol>
        <div className={styles.rampAgent}>
          <h3 className={styles.cardTitle}>Or ask your coding agent</h3>
          <p>
            Coding agents such as Claude Code are good at this setup. Point yours at the quickstart to start a server.
            Give it the integration skill to add your project: it wraps your code, declares metrics and
            visualizations, sets up CI, and checks its work.
          </p>
          <p>Paste this to your agent, in your project:</p>
          <CodeBlock language="text">{AGENT_PROMPT}</CodeBlock>
          <Link to="/docs/agents">Set up QA-Board with a coding agent →</Link>
        </div>
        <p className={styles.rampNeeds}>
          What it needs: Docker or Kubernetes for the server, and a disk for the results. Runs send it their files
          over HTTP (experimental), from any machine that reaches it. For big outputs, they can also save them in a
          folder shared with the server (NFS, SMB...), with no copy.
        </p>
      </div>
    </section>
  );
}

type Collaborator = {audience: string; title: string; text: ReactNode; to: string; experimental?: boolean};

const COLLABORATION: Collaborator[] = [
  {
    audience: 'People',
    title: 'Review in the web app',
    text: 'Every commit’s outputs next to the reference’s, behind a link you can share. Milestones, Trends and tuning, from the browser.',
    to: '/docs/user-guide/overview',
  },
  {
    audience: 'Agents',
    title: 'Read the same results',
    text: (
      <>
        <code>qaboard.runs(url)</code> and <code>qa runs</code> give an agent the runs a page shows. The compare API
        gives it a verdict against the reference.
      </>
    ),
    to: '/docs/apis#runs-in-scripts',
  },
  {
    audience: 'Agents',
    title: 'Learn the conventions',
    text: 'Two skills teach coding agents to integrate a project with QA-Board, and to check the results before they call a change better.',
    to: '/docs/agents',
  },
  {
    audience: 'People and agents',
    title: 'Meet the same targets',
    text: (
      <>
        <code>qa gate</code> fails a change that regresses, whoever wrote it. Its comment on the pull request has the
        table and links to the Metrics diff that shows why.
      </>
    ),
    to: '/docs/quality-gate-pull-requests',
    experimental: true,
  },
];

function PeopleAndAgents() {
  return (
    <section className={styles.section}>
      <div className="container">
        <SectionHeader eyebrow="People and agents" title="One view of quality, for people and agents">
          Coding agents write a growing share of changes. With QA-Board they run the same tests, read the same results
          and meet the same targets as people, and a person decides what ships.
        </SectionHeader>
        <ul className={clsx(styles.cards, styles.cardsFour)}>
          {COLLABORATION.map(({audience, title, text, to, experimental}) => (
            <li key={title} className={styles.card}>
              <span className={styles.cardAudience}>{audience}</span>
              <h3 className={styles.cardTitle}>
                <Link to={to} className={styles.cardLink}>
                  {title}
                </Link>
              </h3>
              {experimental && <StatusBadge status="experimental" />}
              <p className={styles.cardText}>{text}</p>
            </li>
          ))}
        </ul>
        {/* The evidence a reviewer reads: the gate's comment */}
        <div className={clsx(styles.evidence, styles.evidenceOne)}>
          <Shot id="ci/pr-comment" caption="The gate’s comment on a coding agent’s pull request: p99 is far over its limit, with the link to the Metrics diff. Experimental." />
        </div>
      </div>
    </section>
  );
}

const USE_CASES = [
  {
    audience: 'Camera, ISP, imaging',
    title: 'Image quality',
    text: 'A denoiser wins PSNR but adds halos: synced zoom, image differences, a 113 MP test wall, every stage of the pipeline.',
    to: '/docs/use-cases/image-quality',
  },
  {
    audience: 'Computer vision, ML',
    title: 'Model evaluation',
    text: 'An int8 detector is 72% smaller and misses small objects: metrics per class and object size, PR curves over the reference.',
    to: '/docs/use-cases/detection-eval',
  },
  {
    audience: 'Robotics, perception',
    title: 'Odometry and mapping',
    text: 'A false loop closure pulls the trajectory meters away: 6DoF trajectories against the ground truth, point clouds, depth video in sync.',
    to: '/docs/use-cases/robotics-3d',
  },
  {
    audience: 'Performance engineering',
    title: 'Latency and benchmarks',
    text: 'A shared cache saves CPU and takes p99 from milliseconds to seconds: latency tails, flame graph diffs from your profiler’s files, your benchmark harness’s results, Trends.',
    to: '/docs/use-cases/serving-latency',
  },
  {
    audience: 'Software quality',
    title: 'Tests and coverage',
    text: 'Asked to get CI green, a coding agent deletes the failing tests: test counts and coverage per suite over time, tests against the reference’s, a gate on deleted tests.',
    to: '/docs/use-cases/software-quality',
  },
  {
    audience: 'LLM agents',
    title: 'Agent evals',
    text: 'Shorter tool descriptions, and an assistant reboots robots without asking: transcripts diffed, a report per task, pass rate and cost.',
    to: '/docs/use-cases/agent-evals',
  },
];

function UseCases() {
  return (
    <section className={clsx(styles.section, styles.sectionAlt)}>
      <div className="container">
        <SectionHeader eyebrow="Use cases" title="For quality that pass/fail tests can't judge">
          Images, models, trajectories, latency, test suites, agents. Each use case shows a regression that averages
          miss, what your team sees in QA-Board to catch it, and the demo project to try it on.
        </SectionHeader>
        <ul className={clsx(styles.cards, styles.cardsThree)}>
          {USE_CASES.map(({audience, title, text, to}) => (
            <li key={title} className={styles.card}>
              <span className={styles.cardAudience}>{audience}</span>
              <h3 className={styles.cardTitle}>
                <Link to={to} className={styles.cardLink}>
                  {title}
                </Link>
              </h3>
              <p className={styles.cardText}>{text}</p>
            </li>
          ))}
        </ul>
        <p className={styles.sectionMore}>
          <Link to="/docs/use-cases">All use cases →</Link>
        </p>
      </div>
    </section>
  );
}

// Tiles about 370 px wide: the landing/* shots are 16:10 crops made for them (docs-media/shots/landing.spec.ts). Other
// shots fit in the same 16:10 box; `top` shows the top of a tall one, `left` fills the box with the left of a wide one.
// Nothing here repeats the viewers above: the most differentiating first.
type Detail = {title: string; text: ReactNode; media: ReactNode; fit?: 'top' | 'left'};

const DETAILS: Detail[] = [
  {
    title: 'Which runs changed most',
    text: 'The server compares the images of every run on the page with the reference’s, and ranks the runs by their largest difference: start your review where it matters.',
    media: <Shot id="commit/regions-all-runs" caption="" />,
    fit: 'top',
  },
  {
    title: 'Every stage, synced',
    text: 'One slider over a camera pipeline’s stages, from the raw mosaic to the output, drives every run’s card at once.',
    media: <Clip id="landing/every-stage" caption="" />,
  },
  {
    title: 'Bit accuracy before a hardware handoff',
    text: 'Only the output files that changed, each diffed with the reference’s. A commit that changes none is bit-accurate.',
    media: <Clip id="landing/bit-accuracy" caption="" />,
  },
  {
    title: 'Why a run failed',
    text: 'When LSF kills a run, its log says why, compares the memory it used with what it asked for, and says what to change.',
    media: <Shot id="logs/lsf-hints" caption="" />,
    fit: 'left',
  },
  {
    title: 'Tuning frontiers',
    text: 'Every configuration of a sweep, one metric against another: see which ones sit on the efficient frontier.',
    media: <Shot id="tuning/frontier" caption="" />,
    fit: 'left',
  },
  {
    title: 'Which parameter does it',
    text: 'Color a sweep’s parameter sets by one metric, here the halos’ edge overshoot, and follow the worst lines to the values they share.',
    media: <Shot id="tuning/parallel-coordinates" caption="" />,
  },
  {
    title: 'Trainings next to the commits',
    text: 'Runs you start from your training code, with what they logged on the same plots: hover one to bring its curves forward.',
    media: <Shot id="runs/hover-curves" caption="" />,
  },
  {
    title: 'Seeds as one line',
    text: 'Group a sweep’s runs by learning rate: each value’s mean, with the range its seeds span around it.',
    media: <Shot id="runs/mean-and-range" caption="" />,
    fit: 'top',
  },
  {
    title: 'The file’s own values',
    text: 'Hover a pixel: its values in both images as your code saved them, 16-bit or float included, not only the colors on screen.',
    media: <Shot id="landing/pixel-values" caption="" />,
  },
  {
    title: 'Milestones',
    text: 'Save a release as a shared milestone, an experiment as a private one, and compare any commit with them.',
    media: <Shot id="commits/milestones-menu" caption="" />,
    fit: 'left',
  },
  {
    title: 'Live logs',
    text: 'Follow a running log, count its errors, and jump from one to the next.',
    media: <Clip id="logs/live-tail" caption="" />,
  },
  {
    title: 'Earlier attempts’ logs',
    text: 'A run done again keeps the log of each earlier attempt: in the Logs view, switch to the first one to read why it failed.',
    media: <Shot id="logs/attempts" caption="" />,
    fit: 'top',
  },
];

function Details() {
  return (
    <section className={styles.section}>
      <div className="container">
        <SectionHeader eyebrow="The details" title="Polish you'd never build in-house">
          Years of daily use on dozens of projects, in the web app you get on day one. Your coding agent can write{' '}
          <Link to="/docs/alternatives#build-your-own">what only your team knows</Link>, on top of it.
        </SectionHeader>
        <ul className={styles.polishGrid}>
          {DETAILS.map(({title, text, media, fit}) => (
            <li key={title} className={styles.polishItem}>
              <div className={clsx(styles.polishMedia, fit === 'top' && styles.fitTop, fit === 'left' && styles.fitLeft)}>{media}</div>
              <h3 className={styles.polishTitle}>{title}</h3>
              <p className={styles.polishText}>{text}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function ViewersSection() {
  return (
    <section id="viewers" className={clsx(styles.section, styles.stage)}>
      <div className="container">
        <SectionHeader eyebrow="Viewers" title="Built for heavy data">
          Each kind of output gets a viewer that puts the new run next to the reference, in sync, and shows where they
          differ: images and videos down to the pixel, 3D maps, flame graphs, plots and reports.
        </SectionHeader>
        <Viewers />
      </div>
    </section>
  );
}

// The Inputs page: what runs used, without registering anything first (docs/user-guide/inputs-and-collections.mdx)
function YourInputs() {
  return (
    <section id="inputs" className={styles.section}>
      <div className="container">
        <SectionHeader eyebrow="Your data" title="Every input your runs used, ready to explore">
          Nothing to register first: run on your files, and they show up with the runs that used them. Filter them by
          their metadata, find images by what they show, open audio, text and folders in their viewers, and save the
          ones that matter as a versioned collection your whole team runs on. Mark regions on them, and two lines in a
          batch file test every commit on just those.
        </SectionHeader>
        <div className={clsx(styles.evidence, styles.evidenceOne)}>
          <Shot id="inputs/metadata-filters" caption="The camera ISP’s photos, test charts left out: values to tick or leave out, the scenes’ lux on a log scale." />
        </div>
        <p className={styles.sectionMore}>
          <Link to="/docs/user-guide/data">Work with your data →</Link>
        </p>
      </div>
    </section>
  );
}

// Each item is in the docs it links to; the CI tests the rolling deploy and the Helm chart (.github/workflows/ci.yaml)
const PRODUCTION = [
  {title: 'Upgrades without downtime', items: ['Rolling deploys, tested in CI', 'Rollbacks', 'Database backups and restores'], to: '/docs/backend-admin/deployment'},
  {title: 'Kubernetes', items: ['A Helm chart, installed in CI with a real batch', 'Database failover with CloudNativePG'], to: '/docs/backend-admin/kubernetes'},
  {title: 'Access control', items: ['Single sign-on, LDAP, local accounts', 'Project roles, groups from your directory'], to: '/docs/backend-admin/project-access'},
  {title: 'Monitoring', items: ['Errors and traces of the web app, server, jobs and qa', 'Sent to Sentry, hosted or self-hosted'], to: '/docs/backend-admin/monitoring'},
  {title: 'Storage at scale', items: ['What takes space, and whose it is', 'Old outputs deleted automatically'], to: '/docs/user-guide/storage-usage'},
  {title: 'Heavy outputs', items: ['113 MP images, zoomed to the pixel', 'Videos, point clouds, flame graphs'], to: '/docs/visualizations'},
];

function Production() {
  return (
    <section className={styles.section}>
      <div className="container">
        <SectionHeader eyebrow="Production-ready" title="Hardened at scale">
          QA-Board has been Samsung&apos;s central quality platform since 2018: about 50 projects and more than 40
          million runs. Running it for your company is documented and tested.
        </SectionHeader>
        <ul className={styles.stackGrid}>
          {PRODUCTION.map(({title, items, to}) => (
            <li key={title} className={styles.stackItem}>
              <h3 className={styles.stackTitle}>
                <Link to={to}>{title}</Link>
              </h3>
              <ul className={styles.stackList}>
                {items.map(item => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

const STACK = [
  {title: 'Your code', items: ['Python', 'Any executable: C++, shell...'], to: '/docs/running-your-code'},
  {title: 'Git and CI', items: ['GitHub and GitLab webhooks', 'GitHub Actions, GitLab CI, Jenkins', 'CircleCI, Travis CI...'], to: '/docs/ci-integration'},
  {title: 'Runners', items: ['Local processes', 'LSF', 'Dask', 'Celery', 'Kubernetes'], to: '/docs/runners'},
  {title: 'Servers', items: ['Docker Compose', 'Kubernetes (Helm)', 'Air-gapped installs'], to: '/docs/deploy'},
  {title: 'Sign-in', items: ['Single sign-on (OpenID Connect)', 'LDAP, SAML', 'Local accounts'], to: '/docs/backend-admin/sign-in'},
  {title: 'Storage', items: ['Files sent over HTTP (experimental)', 'Or a shared folder (NFS, SMB...)'], to: '/docs/storage/where-is-the-data'},
];

function FitsYourStack() {
  return (
    <section className={clsx(styles.section, styles.sectionAlt)}>
      <div className="container">
        <SectionHeader eyebrow="Integrations" title="Fits your stack">
          QA-Board wraps the code you have, where it runs today. It doesn&apos;t need to be the entrypoint of your build or
          your CI.
        </SectionHeader>
        <ul className={styles.stackGrid}>
          {STACK.map(({title, items, to}) => (
            <li key={title} className={styles.stackItem}>
              <h3 className={styles.stackTitle}>
                <Link to={to}>{title}</Link>
              </h3>
              <ul className={styles.stackList}>
                {items.map(item => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

type LatestNote = {title: string; permalink: string};

// What changed and what's next are a click away: the release notes and the roadmap say it better than cards here
function MoreLinks() {
  const note = useGlobalData()['qaboard-latest-release-note']?.default as LatestNote | null | undefined;
  return (
    <p className={styles.moreLinks}>
      {note ? (
        <>
          What&apos;s new: <Link to={note.permalink}>{note.title}</Link>
        </>
      ) : (
        <Link to="/release-notes">Release notes</Link>
      )}
      <span aria-hidden="true"> · </span>
      What&apos;s next: <Link to="/docs/roadmap">the roadmap</Link>
    </p>
  );
}

const HELP = [
  'Set up a self-hosted server on your own machines, with Docker Compose or Kubernetes',
  'Integrate your first projects: inputs, metrics, visualizations and CI',
  'Plan upgrades, backups and storage as your results grow',
];

function GetInTouch({contact}: {contact: string}) {
  // The footer and the hero link to it: tell the build's link checker it exists
  useBrokenLinks().collectAnchor('get-in-touch');
  return (
    <section id="get-in-touch" className={clsx(styles.section, styles.stage, styles.getInTouch)}>
      <div className="container">
        <div className={styles.getInTouchInner}>
          <div>
            <SectionHeader eyebrow="Get in touch" title="Bring QA-Board to your team">
              We&apos;re looking for teams who track quality, and we help them get started. Tell us what you measure
              and where your code runs, and we&apos;ll help you:
            </SectionHeader>
            <ul className={styles.helpList}>
              {HELP.map(item => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
          <div className={styles.contactCard}>
            <p className={styles.contactLabel}>Write to the maintainers</p>
            <a className={styles.contactEmail} href={`mailto:${contact}?subject=QA-Board`}>
              {contact}
            </a>
            <p className={styles.contactNote}>
              Or open a <Link href={`${GITHUB}/issues`}>GitHub issue</Link> for bugs and feature requests.
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}

function FinalCta() {
  return (
    <section className={styles.section}>
      <div className="container">
        <div className={styles.finalCta}>
          <h2 className={styles.sectionTitle}>See it on your computer</h2>
          <p className={styles.sectionLead}>
            Start a server, run an example project and open its results in a few commands.
          </p>
          <div className={clsx(styles.ctas, styles.ctasCentered)}>
            <Link className="button button--primary button--lg" to="/docs/get-started/quickstart">
              Run it locally
            </Link>
            <Link className="button button--secondary button--lg" to="/docs/user-guide/first-review">
              Take a first look
            </Link>
          </div>
        </div>
        <MoreLinks />
      </div>
    </section>
  );
}

// What the page says, for search engines and AI assistants (schema.org JSON-LD). Only facts the page shows: no
// ratings, no price. Only on the public website, not in the docs built into a web app
const DESCRIPTION =
  "Tests tell you it runs. QA-Board shows you it's better: every commit's outputs and metrics next to the reference's, for people and agents. Open source, self-hosted.";

function StructuredData() {
  const {siteConfig} = useDocusaurusContext();
  const {is_for_webapp, site} = siteConfig.customFields ?? {};
  if (is_for_webapp || site)
    return null;
  const url = `${siteConfig.url}${siteConfig.baseUrl}`;
  const image = siteConfig.themeConfig.image as string | undefined;
  const data = {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': ['SoftwareApplication', 'SoftwareSourceCode'],
        '@id': `${url}#software`,
        name: 'QA-Board',
        alternateName: 'qaboard',
        description:
          'Open-source, self-hosted quality tracking. Every change runs on your test set, and QA-Board puts its outputs (images, videos, point clouds, plots, flame graphs, benchmarks, test reports, logs) and metrics next to the reference’s, for people and coding agents.',
        url,
        ...(image ? {image: new URL(image, url).href} : {}),
        applicationCategory: 'DeveloperApplication',
        operatingSystem: 'Linux, macOS, Windows',
        softwareRequirements: 'Docker or Kubernetes for the server, Python for the qa command line',
        license: 'https://www.apache.org/licenses/LICENSE-2.0',
        isAccessibleForFree: true,
        codeRepository: GITHUB,
        programmingLanguage: ['Python', 'JavaScript'],
        author: {'@type': 'Organization', name: 'Samsung', url: 'https://github.com/Samsung'},
        sameAs: [GITHUB, 'https://pypi.org/project/qaboard/'],
        softwareHelp: {'@type': 'CreativeWork', url: `${url}docs/get-started/quickstart/`},
        releaseNotes: `${url}release-notes/`,
      },
      {
        '@type': 'WebSite',
        '@id': `${url}#website`,
        name: 'QA-Board',
        url,
        about: {'@id': `${url}#software`},
      },
    ],
  };
  return (
    <Head>
      <script type="application/ld+json">{JSON.stringify(data)}</script>
    </Head>
  );
}

export default function Home() {
  const contact = useContact();
  return (
    <Layout title="Quality tracking for people and agents" description={DESCRIPTION}>
      <StructuredData />
      <Hero />
      <main>
        <ProofStrip />
        <StartHere />
        <InHouse />
        <Loop />
        <StartSmall />
        <PeopleAndAgents />
        <ViewersSection />
        <YourInputs />
        <Details />
        <UseCases />
        <Production />
        <FitsYourStack />
        {contact && <GetInTouch contact={contact} />}
        <FinalCta />
      </main>
    </Layout>
  );
}
