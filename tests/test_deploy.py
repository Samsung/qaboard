"""
deployments/deploy.py's images: which are pulled, and which are removed so that the disk doesn't fill up. With a fake
`docker`: CI's docker job runs real deploys.
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

root_dir = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('deploy', root_dir / 'deployments' / 'deploy.py')
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)

REPO = 'registry:4567/group/qaboard'


class TestImages(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.env_file = Path(folder.name) / 'site' / 'staging.env'
    self.env_file.parent.mkdir()
    self.env_file.write_text('COMPOSE_PROJECT_NAME=qaboard_test\n')
    self.state_path = self.env_file.parent / '.deploy-state.qaboard_test.json'
    self.images = set()  # on this host
    self.registry = set()

  def deployment(self, version):
    deployment = deploy.Deployment(str(self.env_file), version=version)
    config = {'services': {
      'backend': {'build': {'context': '.'}, 'image': f'{REPO}:backend-{version}'},
      'mcp': {'image': f'{REPO}:backend-{version}'},
      'frontend': {'build': {'context': '.'}, 'image': f'{REPO}:frontend-{version}'},
      'db': {'image': 'postgres:12'},
    }}
    self.pulled = []

    def compose(command, *services, **_):
      self.assertEqual(command, 'pull')
      self.pulled += services
      self.images |= {config['services'][s]['image'] for s in services} & self.registry

    def docker(command, *args, **_):
      if command == 'image':
        return '\n'.join(sorted(image.rpartition(':')[2] for image in self.images if image.startswith(f'{args[1]}:')))
      self.assertEqual(command, 'rmi')
      self.images.remove(args[0])

    for name, fake in {'config': lambda: config, 'compose': compose, 'docker': docker,
                       'image_exists': lambda image: image in self.images}.items():
      setattr(deployment, name, fake)
    return deployment

  def push(self, *versions):
    self.registry |= {f'{REPO}:{service}-{version}' for service in ('backend', 'frontend') for version in versions}

  def test_pull(self):
    self.push('v1')
    self.deployment('v1').pull()
    self.assertEqual(self.pulled, ['backend', 'mcp', 'frontend'])  # not postgres
    self.assertEqual(self.images, self.registry)
    self.assertEqual(json.loads(self.state_path.read_text())['fetched'], ['v1'])
    # they're here: `up` doesn't download them again
    self.deployment('v1').pull()
    self.assertEqual(self.pulled, [])
    self.assertEqual(json.loads(self.state_path.read_text())['fetched'], ['v1'])

  def test_missing_images_stop_the_deploy(self):
    self.push('v1')
    self.registry.remove(f'{REPO}:frontend-v1')
    with self.assertRaises(SystemExit), mock.patch('sys.stderr') as stderr:
      self.deployment('v1').pull()
    self.assertIn('frontend-v1', ''.join(call.args[0] for call in stderr.write.call_args_list))
    # what was downloaded is removed later
    self.assertEqual(json.loads(self.state_path.read_text())['fetched'], ['v1'])

  def test_cleanup(self):
    fetched = ['v1', 'v2', 'never1', 'v3', 'v4', 'never2', 'v5', 'next']
    self.push(*fetched)
    for version in fetched:
      self.deployment(version).pull()
    self.images |= {f'{REPO}:backend-byhand', 'other:backend-v1'}
    state = json.loads(self.state_path.read_text())
    state['history'] = [{'version': v} for v in ('v1', 'v2', 'v3', 'v4', 'v5')]
    self.state_path.write_text(json.dumps(state))

    deployment = self.deployment('v5')
    config = deployment.config()
    deployment.cleanup_images(config, deployment.our_services(config))
    # The last 3 deployed, the next one that waits for its deploy, and what we know nothing about
    self.assertEqual({i for i in self.images if i.startswith(f'{REPO}:')},
                     {f'{REPO}:{s}-{v}' for s in ('backend', 'frontend') for v in ('v3', 'v4', 'v5', 'next')} | {f'{REPO}:backend-byhand'})
    self.assertIn('other:backend-v1', self.images)

  def test_pull_during_a_deploy_is_remembered(self):
    self.push('v1', 'v2')
    first = self.deployment('v1')
    first.pull()
    self.deployment('v2').pull()
    self.assertEqual(json.loads(self.state_path.read_text())['fetched'], ['v1', 'v2'])
    first.record_fetched()  # it read the state before v2 came
    self.assertEqual(json.loads(self.state_path.read_text())['fetched'], ['v2', 'v1'])


if __name__ == '__main__':
  unittest.main()
