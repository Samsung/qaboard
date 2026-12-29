# Contributing to QA-Board
Thanks for helping! Bug reports, questions, docs fixes and code are all welcome.

- **Found a bug, or missing something?** [Open an issue](https://github.com/Samsung/qaboard/issues). For questions,
  an issue is fine too, or write to [arthur@fl.am](mailto:arthur@fl.am).
- **Found a security problem?** Don't open an issue: follow the [security policy](SECURITY.md).
- **Planning a big change?** Open an issue first, so that we agree on the approach before you spend time on it.

Everyone who takes part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## Find something to work on
The [to-do lists](docs/todo/README.md) have what we know is left to do, by area. Anyone can take what's under **To fix**,
no need to ask; what's under **To decide** needs a decision from the maintainers first. Not sure where to start? Open an
issue that says what you know and what you'd like to learn: we'll find something that fits.

## Find your way around

| Directory | What |
|---|---|
| [`qaboard/`](qaboard/README.md) | The Python package: the `qa` CLI and the SDK, that run your code and send its results |
| [`backend/`](backend/README.md) | The server's HTTP API and jobs worker: Flask, PostgreSQL |
| [`webapp/`](webapp/README.md) | The web app: React |
| [`website/`](website/README.md) | The [website](https://samsung.github.io/qaboard), the [docs](https://samsung.github.io/qaboard/docs/introduction) and the release notes |
| [`services/`](services/), [`deployments/`](deployments/), [`charts/`](charts/) | What a server is made of besides (nginx, the database, the image server...), and how to deploy it with Docker Compose or Helm |
| [`tests/`](tests/) | The Python package's tests (the backend's and the web app's are in their folders). [`tests/scripts/`](tests/scripts/) has the development server, [`tests/realworld/`](tests/realworld/) runs QA-Board against real S3 servers, job schedulers, browsers and GitLab |
| [`examples/`](examples/README.md), [`docs-media/`](docs-media/README.md) | The demo projects, and how we capture the docs' screenshots from them |
| [`docs/`](docs/) | Design docs, RFCs, to-do lists: how things work inside, and why |
| [`skills/`](skills/README.md) | Skills that help coding agents use QA-Board in *your* projects |

[CLAUDE.md](CLAUDE.md) goes further: the conventions, and which pieces must change together. It's written for coding
agents and just as useful to people. Using an agent is fine: review what it wrote before you ask us to.

## Start a development server
You need [uv](https://docs.astral.sh/uv/), [Node.js](https://nodejs.org) 22.12 or later, and PostgreSQL (its binaries, or Docker to run it). The
backend's dependencies also need a few C headers: [how to install them](backend/tests/TESTING.md).

```bash
git clone https://github.com/Samsung/qaboard.git && cd qaboard
uv sync --extra dev
uv run tests/scripts/dev.py up      # database, backend and web app, from your checkout
uv run tests/scripts/dev.py seed    # small projects with results to look at
```
Then open http://localhost:3000. The web app and the backend reload when you edit them. The backend has a copy of `qaboard/`: after
you change or pull it, `(cd backend && uv sync --reinstall-package qaboard)`. `dev.py down` stops everything, `dev.py --help` says the rest.

For the full stack, with nginx and the image server, use Docker Compose: see the [backend's README](backend/README.md).

## Before you open a pull request
Run the tests your change touches while you work, then the checks of the parts you changed:

```bash
# qaboard/, backend/
uv run ruff check backend qaboard
uv run ty check
uv run green tests                 # a part: uv run green tests.test_config

# backend/
(cd backend && uv sync && uv run python -m pytest -q -p no:cacheprovider tests)
uv run ty check --project backend

# webapp/
(cd webapp && npm ci && npm run lint && npm run typecheck && npm test -- --run)

# website/
(cd website && yarn install && yarn build)    # finds broken links
```
[docs/ci.md](docs/ci.md) says what CI runs, and how to run its end-to-end tests yourself.

A pull request to `master` that's easy to merge:
- does one thing, and says why;
- comes with tests, and with the docs when it changes how people use QA-Board (`website/docs/`);
- has a bullet in the release notes if users can see the change: in the newest file of `website/release-notes/` that says
  `draft: true` ([format](website/release-notes/_template.md)). We're happy to write it for you.

Contributions are under the project's license, [Apache 2.0](LICENSE).
