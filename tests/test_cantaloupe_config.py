"""
The image server's configuration (services/cantaloupe/): its delegate script reads images in the storage, else asks
the backend for the ones runs keep in their project's bucket, with requests it signs (backend/backend/image_server.py).
A delegate script that doesn't load makes Cantaloupe answer 500 to every image: it is run here with `ruby` (Cantaloupe
runs it with JRuby; skipped without ruby). Here rather than in backend/tests: CI runs those in the backend's image.
"""
import hmac
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).parent.parent
CANTALOUPE = ROOT / "services" / "cantaloupe"
SECRET = "a-secret-for-the-tests-0123456789"


def properties() -> dict:
  values = {}
  for line in (CANTALOUPE / "cantaloupe.properties").read_text().splitlines():
    if line.strip() and not line.lstrip().startswith('#') and '=' in line:
      key, _, value = line.partition('=')
      values[key.strip()] = value.strip()
  return values


def backend_image_server():
  """backend/backend/image_server.py, which imports only the standard library"""
  spec = importlib.util.spec_from_file_location("image_server", ROOT / "backend" / "backend" / "image_server.py")
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return module


# Loads the delegate script, as Cantaloupe does, with the storage in a folder of the test, and asks it about identifiers
HARNESS = """
require 'json'
load ARGV[0]
class CustomDelegate
  def repository
    ENV['TEST_REPOSITORY']
  end
end
answers = JSON.parse(STDIN.read).map do |identifier|
  delegate = CustomDelegate.new
  delegate.context = {'identifier' => identifier}
  {'source' => delegate.source, 'info' => delegate.httpsource_resource_info,
   'authorize' => delegate.pre_authorize && delegate.authorize, 'redactions' => delegate.redactions}
end
puts JSON.generate(answers)
"""


class TestCantaloupeConfig(unittest.TestCase):
  def test_the_delegate_script_chooses_the_source(self):
    values = properties()
    self.assertEqual(values["delegate_script.enabled"], "true")
    self.assertEqual(values["source.delegate"], "true")
    self.assertEqual(values["HttpSource.lookup_strategy"], "ScriptLookupStrategy")
    self.assertEqual(values["FilesystemSource.lookup_strategy"], "BasicLookupStrategy")
    self.assertEqual(values["FilesystemSource.BasicLookupStrategy.path_prefix"], "/repository/")
    self.assertEqual(values["HttpSource.allow_insecure"], "false")
    # the image is copied where the properties say
    self.assertIn(f"COPY --chown=$user:$group delegates.rb {values['delegate_script.pathname']}\n", (CANTALOUPE / "Dockerfile").read_text())
    # the derivative and info caches are keyed by identifier, as for the storage's files
    self.assertEqual(values["cache.server.resolve_first"], "false")

  def test_what_a_request_can_use_is_limited(self):
    values = properties()
    self.assertTrue(0 < int(values["max_pixels"]) <= 400_000_000)
    self.assertGreater(int(values["processor.pdf.max_memory_bytes"]), 0)
    # no page nor API to change the server's configuration
    self.assertEqual((values["endpoint.admin.enabled"], values["endpoint.api.enabled"]), ("false", "false"))

  def test_the_secret_goes_to_the_image_server_and_the_backend_only(self):
    """Compose and the chart give it to both; nginx never has it, and doesn't serve the backend's route for it"""
    compose = (ROOT / "docker-compose.yml").read_text()
    cantaloupe = compose[compose.index("\n  cantaloupe:\n"):]
    cantaloupe = cantaloupe[:cantaloupe.index("\n\n\n")]
    self.assertIn("QABOARD_IMAGE_SERVER_SECRET: ${QABOARD_IMAGE_SERVER_SECRET:-}", cantaloupe)
    self.assertIn("QABOARD_IMAGE_SERVER_BACKEND_URL: http://backend:3001", cantaloupe)
    # the backend reads .env; deploy.py passes it to compose for the line above
    self.assertIn('"QABOARD_IMAGE_SERVER_SECRET"', (ROOT / "deployments" / "deploy.py").read_text())
    chart = ROOT / "charts" / "qaboard"
    self.assertIn("key: QABOARD_IMAGE_SERVER_SECRET, optional: true", (chart / "templates" / "cantaloupe.yaml").read_text())
    self.assertIn("QABOARD_IMAGE_SERVER_SECRET: {{ $imageServerSecret | quote }}", (chart / "templates" / "secret.yaml").read_text())
    # every conf that serves the API: the default and the chart's (the sites' confs moved to the site
    # repositories, checked by their CI)
    confs = [conf for conf in [*(ROOT / "services" / "nginx" / "conf.d").glob("*.conf"), chart / "files" / "qaboard.conf"]
             if re.search(r"location \^~ /api \{", conf.read_text())]
    self.assertLessEqual({"qaboard.conf"}, {conf.name for conf in confs})
    self.assertGreaterEqual(len(confs), 2)
    for conf in confs:
      text = conf.read_text()
      self.assertRegex(text, r"location \^~ /api \{\s*(#[^\n]*\n\s*)*location = /api/v1/files/image-server \{\s*return 404;\s*\}", conf)
    for path in [*(ROOT / "services" / "nginx").rglob("*"), chart / "files" / "qaboard.conf"]:
      if path.is_file():
        self.assertNotIn("IMAGE_SERVER_SECRET", path.read_text(errors="ignore"), path)

  def test_shared_caches_do_not_keep_images(self):
    values = properties()
    self.assertEqual((values["cache.client.public"], values["cache.client.private"], values["cache.client.shared_max_age"]), ("false", "true", ""))

  @unittest.skipUnless(shutil.which("ruby"), "ruby isn't installed")
  def test_the_delegate_script(self):
    image_server = backend_image_server()
    with tempfile.TemporaryDirectory() as tmp:
      repository = Path(tmp) / "repository"
      (repository / "mnt/qaboard/run").mkdir(parents=True)
      (repository / "mnt/qaboard/run/local.png").write_bytes(b"png")
      harness = Path(tmp) / "harness.rb"
      harness.write_text(HARNESS)
      identifiers = ["mnt/qaboard/run/local.png", "mnt/qaboard/run/in bucket é.tiff", "/mnt/qaboard/run/x.tiff",
                     "mnt/qaboard/../etc/passwd", "a\\b", ""]

      def ask(**env):
        result = subprocess.run(["ruby", str(harness), str(CANTALOUPE / "delegates.rb")], input=json.dumps(identifiers),
                                capture_output=True, text=True, timeout=60,
                                env={"PATH": shutil.os.environ.get("PATH", ""), "TEST_REPOSITORY": f"{repository}/", **env})
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(zip(identifiers, json.loads(result.stdout)))

      # without the secret (or one too short): the storage only, as before the script
      for env in ({}, {"QABOARD_IMAGE_SERVER_SECRET": "short"}):
        for identifier, answer in ask(**env).items():
          self.assertEqual((answer["source"], answer["info"]), ("FilesystemSource", None), (env, identifier))

      started = int(time.time())
      answers = ask(QABOARD_IMAGE_SERVER_SECRET=SECRET, QABOARD_IMAGE_SERVER_BACKEND_URL="http://backend.test:3001/")
      self.assertEqual(answers["mnt/qaboard/run/local.png"]["source"], "FilesystemSource")
      for identifier, path in (("mnt/qaboard/run/in bucket é.tiff", "/mnt/qaboard/run/in bucket é.tiff"),
                               ("/mnt/qaboard/run/x.tiff", "/mnt/qaboard/run/x.tiff")):
        answer = answers[identifier]
        self.assertEqual(answer["source"], "HttpSource")
        # the backend's URL, signed: never the secret, which Cantaloupe would log with the answer
        self.assertEqual(set(answer["info"]), {"uri"})
        self.assertNotIn(SECRET, json.dumps(answer))
        url = urlsplit(answer["info"]["uri"])
        self.assertEqual((url.scheme, url.netloc, url.path), ("http", "backend.test:3001", "/api/v1/files/image-server"))
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        self.assertEqual(query["path"], path)
        self.assertTrue(started + 800 <= int(query["expires"]) <= time.time() + 900)
        # the backend computes the same signature
        self.assertTrue(hmac.compare_digest(query["signature"], image_server.signature(SECRET, path, int(query["expires"]))))
      # identifiers the backend refuses too: no request
      for identifier in ("mnt/qaboard/../etc/passwd", "a\\b", ""):
        self.assertEqual((answers[identifier]["source"], answers[identifier]["info"]), ("FilesystemSource", None), identifier)
      # nothing here authorizes or changes images: nginx checked the user
      self.assertTrue(all(answer["authorize"] is True and answer["redactions"] == [] for answer in answers.values()))

  def test_the_backend_checks_the_signature(self):
    image_server = backend_image_server()
    import os
    previous = os.environ.get("QABOARD_IMAGE_SERVER_SECRET")
    try:
      os.environ["QABOARD_IMAGE_SERVER_SECRET"] = SECRET
      query = image_server.sign("/a/b.tiff")
      self.assertTrue(image_server.verify("/a/b.tiff", query["expires"], query["signature"]))
      self.assertFalse(image_server.verify("/a/c.tiff", query["expires"], query["signature"]))
      self.assertFalse(image_server.verify("/a/b.tiff", str(int(query["expires"]) + 1), query["signature"]))
      expired = image_server.sign("/a/b.tiff", now=time.time() - 1000)
      self.assertFalse(image_server.verify("/a/b.tiff", expired["expires"], expired["signature"]))
      self.assertFalse(image_server.verify("/a/b.tiff", None, query["signature"]))
      os.environ["QABOARD_IMAGE_SERVER_SECRET"] = "short"
      self.assertIsNone(image_server.sign("/a/b.tiff"))
      self.assertFalse(image_server.verify("/a/b.tiff", query["expires"], query["signature"]))
    finally:
      if previous is None:
        os.environ.pop("QABOARD_IMAGE_SERVER_SECRET", None)
      else:
        os.environ["QABOARD_IMAGE_SERVER_SECRET"] = previous

  def test_the_signature_is_the_same_on_both_sides(self):
    """delegates.rb signs what image_server.signature computes"""
    script = (CANTALOUPE / "delegates.rb").read_text()
    self.assertIn('OpenSSL::HMAC.hexdigest(\'SHA256\', key, "qaboard-image-server\\n#{expires}\\n#{path}")', script)
    self.assertIn('f"qaboard-image-server\\n{expires}\\n{path}"', (ROOT / "backend" / "backend" / "image_server.py").read_text())
    self.assertEqual(re.search(r"MIN_SECRET_LENGTH = (\d+)", script).group(1),
                     str(backend_image_server().MIN_SECRET_LENGTH))


if __name__ == '__main__':
  unittest.main()
