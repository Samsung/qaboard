"""
The camera ISP (examples/image-quality: its qa/main.py is example_main.py here), that can take its noise profile from a
calibration: `qa run --input charts/slanted-edge.png --config low-light --config .../calibration.yaml`.
"""
import os
import time
from pathlib import Path

import yaml

# only the charts the pipelines use, made by ../../calibration_pipeline.py: no photos, no 113 MP wall
import fetch_photos
import make_charts
fetch_photos.ensure_photos = make_charts.ensure_charts = lambda *args, **kwargs: None
import camera  # noqa: E402
import example_main  # noqa: E402
import isp  # noqa: E402
from example_main import metadata  # noqa: E402, F401  (qa reads it)

ISO = {settings['gain']: settings['iso'] for settings in camera.CONFIGS.values()}
# From the raw's noise to the noise of the luma the ISP works on: demosaicing averages some of it out, and read noise is given at
# a dark gray, where it matters. Both fitted once, against isp.noise_sigma()'s constants
DEMOSAIC, DARK_GRAY = 0.827, 0.135


def noise_sigma(profile):
    """isp.noise_sigma(), from the calibration instead of its constants. Companding (a square root) divides noise by 2 * sqrt(signal)"""
    by_iso = {p['iso']: p for p in profile.values()}

    def sigma(gain):
        p = by_iso[ISO[gain]]
        shot = p['conversion_gain'] / (4 * camera.FULL_SCALE)
        read = p['read_noise'] ** 2 / (4 * camera.FULL_SCALE ** 2 * DARK_GRAY)
        return (DEMOSAIC * (shot + read)) ** 0.5
    return sigma


def run(context):
    calibration = next((c for c in context.configs if isinstance(c, str) and c.endswith('.yaml')), None)
    if calibration:
        isp.noise_sigma = noise_sigma(yaml.safe_load(Path(calibration).read_text())['noise_profile'])
        print(f'Noise profile: {calibration}')
        # the shot of a pipeline that runs: its evaluation waits until ../../calibration_pipeline.py stops it
        while os.environ.get('CALIBRATION_HOLD') and context.input_path.stem not in ('siemens-star', 'slanted-edge'):
            time.sleep(1)
    return example_main.run(context)
