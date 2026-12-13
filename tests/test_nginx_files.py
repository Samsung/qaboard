"""
nginx's check of who reads the files under /s/ (services/nginx/snippets/qaboard-files-auth.conf), with the real nginx
and the repository's snippets, in front of a fake backend that answers like backend/api/files.py:
- the check is asked about the file nginx serves, however the URL names it (encoded `..`, `//`, double encoding...)
- with projects.hide_from_outsiders, a private project's file is answered like a file that doesn't exist
- users' files on hosts of their own (QABOARD_FILES_URL, snippets/qaboard-files-host.conf), one per project: the app's
  host sends files opened in a tab to their project's host, which signs the user in with a cookie of its own, and
  sends who has none, and the files of other projects, to the app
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
    self.server.asked.append(route)
    self.server.params.append(params)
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
    location ~ "^/api/v1/output/(?:[0-9]+|[a-z2-7]{{16}})/files/" {{
      include snippets/qaboard-uploads-auth.conf;
      include uwsgi_params;
      uwsgi_pass backend;
    }}
    location /api/ {{
      return 200 "API";
    }}
    location / {{
      return 200 "APP";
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
    cls.port = free_port()
    (conf / "generated" / "conf.d").mkdir(parents=True)
    subprocess.run(["sh", str(NGINX / "files-host.sh"), str(conf / "generated")], check=True,
                   env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **cls.files_host_env})
    (conf / "nginx.conf").write_text(CONFIG.format(tmp=cls.tmp, storage=storage, port=cls.port, backend=cls.backend.server_address[1],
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
    cls.backend.shutdown()
    cls.backend.server_close()
    shutil.rmtree(cls.tmp, ignore_errors=True)

  def get(self, path: str, headers=None, host="localhost", full=False):
    """(status, body) for the URL sent as it is: no client normalizes it. full: (status, body, {header: value})"""
    with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
      lines = [f"GET {path} HTTP/1.1", f"Host: {host}", "Connection: close", *(f"{k}: {v}" for k, v in (headers or {}).items())]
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
