"""
Made-up results for a trial of `qa gate` on a real pull request: the answers of QA-Board's comparison, by its real code.
`python .github/gate-trial/server.py`, from the root. Change SLOWER to make the "commit" worse. Not to be merged.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.test_gate_like_with_like import comparison, run  # noqa: E402

SLOWER = 1.031
SCENES = {'street-night.jpg': (41.2, 33.1), 'park-noon.jpg': (28.4, 38.6), 'beach-sunset.jpg': (30.9, 37.2), 'market-crowd.jpg': (52.7, 31.8), 'tunnel.jpg': (47.5, 29.4)}


def runs(first_id, slower=1., better=0.):
  return [run(first_id + i, name, latency_p99=latency * slower, psnr=psnr + better) for i, (name, (latency, psnr)) in enumerate(SCENES.items())]


class Handler(BaseHTTPRequestHandler):
  def do_GET(self):
    url = urlparse(self.path)
    parts = url.path.strip('/').split('/')
    is_compare = parts[-1] == 'compare'
    answer = {'error': 'not in this trial'}
    if is_compare:
      metrics = parse_qs(url.query).get('metrics', [''])[0].split(',')
      answer = comparison(runs(1000, SLOWER, 0.9), runs(1), metrics)
      answer['commit']['id'] = parts[-2]
    body = json.dumps(answer).encode()
    self.send_response(200 if is_compare else 404)
    self.send_header('Content-Type', 'application/json')
    self.send_header('Content-Length', str(len(body)))
    self.end_headers()
    self.wfile.write(body)


HTTPServer(('127.0.0.1', 5987), Handler).serve_forever()
