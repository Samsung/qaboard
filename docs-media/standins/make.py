#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6", "requests>=2.31", "jsonschema>=4.21", "psutil>=5.9", "pillow>=10"]
# ///
"""
Makes the stand-ins of viewers that have a playground, without the demo stack: it runs an example at two commits of
its story, then takes pictures of the web app's playground for the viewer on the two files (light and dark).

  uv run docs-media/standins/make.py                     # all of them
  uv run docs-media/standins/make.py commit/recording    # one of them
  uv run docs-media/standins/make.py --reuse             # only the pictures, from the last measurements

- commit/events: the list of a mission's events, on the playground's own data.
- commit/recording: the robot's recording.mcap on the fast figure-8 (examples/robotics-3d), when loop closure landed
  and at the firmware before, in the recording viewer (the Rerun viewer, WebGL on the CPU: about 1 minute a picture).

Needs `npm ci` in webapp/ (vite and Playwright, with its Chromium), and a quiet machine: the numbers are this
machine's. It writes standins/<id>.webp and <id>-dark.webp and prints their size: update `width`, `height`, and the
numbers in `alt` and `caption`, in ../shots.yaml. Measurements are kept in docs-media/out/standins/.
"""
import argparse
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
EXAMPLES = REPO / 'examples'
WEBAPP = REPO / 'webapp'
OUT = HERE.parent / 'out' / 'standins'
PORT = 5199

STANDINS = {
  # without a project: the playground's own data
  'commit/events': dict(page='events-viewer.html', width=960, max_height=900, query={'moment': '121.7'}, ready='.qa-events-row', settle=500),
  'commit/recording': dict(
    project='robotics-3d', new='merge-loop-closure', ref='fw-26-08',
    page='recording-viewer.html', file='recording.mcap', title='recording.mcap',
    width=1440, max_height=720,
    # the end of the run: the whole path and map, paused; the playground says when both recordings are loaded
    query={'time': 'end', 'height': '600', 'camera': 'above'}, ready='[data-loaded]', settle=4000,
    launch_args=['--enable-unsafe-swiftshader', '--use-angle=swiftshader', '--ignore-gpu-blocklist'], headful=True,
  ),
}


def story_of(project):
  """The example's story, read by seed.py: each commit's effective flags and branch"""
  spec = importlib.util.spec_from_file_location('seed', HERE.parent / 'seed.py')
  seed = importlib.util.module_from_spec(spec)
  sys.modules['seed'] = seed
  spec.loader.exec_module(seed)
  return seed.Story(EXAMPLES / project / 'story.yaml', seed.default_t0())


def with_flags(example: Path, flags: dict, measure):
  """Runs measure() on the example's code as of a commit: its flags in build/flags.json, as the seeder writes them"""
  path = example / 'build' / 'flags.json'
  before = path.read_text() if path.exists() else None
  had_build = path.parent.exists()
  path.parent.mkdir(exist_ok=True)
  path.write_text(json.dumps(flags, indent=2, sort_keys=True) + '\n')
  try:
    measure()
  finally:
    if before is None:
      path.unlink()
      if not had_build and not any(path.parent.iterdir()):
        path.parent.rmdir()
    else:
      path.write_text(before)


def measure_recording(example: Path, output: Path):
  # without QA-Board: python qa/main.py writes the run's outputs in output/<sequence>/, with the flags of build/flags.json
  subprocess.run(['uv', 'run', '--no-project', '--with-requirements', 'requirements.txt', 'python', 'qa/main.py', 'figure8-fast'],
                 cwd=example, check=True)
  shutil.copyfile(example / 'output' / 'figure8-fast' / 'recording.mcap', output)


MEASURES = {'commit/recording': measure_recording}

# Runs with webapp/'s Playwright: a picture of the playground's content, down to max_height
SCREENSHOT = """
const { chromium } = require('@playwright/test');
const [url, path, width, max_height, options] = process.argv.slice(2);
const { ready = '#root table, #root canvas, #root svg', settle = 1500, launch_args = [], headful = false } = JSON.parse(options || '{}');
(async () => {
  // headful: a real device scale factor of 2, in a window (under xvfb-run without a display). Playwright's emulated one
  // gives canvases sized by devicePixelContentBoxSize the size in CSS pixels: the Rerun viewer draws its UI twice too big
  const args = headful ? [...launch_args, '--force-device-scale-factor=2', `--window-size=${width},${+max_height + 300}`] : launch_args;
  // PLAYWRIGHT_CHROMIUM_EXECUTABLE: a Chromium that's already installed, as for the captures
  const browser = await chromium.launch({ headless: !headful, args, executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined });
  const page = headful ? await browser.newPage({ viewport: null }) : await browser.newPage({ viewport: { width: +width, height: 900 }, deviceScaleFactor: 2 });
  await page.goto(url);
  await page.waitForSelector(ready, { timeout: 300000 });
  await page.waitForTimeout(settle);
  // the content's own height: its box is at least as tall as the window
  const box = await page.locator('#root > div').boundingBox();
  const height = await page.evaluate(() => {
    const root = document.querySelector('#root > div');
    return Math.max(...[...root.children].map(e => e.getBoundingClientRect().bottom)) + 16 + window.scrollY;
  });
  if (!headful) {
    await page.setViewportSize({ width: +width, height: Math.ceil(Math.min(height, +max_height)) });
    await page.waitForTimeout(500);
  }
  await page.screenshot({ path, clip: { x: box.x, y: 0, width: box.width, height: Math.ceil(Math.min(height, +max_height)) } });
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def pictures(shot_id: str, standin: dict, labels: dict):
  """The playground on the two files, light and dark, as WebP at scale 2"""
  public = WEBAPP / 'public' / '_standin'   # vite serves webapp/public/
  shutil.rmtree(public, ignore_errors=True)
  public.mkdir(parents=True)
  script = OUT / 'screenshot.cjs'
  script.write_text(SCREENSHOT)
  # in its own process group: vite starts children, which must stop with it
  vite = subprocess.Popen([str(WEBAPP / 'node_modules' / '.bin' / 'vite'), '--port', str(PORT), '--strictPort'], cwd=WEBAPP,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
  try:
    # in a folder per side: the viewers show the files' names, the runs' names
    for side in ('new', 'ref') if labels else ():
      (public / side).mkdir()
      shutil.copyfile(OUT / shot_id / f"{side}-{standin['file']}", public / side / standin['file'])
    for _ in range(60):
      try:
        socket.create_connection(('localhost', PORT), timeout=1).close()
        break
      except OSError:
        time.sleep(1)
    else:
      raise SystemExit("vite didn't start: run `npm ci` in webapp/")
    query = urlencode(standin['query'] if not labels else {
      'new': f"/_standin/new/{standin['file']}", 'ref': f"/_standin/ref/{standin['file']}", 'name': standin['title'],
      'new_label': labels['new'], 'ref_label': labels['ref'], **standin.get('query', {}),
    })
    options = json.dumps({k: standin[k] for k in ('ready', 'settle', 'launch_args', 'headful') if k in standin})
    # a window needs a display
    display = [] if not standin.get('headful') or os.environ.get('DISPLAY') else ['xvfb-run', '-a', '-s', '-screen 0 3000x2000x24']
    for theme in ('', '-dark'):
      png = OUT / shot_id / f"picture{theme}.png"
      url = f"http://localhost:{PORT}/{standin['page']}?{query}{'&dark' if theme else ''}"
      subprocess.run([*display, 'node', str(script), url, str(png), str(standin['width']), str(standin['max_height']), options], check=True,
                     env={**os.environ, 'NODE_PATH': str(WEBAPP / 'node_modules')})
      webp = HERE / f"{shot_id}{theme}.webp"
      webp.parent.mkdir(parents=True, exist_ok=True)
      image = Image.open(png).convert('RGB')
      image.save(webp, quality=90, method=6)
      print(f"{webp.relative_to(REPO)}: width {image.width // 2}, height {image.height // 2}, {webp.stat().st_size // 1000} kB")
  finally:
    os.killpg(vite.pid, signal.SIGTERM)
    shutil.rmtree(public, ignore_errors=True)


def main():
  parser = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
  parser.add_argument('shots', nargs='*', choices=[*STANDINS, []], help="default: all of them")
  parser.add_argument('--reuse', action='store_true', help="Don't measure again: only take the pictures")
  args = parser.parse_args()
  for shot_id in args.shots or STANDINS:
    standin = STANDINS[shot_id]
    (OUT / shot_id).mkdir(parents=True, exist_ok=True)
    if 'project' not in standin:
      pictures(shot_id, standin, {})
      continue
    story = story_of(standin['project'])
    example = EXAMPLES / standin['project']
    labels = {}
    for side in ('ref', 'new'):
      commit = story.commits[standin[side]]
      # what the web app calls the runs: the reference by its branch, the new commit by its branch, or its id on the same one
      labels[side] = commit.branch
      output = OUT / shot_id / f"{side}-{standin['file']}"
      if not args.reuse:
        print(f"{shot_id}: measuring {standin['project']} at {commit.id}", flush=True)
        with_flags(example, commit.flags, lambda: MEASURES[shot_id](example, output))
    if labels['new'] == labels['ref']:
      labels['new'] = standin['new']
    pictures(shot_id, standin, labels)


if __name__ == '__main__':
  main()
