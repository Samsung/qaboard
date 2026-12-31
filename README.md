<!-- PyPI shows this page too: links and images are absolute URLs -->
<p align="center">
  <img src="https://samsung.github.io/qaboard/img/qaboard-logo.svg" alt="" width="88">
</p>
<h1 align="center">QA-Board</h1>
<p align="center">
  <b>Tests tell you it runs. QA-Board shows you it's better.</b><br>
  Self-hosted quality tracking for people and agents: every commit's outputs and metrics next to the reference's.
</p>

<p align="center">
  <a href="https://pypi.org/project/qaboard/"><img src="https://img.shields.io/pypi/v/qaboard" alt="PyPI"/></a>
  <a href="https://pypi.org/project/qaboard/"><img src="https://img.shields.io/pypi/pyversions/qaboard" alt="Python versions"/></a>
  <a href="https://github.com/Samsung/qaboard/actions/workflows/ci.yaml"><img src="https://github.com/Samsung/qaboard/actions/workflows/ci.yaml/badge.svg?branch=master" alt="CI"/></a>
  <a href="https://github.com/Samsung/qaboard/blob/master/LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="License: Apache 2.0"/></a>
</p>

<p align="center">
  <a href="https://samsung.github.io/qaboard">Website</a> ·
  <a href="https://samsung.github.io/qaboard/docs/get-started/quickstart">Quickstart</a> ·
  <a href="https://samsung.github.io/qaboard/docs/introduction">Docs</a> ·
  <a href="https://samsung.github.io/qaboard/release-notes">Release notes</a> ·
  <a href="https://github.com/Samsung/qaboard/blob/master/CONTRIBUTING.md">Contributing</a>
</p>

Your code turns inputs into results: images, detections, maps, timings, answers. Each time it changes, whether a person
or a coding agent wrote the change, run it on the same inputs. QA-Board shows every result next to the one from the
version you trust, in viewers made for images, videos, robots' recordings, plots, flame graphs, test reports and LLM
conversations, so everyone sees what got better, what got worse, and where. For camera and imaging pipelines, ML models, robotics, embedded code,
performance, test suites and LLM agents: anything whose quality you measure.

<p align="center">
  <a href="https://samsung.github.io/qaboard">
    <img src="https://samsung.github.io/qaboard/media/shots/landing/hero/4c2d0214d11081e5.webp" width="820"
      alt="The Metrics diff of a new denoiser, PSNR up and edge overshoot up, above its image and the reference's with their difference between them.">
  </a>
</p>
<p align="center">
  <i>A new denoiser wins PSNR, and the images show the halos it adds.
  <a href="https://samsung.github.io/qaboard">Clips and use cases on the website</a>.</i>
</p>

## Try it on your computer
With Docker, and about 7 GB of free disk space (2 GB to download):
```bash
mkdir -p /tmp/qaboard
curl -fsSLO https://raw.githubusercontent.com/Samsung/qaboard/master/deployments/quickstart/compose.yml
docker compose up -d --wait
```
Then open http://localhost:5151 and explore the demo projects. Prefer Kubernetes, or want to send your first results?
See [the quickstart](https://samsung.github.io/qaboard/docs/get-started/quickstart).

## Set it up one step at a time
Start with a server on your computer. Add your project next, then your team.

1. **A server on your computer**, with demo projects: the commands above.
2. **Your project, one step at a time:** `qa init`, then your inputs, your code, its metrics, its files. Most steps take
   5 to 30 minutes, and each shows something new in the web app. Runners and CI come when you want them.
   See [the steps](https://samsung.github.io/qaboard/docs/introduction#steps) and
   [the tutorial](https://samsung.github.io/qaboard/docs/get-started/tutorial).
3. **A server for your team:** the same Compose files, or the Helm chart, on your machines. Add single sign-on, project
   roles, backups and monitoring when you need them.
   See [Start a server](https://samsung.github.io/qaboard/docs/deploy).

**Or ask your coding agent.** Coding agents such as Claude Code are good at this setup. Point yours at the quickstart
to start a server, and give it the [integration skill](https://github.com/Samsung/qaboard/tree/master/skills/qaboard-integration) to add your project: see
[Coding agents](https://samsung.github.io/qaboard/docs/agents).

What it needs: Docker or Kubernetes for the server, and a disk for the results. Runs send it their files over HTTP
([experimental](https://samsung.github.io/qaboard/docs/storage/uploads)), from any machine that reaches it. For big
outputs, they can also save them in a folder shared with the server (NFS, SMB...), with no copy.

## What you get
- **Compare every commit with a reference:** the reference branch, a release or a milestone, metric by metric, with
  regressions in red.
- **Look at the outputs themselves:** images down to the pixel with synced zoom and diffs, videos, point clouds and
  trajectories, plots, flame graphs, test reports, logs.
- **Performance, from the files you have:** flame graph diffs from what profilers write, and benchmark results from
  pytest-benchmark, Google Benchmark, hyperfine, Criterion, JMH, BenchmarkDotNet, Catch2, `go test`, and the load tests
  k6, vegeta and Locust, each against the reference's.
- **Find the commit that changed it:** History follows a metric across commits, input by input.
- **Tune from the browser:** parameter sweeps and automated tuning (`qa optimize`, with Optuna).
- **People and agents together:** coding agents read the same results as people (`qaboard.runs(url)`, `qa runs`, the
  [HTTP API](https://samsung.github.io/qaboard/docs/http-api)), and `qa gate` (experimental) fails CI when quality
  regresses, whoever wrote the change.
- **Fits your stack:** wraps any executable, runs locally, on LSF, Dask, Celery or Kubernetes, or in CI (GitHub
  Actions, GitLab CI, Jenkins...). Open source (Apache 2.0) and self-hosted: your results stay on your network.

## In production at scale
QA-Board has been Samsung's central quality platform since 2018: about 50 projects and more than 40 million runs.
Running it is documented and tested in CI: zero-downtime upgrades and rollbacks, backups, and a Helm chart for
Kubernetes. Users sign in with single sign-on or LDAP, project roles control access, and errors go to Sentry.

## We help you get started
We're looking for teams who track quality, and we help them get started: setting up a self-hosted server, integrating
the first projects, planning upgrades and storage as results grow. Write to **arthur@fl.am**, or
[open an issue](https://github.com/Samsung/qaboard/issues). Admins can also write from their server's
**Admin → Overview** ([getting help](https://samsung.github.io/qaboard/docs/backend-admin/support)).

## Contributing
[CONTRIBUTING.md](https://github.com/Samsung/qaboard/blob/master/CONTRIBUTING.md) says how the code is organized, how to start a development server,
and what to check before a pull request. Found a bug? [Open an issue](https://github.com/Samsung/qaboard/issues). Found a security problem? Follow the
[security policy](https://github.com/Samsung/qaboard/blob/master/SECURITY.md).

## Contributors
QA-Board was started at [Samsung](https://www.linkedin.com/company/samsung-israel-r-d-center-sirc/) by [Arthur Flam](https://shapescience.xyz).

Thanks to the following people for their contributions, testing, feedback or bug reports: Amir Fruchtman, Avi Schori, Yochay Doutsh, Itamar Persi, Amichay Amitay, Lena Grechikhin, Gal Hai, Rivka Emmanuel, Nadav Ofer. Thanks also to Sebastien Derhy, Elad Rozin, Nathan Levy, Shahaf Duenyas, Asaf Jazcilevich and Yoel Yaffe for supporting the project.

> You don't see your name? Get in touch to be added to the list!
