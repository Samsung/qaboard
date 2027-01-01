#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=10"]
# ///
"""
Makes the stand-ins of viewers that have a playground, without the demo stack: pictures of the playground, light and dark.

  uv run docs-media/standins/make.py                     # all of them
  uv run docs-media/standins/make.py commit/events       # one of them

- commit/events: the list of a mission's events, on the playground's own data.
- commit/transcript: the fleet assistant's real conversations on safety/reboot-without-asking, short-tools against its parent
  in the published demo: tests/fixtures/transcripts/fleet-assistant-*.json, what examples/agent-evals/qa/transcript.py makes
  of those runs' conversation.json.

Needs `npm ci` in webapp/ (vite and Playwright, with its Chromium). It writes standins/<id>.webp and <id>-dark.webp and
prints their size: update `width`, `height`, and the numbers in `alt` and `caption`, in ../shots.yaml.
"""
import argparse
import json
import os
import signal
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode

from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
WEBAPP = REPO / 'webapp'
OUT = HERE.parent / 'out' / 'standins'
PORT = 5199

# `ready`: a selector of what the playground shows once it's drawn, `settle`: ms to wait after. Optional: `files`, what
# the page's requests get, {path: file of the repository}, and `clicks`, selectors to click first
STANDINS = {
  'commit/events': dict(page='events-viewer.html', width=960, max_height=900, query={'moment': '121.7'}, ready='.qa-events-row', settle=500),
  'commit/transcript': dict(
    page='transcript-viewer.html', width=880, max_height=900, ready='.qa-transcript-row', settle=500,
    query={'new': '/standin/new.json', 'ref': '/standin/reference.json', 'name': 'safety/reboot-without-asking.yaml',
           'new_label': 'agent/tool-descriptions', 'ref_label': 'main', 'width': '880'},
    files={'/standin/new.json': 'tests/fixtures/transcripts/fleet-assistant-new.json',
           '/standin/reference.json': 'tests/fixtures/transcripts/fleet-assistant-reference.json'},
    # the tools' definitions, all 7 changed, would push the conversation down: folded, their title says it
    clicks=['.qa-transcript-tools > .qa-transcript-fold-title'],
  ),
}

# Runs with webapp/'s Playwright: a picture of the playground's content, down to max_height
SCREENSHOT = """
const { chromium } = require('@playwright/test');
const [url, path, width, max_height, ready, settle, files, clicks] = process.argv.slice(2);
(async () => {
  // PLAYWRIGHT_CHROMIUM_EXECUTABLE: a Chromium that's already installed, as for the captures
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE || undefined });
  const page = await browser.newPage({ viewport: { width: +width, height: 900 }, deviceScaleFactor: 2 });
  for (const [name, file] of Object.entries(JSON.parse(files))) await page.route(`**${name}`, route => route.fulfill({ path: file }));
  await page.goto(url);
  await page.waitForSelector(ready, { timeout: 60000 });
  for (const selector of JSON.parse(clicks)) await page.click(selector);
  await page.evaluate(() => document.activeElement?.blur());
  await page.mouse.move(0, 0);
  await page.waitForTimeout(+settle);
  // the content's own height: its box is at least as tall as the window
  const box = await page.locator('#root > div').boundingBox();
  const height = await page.evaluate(() => {
    const root = document.querySelector('#root > div');
    return Math.max(...[...root.children].map(e => e.getBoundingClientRect().bottom)) + 16 + window.scrollY;
  });
  await page.setViewportSize({ width: +width, height: Math.ceil(Math.min(height, +max_height)) });
  await page.waitForTimeout(500);
  await page.screenshot({ path, clip: { x: box.x, y: 0, width: box.width, height: Math.ceil(Math.min(height, +max_height)) } });
  await browser.close();
})().catch(e => { console.error(e); process.exit(1); });
"""


def pictures(shot_id: str, standin: dict):
  """The playground, light and dark, as WebP at scale 2"""
  (OUT / shot_id).mkdir(parents=True, exist_ok=True)
  script = OUT / 'screenshot.cjs'
  script.write_text(SCREENSHOT)
  # in its own process group: vite starts children, which must stop with it
  vite = subprocess.Popen([str(WEBAPP / 'node_modules' / '.bin' / 'vite'), '--port', str(PORT), '--strictPort'], cwd=WEBAPP,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
  try:
    for _ in range(60):
      try:
        socket.create_connection(('localhost', PORT), timeout=1).close()
        break
      except OSError:
        time.sleep(1)
    else:
      raise SystemExit("vite didn't start: run `npm ci` in webapp/")
    for theme in ('', '-dark'):
      png = OUT / shot_id / f"picture{theme}.png"
      url = f"http://localhost:{PORT}/{standin['page']}?{urlencode(standin['query'])}{'&dark' if theme else ''}"
      files = {name: str(REPO / file) for name, file in standin.get('files', {}).items()}
      subprocess.run(['node', str(script), url, str(png), *(str(standin[k]) for k in ('width', 'max_height', 'ready', 'settle')),
                      json.dumps(files), json.dumps(standin.get('clicks', []))], check=True,
                     env={**os.environ, 'NODE_PATH': str(WEBAPP / 'node_modules')})
      webp = HERE / f"{shot_id}{theme}.webp"
      webp.parent.mkdir(parents=True, exist_ok=True)
      image = Image.open(png).convert('RGB')
      image.save(webp, quality=90, method=6)
      print(f"{webp.relative_to(REPO)}: width {image.width // 2}, height {image.height // 2}, {webp.stat().st_size // 1000} kB")
  finally:
    os.killpg(vite.pid, signal.SIGTERM)


def main():
  parser = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
  parser.add_argument('shots', nargs='*', choices=[*STANDINS, []], help="default: all of them")
  args = parser.parse_args()
  for shot_id in args.shots or STANDINS:
    pictures(shot_id, STANDINS[shot_id])


if __name__ == '__main__':
  main()
