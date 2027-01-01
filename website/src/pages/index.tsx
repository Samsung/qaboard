// The landing page. Every claim here is shipped, or labeled: see website/STYLE.md.
// Media ids are literals, so the docs build checks them (plugins/media); unpublished ones show as placeholders.
// Budgets: the hero poster is the LCP element, media have their size before they load (no layout shift), clips only
// load and play when in view, and of the topics and the viewers, only what's open has its media in the page.
// Positioning (website/STYLE.md, "Positioning"): quality tracking for anything teams measure, reviewed by people and
// coding agents alike, proven in production at Samsung.
// Order: what it is and the first step (hero), proof, one door per kind of visitor, how it works on one example, is it for
// me (use cases), then what each visitor picks: topics, viewers, setup, questions. Say a thing once: a new feature goes in
// a topic (landing/Topics.tsx) or a viewer (landing/Viewers.tsx), not in a section of its own.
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
import Compare from '@site/src/components/Compare';
import Topics from '@site/src/components/landing/Topics';
import Viewers from '@site/src/components/landing/Viewers';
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

function Hero() {
  return (
    <header className={styles.hero}>
      <div className={clsx('container', styles.heroInner)}>
        <div className={styles.heroText}>
          <p className={styles.eyebrow}>Open-source quality tracking</p>
          <h1 className={styles.heroTitle}>
            Tests tell you it runs. <span className={styles.heroAccent}>QA-Board shows you it&apos;s better.</span>
          </h1>
          <p className={styles.heroLead}>
            Your code turns inputs into results: images, detections, maps, timings, answers. Each time it changes, run it
            on the same inputs. QA-Board shows every result next to the one from the version you trust, so you see what
            got better, what got worse, and where.
          </p>
          <div className={styles.ctas}>
            <Link className="button button--primary button--lg" to="/docs/get-started/quickstart">
              Try it on your computer
            </Link>
            <Link className="button button--secondary button--lg" to="/docs/user-guide/first-review">
              See an example
            </Link>
          </div>
          <p className={styles.heroNote}>
            Free, on your own servers, with the code, CI and cluster you already have.{' '}
            <Link className={styles.githubLink} href={GITHUB}>
              <GitHubIcon />
              GitHub
            </Link>
          </p>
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

type EntryPoint = {title: string; text: string; to: string; linkLabel: string};

// One per docs section (sidebars.ts), in the visitor's words: the same jobs as docs/get-started/overview.mdx
const ENTRY_POINTS: EntryPoint[] = [
  {
    title: 'My team has QA-Board',
    text: 'Open a commit, compare it, zoom into its images, share what you found. Nothing to install.',
    to: '/docs/user-guide/overview',
    linkLabel: 'User guide',
  },
  {
    title: 'I have a project to connect',
    text: 'Wrap your code in a few steps, log from a training loop, or upload the reports you already have.',
    to: '/docs/introduction',
    linkLabel: 'Project integration',
  },
  {
    title: 'I work with a coding agent',
    text: 'Give it one line to paste. It wraps your code, sets up CI and checks its work. You review the change.',
    to: '/docs/agents',
    linkLabel: 'With a coding agent',
  },
  {
    title: 'I run servers for my team',
    text: 'Docker Compose or Helm, then sign-in, roles, backups and monitoring when you need them.',
    to: '/docs/deploy',
    linkLabel: 'Set up a server',
  },
];

function StartHere() {
  // Older links lead to it: tell the build's link checker it exists
  useBrokenLinks().collectAnchor('start-here');
  return (
    <section id="start-here" className={styles.doors}>
      <div className="container">
        <h2 className={styles.doorsTitle}>Where to start</h2>
        <ul className={styles.doorList}>
          {ENTRY_POINTS.map(({title, text, to, linkLabel}) => (
            <li key={title} className={styles.door}>
              <h3 className={styles.doorTitle}>
                <Link to={to} className={styles.cardLink}>
                  {title}
                </Link>
              </h3>
              <p>{text}</p>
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

// One change of the demo's camera pipeline, from its inputs to the decision: the docs' words, on an example
function HowItWorks() {
  return (
    <section className={styles.section}>
      <div className={clsx('container', styles.how)}>
        <div>
          <h2 className={styles.sectionTitle}>How it works, on one change</h2>
          <p className={styles.sectionLead}>An engineer replaces the denoiser of a robot&apos;s camera.</p>
          <ol className={styles.howSteps}>
            <li>
              <strong>Pick inputs that matter.</strong> Here, photos and test charts. Every version gets the same ones.
            </li>
            <li>
              <strong>Run each version on them,</strong> from a laptop, a cluster or the CI. Each <em>run</em> saves its
              numbers and its files.
            </li>
            <li>
              <strong>Compare with a reference,</strong> the version you trust: your main branch, or the last release.
              Here, the noise is down and the score, PSNR, is up.
            </li>
            <li>
              <strong>Look before you decide.</strong> The new denoiser draws dark halos around the leaves. Drag to see
              the fix.
            </li>
          </ol>
          <Link to="/docs/user-guide/first-review">Follow this review, step by step →</Link>
        </div>
        <Compare before="commit/halo-before" after="commit/halo-after" beforeLabel="New denoiser" afterLabel="Fixed" caption="PSNR went up with the halos in. The image says what the score doesn’t." />
      </div>
    </section>
  );
}

// `media`: what the use case finds. Boxes are 16:10: `top` shows the top of a tall picture, `left` the left of a wide one
type UseCase = {audience: string; title: string; text: string; to: string; media: ReactNode; fit?: 'top' | 'left'};

const USE_CASES: UseCase[] = [
  {
    audience: 'Camera and imaging',
    title: 'A better score, a worse picture',
    text: 'The new denoiser wins PSNR and adds halos. See it at the pixel, at every stage of the pipeline.',
    to: '/docs/use-cases/image-quality',
    media: <Shot id="landing/pixel-values" caption="" zoom={false} />,
  },
  {
    audience: 'Computer vision and ML',
    title: 'A smaller model that misses people',
    text: 'Quantized to int8, the detector is 72% smaller. The small objects pay for it.',
    to: '/docs/use-cases/detection-eval',
    media: <Shot id="commit/detections" caption="" zoom={false} />,
    fit: 'left',
  },
  {
    audience: 'Robotics',
    title: 'A robot that thinks it’s somewhere else',
    text: 'False loop closures pull its path meters away. Replay the drive next to the last release’s.',
    to: '/docs/use-cases/robotics-3d',
    media: <Shot id="commit/recording" caption="" zoom={false} />,
    fit: 'top',
  },
  {
    audience: 'Performance',
    title: 'Less CPU, and seconds of latency',
    text: 'A shared cache looks like a win until the tail. Find the lock in a flame graph diff.',
    to: '/docs/use-cases/serving-latency',
    media: <Shot id="commit/flame-diff" caption="" zoom={false} />,
    fit: 'left',
  },
  {
    audience: 'LLM agents',
    title: 'An assistant that stopped asking',
    text: 'After a change to save tokens, it reboots robots without a confirmation. Its conversation shows where.',
    to: '/docs/use-cases/agent-evals',
    media: <Shot id="commit/transcript" caption="" zoom={false} />,
    fit: 'top',
  },
  {
    audience: 'Test suites',
    title: 'Green CI, half the tests gone',
    text: 'Asked to fix the CI, a coding agent deleted what failed. Follow tests and coverage, commit after commit.',
    to: '/docs/use-cases/software-quality',
    media: <Shot id="history/trends-tests" caption="" zoom={false} />,
    fit: 'left',
  },
];

function UseCases() {
  return (
    <section className={clsx(styles.section, styles.sectionAlt)}>
      <div className="container">
        <SectionHeader title="What does your code make?">
          Six changes that looked fine to tests or averages, each with a demo project to try.
        </SectionHeader>
        <ul className={styles.useCases}>
          {USE_CASES.map(({audience, title, text, to, media, fit}) => (
            <li key={title} className={clsx(styles.card, styles.useCase)}>
              <div className={clsx(styles.useCaseMedia, fit === 'top' && styles.fitTop, fit === 'left' && styles.fitLeft)}>{media}</div>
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

function WhatYouCanDo() {
  return (
    <section id="features" className={styles.section}>
      <div className="container">
        <SectionHeader title="What you can do with it">Pick what you came for. The rest is there when you need it.</SectionHeader>
        <Topics />
      </div>
    </section>
  );
}

function ViewersSection() {
  return (
    <section id="viewers" className={clsx(styles.section, styles.stage)}>
      <div className="container">
        <SectionHeader title="Open the results, not only the numbers">
          Each kind of file opens in a viewer made for it, new version and reference in sync.
        </SectionHeader>
        <Viewers />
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
  {title: 'Audit log', items: ['Who ran, changed or deleted what', 'For admins, and for each project'], to: '/docs/backend-admin/audit-log'},
];

const STACK = [
  {title: 'Your code', items: ['Python', 'Any executable: C++, shell...'], to: '/docs/running-your-code'},
  {title: 'Git and CI', items: ['GitHub and GitLab webhooks', 'GitHub Actions, GitLab CI, Jenkins', 'CircleCI, Travis CI...'], to: '/docs/ci-integration'},
  {title: 'Runners', items: ['Local processes', 'LSF', 'Slurm, PBS, SGE (with Dask)', 'Celery', 'Kubernetes'], to: '/docs/runners'},
  {title: 'Servers', items: ['Docker Compose', 'Kubernetes (Helm)', 'Air-gapped installs'], to: '/docs/deploy'},
  {title: 'Sign-in', items: ['Single sign-on (OpenID Connect)', 'LDAP, SAML', 'Local accounts'], to: '/docs/backend-admin/sign-in'},
  {title: 'Storage', items: ['Files sent over HTTP (experimental)', 'Or a shared folder (NFS, SMB...)'], to: '/docs/storage/where-is-the-data'},
];

function LinkGrid({groups}: {groups: {title: string; items: string[]; to: string}[]}) {
  return (
    <ul className={styles.stackGrid}>
      {groups.map(({title, items, to}) => (
        <li key={title}>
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
  );
}

// What teams ask before they adopt it, collapsed: each visitor opens what they wonder about
const QUESTIONS: {question: string; answer: ReactNode}[] = [
  {
    question: 'Does it work with our language, CI and cluster?',
    answer: (
      <>
        <p>
          QA-Board wraps the code you have, where it runs today. It doesn&apos;t need to be the entrypoint of your build or
          your CI.
        </p>
        <LinkGrid groups={STACK} />
      </>
    ),
  },
  {
    question: 'We already have scripts and a dashboard. Why change?',
    answer: (
      <>
        <p>
          Most teams build half of this: metrics in a spreadsheet, screenshots in a chat, a dashboard someone maintains on
          weekends. It fits, at first. QA-Board is what those tools become after years of use on dozens of projects. Keep
          what only your team knows, and put it on top.
        </p>
        <p>
          <Link to="/docs/alternatives#in-house">Notebooks, spreadsheets and in-house dashboards →</Link>
        </p>
      </>
    ),
  },
  {
    question: 'How is it different from W&B, MLflow, DVC or an LLM eval platform?',
    answer: (
      <>
        <p>
          They start from trainings, data versions or prompts. QA-Board starts from what your code puts out, whatever it is,
          and compares two versions of it, input by input. Use both, or bring what you already log.
        </p>
        <p>
          <Link to="/docs/alternatives">The comparison, tool by tool →</Link>
        </p>
      </>
    ),
  },
  {
    question: 'Where do our results go?',
    answer: (
      <>
        <p>
          To your own server: no third-party service sees them, and it also works on networks without internet access. Runs
          send it their files over HTTP (experimental), from any machine that reaches it. For big outputs, use a folder
          shared with the server. A project can also bring its own S3 bucket (experimental).
        </p>
        <p>
          <Link to="/docs/storage/where-is-the-data">Where the data is saved →</Link>
        </p>
      </>
    ),
  },
  {
    question: 'Can a company rely on it?',
    answer: (
      <>
        <p>
          It has been Samsung&apos;s central quality platform since 2018. Running it for your company is documented and
          tested.
        </p>
        <LinkGrid groups={PRODUCTION} />
      </>
    ),
  },
];

function Questions() {
  return (
    <section className={styles.section}>
      <div className="container">
        <SectionHeader title="Questions teams ask first" />
        <div>
          {QUESTIONS.map(({question, answer}) => (
            <details key={question} className={styles.question}>
              <summary>{question}</summary>
              <div className={styles.answer}>{answer}</div>
            </details>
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
  // Older links lead to it: tell the build's link checker it exists
  useBrokenLinks().collectAnchor('start-small');
  return (
    <section id="start-small" className={clsx(styles.section, styles.sectionAlt)}>
      <div className="container">
        <SectionHeader title="Set it up one step at a time">
          Start with a server on your computer. Add your project next, then your team.
        </SectionHeader>
        <ol className={styles.ramp}>
          {RAMP.map(({when, title, text, to, linkLabel}, index) => (
            <li key={title} className={styles.rampStep}>
              <span className={styles.rampWhen}>
                <span className={styles.stepNumber} aria-hidden="true">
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
            Agents such as Claude Code are good at this setup. Paste this in your project: it wraps your code, declares
            metrics and visualizations, sets up CI, and checks its work.
          </p>
          <CodeBlock language="text">{AGENT_PROMPT}</CodeBlock>
          <Link to="/docs/agents">Set up QA-Board with a coding agent →</Link>
        </div>
        <p className={styles.rampNeeds}>What it needs: Docker or Kubernetes for the server, and a disk for the results.</p>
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
  // The footer links to it: tell the build's link checker it exists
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

// What the page says, for search engines and AI assistants (schema.org JSON-LD). Only facts the page shows: no
// ratings, no price. Only on the public website, not in the docs built into a web app
const DESCRIPTION =
  "Tests tell you it runs. QA-Board shows you it's better: each time your code changes, its images, metrics and files next to the ones from the version you trust. Open source, self-hosted.";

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
    <Layout title="Open-source quality tracking" description={DESCRIPTION}>
      <StructuredData />
      <Hero />
      <main>
        <ProofStrip />
        <StartHere />
        <HowItWorks />
        <UseCases />
        <WhatYouCanDo />
        <ViewersSection />
        <Questions />
        <StartSmall />
        {contact && <GetInTouch contact={contact} />}
        <div className="container">
          <MoreLinks />
        </div>
      </main>
    </Layout>
  );
}
