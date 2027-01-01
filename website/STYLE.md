# Writing the QA-Board docs

Rules for everything under `website/` (docs, landing page, blog, release notes) and the text in the web app that
points to it. Agents and people follow the same rules; reviewers check them.

## Readers
The docs have one sidebar per audience (`website/sidebars.ts`):
- **User guide** (`user-guide/`): engineers who look at results in the web app.
- **Project integration**: whoever wraps a project with `qa`: *qaboard.yaml*, metrics, visualizations, runners, CI.
- **Admin** (`backend-admin/`): whoever runs the server.

Know which one you're writing for, and link to the others instead of mixing them. When a change affects how people
use the web app, update the user guide in the same PR.

Readers of the user guide are often not software engineers: an image-quality technician, a test or integration
engineer, a team lead. Explain QA-Board's words in plain language the first time, and keep developer details (URL
parameters, JSON, regular expressions) in tips or collapsed details. Do use the precise terms of their field in
examples (PSNR, ΔE 2000, chroma subsampling, p99, mAP, loop closure): they show the tool is used for real work.

## Positioning
How we describe QA-Board, on the landing page, the README, titles and descriptions, and the first paragraph of
overview pages:

- **What it is: quality tracking, for people and agents.** Every change's outputs and metrics next to a
  reference's, so the team sees what changed and agrees it's better. The tagline stays: "Tests tell you it runs.
  QA-Board shows you it's better."
- **Start from what readers have.** The landing page's first paragraph explains the idea before our words for it: your code
  turns inputs into results, run it again on the same inputs, see each result next to the one from the version you
  trust. "Run", "reference" and "batch" come after, each with what it means. Integrations ("works with git") say how it fits,
  not what it's for: don't lead with them.
- **For anyone who measures quality**, not only algorithm teams: camera and imaging, ML, robotics, embedded,
  performance, test suites and coverage, LLM agents. Name a field in examples; don't narrow the product to one
  ("for algorithm teams", "for algo engineers").
- **People and coding agents review together.** Agents run the same tests, read the same results and meet the same
  targets as people; a person decides what ships. Claim only what agents can do today (`qaboard.runs(url)`,
  `qa runs`, the compare API, the skills, `qa gate`, `qa mcp` and the remote MCP server labeled Experimental).
- **Proven in production, not "the best".** Earn trust with facts: Samsung's central quality platform since 2018,
  about 50 projects, more than 40 million runs; zero-downtime upgrades and the Helm chart tested in CI. Say "Samsung",
  not the name of one of its R&D centers. No superlatives (see Voice): numbers convince, adjectives don't.
- **We help teams get started.** The public site and the README invite teams to get in touch with the maintainers
  (the contact is `contact` in *docusaurus.config.ts*, nowhere else in the docs). The web app's docs for a site
  (`QABOARD_SITE`) don't show it: their readers ask their own admins. Don't mention pricing, plans or services.
- **One step at a time.** Say it in plain words (the landing page's title is "Set it up one step at a time"): a server with demo projects in a few
  commands, a project's integration in steps of minutes that each show something new, then a server for the team, with
  sign-in, roles, backups and monitoring added when needed. Coding agents do these setups well, with the quickstart
  and the skills: say so, name Claude Code as an example, and keep the times and sizes the docs state. Also say what
  it needs (Docker or Kubernetes, and a disk for the results: runs send the server their files over HTTP,
  experimental; a folder they share with it is an optimization for big outputs).
- Professional and precise in tone: plain words, concrete outcomes, no mascots or jokes in product copy.

## Page structure
A guide, not a data sheet: readers should get their task done from the first screen, and find every detail when they
need it.

- **Task first.** The first paragraph says what the page helps the reader do; the first section is the most common
  task, with a picture. Headings are tasks or questions where it helps ("Find where two images differ").
- **Essentials first, details later.** Exhaustive menu lists, every option and edge cases go at the end of the page,
  or collapsed, so the page reads well without them:

  ```mdx
  <details>
  <summary>Every item of the Change menu</summary>

  | Menu item | What it does |
  ...

  </details>
  ```
  Leave blank lines inside, so the Markdown renders. Never collapse what most readers need, never nest them.
- **One page per task or tool.** A rich tool gets its own page (the image viewer, the video viewer, milestones), and
  other pages link to it instead of repeating it. When a page needs more than a few minutes to skim, split it.
- **A real case.** Rich pages walk through one review of a demo project (numbered steps, each linking to its
  section), before the reference of each tool.
- **Where next.** `<Cards>` of `<Card title="..." to="/docs/...">` (no import needed) link to the next pages, at the
  start of overview pages and at the end of guides. Use them sparingly.

## Voice
- **Confident and concrete.** Say what the reader can do and what they'll see: "Hover a point to see its commit", not
  "QA-Board offers powerful hover capabilities".
- **Second person, present tense, active voice.** "You", "QA-Board shows". "We" only for the maintainers: their
  plans on the roadmap page and the blog, and their offer to help on the landing page and the README.
- **Short sentences, one idea each.** Lead with the point; details after.
- **Write for the reader, not the committer** (the release notes' rule, see `website/CLAUDE.md`): what changed for them, not
  how it was built. In release notes, one change per bullet, starting with a verb.
- **No hype:** no "powerful", "seamless", "blazing", "revolutionary", "magic", "best-in-class", "game-changing".
- **No "simply", "just", "easy", "obviously", "of course", "note that", "please".** If it's easy, the reader will
  see; if it isn't, they'll feel bad.
- US English. Sentence-case headings. No exclamation marks.

## Terminology
Name things the way the web app does, and the same way every time.

| Use | Not | |
|---|---|---|
| QA-Board | QABoard, Qa-Board | `qaboard` only for the Python package |
| the web app | the UI, the GUI, the web application, the webapp | |
| `qa` | qatools | the CLI |
| *qaboard.yaml* | qatools.yaml | file names of documents in italics |
| run | output, job | "output files" are what a run writes |
| batch, the **default** batch | the CI batch | a commit's runs with one label; the one CI runs is `default` (a small CI tag may say CI ran it) |
| test list | | a named list of tests in a batch file (`qa batch <name>` runs one); the app's **Test lists** |
| `database`, the folder your inputs live in | the inputs database | the *qaboard.yaml* key; say it's a folder, not a SQL database, where it first appears |
| input | test case, sample | "test" for an input with its configuration, as in **Available Tests** |
| configuration | config | `configs` only as the YAML key |
| metric | KPI, figure of merit | the views were renamed from "KPIs" |
| target | threshold, goal | |
| new, reference | ref | `ref` only when quoting the app |
| milestone (shared or private) | bookmark, baseline | |
| reference branch | master branch | |
| tuning, a tuning experiment, automated tuning | auto-tuning, hyper-parameter search | automated tuning is `qa optimize` |
| quality gate, `qa gate` | | Experimental, see below |
| quality tracking, results review | experiment tracking | how we describe the product, see Positioning |
| self-hosted | on-prem | |

**UI labels** are written exactly as the app shows them, in bold. The source of truth is the code
(`webapp/src/sider/AppSider.jsx` for the sidebar).

- Commit page sections and views: **Metrics** (**Summary**, **Metrics table**, **Metrics diff**), **Outputs**
  (**Visualizations**, **Output Files**, **Logs**), **Source** (**Artifacts & Configs**, **Code**), **Tuning**
  (**Available Tests**, **Run Tests / Tuning**, **Tuning Analysis**).
- Elsewhere: **Trends** (formerly "History"), **Milestones**, **Integrations** (formerly "Actions & Links"), the
  **View options** panel (formerly "Controls") with **Compare images** (formerly "Image Diff") and **Files to show**
  (formerly "Dynamic Options"), **What's new**, the file browser.

## Claims
**Every claim about the product can be seen in a screenshot or verified in the code on `master`.**

- Before writing "you can", find the code that does it. If you can't, don't write it.
- In the PR description, list the feature claims you added with where they're implemented (`path:line`, or a shot id).
  The claims reviewer checks them.
- Numbers come from measurements or the demo data, never from memory: "a 113 MP image", not "huge images".
- Describe what the code does today, not what it should do. A known gap is stated plainly ("LSF batches started from
  the web app need a shared storage"), with a link to the roadmap.
- Comparisons with other tools are fair and dated: what they're great at, then where QA-Board differs.

### Experimental features
Features that may change without notice (the quality gate when it ships) are marked everywhere:
- a `:::caution[Experimental]` admonition at the top of their page or section, saying what may change;
- the word "experimental" in their release note;
- no use on the landing page without the label.

### The roadmap
Unshipped work lives on the roadmap page only, with its status: **Shipped**, **Experimental**, **Next**,
**Exploring**. Elsewhere, at most one sentence that links to it ("Not yet: see the [roadmap](/docs/roadmap)"), never
in the present tense. The landing page only claims Shipped and Experimental items.

## Screenshots and clips
- **Use the components:** `<Shot id="...">`, `<Clip id="...">`, `<Compare before="..." after="...">`, with ids from
  `docs-media/shots.yaml` (see `docs-media/README.md`). Props are literal strings. Don't add app screenshots to
  `website/static/img/`: they rot, and the build can't check them.
- **Only the demo world:** screenshots show the Kitefin projects (`examples/README.md`), never real projects, people,
  hosts or paths. No error states, spinners or empty pages unless that's the point.
- **A caption says what to notice,** not what the picture is:
  - Yes: "The p99 line jumps at the commit that copied payloads; hovering it shows that commit's cards."
  - No: "The History page."
- **Alt text says what's there,** for someone who can't see it: the view, the state that matters, the key values.
  One or two sentences, no "screenshot of", no file names, no repeat of the caption. Clips: describe the action
  ("Zooming into the image; the reference follows, then their difference shows").
- **Call-outs:** at most 4, labeled with the UI's names, anchored to elements recorded by the shot (`anchor`), not to
  pixel positions, when possible.
- **Diagrams** that explain concepts (not the app) are hand-written SVG files in `static/img/`, imported in MDX
  (`import HowItFits from '@site/static/img/concepts/how-it-fits.svg'`, then
  `<figure className="qb-diagram"><HowItFits role="img" /></figure>`): inlined, their text stays text. They have a
  `<title>` and a `<desc>` that says everything they show, no `id`s (the build's SVGO renames them), class names prefixed with `qbd-` (inlined, their `<style>` applies to the
  whole page), and colors from the
  `--qb-dg-*` variables of `src/css/custom.css`, with the light ones as fallbacks, so they follow the dark theme. Use
  the demo world's names, and the app's words.
- Put the shot right after the paragraph it illustrates. One shot per idea; a clip when the point is a motion (sync,
  hover, live updates), a still otherwise.

### Live viewers
- **`<Playground id="...">`** lets readers try a viewer in the page (ids: `src/components/Playground/playgrounds.json`). One per
  viewer, on its page, in the place of its first picture. Put that `<Shot>` or `<Clip>` inside: servers' docs show it instead.
- Keep a picture when the point is what QA-Board found in a real project: playgrounds run on samples.

## Links
- To a doc page: `[text](/docs/page-id)`, with the page's id (its frontmatter `id`, prefixed by its folder:
  `/docs/user-guide/commit-page`, `/docs/visualizations`). Add `#heading-id` for a section.
- The ids the web app links to never change: `user-guide/overview`, `user-guide/files`, `visualizations`,
  `computing-quantitative-metrics`, `installation`, `triggering-third-party-tools`,
  `batches-running-on-multiple-inputs`, `celery-integration`, `auto-optimization`. A moved page keeps its id or gets a
  redirect.
- Link text says where it goes: "see [Batches of inputs](/docs/batches-running-on-multiple-inputs)", never "click
  here".
- To the repository: `https://github.com/Samsung/qaboard/...`; images: `ghcr.io/samsung/qaboard`. The docs site is
  `samsung.github.io/qaboard`.
- External links go to stable public pages.

## Admonitions
| Kind | For |
|---|---|
| `:::note` | Side information the reader can skip |
| `:::tip` | A shortcut or a better way |
| `:::info` | Context needed before the steps, like prerequisites |
| `:::caution` | A pitfall: something that silently gives wrong results, or Experimental |
| `:::danger` | Data loss, security, irreversible actions |

At most one per section, never two in a row. A title only when it adds information (`:::caution[Experimental]`).

## Code blocks
- Always a language: `bash`, `yaml`, `python`, `text` for output.
- Files get a title with their path: ` ```yaml title="qaboard.yaml" `. Highlight what matters with `{3-5}`.
- Shell blocks hold commands only, without a `$` prompt, so they can be copied. Show output in a separate `text`
  block.
- Placeholders look like `<your-qaboard>` and are explained right after the block.
- A snippet that shows a file of the repository is that file: `<RepoFile path="charts/qaboard/kind.yaml" />`
  imports it at build time, so it can't drift (`lines="3-10"` shows a part, `title` names it for the reader).
- CI configurations that no CI of ours runs (GitLab CI, Jenkins, the reader's GitHub Actions workflow) are files in
  `website/snippets/`, shown with `<RepoFile ... untested />`, which says "Not run in our CI". The website
  workflow lints the GitHub Actions ones (`github-actions*.yml`) with actionlint.
- Lines under 100 characters when possible.

## Tabs and the stack picker
- The quickstart and the tutorials start with `<StackPicker />`. It sets every tab group of the site at once, and
  links carry the choice (`?server=k8s&ci=github-actions`).
- Tabs that depend on the reader's stack use the shared groups and values from `website/src/components/stack.ts`:
  `<Tabs groupId="ci" queryString>` with `<TabItem value="github-actions" label="GitHub Actions" default>`.
  Groups: `server`, `forge`, `ci`, `runner`, `code`. The GitHub option is the default. `<StackPicker>`, `<Tabs>`
  and `<TabItem>` need no import.
- The build fails on a stack tab group without `queryString`, an unknown value, a label that differs from
  `stack.ts`, or `default` on another value than the group's default.
- `<StackPicker groups={['server', 'ci']} />` shows only some groups, `compact` makes it one line.
- Every tab of a group has the same steps in the same order; only the content differs.
- Don't nest tabs, and don't use tabs for one differing line: write a sentence.

## What never goes in
- Internal hostnames, IPs, paths, registries or runbooks of any company. Examples use `localhost:5151`,
  `<your-qaboard>`, `kitefin.example`, and `/mnt/qaboard`.
- Names of real people (colleagues, users, customers), except credited quotes with their permission.
- Ticket, issue or merge request ids from internal trackers, commit shas.
- Secrets, tokens, personal emails (the maintainers' contact is the exception, from `contact` in
  *docusaurus.config.ts*).

## Page checklist
- Frontmatter: `id`, `title`, `sidebar_label`, and a one-sentence `description`.
- The first paragraph says what the page helps the reader do.
- The first screen gets the most common task done; details are lower or collapsed.
- Task pages use numbered steps, one action each, with the expected result.
- `yarn build` passes: no broken links, no unknown shot ids.
