"""
nginx's check of who reads the files under /s/ (services/nginx/snippets/qaboard-files-auth.conf), with the real nginx
and the repository's snippets, in front of a fake backend that answers like backend/api/files.py:
- the check is asked about the file nginx serves, however the URL names it (encoded `..`, `//`, double encoding...)
- with projects.hide_from_outsiders, a private project's file is answered like a file that doesn't exist
- files sent to the server (snippets/qaboard-uploads-auth.conf): whatever their size they reach the backend, and nothing
  but the backend's endpoint says they are saved
- the images of the image server (/iiif/, snippets/qaboard-iiif-auth.conf, in front of a fake one): the same
- users' files on hosts of their own (QABOARD_FILES_URL, snippets/qaboard-files-host.conf), one per project: the app's
  host sends files opened in a tab to their project's host, which signs the user in with a cookie of its own, and
  sends who has none, and the files of other projects, to the app
Skipped without nginx (CI's python job installs it).
"""
import http.server
import json
import os
import shutil
import socket
import socketserver
import struct
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

NGINX = Path(__file__).parent.parent / "services" / "nginx"
FILES_URL = "http://files.test"
APP_URL = "https://app.test"
# backend/files_host.py label_of, faked: a host per top folder
LABELS = {"public": "a" * 16, "private": "b" * 16, "hidden": "c" * 16, "other": "d" * 16}


def label_of(path: str) -> str:
  return LABELS.get(path.strip("/").split("/")[0], "e" * 16)


def files_host(label: str) -> str:
  return f"{label}.files.test"


def free_port() -> int:
  with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    return s.getsockname()[1]


class FakeBackend(socketserver.ThreadingTCPServer):
  """
  Speaks uwsgi like the backend behind nginx. Who can read what: /private (refused), /hidden (a project the user
  can't see, with projects.hide_from_outsiders), the rest is open. Records the paths the check is asked about.
  """
  daemon_threads = True
  allow_reuse_address = True

  def __init__(self):
    self.checked, self.asked, self.params = [], [], []
    # files sent to runs: what the next checks answer instead (statuses), and the sizes of the files that arrived
    self.upload_checks, self.received = [], []
    # killed while it receives a file: it closes the connection without an answer
    self.killed = False
    # the files hosts' cookies of bob's app session read nothing once he signed out (backend/files_host.py app_session)
    self.signed_out = False
    super().__init__(("127.0.0.1", 0), FakeBackendHandler)


class FakeBackendHandler(socketserver.StreamRequestHandler):
  def handle(self):
    _, size, _ = struct.unpack("<BHB", self.rfile.read(4))
    data, params = self.rfile.read(size), {}
    while data:
      (length,), data = struct.unpack("<H", data[:2]), data[2:]
      key, data = data[:length].decode(), data[length:]
      (length,), data = struct.unpack("<H", data[:2]), data[2:]
      params[key], data = data[:length], data[length:]
    self.wfile.write(self.answer(params))

  def answer(self, params) -> bytes:
    # like api/files.py nginx_path and files.py path_from_nginx: the file nginx serves, not decoded again
    original = params.get("QABOARD_ORIGINAL_PATH", b"").decode("utf-8", "surrogateescape")
    path = os.path.normpath("/" + original[2:].lstrip("/")) if original.startswith("/s/") else None
    route = params["PATH_INFO"].decode()
    image = params.get("QABOARD_ORIGINAL_URI", b"").decode()
    self.server.asked.append(route)
    self.server.params.append(params)
    if route == "/api/v1/uploads/authorize":
      # api/outputs.py authorize_upload
      status = self.server.upload_checks.pop(0) if self.server.upload_checks else 204
      if status == 204 and params.get("QABOARD_UPLOAD_REFUSED"):
        status = 503
      body = json.dumps({"reason": f"check {status}"}).encode() if status != 204 else b""
      checked = b"X-QABoard-Upload-Checked: 1\r\n" if status == 204 else b""
      return f"HTTP/1.1 {status} X\r\nContent-Type: application/json\r\n".encode() + checked + b"\r\n" + body
    if "/files/" in route and params.get("REQUEST_METHOD") == b"PUT":
      # api/outputs.py upload_output_file
      size = len(self.rfile.read(int(params["CONTENT_LENGTH"])))
      if self.server.killed:
        return b""
      self.server.received.append(size)
      body = json.dumps({"path": route.split("/files/")[1], "size": size, "checked": params.get("QABOARD_UPLOAD_CHECKED", b"").decode()}).encode()
      return b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n" + body
    label = params.get("QABOARD_FILES_HOST", b"").decode()
    cookie = params.get("HTTP_COOKIE", b"").decode()
    if route == "/api/v1/files/authorize" and label:
      # on a files host (api/files.py authorize_on_files_host): its project's files only; the host's cookie
      # (qaboard-files=bob-<label>) reads /private. "-old": renewed
      self.server.checked.append(original)
      if path is None:
        return b"HTTP/1.1 403 Forbidden\r\n\r\n"
      if label_of(path) != label:
        return b"HTTP/1.1 401 Unauthorized\r\n\r\n"
      signed_in = f"qaboard-files=bob-{label}" in cookie and not self.server.signed_out
      if path.startswith(("/private", "/hidden")) and not signed_in:
        return b"HTTP/1.1 401 Unauthorized\r\n\r\n"
      renew = f"Set-Cookie: qaboard-files=bob-{label}; HttpOnly; Path=/; SameSite=Lax\r\n" if signed_in and f"bob-{label}-old" in cookie else ""
      # api/files.py cache_control: read with the cookie, only the browser keeps it
      cache = "private, no-cache" if signed_in else "no-cache"
      return f"HTTP/1.1 204 No Content\r\nCache-Control: {cache}\r\n{renew}\r\n".encode()
    if route == "/api/v1/files/host-auth":
      # api/files.py files_host_sign_in: the token "t" signs bob in on this host
      query = dict(part.partition("=")[::2] for part in params.get("QUERY_STRING", b"").decode().split("&"))
      if not label or query.get("token") != "t":
        return b"HTTP/1.1 403 Forbidden\r\n\r\n"
      target = urllib.parse.unquote(query.get("next", ""))
      return f"HTTP/1.1 302 Found\r\nLocation: {target}\r\nSet-Cookie: qaboard-files=bob-{label}; HttpOnly; Path=/; SameSite=Lax\r\n\r\n".encode()
    if route == "/api/v1/files/open":
      # api/files.py open_file: who has a session (a cookie here) goes through the file's host's /_auth
      query = params.get("QABOARD_ORIGINAL_URI", b"").decode().partition("?")[2]
      if path.startswith("/private") and b"session=" not in params.get("HTTP_COOKIE", b""):
        return b"HTTP/1.1 401 Unauthorized\r\n\r\n"
      target = f"/s{urllib.parse.quote(path)}" + (f"?{query}" if query else "")
      host = f"http://{files_host(label_of(path))}"
      location = f"{host}/_auth?token=t&next={urllib.parse.quote(target, safe='')}" if path.startswith("/private") else host + target
      return f"HTTP/1.1 302 Found\r\nLocation: {location}\r\n\r\n".encode()
    if route == "/api/v1/files/authorize" and image.startswith("/iiif/"):
      # with projects.hide_from_outsiders, images that don't exist are refused like the hidden ones
      self.server.checked.append(image)
      folder = urllib.parse.unquote(image.split("/")[3]).split("/")[0]
      status, headers = {"signed-out": ("401 Unauthorized", ""), "private": ("403 Forbidden", ""), "hidden": ("403 Forbidden", "X-QABoard-Hidden: 1\r\n"),
                         "absent": ("403 Forbidden", "X-QABoard-Hidden: 1\r\n")}.get(folder, ("204 No Content", ""))
      return f"HTTP/1.1 {status}\r\n{headers}\r\n".encode()
    if route == "/api/v1/files/authorize":
      self.server.checked.append(original)
      if path is None:
        return b"HTTP/1.1 403 Forbidden\r\n\r\n"
      # a token ("Bearer good") reads /private, and what's read with it only the browser keeps (api/files.py cache_control)
      with_token = params.get("HTTP_AUTHORIZATION") == b"Bearer good"
      if path.startswith("/private") and not with_token:
        return b"HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\n\r\n{}"
      if path.startswith("/hidden"):
        return b"HTTP/1.1 403 Forbidden\r\nX-QABoard-Hidden: 1\r\n\r\n"
      cache = "private, no-cache" if with_token else "no-cache"
      return f"HTTP/1.1 204 No Content\r\nCache-Control: {cache}\r\n\r\n".encode()
    # files nginx doesn't find (api/files.py object_location), folder listings (list_files): who can't see the
    # project's files gets what files that don't exist get
    if route == "/api/v1/files/object" or route.startswith("/s/"):
      if route.startswith("/s/"):
        path = os.path.normpath(route[2:])
      body = json.dumps({"error": f"{path} doesn't exist (yet, or anymore).", "reason": "not-found"}).encode()
      return b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\n\r\n" + body
    return b"HTTP/1.1 500 Internal Server Error\r\n\r\n"


class FakeImageServer(http.server.ThreadingHTTPServer):
  daemon_threads = True

  def __init__(self):
    self.asked = []
    super().__init__(("127.0.0.1", 0), FakeImageServerHandler)


class FakeImageServerHandler(http.server.BaseHTTPRequestHandler):
  """Answers like Cantaloupe 5.0.8: what it says of an image that doesn't exist depends on the rest of the URL"""
  def do_GET(self):
    self.server.asked.append(self.path)
    _, _, _, identifier, *rest = self.path.split("/")
    folder = urllib.parse.unquote(identifier).split("/")[0]
    if self.command not in ("GET", "HEAD"):
      status, body = 405, "405 Method Not Allowed"
    elif not rest:
      status, body = 303, ""
    elif folder in ("gone", "broken", "busy", "forbidden"):
      status = {"gone": 404, "broken": 501, "busy": 503, "forbidden": 403}[folder]
      body = f"{status}: the image server's message"
    else:
      status, body = 200, "IMAGE"
    self.send_response(status)
    self.send_header("X-Powered-By", "Cantaloupe/5.0.8")
    self.send_header("Content-Type", "text/plain;charset=utf-8")
    self.send_header("Content-Length", str(len(body)))
    if status == 303:
      self.send_header("Location", f"{self.path}/info.json")
    self.end_headers()
    if self.command != "HEAD":
      self.wfile.write(body.encode())

  do_HEAD = do_POST = do_PUT = do_GET

  def log_message(self, *args):
    pass


CONFIG = """
daemon off;
pid {tmp}/nginx.pid;
error_log {tmp}/error.log;
{user}
events {{}}
http {{
  include mime.types;
  access_log off;
  client_body_temp_path {tmp}/client;
  proxy_temp_path {tmp}/proxy;
  fastcgi_temp_path {tmp}/fastcgi;
  uwsgi_temp_path {tmp}/uwsgi;
  scgi_temp_path {tmp}/scgi;
  map $host $qaboard_sandbox_html {{ default on; }}
  map $qaboard_on_files_host $qaboard_frame_html {{ default on; 1 off; }}
  include {names};
  include conf.d/qaboard-files-host.conf;
  include conf.d/qaboard-client.conf;
  include conf.d/qaboard-errors.conf;
  include {files};
  include conf.d/qaboard-forwarded.conf;
  include conf.d/qaboard-limits.conf;
  include conf.d/qaboard-request-id.conf;
  include conf.d/qaboard-robots.conf;
  upstream backend {{ server 127.0.0.1:{backend}; }}
  server {{
    listen 127.0.0.1:{port};
    location ^~ /s/ {{
      alias {storage}/;
      include snippets/qaboard-files.conf;
      include snippets/qaboard-files-auth.conf;
    }}
    include snippets/qaboard-files-server.conf;
    include {errors};
    # as in conf.d/qaboard.conf: the server snippet's other checks need it
    location ~ "^/api/v1/output/(?:[0-9]+|[a-z2-7]{{16}})/files/" {{
      client_max_body_size 4m;
      include snippets/qaboard-uploads-auth.conf;
      include uwsgi_params;
      uwsgi_pass backend;
    }}
    # as in conf.d/qaboard.conf (tests/test_nginx_snippets.py compares them)
    location /iiif/ {{
      include cors;
      include snippets/qaboard-iiif-auth.conf;
      include snippets/qaboard-images-limits.conf;
      proxy_pass http://127.0.0.1:{images};
    }}
    location /api/ {{
      return 200 "API";
    }}
    location / {{
      # as in conf.d/qaboard.conf: every page is index.html
      root {tmp}/builds;
      try_files $uri /index.html =503;
      include snippets/qaboard-app-headers.conf;
    }}
  }}
}}
"""


@unittest.skipUnless(shutil.which("nginx"), "needs nginx")
class TestFilesCheckInNginx(unittest.TestCase):
  # QABOARD_FILES_URL, QABOARD_URL: as files-host.sh reads them
  files_host_env = {}

  @classmethod
  def setUpClass(cls):
    cls.tmp = Path(tempfile.mkdtemp())
    storage = cls.tmp / "storage"
    (cls.tmp / "builds").mkdir()
    (cls.tmp / "builds" / "index.html").write_text("APP")
    (storage / "public").mkdir(parents=True)
    (storage / "public" / "page.html").write_text("<p>PAGE</p>")
    (storage / "public" / "f").write_text("PUBLIC")
    for name in ("a b?.txt", "100%.txt", "é.txt"):
      (storage / "public" / name).write_text(f"NAMED {name}")
    for folder, text in (("private", "SECRET"), ("hidden", "HIDDEN"), ("s/private", "DECOY"), ("public/%2e%2e", "PERCENT")):
      (storage / folder).mkdir(parents=True)
      (storage / folder / "f").write_text(text)
    # the configuration's relative paths are from its folder: the repository's files, and ours
    conf = cls.tmp / "conf"
    conf.mkdir()
    for name in ("snippets", "conf.d", "errors", "cors", "mime.types", "uwsgi_params"):
      (conf / name).symlink_to(NGINX / name)
    cls.backend = FakeBackend()
    threading.Thread(target=cls.backend.serve_forever, daemon=True).start()
    cls.images = FakeImageServer()
    threading.Thread(target=cls.images.serve_forever, daemon=True).start()
    cls.port = free_port()
    (conf / "generated" / "conf.d").mkdir(parents=True)
    subprocess.run(["sh", str(NGINX / "files-host.sh"), str(conf / "generated")], check=True,
                   env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **cls.files_host_env})
    # nginx's errors and the maintenance page: with absolute paths, here in our folder
    (conf / "generated" / "errors.conf").write_text((NGINX / "snippets" / "qaboard-errors.conf").read_text()
                                                    .replace("/etc/nginx/", f"{conf}/").replace("/etc/qaboard/", f"{cls.tmp}/"))
    (cls.tmp / "maintenance").mkdir()
    # the image checks' cache is ours: other tests' nginx, or the last run's, must not answer for this one
    files = (NGINX / "conf.d" / "qaboard-files.conf").read_text()
    assert "uwsgi_cache_path /tmp/qaboard-iiif-auth " in files
    (conf / "generated" / "files.conf").write_text(files.replace("/tmp/qaboard-iiif-auth ", f"{cls.tmp}/iiif-auth "))
    (conf / "nginx.conf").write_text(CONFIG.format(tmp=cls.tmp, errors=conf / "generated" / "errors.conf", storage=storage, port=cls.port, backend=cls.backend.server_address[1],
                                                   images=cls.images.server_address[1], files=conf / "generated" / "files.conf",
                                                   names=conf / "generated" / "conf.d" / "qaboard-files-host-names.conf",
                                                   user="user root;" if os.geteuid() == 0 else ""))
    cls.nginx = subprocess.Popen(["nginx", "-c", str(conf / "nginx.conf"), "-p", str(cls.tmp)], stderr=subprocess.PIPE)
    for _ in range(100):
      try:
        socket.create_connection(("127.0.0.1", cls.port), timeout=1).close()
        break
      except OSError:
        if cls.nginx.poll() is not None:
          raise RuntimeError(f"nginx didn't start: {cls.nginx.stderr.read().decode()}")
        time.sleep(0.05)

  @classmethod
  def tearDownClass(cls):
    cls.nginx.terminate()
    cls.nginx.wait()
    for server in (cls.backend, cls.images):
      server.shutdown()
      server.server_close()
    shutil.rmtree(cls.tmp, ignore_errors=True)

  def get(self, path: str, headers=None, host="localhost", full=False, method="GET"):
    """(status, body) for the URL sent as it is: no client normalizes it. full: (status, body, {header: value})"""
    with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
      lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", "Connection: close", *(f"{k}: {v}" for k, v in (headers or {}).items())]
      connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
      response = b""
      while chunk := connection.recv(65536):
        response += chunk
    head, _, body = response.partition(b"\r\n\r\n")
    status = int(head.split(b" ")[1])
    found = dict(line.decode().split(": ", 1) for line in head.split(b"\r\n")[1:] if b": " in line)
    if b"transfer-encoding: chunked" in head.lower():
      decoded = b""
      while body:
        size, _, rest = body.partition(b"\r\n")
        size = int(size, 16)
        if not size:
          break
        decoded, body = decoded + rest[:size], rest[size + 2:]
      body = decoded
    if full:
      return status, body.decode(errors="replace"), {name.lower(): value for name, value in found.items()}
    return status, body.decode(errors="replace")

  def test_the_check_is_asked_about_the_file_nginx_serves(self):
    self.assertEqual(self.get("/s/public/f"), (200, "PUBLIC"))
    for url in ("/s/private/f", "/s/public/../private/f", "/s/public/%2e%2e/private/f", "/s/%2e%2e/s/private/f", "/s/../s/private/f",
                "//s/private/f", "/s//private/f", "/s/private%2ff", "/s%2fprivate/f", "/s/./private/f", "/x/../s/private/f",
                "/s/public/x;/../../private/f", "/s/private/f?x=1", "/s/%2fprivate/f"):
      self.backend.checked.clear()
      status, body = self.get(url)
      self.assertNotIn("SECRET", body, url)
      self.assertNotEqual(status, 200, url)
      self.assertEqual(self.backend.checked, ["/s/private/f"], url)
    # decoded once, by nginx: '%252e' is a folder named '%2e'
    self.backend.checked.clear()
    self.assertEqual(self.get("/s/public/%252e%252e/f"), (200, "PERCENT"))
    self.assertEqual(self.backend.checked, ["/s/public/%2e%2e/f"])

  def test_hidden_projects_files_are_answered_like_missing_ones(self):
    """projects.hide_from_outsiders: the backend's X-QABoard-Hidden refusal, answered like a file that doesn't exist"""
    def same(url):
      status, body = self.get(url, {"Accept": "application/json"})
      return status, body.replace("hidden", "<name>").replace("absent", "<name>")
    for url in ("/s/{}/f", "/s/{}/", "/s/{}/a/b.png?download"):
      hidden, absent = same(url.format("hidden")), same(url.format("absent"))
      self.assertEqual(hidden[0], 404, url)
      self.assertEqual(hidden, absent, url)
      self.assertNotIn("HIDDEN", hidden[1])
    # other refusals still get the file browser's page (/builds/files.html, not here), which asks the backend why
    self.backend.asked.clear()
    self.get("/s/private/f")
    self.assertEqual(self.backend.asked, ["/api/v1/files/authorize"])
    self.assertIn('"/builds/files.html" failed', (self.tmp / "error.log").read_text())

  def put(self, size):
    """(status, JSON) for a file of `size` bytes sent to a run"""
    request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/v1/output/1/files/a.bin", data=b"x" * size, method="PUT",
                                     headers={"Content-Type": "application/octet-stream", "Accept": "application/json"})
    try:
      with urllib.request.urlopen(request, timeout=10) as r:
        return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
      content = e.read()
      return e.code, json.loads(content) if content.startswith(b"{") else None

  def test_files_of_any_size_reach_the_backend(self):
    self.backend.received.clear()
    sizes = (0, 1024**2, 1024**2 + 1, 3 * 1024**2)  # 1 MB: nginx's default limit
    for size in sizes:
      self.assertEqual(self.put(size), (200, {"path": "a.bin", "size": size, "checked": "1"}))
    self.assertEqual(self.backend.received, list(sizes))
    # over the location's own limit
    self.assertEqual(self.put(5 * 1024**2)[0], 413)

  def test_a_file_that_doesnt_reach_the_backend_is_never_said_to_be_saved(self):
    """The check failed: the client gets why, or an error to try again on, even when the backend says yes once asked again"""
    self.backend.received.clear()
    for checks, expected in (([401, 401], (401, {"reason": "check 401"})), ([503, 503], (503, {"reason": "check 503"})),
                             ([500, 204], (503, {"reason": "check 503"})), ([403, 204], (503, {"reason": "check 503"}))):
      self.backend.upload_checks[:] = checks
      self.assertEqual(self.put(10), expected, checks)
      self.assertEqual(self.backend.upload_checks, [], checks)
    self.assertEqual(self.backend.received, [])

  def test_big_files_sent_while_the_server_is_away_are_tried_again(self):
    """A 502 or 503 that says to try again, not a 413: `qa` doesn't send a file that is too large again"""
    self.backend.killed = True
    self.addCleanup(setattr, self.backend, "killed", False)
    status, answer = self.put(3 * 1024**2)
    self.assertEqual((status, answer["reason"]), (502, "unavailable"))
    maintenance = self.tmp / "maintenance" / "on"
    maintenance.touch()
    self.addCleanup(maintenance.unlink)
    (self.tmp / "maintenance" / "message.json").write_text('"Back at noon"')
    status, answer = self.put(3 * 1024**2)
    self.assertEqual((status, answer["reason"], answer["message"]), (503, "maintenance", "Back at noon"))

  def test_hidden_projects_images_are_answered_like_missing_ones(self):
    """projects.hide_from_outsiders: status, body and headers, whatever is asked of the image, first and from the cache"""
    self.images.asked.clear()
    for method in ("GET", "HEAD", "POST", "PUT"):
      for rest in ("/info.json", "/full/max/0/default.jpg", "", "/", "/bad/max/0/default.jpg", "/info.json?x=1"):
        answers = []
        for name in ("hidden", "absent"):
          for _ in range(2):
            status, body, headers = self.get(f"/iiif/2/{name}%2Fa.png{rest}", method=method, full=True)
            headers.pop("date")
            answers.append((status, body, headers))
        self.assertEqual(answers, [answers[0]] * 4, (method, rest))
        status, body, headers = answers[0]
        self.assertEqual(status, 404, (method, rest))
        self.assertEqual((headers["content-type"], headers["access-control-allow-origin"], headers["cache-control"]), ("application/json", "*", "no-cache"))
        if method != "HEAD":
          self.assertEqual(json.loads(body)["reason"], "not-found")
    self.assertEqual(self.images.asked, [])

  def test_hidden_images_are_kept_hidden_by_the_checks_cache(self):
    self.backend.checked.clear()
    answers = [self.get(f"/iiif/2/hidden%2Fcached.png/{tile},0,512,512/max/0/default.jpg") for tile in (0, 512, 1024)]
    self.assertEqual(len(self.backend.checked), 1)
    self.assertEqual([status for status, _ in answers], [404] * 3)
    self.assertEqual(len(set(answers)), 1)

  def test_other_answers_about_images_are_passed_on(self):
    self.assertEqual(self.get("/iiif/2/public%2Fa.png/info.json"), (200, "IMAGE"))
    # without projects.hide_from_outsiders: signed out, not a member. nginx's own pages
    for name, expected in (("signed-out", 401), ("private", 403)):
      status, body, headers = self.get(f"/iiif/2/{name}%2Fa.png/info.json", full=True)
      self.assertEqual((status, headers["content-type"], headers["access-control-allow-origin"]), (expected, "text/html", "*"), name)
      self.assertIn(f"<title>{expected} ", body)
    # the image server's errors keep their messages, its 404 too
    for name, expected in (("gone", 404), ("broken", 501), ("busy", 503), ("forbidden", 403)):
      self.assertEqual(self.get(f"/iiif/2/{name}%2Fa.png/info.json"), (expected, f"{expected}: the image server's message"), name)

  def test_search_engines_dont_list_the_administration_pages(self):
    """conf.d/qaboard-robots.conf. webapp/src/__tests__/robots.test.js checks each page's URL"""
    for url in ("/admin/users", "/storage", "/settings?x=1", "/login?next=%2Fkitefin%2Fcommit%2F1%3Fa%3Db", "/kitefin/access", "/team/project/admin/storage"):
      self.assertEqual(self.get(url, full=True)[2].get("x-robots-tag"), "noindex", url)
    for url in ("/", "/login", "/projects", "/kitefin", "/kitefin/commits/main"):
      status, body, headers = self.get(url, full=True)
      self.assertEqual((status, body), (200, "APP"), url)
      self.assertNotIn("x-robots-tag", headers, url)
      self.assertEqual(headers["x-frame-options"], "SAMEORIGIN", url)

  def test_search_engines_list_a_page_once(self):
    """Its filters, views... are in the query: the canonical URL is without it"""
    def canonical(url, **headers):
      return self.get(url, headers, host="qa.test:5151", full=True)[2].get("link")
    commit = "/kitefin/fleet%20a/commit/b3d76ed"
    self.assertEqual(canonical(f"{commit}?filter=a%252Fb.yaml&reference=6d3?x"), f'<http://qa.test:5151{commit}>; rel="canonical"')
    self.assertEqual(canonical("/?q=1"), '<http://qa.test:5151/>; rel="canonical"')
    # behind another proxy: the URL people use
    self.assertEqual(canonical(f"{commit}?a", **{"X-Forwarded-Proto": "https", "X-Forwarded-Host": "qa.example"}), f'<https://qa.example{commit}>; rel="canonical"')
    # already at that URL; pages that aren't listed at all
    for url in (commit, "/", "/login?next=%2Fkitefin", "/kitefin/access?tab=1", "/admin/users?q=a"):
      self.assertIsNone(canonical(url), url)

  def test_who_caches_files(self):
    """What's read with credentials only the browser keeps; the rest caches may keep, asking whether it changed"""
    for url, headers, expected in (("/s/private/f", {"Authorization": "Bearer good"}, "private, no-cache"), ("/s/public/f", {}, "no-cache"),
                                   ("/s/private/f", {"Authorization": "Bearer good", "Range": "bytes=0-1"}, "private, no-cache")):
      status, _, answer = self.get(url, headers, full=True)
      self.assertIn(status, (200, 206), url)
      self.assertEqual(answer.get("cache-control"), expected, (url, headers))
    # requests with a token are answered here, never sent to a files host
    self.assertEqual(self.get("/s/private/f", {"Authorization": "Bearer good", "Sec-Fetch-Dest": "document"}), (200, "SECRET"))

  def test_without_a_files_host_nothing_goes_there(self):
    """QABOARD_FILES_URL unset: files opened in a tab are served here, /_auth doesn't exist, every host is the app's"""
    self.backend.asked.clear()
    self.backend.params.clear()
    self.assertEqual(self.get("/s/public/f", {"Sec-Fetch-Dest": "document"}), (200, "PUBLIC"))
    self.assertEqual(self.get("/_auth?token=t&next=/s/public/f")[0], 404)
    self.assertEqual(self.get("/api/v1/user/me/", host=files_host(LABELS["public"])), (200, "API"))
    status, _, headers = self.get("/s/public/page.html", {"Sec-Fetch-Dest": "iframe"}, host=files_host(LABELS["public"]), full=True)
    self.assertEqual(status, 200)
    self.assertNotIn("cross-origin-resource-policy", headers)
    self.assertNotIn("set-cookie", headers)
    self.assertEqual(self.backend.asked, ["/api/v1/files/authorize"] * 2)
    self.assertNotIn("QABOARD_FILES_HOST", self.backend.params[-1])


class TestFilesHostInNginx(TestFilesCheckInNginx):
  """Users' files on hosts of their own, <label>.files.test, for the app at app.test (snippets/qaboard-files-host.conf)"""
  files_host_env = {"QABOARD_FILES_URL": FILES_URL, "QABOARD_URL": APP_URL}

  def test_without_a_files_host_nothing_goes_there(self):
    pass

  def files(self, path, project="public", **headers):
    return self.get(path, headers, host=files_host(LABELS[project]), full=True)

  def test_files_opened_in_a_tab_go_to_their_host(self):
    """The backend's /api/v1/files/open says where, after the same checks. Not what pages fetch, nor frames"""
    self.backend.asked.clear()
    status, _, headers = self.get("/s/private/f?page=2", {"Sec-Fetch-Dest": "document", "Cookie": "session=x"}, full=True)
    self.assertEqual((status, headers["location"]), (302, f"http://{files_host(LABELS['private'])}/_auth?token=t&next=%2Fs%2Fprivate%2Ff%3Fpage%3D2"))
    self.assertEqual(self.backend.asked, ["/api/v1/files/open"])
    self.assertEqual(self.backend.params[-1]["QABOARD_ORIGINAL_PATH"], b"/s/private/f")
    self.assertNotIn("QABOARD_FILES_HOST", self.backend.params[-1])
    self.assertEqual(self.get("/s/public/f", {"Sec-Fetch-Dest": "document"}, full=True)[2]["location"], f"http://{files_host(LABELS['public'])}/s/public/f")
    # without Sec-Fetch-Dest: pages' types and PDFs
    self.assertEqual(self.get("/s/public/report.html", full=True)[0], 302)
    # signed out: the file browser's page says to sign in (/builds/files.html, not here)
    self.assertEqual(self.get("/s/private/f", {"Sec-Fetch-Dest": "document"})[0], 404)
    self.assertIn('"/builds/files.html" failed', (self.tmp / "error.log").read_text())
    # what pages fetch, frames (the files hosts' cookie isn't sent there), images, downloads, scripts with a token,
    # folders, other files without Sec-Fetch-Dest: here
    for url, headers in (("/s/public/f", {"Sec-Fetch-Dest": "empty"}), ("/s/public/f", {"Sec-Fetch-Dest": "image"}),
                         ("/s/public/f", {"Sec-Fetch-Dest": "iframe"}), ("/s/public/f", {"Sec-Fetch-Dest": "embed"}),
                         ("/s/public/f?download", {"Sec-Fetch-Dest": "document"}), ("/s/public/f", {"Sec-Fetch-Dest": "document", "Authorization": "Bearer x"}),
                         ("/s/public/f?token=x", {"Sec-Fetch-Dest": "document"}), ("/s/public/f", {})):
      self.assertEqual(self.get(url, headers), (200, "PUBLIC"), (url, headers))
    self.assertNotEqual(self.get("/s/public/", {"Sec-Fetch-Dest": "document", "Accept": "application/json"})[0], 302)

  def test_the_app_doesnt_sign_in_files_hosts(self):
    self.backend.asked.clear()
    self.assertEqual(self.get("/_auth?token=t&next=/s/private/f")[0], 404)
    self.assertEqual(self.backend.asked, [])

  def test_signing_in_on_the_files_host(self):
    """/_auth sets the host's cookie and goes to the file: the token doesn't stay in the address bar"""
    self.backend.params.clear()
    status, _, headers = self.files("/_auth?token=t&next=%2Fs%2Fprivate%2Fa%2520b.txt%3Fx%3D1", "private")
    self.assertEqual((status, headers["location"]), (302, "/s/private/a%20b.txt?x=1"))
    self.assertTrue(headers["set-cookie"].startswith(f"qaboard-files=bob-{LABELS['private']}"))
    sign_in = self.backend.params[-1]
    self.assertEqual((sign_in["PATH_INFO"], sign_in["QABOARD_FILES_HOST"]), (b"/api/v1/files/host-auth", LABELS["private"].encode()))
    self.assertEqual(self.files("/_auth?token=bad&next=/s/private/f", "private")[0], 403)

  def test_private_files_need_the_hosts_cookie(self):
    self.backend.params.clear()
    cookie = f"session=x; qaboard-files=bob-{LABELS['private']}"
    status, body, headers = self.files("/s/private/f", "private", Cookie=cookie, Authorization="Bearer x")
    self.assertEqual((status, body), (200, "SECRET"))
    # in an origin of their own, not for search engines nor referers, nor other projects' pages; not renewed yet
    self.assertEqual(headers["x-robots-tag"], "noindex, nofollow")
    self.assertEqual(headers["referrer-policy"], "no-referrer")
    self.assertEqual(headers["cross-origin-resource-policy"], "same-origin")
    self.assertNotIn("set-cookie", headers)
    check = self.backend.params[-1]
    self.assertEqual((check["QABOARD_FILES_HOST"], check["QABOARD_ORIGINAL_PATH"]), (LABELS["private"].encode(), b"/s/private/f"))
    # pages run as they are, never the file page, without a sandbox: their origin is their project's
    html = self.files("/s/public/page.html", **{"Sec-Fetch-Dest": "document"})
    self.assertEqual(html[:2], (200, "<p>PAGE</p>"))
    self.assertNotIn("content-security-policy", html[2])
    # renewed while it's used, also with a Range
    for headers in ({}, {"Range": "bytes=0-1"}):
      status, _, answer = self.files("/s/private/f", "private", Cookie=f"qaboard-files=bob-{LABELS['private']}-old", **headers)
      self.assertIn(status, (200, 206))
      self.assertTrue(answer["set-cookie"].startswith(f"qaboard-files=bob-{LABELS['private']}"), headers)

  def test_signing_out_ends_the_files_hosts_cookies(self):
    """Signed out of QA-Board (the app session the cookie was made in is revoked): back to the app, which asks to sign in"""
    cookie = f"qaboard-files=bob-{LABELS['private']}"
    self.assertEqual(self.files("/s/private/f", "private", Cookie=cookie)[:2], (200, "SECRET"))
    self.backend.signed_out = True
    try:
      status, body, headers = self.files("/s/private/f", "private", Cookie=cookie)
      self.assertEqual((status, headers.get("location")), (302, APP_URL + "/s/private/f"))
      self.assertNotIn("SECRET", body)
    finally:
      self.backend.signed_out = False

  def test_who_caches_files_on_their_host(self):
    """Read with the host's cookie: only the browser keeps it. Public files: no-cache"""
    status, _, headers = self.files("/s/private/f", "private", Cookie=f"qaboard-files=bob-{LABELS['private']}")
    self.assertEqual((status, headers["cache-control"]), (200, "private, no-cache"))
    status, _, headers = self.files("/s/public/f")
    self.assertEqual((status, headers["cache-control"]), (200, "no-cache"))

  def test_a_page_never_reads_another_projects_files(self):
    """
    A page on one project's host opens (window.open) or loads another project's file: its host sends it to the app,
    which sends it to that project's host, never back to the page's, even with the app's session (SameSite=Lax, sent
    with top-level navigations)
    """
    other = f"qaboard-files=bob-{LABELS['other']}; qaboard-files=bob-{LABELS['private']}"
    for url in ("/s/private/f", "/s/public/f", "/s/other/../private/f"):
      status, body, headers = self.files(url, "other", Cookie=other)
      self.assertEqual((status, headers.get("location")), (302, APP_URL + url), url)
      self.assertNotIn("SECRET", body)
    status, _, headers = self.get("/s/private/f", {"Sec-Fetch-Dest": "document", "Cookie": "session=x"}, full=True)
    self.assertEqual(status, 302)
    self.assertTrue(headers["location"].startswith(f"http://{files_host(LABELS['private'])}/_auth?"), headers["location"])
    # its sign-in sets the cookie of the private project's host, which the other's pages never get
    self.assertNotIn(LABELS["other"], headers["location"])

  def test_any_file_name_on_the_files_host(self):
    """Names keep their spaces, `?`, `%` and UTF-8"""
    for url, name in (("/s/public/a%20b%3F.txt", "a b?.txt"), ("/s/public/100%25.txt", "100%.txt"), ("/s/public/%C3%A9.txt", "é.txt")):
      self.assertEqual(self.files(url)[:2], (200, f"NAMED {name}"), url)

  def test_files_without_the_cookie_go_to_the_app(self):
    """No cookie, or another host's: the same file on the app's host, which signs in and sends it to its host"""
    for url, project, expected in (("/s/private/f?download", "private", "/s/private/f?download"), ("/s/hidden/a%20b.txt", "hidden", "/s/hidden/a%20b.txt"),
                                   ("/s/private/folder/", "private", "/s/private/folder/"), ("/s/public/", "public", "/s/public/")):
      status, body, headers = self.files(url, project, Cookie=f"qaboard-files=bob-{LABELS['other']}")
      self.assertEqual((status, headers.get("location")), (302, APP_URL + expected), url)
      self.assertNotIn("SECRET", body)
    # public files need no cookie
    self.assertEqual(self.files("/s/public/f")[:2], (200, "PUBLIC"))

  def test_the_files_host_serves_only_files(self):
    for host in (files_host(LABELS["public"]), files_host(LABELS["private"])):
      for url in ("/api/v1/user/me/", "/", "/login", "/iiif/2/x/info.json", "/s/../api/v1/user/me/", "/__qaboard/files-auth", "/flower/", "/_auth/x"):
        status, body, _ = self.get(url, host=host, full=True)
        self.assertEqual(status, 404, (host, url))
        self.assertNotIn("API", body, url)
        self.assertNotIn("APP", body, url)
    # the base's name, and names that aren't a project's label, serve nothing
    for host in ("files.test", "x.files.test", "AAAAAAAAAAAAAAAA1.files.test", f"x.{files_host(LABELS['public'])}"):
      self.assertEqual(self.get("/s/public/f", host=host)[0], 404, host)
