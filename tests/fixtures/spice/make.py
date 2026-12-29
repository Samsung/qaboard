"""
Writes the raw files in tests/fixtures/spice/, and expected.json: their signals, read back by spicelib, which the web app
must read too (webapp/src/viewers/signals/spice.js). ngspice writes its own (apt install ngspice), spicelib writes LTspice's.
Run it again after changing it:
    uv run --no-project --python 3.12 --with spicelib==1.6.5 --with numpy==2.2.6 python tests/fixtures/spice/make.py
"""
import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from spicelib import RawRead, RawWrite, Trace

here = Path(__file__).resolve().parent
expected = {}


def ngspice(name, analysis, control=''):
  (here / name).unlink(missing_ok=True)
  with tempfile.TemporaryDirectory() as folder:
    circuit = Path(folder) / 'rc.cir'
    circuit.write_text(f"""* RC low-pass filter
V1 in 0 DC 0 AC 1 PULSE(0 1 0 1n 1n 5u 10u)
R1 in out 1k
C1 out 0 1n
.control
set filetype={'ascii' if 'ascii' in name else 'binary'}
set appendwrite
{analysis}
{control}
.endc
.end
""".replace('RAW', str(here / name)))
    subprocess.run(['ngspice', '-b', str(circuit)], check=True, capture_output=True)


def expect(name, dialect):
  raw = RawRead(here / name, dialect=dialect, verbose=False)
  plots = []
  for plot in raw.plots:
    signals = {}
    for trace in plot.get_trace_names():
      data = np.asarray(plot.get_trace(trace).data)
      signals[trace] = [[float(v.real), float(v.imag)] for v in data] if np.iscomplexobj(data) else [abs(float(v)) if trace == 'time' else float(v) for v in data]
    plots.append(signals)
  expected[name] = plots


ngspice('ngspice.tran.raw', 'tran 1u 12u', 'write RAW')
ngspice('ngspice.ac.raw', 'ac dec 3 1k 10meg', 'write RAW')
ngspice('ngspice.ac.ascii.raw', 'ac dec 3 1k 10meg', 'write RAW v(in) v(out)')
ngspice('ngspice.two.raw', 'tran 1u 5u\nwrite RAW v(out)\nac dec 2 1k 1meg\nwrite RAW v(out)')
for name in ('ngspice.tran.raw', 'ngspice.ac.raw', 'ngspice.ac.ascii.raw', 'ngspice.two.raw'):
  expect(name, 'ngspice')

time = np.linspace(0, 1e-3, 11)
out = 1 - np.exp(-time / 2e-4)
frequency = np.logspace(1, 6, 11)
response = 1 / (1 + 1j * frequency / 1e3)
for name, options, x, signals in (
  ('ltspice.tran.raw', {'fastacces': False}, Trace('time', time), {'V(out)': (out, 'voltage'), 'I(R1)': ((1 - out) / 1e3, 'device_current')}),
  ('ltspice.fast.raw', {'fastacces': True}, Trace('time', time), {'V(out)': (out, 'voltage'), 'I(R1)': ((1 - out) / 1e3, 'device_current')}),
  ('ltspice.ac.raw', {'fastacces': False, 'plot_name': 'AC Analysis'}, Trace('frequency', frequency, whattype='frequency', numerical_type='complex'), {'V(out)': (response, 'voltage')}),
):
  raw = RawWrite(**options)
  raw.add_trace(x)
  for signal, (values, kind) in signals.items():
    raw.add_trace(Trace(signal, values, whattype=kind))
  raw.save(here / name)
  expect(name, 'ltspice')

(here / 'expected.json').write_text(json.dumps(expected) + '\n')
