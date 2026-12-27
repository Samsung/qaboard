"""
Tests for the site's base qaboard.yaml (QABOARD_SITE_CONFIG), that projects' configurations are merged on.
"""
import os
import sys
import json
import tempfile
import unittest
import subprocess
from pathlib import Path

import yaml


def site_config(root):
  return {
    "runners": {"default": "lsf", "lsf": {"queue": "site_queue"}},
    "storage": {"outputs": f"{root}/site/outputs/{{user}}", "artifacts": f"{root}/site/artifacts"},
    "inputs": {"database": {"linux": f"{root}/site/datasets", "windows": "//site/datasets"}},
  }


class TestSiteConfig(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.dir = Path(tmp.name)
    self.site_config = self.dir / 'site.yaml'
    self.site = site_config(self.dir)
    self.site_config.write_text(yaml.safe_dump(self.site))
    self.project = self.dir / 'project'
    self.project.mkdir()

  def config(self, project_config):
    """The configuration of a project, as seen from a new `qa` process."""
    (self.project / 'qaboard.yaml').write_text(yaml.safe_dump(project_config))
    env = {k: v for k, v in os.environ.items() if k not in ('QA_STORAGE', 'QA_DATABASE')}
    out = subprocess.run(
      [sys.executable, '-c', 'import json; from qaboard.config import config; print(json.dumps(config))'],
      cwd=self.project,
      env={**env, 'QABOARD_SITE_CONFIG': str(self.site_config), 'QABOARD_HOST': 'localhost:5151'},
      stdout=subprocess.PIPE,
      encoding='utf-8',
      check=True,
    )
    return json.loads(out.stdout.splitlines()[-1])

  def test_merge(self):
    config = self.config({
      "project": {"name": "group/project", "url": "git@server:group/project"},
      "runners": {"lsf": {"max_memory": 1000}},
    })
    self.assertEqual(config['project']['name'], 'group/project')
    self.assertEqual(config['runners'], {"default": "lsf", "lsf": {"queue": "site_queue", "max_memory": 1000}})
    self.assertEqual(config['storage'], self.site['storage'])
    self.assertEqual(config['inputs']['database'], self.site['inputs']['database'])

  def test_locations_are_replaced(self):
    config = self.config({
      "project": {"name": "group/project", "url": "git@server:group/project"},
      "storage": str(self.dir / "project_storage"),
      "inputs": {"database": {"linux": "/project/datasets"}},
    })
    self.assertEqual(config['storage'], str(self.dir / "project_storage"))
    self.assertEqual(config['inputs']['database'], {"linux": "/project/datasets"})

  def test_how_long_results_are_kept_isnt_a_location(self):
    """`storage: {garbage: ...}` says nothing about where results are saved: they stay in the site's storage"""
    project = {"project": {"name": "group/project", "url": "git@server:group/project"}, "storage": {"garbage": {"after": "1month"}}}
    config = self.config(project)
    self.assertEqual(config['storage'], {**self.site['storage'], "garbage": {"after": "1month"}})
    self.site_config.write_text(yaml.safe_dump({**self.site, "storage": str(self.dir / "site")}))
    config = self.config(project)
    self.assertEqual(config['storage'], {"path": str(self.dir / "site"), "garbage": {"after": "1month"}})
    # a site whose runs send their files, or that doesn't say
    from qaboard.conventions import sends_files
    for storage in ({"storage": "upload"}, {}):
      self.site_config.write_text(yaml.safe_dump({k: v for k, v in self.site.items() if k != 'storage'} | storage))
      config = self.config(project)
      self.assertEqual(config['storage'], {"garbage": {"after": "1month"}})
      self.assertTrue(sends_files(config))

  def where_results_go(self):
    """What a new `qa` process says of the project: whether runs send their files, and else where they save them"""
    env = {k: v for k, v in os.environ.items() if k not in ('QA_STORAGE', 'QA_DATABASE')}
    out = subprocess.run(
      [sys.executable, '-c', 'import json; from qaboard.config import uploads_files, outputs_root; print(json.dumps([uploads_files, str(outputs_root)]))'],
      cwd=self.project,
      env={**env, 'QABOARD_SITE_CONFIG': str(self.site_config), 'QABOARD_HOST': 'localhost:5151', 'QA_USER': 'me'},
      stdout=subprocess.PIPE,
      encoding='utf-8',
      check=True,
    )
    return json.loads(out.stdout.splitlines()[-1])

  def test_init(self):
    out = subprocess.run(
      [sys.executable, '-m', 'qaboard', 'init'],
      cwd=self.project,
      env={**os.environ, 'QABOARD_SITE_CONFIG': str(self.site_config), 'QABOARD_HOST': 'localhost:5151'},
      stdout=subprocess.PIPE,
      stderr=subprocess.STDOUT,
      encoding='utf-8',
    )
    self.assertIn('site defaults', out.stdout)
    config_text = (self.project / 'qaboard.yaml').read_text()
    project_config = yaml.safe_load(config_text)
    # the sample project's values would override the site's
    self.assertNotIn('storage', project_config)
    self.assertNotIn('database', project_config['inputs'])
    # but we show them
    self.assertIn(f'#   outputs: {self.dir}/site/outputs/{{user}}', config_text)
    # projects use the site's storage, and their configuration says so
    self.assertIn("Runs save their files in your site's storage", config_text)
    self.assertNotIn('send them to the QA-Board server', config_text)
    self.assertNotIn('/mnt/qaboard', config_text)
    uploads_files, outputs_root = self.where_results_go()
    self.assertFalse(uploads_files)
    self.assertTrue(outputs_root.startswith(f'{self.dir}/site/outputs'), outputs_root)
    # what isn't defined by the site is kept
    self.assertEqual(project_config['inputs']['batches'], ['qa/batches.yaml'])
    self.assertEqual(project_config['runners']['local'], {'concurrency': -1})


class TestSiteConfigPath(unittest.TestCase):
  def path(self, value):
    from unittest import mock
    from qaboard.site_config import site_qaboard_config_path
    with mock.patch.dict(os.environ, {'QABOARD_SITE_CONFIG': value}):
      return site_qaboard_config_path()

  def test_path(self):
    self.assertEqual(self.path('/site/qaboard.yaml'), Path('/site/qaboard.yaml'))
    self.assertIsNone(self.path(''))

  def test_per_platform(self):
    platform = 'windows' if os.name == 'nt' else 'linux'
    spec = {"linux": "/mnt/site.yaml", "windows": "//server/site.yaml"}
    self.assertEqual(self.path(json.dumps(spec)), Path(spec[platform]))

  def test_invalid_json(self):
    with self.assertRaisesRegex(ValueError, 'JSON'):
      self.path('{"linux": ')

  def test_errors_are_loud_but_not_fatal(self):
    from unittest import mock
    from qaboard.site_config import site_qaboard_config
    for value in ('/does/not/exist.yaml', '{"linux": ', '{"other-platform": "/x"}'):
      with mock.patch.dict(os.environ, {'QABOARD_SITE_CONFIG': value}), mock.patch('qaboard.ui.error') as error:
        self.assertEqual(site_qaboard_config(), {})
      self.assertIn("Could not read the site's base qaboard.yaml", error.call_args[0][0])


class TestSitePackages(unittest.TestCase):
  def test_ignore_site(self):
    """qaboard's tests run with QABOARD_IGNORE_SITE (tests/__init__.py): they don't see the site where they run"""
    from unittest import mock
    from qaboard import site_config
    site = mock.Mock(**{'load.return_value': {'QABOARD_URL': 'https://site'}})
    with mock.patch.object(site_config, 'site_entry_points', return_value=[site]):
      with mock.patch.dict(os.environ, {'QABOARD_IGNORE_SITE': ''}):
        self.assertEqual(site_config._load_site_defaults(), {'QABOARD_URL': 'https://site'})
      with mock.patch.dict(os.environ, {'QABOARD_IGNORE_SITE': '1'}):
        self.assertEqual(site_config._load_site_defaults(), {})


class TestUseSiteDefaults(unittest.TestCase):
  def test_shadowed_keys(self):
    from qaboard.init import shadowed_keys
    sample = {"a": {"b": 1, "c": 2}, "d": {"e": 1}, "l": [1], "storage": {"linux": "/x"}, "n": None}
    self.assertEqual(
      shadowed_keys(sample, {"a": {"b": 0}, "d": {"e": 0}, "l": [2], "storage": {"outputs": "/y"}, "n": {"m": 1}}),
      [("a", "b"), ("d",), ("storage",), ("n",)],
    )

  def test_use_site_defaults(self):
    from qaboard.init import use_site_defaults
    sample = "\n".join([
      "a:",
      "  # comment",
      "  b: 1 # comment",
      "  c: |",
      "    multi",
      "    line",
      "  # trailing comment",
      "d: 2",
    ])
    out = use_site_defaults(sample, {"a": {"c": "site"}})
    self.assertEqual(yaml.safe_load(out), {"a": {"b": 1}, "d": 2})
    self.assertIn("  # c: site\n  # trailing comment\nd: 2", out)

  def test_use_site_defaults_keeps_the_schema_first(self):
    from qaboard.init import use_site_defaults
    sample = (Path(__file__).parent.parent / 'qaboard/sample_project/qaboard.yaml').read_text()
    out = use_site_defaults(sample, {"storage": "/site"})
    self.assertTrue(out.splitlines()[1].startswith("# yaml-language-server: $schema="), out[:300])
    self.assertIn("# This configuration is merged on top of the site defaults", out.splitlines()[2])

  def test_use_site_defaults_storage(self):
    from qaboard.init import use_site_defaults
    sample = (Path(__file__).parent.parent / 'qaboard/sample_project/qaboard.yaml').read_text()
    # a site with a shared storage
    out = use_site_defaults(sample, {"storage": "/site"})
    self.assertTrue(out.endswith("there is nothing to set.\n# Inherited from the site defaults, override if needed:\n# storage: /site\n"), out[-300:])
    # its runs send their files
    out = use_site_defaults(sample, {"storage": "upload"})
    self.assertIn("# storage: upload\n", out)
    self.assertNotIn("site's storage", out)
    # it doesn't say: the sample's explanation is true
    for site in ({"runners": {"default": "lsf"}}, {"storage": {"garbage": {"after": "1month"}}}):
      self.assertIn("send them to the QA-Board server", use_site_defaults(sample, site))


class TestMerge(unittest.TestCase):
  def test_dict_replaces_string(self):
    from qaboard.utils import merge
    self.assertEqual(merge({"storage": {"linux": "/x"}}, {"storage": "/y"}), {"storage": {"linux": "/x"}})
    self.assertEqual(merge({"storage": "/y"}, {"storage": {"linux": "/x"}}), {"storage": "/y"})


class TestRequestsVerify(unittest.TestCase):
  def test_as_requests_verify(self):
    from qaboard.site_config import as_requests_verify
    for value in (None, True, '', 'true', 'True', '1', 'yes', 'on'):
      self.assertIs(as_requests_verify(value), True, value)
    for value in (False, 'false', 'FALSE', '0', 'no', 'off', ' false '):
      self.assertIs(as_requests_verify(value), False, value)
    self.assertEqual(as_requests_verify('/etc/ssl/certs/internal-ca.pem'), '/etc/ssl/certs/internal-ca.pem')

  def test_tls_warnings(self):
    # as urllib3 warns behind a proxy: about the proxy's host, not the server's
    code = '''
import warnings
from urllib3.exceptions import InsecureRequestWarning
import qaboard.api
warnings.warn("Unverified HTTPS request is being made to host 'webproxy'. Adding...", InsecureRequestWarning)
warnings.warn("something else")
'''
    for value, shown in ((None, True), ('true', True), ('false', False)):
      env = {**os.environ, 'QABOARD_API_VERIFY': 'false', 'QABOARD_URL': 'https://qa.test'}
      env.pop('PYTHONWARNINGS', None)
      if value:
        env['QABOARD_TLS_WARNINGS'] = value
      out = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, encoding='utf-8')
      self.assertEqual(out.returncode, 0, out.stderr)
      self.assertEqual('Unverified HTTPS request' in out.stderr, shown, (value, out.stderr))
      self.assertIn('something else', out.stderr)


if __name__ == '__main__':
  unittest.main()
