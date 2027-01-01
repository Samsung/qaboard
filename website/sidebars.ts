import type {SidebarsConfig} from '@docusaurus/plugin-content-docs';

// One sidebar per audience, see the navbar in docusaurus.config.ts. The links between them, at the top of every
// sidebar, are in src/components/DocsSwitcher: add a sidebar there too.
// Each section answers one question: "I want to look at results my team produced" is the user guide, "I want to send my
// project's results" is Project integration, "I run the server" is Admin. Get started sends readers to the right one.
// What people open first is unfolded, the rest is folded: a sidebar fits in a screen or so, and the section of the
// current page opens by itself.
// A page with sub-pages (log from code, then deep learning and its W&B and MLflow shims) is a category whose index is that page: grouping
// pages here keeps their URLs. A page that moves to another folder needs a redirect in docusaurus.config.ts.
// A doc's sidebar label is its frontmatter's sidebar_label: it wins over a `label` given here.

// @ts-check
const sidebars: SidebarsConfig = {
  // Everyone's first stop: which section to read, try QA-Board, see what it's for. The navbar's "Docs" and "Use cases"
  start: [
    {
      type: 'category',
      label: 'Get started',
      collapsible: false,
      // Where to start, by what the reader wants to do: the DocsSwitcher's "Get started" opens it
      link: {type: 'doc', id: 'get-started/overview'},
      items: [
        // The viewers live in the page, before installing anything
        'get-started/playground',
        'get-started/quickstart',
        'get-started/tutorial',
        'get-started/concepts',
        // The walkthrough of the web app on the demo projects lives in the user guide (it replaced the product tour)
        {type: 'link', label: 'Your first review (user guide)', href: '/docs/user-guide/first-review'},
        // Teams that train models: the path from a training to a release, in Project integration
        {type: 'link', label: 'Deep learning', href: '/docs/deep-learning'},
        // Project integration's page for coding agents, which do most of an integration
        {type: 'link', label: 'With a coding agent', href: '/docs/agents'},
      ],
    },
    {
      type: 'category',
      label: 'Use cases',
      collapsible: false,
      // The overview (slug /use-cases) shows each use case's problem with a screenshot
      link: {type: 'doc', id: 'use-cases/overview'},
      items: [
        'use-cases/image-quality',
        'use-cases/detection-eval',
        'use-cases/serving-latency',
        'use-cases/robotics-3d',
        'use-cases/agent-evals',
        'use-cases/software-quality',
        // Where QA-Board fits next to experiment trackers, LLM eval platforms and test dashboards
        'alternatives',
      ],
    },
  ],

  // People who look at results in the web app: start with a walkthrough, then one page per task, viewers on their own
  userGuide: [
    'user-guide/overview',
    'user-guide/first-review',
    // The picture of how projects, commits, batches, tests and runs fit together, from Get started
    {type: 'link', label: 'Key concepts', href: '/docs/get-started/concepts'},
    {
      type: 'category',
      label: 'Find and compare',
      collapsed: false,
      items: [
        'user-guide/finding-results',
        'user-guide/commit-page',
        'user-guide/metrics',
        {
          // Choosing the reference, then each run's reference run
          type: 'category',
          label: 'New and reference',
          link: {type: 'doc', id: 'user-guide/comparing-results'},
          items: ['user-guide/reference-runs'],
        },
        'user-guide/milestones',
        'user-guide/trends',
        'user-guide/local-changes',
      ],
    },
    {
      // Data in the project's sidebar: where to start by role (who marks, who tests, who codes), then a page per tool.
      // The batch files' and the scripts' pages are in Project integration
      type: 'category',
      label: 'Data',
      collapsed: true,
      items: [
        'user-guide/data',
        'user-guide/inputs-and-collections',
        'user-guide/annotations',
        {type: 'link', label: 'Test on annotations', href: '/docs/annotations-in-batches'},
        {type: 'link', label: 'Data from scripts', href: '/docs/data-lifecycle'},
      ],
    },
    {
      // Projects whose code creates runs (training loops, notebooks): the Runs page, then what a run's card shows of
      // what it logged. The sidebar of the web app shows Runs to those projects only (webapp/src/runs/state.js)
      type: 'category',
      label: 'Trainings',
      collapsed: true,
      items: [
        'user-guide/runs',
        {type: 'link', label: 'Logged series', href: '/docs/user-guide/other-viewers#logged-series'},
        {type: 'link', label: 'Logged media', href: '/docs/user-guide/other-viewers#logged-media'},
      ],
    },
    {
      type: 'category',
      label: 'Look at outputs',
      collapsed: false,
      items: ['user-guide/image-viewer', 'user-guide/video-viewer', 'user-guide/other-viewers'],
    },
    {
      type: 'category',
      label: 'Run and tune',
      collapsed: true,
      items: [
        'user-guide/running-from-the-webapp',
        'user-guide/available-tests',
        {
          // Tuning by hand, then letting QA-Board search
          type: 'category',
          label: 'Tuning, step by step',
          link: {type: 'doc', id: 'user-guide/tuning'},
          items: ['user-guide/automated-tuning'],
        },
        'user-guide/logs',
        'user-guide/runs-activity',
      ],
    },
    {
      type: 'category',
      label: 'Share and manage files',
      collapsed: true,
      items: ['user-guide/sharing', 'user-guide/files', 'user-guide/storage-usage', 'user-guide/storage-quotas'],
    },
    {
      // A project's Admin pages (Access, Quality gate) and your own account
      type: 'category',
      label: 'Account and projects',
      collapsed: true,
      items: ['user-guide/account', 'user-guide/people', 'user-guide/project-access', 'user-guide/project-gate', 'user-guide/project-audit-log'],
    },
    'user-guide/tips-and-faq',
  ],

  // Project integration: wrapping code with qa, qaboard.yaml, runners, CI. Grouped by what the integrator is doing.
  // The overview first (what an integration makes the web app show, and the steps), then coding agents, which do most
  // of an integration
  docs: [
    'introduction',
    'agents',
    {
      type: 'category',
      label: 'Set up a project',
      collapsed: false,
      items: [
        'installation',
        'project-init',
        {
          type: 'category',
          label: 'Inputs',
          link: {type: 'doc', id: 'inputs'},
          items: ['inputs-in-buckets'],
        },
        'running-your-code',
        'specifying-configurations',
      ],
    },
    // The command behind all of it: its everyday options. Each option is in the reference
    'using-the-qa-cli',
    {
      // What's known about the inputs, once they run: optional, unlike Inputs above. What people do with it in the web
      // app is the user guide's Data
      type: 'category',
      label: 'Data and annotations',
      collapsed: true,
      items: [
        {type: 'link', label: 'Work with your data (user guide)', href: '/docs/user-guide/data'},
        'annotations-in-batches',
        'metadata-integration-external-databases',
        'data-lifecycle',
      ],
    },
    {
      // Runs that qa run doesn't start: code that starts by itself, and files other tools already wrote
      type: 'category',
      label: 'Log from code, upload results',
      collapsed: true,
      items: [
        {
          // Training loops and notebooks; then the path of teams that train, from a training to a release (it was a
          // recipe: the same URL); then the same from code written for W&B or MLflow: shims, with their
          // compatibility matrices; and the Runs page, in the user guide
          type: 'category',
          label: 'Log from your code',
          link: {type: 'doc', id: 'log-from-code'},
          collapsed: false,
          items: [
            'deep-learning',
            'from-wandb',
            'from-mlflow',
            'from-dvc',
            {type: 'link', label: 'The Runs page (user guide)', href: '/docs/user-guide/runs'},
          ],
        },
        // Results other tools already wrote: test reports, benchmarks, profiles, then following them on Trends
        {
          // then from tools that write files of their own
          type: 'category',
          label: 'Upload results',
          link: {type: 'doc', id: 'upload-results'},
          items: ['from-matlab', 'from-openroad'],
        },
      ],
    },
    {
      type: 'category',
      label: 'Show results',
      collapsed: true,
      items: [
        'computing-quantitative-metrics',
        'metrics-file',
        // Scores computed the same way by a whole field: codecs, search, detection
        'scoring',
        {
          // Which files the commit page shows, then what each viewer reads, then the performance formats
          type: 'category',
          label: 'Visualizations',
          link: {type: 'doc', id: 'visualizations'},
          items: ['viewers', 'benchmarks', 'benchmarking-in-ci', 'flame-graphs', 'robot-recordings'],
        },
        // What runs use of their machine: memory, CPU, GPUs
        'system-metrics',
        'references-and-milestones',
      ],
    },
    {
      type: 'category',
      label: 'Run batches',
      collapsed: true,
      items: [
        {
          type: 'category',
          label: 'Batches',
          link: {type: 'doc', id: 'batches-running-on-multiple-inputs'},
          items: ['batches-advanced'],
        },
        // Where runs execute: the overview picks a runner, then one page per runner, from a laptop to a cluster
        {
          type: 'category',
          label: 'Where runs execute',
          link: {type: 'doc', id: 'runners'},
          items: [
            'local-multiprocessing',
            'lsf-integration',
            'dask-integration',
            'kubernetes-runner',
            'celery-integration',
            'jenkins-integration',
            'doctor',
            // The compute of MLflow Projects, W&B Launch, ClearML, job arrays...: mapped to runners
            'coming-from-other-tools',
          ],
        },
        // Batches and scripts, one after the other
        'pipelines',
        // What code local runs ran: their changes compared with their commit
        'local-changes',
      ],
    },
    {
      type: 'category',
      label: 'CI and quality gate',
      items: [
        'ci-integration',
        {
          type: 'category',
          label: 'Quality gate',
          link: {type: 'doc', id: 'quality-gate'},
          items: ['quality-gate-pull-requests', 'quality-gate-reference'],
        },
        'triggering-third-party-tools',
      ],
    },
    {
      type: 'category',
      label: 'Tuning',
      items: ['tuning-from-the-webapp', 'auto-optimization'],
    },
    {
      // Where runs' files go, then sending them over HTTP, the artifacts, and deleting old ones
      type: 'category',
      label: 'Storage and artifacts',
      link: {type: 'doc', id: 'storage/where-is-the-data'},
      items: ['storage/uploads', 'storage/buckets', 'storage/s3-servers', 'storage/artifacts', 'storage/deleting-old-data'],
    },
    {
      // Results read from scripts, CI jobs and agents: Python and qa, then any language, then MCP clients
      type: 'category',
      label: 'Results in scripts',
      link: {type: 'doc', id: 'apis'},
      items: ['http-api', 'mcp'],
    },
    {
      type: 'category',
      label: 'Recipes',
      items: ['bit-accuracy', 'monorepo-subprojects', 'debugging-runs-with-an-IDE'],
    },
    'faq',
  ],

  // Exact names, types and defaults, for everyone who writes configurations, commands or requests. Generated from the code
  // (plugins/reference), and links to the reference pages people write, which stay in their own sidebar
  reference: [
    'reference/overview',
    {
      type: 'category',
      label: 'Files of your project',
      collapsed: false,
      items: [
        'reference/qaboard-yaml',
        'reference/batches-yaml',
        'reference/metrics-yaml',
        {type: 'link', label: 'Quality gate rules', href: '/docs/quality-gate-reference'},
        {type: 'link', label: 'Viewers and file formats', href: '/docs/viewers'},
      ],
    },
    'reference/qa-cli',
    {
      type: 'category',
      label: 'HTTP API',
      collapsed: false,
      link: {type: 'doc', id: 'reference/api/overview'},
      items: [
        {type: 'link', label: 'Guide: your first request', href: '/docs/http-api'},
        {
          type: 'category',
          label: 'Results',
          items: [
            'reference/api/projects', 'reference/api/commits', 'reference/api/runs', 'reference/api/compare',
            'reference/api/batches', 'reference/api/milestones', 'reference/api/exports',
          ],
        },
        {
          type: 'category',
          label: 'Inputs and annotations',
          items: ['reference/api/inputs', 'reference/api/collections', 'reference/api/annotations'],
        },
        {
          type: 'category',
          label: 'People and projects',
          items: [
            'reference/api/account', 'reference/api/project-settings', 'reference/api/users-and-groups',
            'reference/api/service-accounts', 'reference/api/oauth',
          ],
        },
        {
          type: 'category',
          label: 'The server',
          items: ['reference/api/administration', 'reference/api/storage', 'reference/api/server'],
        },
      ],
    },
    {type: 'link', label: 'Server settings', href: '/docs/backend-admin/settings#every-setting'},
  ],

  // Admins who run the QA-Board server: install it, let people in, choose what it runs and keeps, then operate it
  admin: [
    'backend-admin/overview',
    {
      type: 'category',
      label: 'Install and upgrade',
      collapsed: false,
      items: ['deploy', 'backend-admin/kubernetes', 'backend-admin/deployment', 'upgrade-notes', 'backend-admin/site-directory', 'backend-admin/git-hosts', 'backend-admin/settings', 'backend-admin/server-actions', 'backend-admin/security', 'backend-admin/branding'],
    },
    {
      type: 'category',
      label: 'Users and access',
      collapsed: true,
      items: ['backend-admin/user-management', 'backend-admin/sign-in', 'backend-admin/project-access', 'backend-admin/mcp-clients', 'backend-admin/audit-log'],
    },
    {
      type: 'category',
      label: 'Runs and storage',
      collapsed: true,
      items: ['backend-admin/runners', 'backend-admin/agents', 'backend-admin/uploads', 'backend-admin/uploads-reference', 'backend-admin/storage', 'backend-admin/storage-quotas', 'backend-admin/annotations', 'backend-admin/thumbnails', 'backend-admin/smart-search'],
    },
    {
      type: 'category',
      label: 'Operate',
      collapsed: true,
      items: ['backend-admin/logs', 'backend-admin/monitoring', 'backend-admin/notifications', 'backend-admin/usage-analytics', 'backend-admin/maintenance', 'backend-admin/troubleshooting', 'backend-admin/support'],
    },
  ],
};

module.exports = sidebars;
