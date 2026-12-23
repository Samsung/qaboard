"""
nginx verifies the certificates of projects' buckets (/__qaboard/object in services/nginx/snippets/qaboard-files-server.conf),
with the CAs services/nginx/bucket-cas.sh writes for it: the system's and QABOARD_BUCKET_CA_FILE's. With the real nginx,
in front of a fake backend that sends it to a TLS server whose certificate a private CA signed:
- with the system's CAs only, the file isn't read (502), and the server gets no request
- with that CA in QABOARD_BUCKET_CA_FILE, it is, for the host the URL was signed for, and no other
- without bucket-cas.sh (the repository's snippet), no bucket is read
Skipped without nginx or openssl (CI's python job has both).
"""
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .test_nginx_files import CONFIG, NGINX, FakeBackend, FakeBackendHandler, free_port

HOST = "bucket.example.com"


def openssl(*args, cwd):
  subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


def make_ca(folder: Path, name: str):
  openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
          "-keyout", f"{name}.key", "-out", f"{name}.pem", "-subj", f"/CN=QA-Board tests {name}",
          "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=folder)


class Bucket(BaseHTTPRequestHandler):
  def do_GET(self):
    self.server.asked.append((self.path, self.headers.get("Host"), self.headers.get("Cookie")))
    body = b"BUCKET-BYTES"
    self.send_response(200)
    self.send_header("Content-Length", str(len(body)))
    for name, value in self.server.headers.items():
      self.send_header(name, value)
    self.end_headers()
    self.wfile.write(body)

  def log_message(self, *args):
    pass


class ObjectBackendHandler(FakeBackendHandler):
  """Like api/files.py object_location: the file is in a bucket, at a URL signed for `server.object_host`"""
  def answer(self, params) -> bytes:
    if params["PATH_INFO"].decode() != "/api/v1/files/object":
      return super().answer(params)
    self.server.asked.append("/api/v1/files/object")
    url = f"https://127.0.0.1:{self.server.bucket_port}/bucket/runs/f?X-Amz-Signature=abc"
    return (b"HTTP/1.1 200 OK\r\nX-Accel-Redirect: /__qaboard/object\r\n"
            + f"X-QABoard-Object-URL: {url}\r\nX-QABoard-Object-Host: {self.server.object_host}\r\n\r\n".encode())


@unittest.skipUnless(shutil.which("nginx") and shutil.which("openssl"), "needs nginx and openssl")
class TestBucketsCertificatesInNginx(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.tmp = Path(tempfile.mkdtemp(prefix="qaboard-bucket-tls-"))
    # a private CA that signs the bucket's certificate, and another as the system's (it signs nothing here)
    make_ca(cls.tmp, "private")
    make_ca(cls.tmp, "system")
    (cls.tmp / "san.cnf").write_text(f"subjectAltName=DNS:{HOST}\n")
    openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", "bucket.key",
            "-out", "bucket.csr", "-subj", f"/CN={HOST}", cwd=cls.tmp)
    openssl("x509", "-req", "-in", "bucket.csr", "-CA", "private.pem", "-CAkey", "private.key", "-CAcreateserial",
            "-days", "2", "-extfile", "san.cnf", "-out", "bucket.pem", cwd=cls.tmp)

    cls.bucket = ThreadingHTTPServer(("127.0.0.1", 0), Bucket)
    cls.bucket.daemon_threads = True
    cls.bucket.asked, cls.server_names, cls.bucket.headers = [], [], {}
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cls.tmp / "bucket.pem", cls.tmp / "bucket.key")
    context.sni_callback = lambda sock, name, ctx: cls.server_names.append(name)
    cls.bucket.socket = context.wrap_socket(cls.bucket.socket, server_side=True)
    threading.Thread(target=cls.bucket.serve_forever, daemon=True).start()

    cls.backend = FakeBackend()
    cls.backend.RequestHandlerClass = ObjectBackendHandler
    cls.backend.bucket_port = cls.bucket.server_address[1]
    threading.Thread(target=cls.backend.serve_forever, daemon=True).start()
    cls.storage = cls.tmp / "storage"
    (cls.storage / "public").mkdir(parents=True)

  @classmethod
  def tearDownClass(cls):
    for server in (cls.bucket, cls.backend):
      server.shutdown()
      server.server_close()
    shutil.rmtree(cls.tmp, ignore_errors=True)

  def start_nginx(self, name: str, ca_file=None, bucket_cas=True):
    """nginx with the repository's configuration, after bucket-cas.sh (or not) as configure.sh runs it"""
    tmp = self.tmp / name
    conf = tmp / "conf"
    snippets = conf / "snippets"
    snippets.mkdir(parents=True)
    for snippet in (NGINX / "snippets").iterdir():
      (snippets / snippet.name).symlink_to(snippet)
    for other in ("conf.d", "errors", "cors", "mime.types", "uwsgi_params"):
      (conf / other).symlink_to(NGINX / other)
    if bucket_cas:
      env = {**os.environ, "QABOARD_BUCKET_CA_FILE": str(ca_file or "")}
      subprocess.run(["sh", str(NGINX / "bucket-cas.sh"), str(conf), str(self.tmp / "system.pem")], env=env, check=True, capture_output=True)
      self.assertFalse((snippets / "qaboard-bucket-tls.conf").is_symlink())
    port = free_port()
    # without hosts for users' files (QABOARD_FILES_URL unset: the repository's file)
    (conf / "nginx.conf").write_text(CONFIG.format(tmp=tmp, errors=NGINX / "snippets" / "qaboard-errors.conf", storage=self.storage, port=port, backend=self.backend.server_address[1],
                                                   names=NGINX / "conf.d" / "qaboard-files-host-names.conf",
                                                   # no image server: these tests don't ask for images
                                                   files=NGINX / "conf.d" / "qaboard-files.conf", images=1,
                                                   user="user root;" if os.geteuid() == 0 else ""))
    nginx = subprocess.Popen(["nginx", "-c", str(conf / "nginx.conf"), "-p", str(tmp)], stderr=subprocess.PIPE)
    self.addCleanup(nginx.wait)
    self.addCleanup(nginx.terminate)
    for _ in range(100):
      try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return port, tmp
      except OSError:
        if nginx.poll() is not None:
          raise RuntimeError(f"nginx didn't start: {nginx.stderr.read().decode()}")
        time.sleep(0.05)
    raise RuntimeError("nginx didn't start")

  def get(self, port: int, object_host: str):
    self.backend.object_host = object_host
    self.bucket.asked.clear()
    self.server_names.clear()
    with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
      connection.sendall(b"GET /s/public/f HTTP/1.1\r\nHost: localhost\r\nCookie: session=secret\r\nConnection: close\r\n\r\n")
      response = b""
      while chunk := connection.recv(65536):
        response += chunk
    head, _, body = response.partition(b"\r\n\r\n")
    self.headers = [tuple(line.split(": ", 1)) for line in head.decode().split("\r\n")[1:] if ": " in line]
    return int(head.split(b" ")[1]), body.decode(errors="replace")

  def test_a_certificate_no_ca_trusted_signed_is_refused(self):
    port, tmp = self.start_nginx("system-only")
    status, body = self.get(port, f"{HOST}:{self.bucket.server_address[1]}")
    self.assertEqual(status, 502)
    self.assertIn("bucket_refused", body)
    self.assertNotIn("BUCKET-BYTES", body)
    # the handshake failed: nothing was asked, the signed URL wasn't sent
    self.assertEqual(self.bucket.asked, [])
    self.assertIn("upstream SSL certificate verify error", (tmp / "error.log").read_text())

  def test_the_ca_of_qaboard_bucket_ca_file_is_trusted_for_the_signed_host_only(self):
    port, tmp = self.start_nginx("private-ca", ca_file=self.tmp / "private.pem")
    bucket_port = self.bucket.server_address[1]
    self.assertEqual(self.get(port, f"{HOST}:{bucket_port}"), (200, "BUCKET-BYTES"))
    # the URL's address, the host it was signed for in Host and SNI (without the port), none of the user's cookies
    self.assertEqual(self.bucket.asked, [("/bucket/runs/f?X-Amz-Signature=abc", f"{HOST}:{bucket_port}", None)])
    self.assertEqual(self.server_names, [HOST])
    # a certificate of the CA, for another host than the one signed
    status, body = self.get(port, f"other.example.com:{bucket_port}")
    self.assertEqual(status, 502)
    self.assertNotIn("BUCKET-BYTES", body)
    self.assertEqual(self.bucket.asked, [])

  def test_headers_browsers_act_on_do_not_come_from_the_bucket(self):
    port, _ = self.start_nginx("headers", ca_file=self.tmp / "private.pem")
    steering = ("NEL", "Report-To", "Reporting-Endpoints", "Strict-Transport-Security", "Alt-Svc", "Service-Worker-Allowed",
                "Clear-Site-Data", "Set-Cookie", "Content-Security-Policy", "Content-Security-Policy-Report-Only", "Permissions-Policy",
                "Refresh", "Link", "SourceMap", "WWW-Authenticate", "Access-Control-Allow-Origin", "Access-Control-Allow-Credentials",
                "Cross-Origin-Resource-Policy", "Speculation-Rules", "Cache-Control", "Expires", "Vary", "X-Accel-Redirect")
    self.bucket.headers = {**{name: "from-the-bucket" for name in steering}, "ETag": '"v1"', "Content-Encoding": "identity"}
    self.addCleanup(setattr, self.bucket, "headers", {})
    self.assertEqual(self.get(port, f"{HOST}:{self.bucket.server_address[1]}"), (200, "BUCKET-BYTES"))
    self.assertEqual([name for name, value in self.headers if "from-the-bucket" in value], [])
    # what describes the file does
    names = {name.lower() for name, _ in self.headers}
    self.assertLessEqual({"etag", "content-encoding", "content-length"}, names)

  def test_without_bucket_cas_no_bucket_is_read(self):
    """The repository's snippet, for servers that don't run configure.sh: never unverified"""
    port, _ = self.start_nginx("no-configure", bucket_cas=False)
    self.assertTrue((self.tmp / "no-configure" / "conf" / "snippets" / "qaboard-bucket-tls.conf").is_symlink())
    status, body = self.get(port, f"{HOST}:{self.bucket.server_address[1]}")
    self.assertEqual(status, 502)
    self.assertNotIn("BUCKET-BYTES", body)
    self.assertEqual(self.bucket.asked, [])
    self.assertEqual(self.server_names, [])


if __name__ == "__main__":
  unittest.main()
