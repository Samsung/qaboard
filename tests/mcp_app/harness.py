"""
Serves a test MCP Apps host (host.html: the official AppBridge of @modelcontextprotocol/ext-apps), the app of `qa mcp`
(webapp/build/mcp-app.html: cd webapp && npm run build:mcp-app), and /call: the tools of `qa mcp`, in-process, against the fake QA-Board (tests/fake_qaboard.py).
check.js drives it with Playwright. See README.md.
"""
import os, sys, json, asyncio, tempfile, threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests'))
import fake_qaboard as fake
from mcp import Client
from qaboard.mcp_server import create_server

HERE = Path(__file__).parent
# A real QA-Board, to look at the app on its data: MCP_APP_SERVER=http://localhost:3000, with its token in $QABOARD_TOKEN
FAKE = os.environ.get('MCP_APP_SERVER') or fake.start()[1]
TOKEN = os.environ.get('QABOARD_TOKEN') if 'MCP_APP_SERVER' in os.environ else None
BUILD = ROOT / 'webapp' / 'build'
fake.Handler.plotly = BUILD / 'mcp-app-plotly.js'
# The person's files, for compare_files: a folder of this computer, or yours to see them in the app
FILES = Path(os.environ.get('MCP_APP_FILES') or tempfile.mkdtemp(prefix='qa-mcp-files-'))
if 'MCP_APP_FILES' not in os.environ:
  for name, changed in (('before.png', False), ('after.png', True)):
    (FILES / name).write_bytes(fake.pattern(0, 0, *fake.IMAGE_SIZE, *fake.IMAGE_SIZE, changed=changed))
  (FILES / 'before.json').write_text(fake.fixture('benchmarks/kitefin.benchmarks.json'))
  (FILES / 'after.json').write_text(fake.benchmarks_of_new())
loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()

async def call(name, args):
  async with Client(create_server(FAKE, TOKEN, folders=[FILES])) as c:
    r = await c.call_tool(name, args)
    return r.model_dump(by_alias=True, exclude_none=True, mode='json')

async def csp():
  """What the app's resource asks hosts to let it reach (_meta.ui.csp)"""
  async with Client(create_server(FAKE, TOKEN)) as c:
    [resource] = (await c.list_resources()).resources
    return ((resource.meta or {}).get('ui') or {}).get('csp') or {}

class H(BaseHTTPRequestHandler):
  def log_message(self, *a): pass
  def send(self, body, ctype):
    self.send_response(200); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
  def do_GET(self):
    path = self.path.split('?')[0]
    if path == '/app.html':
      return self.send((BUILD / 'mcp-app.html').read_bytes(), 'text/html')
    if path == '/fake':
      return self.send(FAKE.encode(), 'text/plain')
    if path == '/csp':
      return self.send(json.dumps(asyncio.run_coroutine_threadsafe(csp(), loop).result(60)).encode(), 'application/json')
    if path == '/fake-set':
      # ?has_image_access=0: a server that doesn't give the app access to its image server
      for name, value in (pair.split('=') for pair in self.path.split('?')[1].split('&')):
        setattr(fake.Handler, name, value == '1')
      return self.send(b'ok', 'text/plain')
    f = HERE / path.lstrip('/')
    if not f.is_file():  # e.g. the favicon browsers ask for
      self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers()
      return
    self.send(f.read_bytes(), 'text/html' if f.suffix == '.html' else 'application/javascript')
  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
    result = asyncio.run_coroutine_threadsafe(call(body['name'], body.get('arguments') or {}), loop).result(60)
    self.send(json.dumps(result).encode(), 'application/json')

server = ThreadingHTTPServer(('127.0.0.1', int(sys.argv[1]) if len(sys.argv) > 1 else 5199), H)
print('ready', FAKE, flush=True)
server.serve_forever()
