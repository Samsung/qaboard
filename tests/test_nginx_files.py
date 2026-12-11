"""
nginx's check of who reads the files under /s/ (services/nginx/snippets/qaboard-files-auth.conf), with the real nginx
and the repository's snippets, in front of a fake backend that answers like backend/api/files.py:
- the check is asked about the file nginx serves, however the URL names it (encoded `..`, `//`, double encoding...)
- with projects.hide_from_outsiders, a private project's file is answered like a file that doesn't exist
Skipped without nginx (CI's python job installs it).
"""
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
import urllib.request
from pathlib import Path

NGINX = Path(__file__).parent.parent / "services" / "nginx"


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
    self.checked, self.asked = [], []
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
    self.server.asked.append(route)
    if route == "/api/v1/files/authorize":
      self.server.checked.append(original)
      if path is None:
        return b"HTTP/1.1 403 Forbidden\r\n\r\n"
      if path.startswith("/private"):
        return b"HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\n\r\n{}"
      if path.startswith("/hidden"):
        return b"HTTP/1.1 403 Forbidden\r\nX-QABoard-Hidden: 1\r\n\r\n"
      return b"HTTP/1.1 204 No Content\r\n\r\n"
    # files nginx doesn't find (api/files.py object_location), folder listings (list_files): who can't see the
    # project's files gets what files that don't exist get
    if route == "/api/v1/files/object" or route.startswith("/s/"):
      if route.startswith("/s/"):
        path = os.path.normpath(route[2:])
      body = json.dumps({"error": f"{path} doesn't exist (yet, or anymore).", "reason": "not-found"}).encode()
      return b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\n\r\n" + body
    return b"HTTP/1.1 500 Internal Server Error\r\n\r\n"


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
  map $host $qaboard_frame_html {{ default on; }}
  include conf.d/qaboard-client.conf;
  include conf.d/qaboard-errors.conf;
  include conf.d/qaboard-files.conf;
  include conf.d/qaboard-forwarded.conf;
  include conf.d/qaboard-limits.conf;
  include conf.d/qaboard-request-id.conf;
  upstream backend {{ server 127.0.0.1:{backend}; }}
  server {{
    listen 127.0.0.1:{port};
    location ^~ /s/ {{
      alias {storage}/;
      include snippets/qaboard-files.conf;
      include snippets/qaboard-files-auth.conf;
    }}
    include snippets/qaboard-files-server.conf;
    # as in conf.d/qaboard.conf: the server snippet's other checks need it
    location ~ ^/api/v1/output/[0-9]+/files/ {{
      include snippets/qaboard-uploads-auth.conf;
      include uwsgi_params;
      uwsgi_pass backend;
    }}
  }}
}}
"""


@unittest.skipUnless(shutil.which("nginx"), "needs nginx")
class TestFilesCheckInNginx(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.tmp = Path(tempfile.mkdtemp())
    storage = cls.tmp / "storage"
    for folder, text in (("public", "PUBLIC"), ("private", "SECRET"), ("hidden", "HIDDEN"), ("s/private", "DECOY"), ("public/%2e%2e", "PERCENT")):
      (storage / folder).mkdir(parents=True)
      (storage / folder / "f").write_text(text)
    # the configuration's relative paths are from its folder: the repository's files, and ours
    conf = cls.tmp / "conf"
    conf.mkdir()
    for name in ("snippets", "conf.d", "errors", "cors", "mime.types", "uwsgi_params"):
      (conf / name).symlink_to(NGINX / name)
    cls.backend = FakeBackend()
    threading.Thread(target=cls.backend.serve_forever, daemon=True).start()
    cls.port = free_port()
    (conf / "nginx.conf").write_text(CONFIG.format(tmp=cls.tmp, storage=storage, port=cls.port, backend=cls.backend.server_address[1],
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
    cls.backend.shutdown()
    cls.backend.server_close()
    shutil.rmtree(cls.tmp, ignore_errors=True)

  def get(self, path: str, headers=None):
    """(status, body) for the URL sent as it is: no client normalizes it"""
    with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
      lines = [f"GET {path} HTTP/1.1", "Host: localhost", "Connection: close", *(f"{k}: {v}" for k, v in (headers or {}).items())]
      connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
      response = b""
      while chunk := connection.recv(65536):
        response += chunk
    head, _, body = response.partition(b"\r\n\r\n")
    status = int(head.split(b" ")[1])
    if b"transfer-encoding: chunked" in head.lower():
      decoded = b""
      while body:
        size, _, rest = body.partition(b"\r\n")
        size = int(size, 16)
        if not size:
          break
        decoded, body = decoded + rest[:size], rest[size + 2:]
      body = decoded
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
