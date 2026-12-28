# The web app in Chromium, Firefox and WebKit

What it proves: people can look at their results in the browser they have. It starts a real QA-Board server, sends it a run per kind of file
(images, videos and sounds by codec, plots, 3D, recordings, reports: 38 runs on two commits), serves the production build, and opens them in the three engines
of [Playwright](https://playwright.dev)'s image. The checks look at what people see: the pixels of videos say which frame shows, the canvases aren't
empty, sounds play, columns are aligned, a tap shows a tooltip, pages fit a phone.

```bash
realworld/browsers/run.sh                                  # about 10 minutes: the table below
realworld/browsers/run.sh --only videos --browsers firefox # some of it
realworld/browsers/run.sh --shots /tmp/shots               # a screenshot of each, side by side in index.html
realworld/browsers/run.sh --keep                           # leaves the server up, to look around
realworld/browsers/run.sh --e2e --browsers firefox,webkit  # the end-to-end tests (webapp/e2e), 206 per browser
```

It needs Linux, docker, uv, node, and PostgreSQL's binaries or docker for the server (`scripts/dev.py`). It uses 4 ports from 3450 (`PORT=`), never touches your
`.dev/` server, and removes what it started, not the image. Behind a proxy: `QABOARD_DOCKER_ARGS="-e HTTPS_PROXY=..."`, only for `--sound`.

**WebKit isn't Safari.** It's the engine Safari uses, built for Linux: other video decoders, other GPU, no Mac or iPhone. What passes here
can still fail there, and the other way around.

## Results, December 28, 2026
All 165 checks passed (55 in each engine), of these versions: Chromium 159.0.8154.6, Firefox 159.0, WebKit 27.2 (`mcr.microsoft.com/playwright:v1.65.1-noble`, the
version in `webapp/package-lock.json`). What isn't a plain "ok":

- HEVC and MPEG-4 part 2 don't play in Chromium, nor the latter in Firefox. The page says so, and how to convert them: that's what is checked.
- Firefox doesn't play sounds without a sound device, and the image has none: the table says so. With `--sound`, a virtual one, the five formats play.
- WebKit shows the right frame of H.264 and HEVC in *.mp4* and *.mov*, and the page can't tell which one it is ("Frame 10?").
- TIFF needs the image server, that this server doesn't have. Copied links are read back in Chromium and Firefox only.

The end-to-end tests (`--e2e`, 206 per engine, 2 at a time), while other programs used the same 4 cores: Chromium 206 passed in 6.7 minutes, Firefox 206 in
7.2, WebKit 203 in 12.9. The 3 others timed out together, when the machine was at its busiest, and passed 3 times out of 3 alone. Slow machine, WebKit: run the
failures again (`--only "usage videos"`) before you believe them. It was never all green in one run.

| | |
|---|---|
| Time | 10 minutes on 4 busy cores: 1.5 to build the web app, 1 to start and fill the server, 2 to 3.5 per browser |
| Disk | 3.7 GB for the image (1 GB to download), 0.1 GB for the server's data, 1.3 GB for `webapp/node_modules` |
| Memory | up to 2 GB for the container with 2 browsers at a time, and 1 GB for the server |

What we learnt about the browsers: [FACTS.md](FACTS.md). For people who use the web app: *website/docs/user-guide/browsers.mdx*.
