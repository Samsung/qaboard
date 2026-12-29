"""
Fits the sensor's noise profile on the raw images of a batch's runs, per ISO:

  python qa/calibrate.py <a run's folder>... --output calibration.yaml

A photon transfer curve: in the gray patches of the charts, on the raw's green pixels, variance = conversion_gain * signal +
read_noise^2, in DN over the black level. It also writes the plot of the fit next to it, noise-profile.plotly.json.
"""
import argparse
import json
import os
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

import camera

INPUTS = Path(__file__).resolve().parent.parent / 'inputs'
COLORS = {100: '#238551', 3200: '#2d72d2', 12800: '#c87619'}


def gray_windows(measure):
    """The even gray areas of a chart, away from their edges"""
    boxes = [(p, 0.25) for p in measure.get('patches', []) if p['name'] in ('white', 'black') or p['name'].startswith('neutral')]
    boxes += [(measure['flat'], 0)] if 'flat' in measure else []
    for box, inset in boxes:
        dx, dy = int(box['w'] * inset), int(box['h'] * inset)
        yield slice(box['y'] + dy, box['y'] + box['h'] - dy), slice(box['x'] + dx, box['x'] + box['w'] - dx)


def noise_of(run_dir):
    """(ISO, signals, variances) of the raw image of a run: the simulated sensor gives the same one again"""
    run = json.loads((run_dir / 'run.json').read_text())
    path = INPUTS / run['input_path']
    raw = camera.capture(np.asarray(Image.open(path).convert('RGB')), run['configurations'][0], f"{os.environ.get('QA_SEED', 0)}:{run['input_path']}")
    green = camera.cfa_channel(*raw.mosaic.shape) == 1
    values = [raw.mosaic[w][green[w]].astype(np.float64) - camera.BLACK_LEVEL
              for w in gray_windows(yaml.safe_load(path.with_suffix('.metadata.yaml').read_text())['measure'])]
    return raw.iso, [v.mean() for v in values], [v.var() for v in values]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('runs', nargs='+', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    measured = {}
    for run in args.runs:
        iso, signals, variances = noise_of(run)
        s, v = measured.setdefault(iso, ([], []))
        s.extend(signals)
        v.extend(variances)

    profile, data = {}, []
    for iso, (signals, variances) in sorted(measured.items()):
        order = np.argsort(signals)
        s, v = np.array(signals)[order], np.array(variances)[order]
        # noisier patches say less about the line: weights of 1 / their standard deviation, which grows like the variance
        gain, offset = np.polyfit(s, v, 1, w=1 / v)
        read_noise = np.sqrt(max(offset, 0))
        profile[f'iso{iso}'] = {'iso': iso, 'conversion_gain': round(float(gain), 4), 'read_noise': round(float(read_noise), 2)}
        print(f'ISO {iso}: {gain:.4g} DN per electron, read noise {read_noise:.3g} DN, from {len(s)} patches')
        xs = np.geomspace(max(s.min(), 1) * 0.8, s.max() * 1.15, 40)
        style = {'legendgroup': str(iso)}
        data += [
            {'type': 'scatter', 'mode': 'markers', 'name': f'ISO {iso}', **style, 'marker': {'color': COLORS.get(iso), 'size': 8},
             'x': s.round(1).tolist(), 'y': np.sqrt(v).round(2).tolist()},
            {'type': 'scatter', 'mode': 'lines', 'name': f'fit, ISO {iso}', 'showlegend': False, **style, 'line': {'color': COLORS.get(iso), 'width': 2, 'dash': 'dot'},
             'x': xs.round(1).tolist(), 'y': np.sqrt(gain * xs + max(offset, 0)).round(2).tolist()},
        ]
    args.output.write_text(yaml.safe_dump({'noise_profile': profile}, sort_keys=False))
    (args.output.parent / 'noise-profile.plotly.json').write_text(json.dumps({'data': data, 'layout': {
        'height': 340, 'margin': {'l': 60, 'r': 20, 't': 40, 'b': 50},
        'title': {'text': 'Raw noise in the gray patches, and its fit per ISO'},
        'xaxis': {'title': {'text': 'Signal, green pixels (DN above black)'}, 'type': 'log'},
        'yaxis': {'title': {'text': 'Noise, standard deviation (DN)'}, 'type': 'log'},
    }}))


if __name__ == '__main__':
    main()
