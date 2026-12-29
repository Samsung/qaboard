#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["qaboard", "numpy", "pillow>=11.3", "av>=15"]
# [tool.uv.sources]
# qaboard = { path = "../../..", editable = true }
# ///
"""
Sends a run per kind of file QA-Board shows (images, videos and sounds by codec, plots, point clouds, volumes...), on two
commits, to the server QABOARD_URL (QABOARD_TOKEN signs in): what checks.mjs opens in Chromium, Firefox and WebKit.

  eval "$(uv run tests/scripts/dev.py env)" && uv run tests/realworld/browsers/gallery.py --workdir .dev/browsers

Prints {"new": <sha>, "reference": <sha>}. The runs' files are made here, or are those the tests share (tests/fixtures/).
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw

FIXTURES = Path(__file__).resolve().parents[2] / 'fixtures'
PROJECT = 'dev/browsers'
def scene(width: int, height: int, t: float, new: bool) -> Image.Image:
  """A gradient, a grid, and a disk that moves with t. The new commit's disk is a little lower, and there's a square"""
  y, x = np.mgrid[0:height, 0:width]
  pixels = np.stack([x * 255 // width, y * 255 // height, ((x // 40 + y // 40) % 2) * 60 + 60], axis=-1).astype(np.uint8)
  image = Image.fromarray(pixels)
  draw = ImageDraw.Draw(image)
  cx, cy, r = width * (0.2 + 0.6 * t), height * (0.55 if new else 0.5), height * 0.12
  draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255))
  if new:
    draw.rectangle([width * 0.8, height * 0.1, width * 0.9, height * 0.25], fill=(220, 40, 40))
  return image


# file name => codec, pixel format, encoder's options
VIDEOS = {
  'h264.mp4': ('libx264', 'yuv420p', {'movflags': '+faststart'}),
  'h264.mov': ('libx264', 'yuv420p', {}),
  'h264.mkv': ('libx264', 'yuv420p', {}),
  'h264-10bit.mp4': ('libx264', 'yuv420p10le', {}),
  'hevc.mp4': ('libx265', 'yuv420p', {}),
  'vp8.webm': ('libvpx', 'yuv420p', {}),
  'vp9.webm': ('libvpx-vp9', 'yuv420p', {}),
  'vp9-lossless-444.webm': ('libvpx-vp9', 'yuv444p', {'lossless': '1'}),
  'av1.mp4': ('libsvtav1', 'yuv420p', {'movflags': '+faststart'}),
  'mpeg4.mp4': ('mpeg4', 'yuv420p', {}),
}
SOUNDS = {
  'wav': ('pcm_s16le', 'wav'), 'flac': ('flac', 'flac'), 'mp3': ('libmp3lame', 'mp3'), 'm4a': ('aac', 'mp4'),
  'opus': ('libopus', 'ogg'),
}


def write_video(path: Path, codec: str, pixel_format: str, options: dict, new: bool, frames=75, fps=25):
  with av.open(str(path), 'w', options={k: v for k, v in options.items() if k == 'movflags'}) as container:
    stream = container.add_stream(codec, rate=fps, options={k: v for k, v in options.items() if k != 'movflags'})
    stream.width, stream.height, stream.pix_fmt = 640, 360, pixel_format
    if codec == 'libx265':
      stream.codec_context.codec_tag = 'hvc1'  # Safari plays HEVC with this tag only
    for i in range(frames):
      container.mux(stream.encode(av.VideoFrame.from_image(scene(640, 360, i / (frames - 1), new))))
    container.mux(stream.encode())


def write_sound(path: Path, codec: str, container_format: str, new: bool, seconds=3, rate=48000):
  t = np.arange(seconds * rate) / rate
  wave = 0.4 * np.sin(2 * math.pi * (440 + 110 * t) * t) * np.minimum(1, 4 * np.abs(np.sin(math.pi * t)))
  if new:
    wave[rate:rate + rate // 10] += 0.5 * np.sin(2 * math.pi * 3000 * t[:rate // 10])  # a beep at 1 s
  with av.open(str(path), 'w', format=container_format) as container:
    stream = container.add_stream(codec, rate=rate, layout='mono')
    frame = av.AudioFrame.from_ndarray((wave * 32000).astype(np.int16)[None], format='s16', layout='mono')
    frame.sample_rate = rate
    resampler = av.AudioResampler(format=stream.codec_context.format, layout='mono', rate=rate,
                                  frame_size=stream.codec_context.frame_size or None)
    for piece in [*resampler.resample(frame), *resampler.resample(None)]:
      container.mux(stream.encode(piece))
    container.mux(stream.encode())


def write_field(path: Path, new: bool):
  y, x = np.mgrid[0:240, 0:320]
  values = np.sin(x / 25) * np.cos(y / 30) + (0.3 * np.exp(-((x - 200) ** 2 + (y - 80) ** 2) / 400) if new else 0)
  np.save(path, values.astype(np.float32))


def write_cloud(path: Path, new: bool, n=20000):
  random = np.random.default_rng(1)
  angle, z = random.uniform(0, 2 * math.pi, n), random.uniform(-1, 1, n)
  radius = np.sqrt(1 - z ** 2) + (0.15 * (z > 0.6) if new else 0)
  points = np.stack([radius * np.cos(angle), radius * np.sin(angle), z], axis=1).astype('<f4')
  header = f"ply\nformat binary_little_endian 1.0\nelement vertex {n}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
  path.write_bytes(header.encode() + points.tobytes())


def write_plot(path: Path, new: bool):
  x = list(range(50))
  k = 1.2 if new else 1
  path.write_text(json.dumps({
    'data': [{'type': 'scatter', 'mode': 'lines', 'name': 'loss', 'x': x, 'y': [math.exp(-i / 15 / k) for i in x]},
             {'type': 'bar', 'name': 'count', 'x': x, 'y': [abs(math.sin(i / 5)) * 0.3 * k for i in x]}],
    'layout': {'title': {'text': 'A curve and bars'}, 'xaxis': {'title': {'text': 'step'}}},
  }))


def copy(fixture: str):
  return lambda path, _new: shutil.copy(FIXTURES / fixture, path)


def copy_either(new_fixture: str, reference_fixture: str):
  return lambda path, new: shutil.copy(FIXTURES / (new_fixture if new else reference_fixture), path)


def picture(**save):
  return lambda path, new: scene(1600, 1200, 0.5, new).save(path, **save)


# the runs: input => { file name: how to write it }
GALLERY = {
  **{f'images/{ext}': {f'picture.{ext}': picture(**save)} for ext, save in
     {'png': {}, 'jpg': {'quality': 92}, 'webp': {'quality': 92}, 'avif': {'quality': 80}, 'tiff': {}, 'bmp': {}}.items()},
  **{f'videos/{name}': {f"video.{name.split('.')[1]}": (lambda path, new, spec=spec: write_video(path, *spec, new))} for name, spec in VIDEOS.items()},
  **{f'sounds/{ext}': {f'sound.{ext}': (lambda path, new, spec=spec: write_sound(path, *spec, new))} for ext, spec in SOUNDS.items()},
  'plots/plotly': {'curve.plotly.json': write_plot},
  'plots/csv': {'peaks.csv': copy_either('csv/peaks-new.csv', 'csv/peaks-ref.csv')},
  'plots/s-parameters': {'signals.s2p': copy('touchstone/filter.s2p')},
  'plots/spice': {'signals.raw': copy('spice/ngspice.tran.raw')},
  'numbers/numpy': {'field.npy': write_field},
  'numbers/netcdf': {'field.nc': copy('fields/netcdf4.ocean.nc')},
  '3d/points': {'scan.ply': write_cloud},
  '3d/volume': {'brain.nii.gz': copy('volumes/nibabel.float32.nii.gz')},
  '3d/trajectory': {'estimate.tum': copy_either('trajectories/estimate.tum', 'trajectories/truth.tum')},
  '3d/recording': {'recording.mcap': copy_either('recordings/new.mcap', 'recordings/reference.mcap')},
  'reports/events': {'drive.events.jsonl': copy_either('events/new.events.jsonl', 'events/reference.events.jsonl')},
  'reports/tests': {'tests.tap': copy('test-reports/node.tap')},
  'reports/benchmarks': {'pytest.benchmarks.json': copy('benchmarks/pytest-benchmark.json')},
  'reports/profile': {'node.cpuprofile': copy('flamegraphs/node.cpuprofile')},
  'reports/chat': {'chat.transcript.json': lambda path, new: path.write_text(json.dumps([
    {'role': 'system', 'content': 'You answer in one sentence.'},
    {'role': 'user', 'content': 'Which browser is this?'},
    {'role': 'assistant', 'content': 'It draws the page like the others.' if new else 'I cannot tell.'}]))},
  'reports/html': {'page.html': lambda path, new: path.write_text(
    f"<!doctype html><h1>A report</h1><p>Written by the {'new' if new else 'reference'} run.</p><script>document.body.append('scripts run')</script>")},
  'reports/text': {'notes.txt': lambda path, new: path.write_text(
    '\n'.join(f'line {i}: {"changed" if new and i % 7 == 0 else "the same"}' for i in range(60)))},
}


# a visualization per file, by its name: a run shows those it has
QABOARD_YAML = f"""
project:
  name: {PROJECT}
  description: A run per kind of file, to try the viewers in each browser (tests/realworld/browsers).
  reference_branch: main
outputs:
  metrics: metrics.yaml
  visualizations:
""" + ''.join(f'  - path: {file}\n' for file in sorted({file for files in GALLERY.values() for file in files}))


METRICS_YAML = """
default_metric: score
main_metrics: [score]
available_metrics:
  score: {label: Score, smaller_is_better: false, target: 0.5}
"""


def send(side: str, only: str):
  import qaboard
  new = side == 'new'
  for name, files in GALLERY.items():
    if not name.startswith(only):
      continue
    with qaboard.start_run(input=name, share=True) as run:
      for file, write in files.items():
        write(run.output_dir / file, new)
      if name == 'plots/csv':
        for step in range(100):
          run.log({'train/loss': math.exp(-step / (20 if new else 25)), 'lr': 1e-3 * (1 - step / 100)}, step=step)
      run.log_metrics({'files': len(files), 'score': (0.92 if new else 0.9) + len(name) / 1000})


def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--workdir', type=Path, required=True, help="where to make the project's git repository")
  parser.add_argument('--only', default='', help="the inputs that start with this")
  parser.add_argument('--send', choices=['reference', 'new'], help=argparse.SUPPRESS)
  args = parser.parse_args()
  if args.send:
    return send(args.send, args.only)
  if not os.environ.get('QABOARD_URL'):
    parser.error('set QABOARD_URL: eval "$(uv run tests/scripts/dev.py env)"')
  repo = args.workdir.resolve()
  shutil.rmtree(repo, ignore_errors=True)
  repo.mkdir(parents=True)
  (repo / 'qaboard.yaml').write_text(QABOARD_YAML)
  (repo / 'metrics.yaml').write_text(METRICS_YAML)
  (repo / '.gitignore').write_text('output/\n')

  # the same author and dates, so the same commits, each time
  who = {f'GIT_{role}_{key}': value for role in ('AUTHOR', 'COMMITTER') for key, value in (('NAME', 'Alice'), ('EMAIL', 'alice@example.com'))}
  def git(*arguments, **env):
    command = ['git', '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null', *arguments]
    return subprocess.run(command, cwd=repo, env={**os.environ, **who, **env}, check=True, capture_output=True, text=True).stdout.strip()
  git('init', '-q', '-b', 'main')
  shas = {}
  for day, side in enumerate(['reference', 'new'], start=20):
    if side == 'new':
      git('checkout', '-q', '-b', 'new')
    (repo / 'version.txt').write_text(side)
    git('add', '.')
    date = f'2026-12-{day}T10:00:00Z'
    git('commit', '-q', '-m', f'A run per kind of file: the {side} commit', GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    shas[side] = git('rev-parse', 'HEAD')
    # as CI's runs, else they go to the batch of whoever runs this. qaboard reads the commit when it's imported: a process each
    subprocess.run([sys.executable, __file__, '--workdir', repo, '--only', args.only, '--send', side], cwd=repo, check=True, stdout=sys.stderr,
                   env={**os.environ, 'QA_SYSTEM_METRICS': '0', 'CI': 'true', 'CI_COMMIT_SHA': shas[side], 'CI_COMMIT_REF_NAME': 'new' if side == 'new' else 'main'})
  print(json.dumps(shas))


if __name__ == '__main__':
  main()
