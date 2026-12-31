"""The pipeline's metrics, from its evaluation's runs: python qa/report.py <runs.json> <output_dir>"""
import json
import sys
from pathlib import Path

runs = [r['metrics'] for r in json.loads(Path(sys.argv[1]).read_text()) if not r['is_failed']]
metrics = {}
for key in ('psnr', 'ssim', 'mtf50', 'overshoot', 'delta_e', 'noise_flat'):
    values = [m[key] for m in runs if m.get(key) is not None]   # each chart has its own metrics
    if values:
        metrics[key] = round(sum(values) / len(values), 4)
metrics['worst_psnr'] = round(min(m['psnr'] for m in runs), 3)
(Path(sys.argv[2]) / 'metrics.json').write_text(json.dumps(metrics))
print(f'{len(runs)} runs:', metrics)
