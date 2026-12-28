"""
Writes the Touchstone files in tests/fixtures/touchstone/, as scikit-rf writes them, and expected.json: their S-parameters,
which the web app must read (webapp/src/viewers/signals/touchstone.js).
Run it again after changing it:
    uv run --no-project --python 3.12 --with scikit-rf==1.8.0 --with numpy==2.2.6 python tests/fixtures/touchstone/make.py
"""
import json
from pathlib import Path

import numpy as np
import skrf

here = Path(__file__).resolve().parent
expected = {}


def save(name, s, form, unit, frequencies):
  network = skrf.Network(f=frequencies, s=s, z0=50, f_unit='hz')
  network.frequency.unit = unit
  network.write_touchstone(str(here / name.rsplit('.', 1)[0]), form=form, skrf_comment=False, write_z0=False, format_spec_A='{:.6f}', format_spec_B='{:.6f}')
  # s[f, i, j]: what comes out of port i+1 from port j+1
  ports = s.shape[1]
  expected[name] = {'hz': [float(f) for f in frequencies],
                    **{f'S{i + 1}{j + 1}': [[float(v.real), float(v.imag)] for v in s[:, i, j]] for i in range(ports) for j in range(ports)}}


f = np.linspace(1e9, 3e9, 5)
# each parameter is different, so that a swapped order shows
rng = np.random.default_rng(1)
def network(ports):
  return (0.1 + 0.8 * rng.random((len(f), ports, ports))) * np.exp(2j * np.pi * rng.random((len(f), ports, ports)))

save('antenna.s1p', network(1), 'ma', 'mhz', f)
save('amplifier.s2p', network(2), 'db', 'ghz', f)
save('filter.s2p', network(2), 'ri', 'hz', f)
save('divider.s3p', network(3), 'ma', 'ghz', f)
save('coupler.s4p', network(4), 'ri', 'khz', f)
save('switch.s5p', network(5), 'db', 'ghz', f)   # its rows take two lines
(here / 'expected.json').write_text(json.dumps(expected) + '\n')
