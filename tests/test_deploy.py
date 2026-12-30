"""
deployments/deploy.py's images: which are pulled, and which are removed so that the disk doesn't fill up; and when it
recreates the proxy. With a fake `docker`: CI's docker job runs real deploys.
"""
import importlib.util
import json
import shutil
import socket
import subprocess
import tempfile
import time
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


class TestProxy(unittest.TestCase):
  """Requests fail while the proxy is recreated: only when it must be"""
  def deployment(self, images):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    env_file = Path(folder.name) / 'staging.env'
    env_file.write_text('COMPOSE_PROJECT_NAME=qaboard_test\n')
    deployment = deploy.Deployment(str(env_file), version='v2')
    deployment.docker = lambda *args, **_: json.dumps(images[args[-1]]) if args[-1] in images else ''
    return deployment

  def test_only_the_copied_configuration_changed(self):
    def image(*layers, **config):
      return {'RootFS': {'Layers': list(layers)}, 'Config': {'Cmd': ['nginx'], 'Env': ['A=1'], **config}}
    deployment = self.deployment({
      'old': image('debian', 'nginx', 'configuration 1'),
      'configuration': image('debian', 'nginx', 'configuration 2', Labels={'version': 'v2'}),
      'nginx': image('debian', 'nginx with a security fix', 'configuration 1'),
      'layer': image('debian', 'nginx', 'configuration 1', 'more'),
      'env': image('debian', 'nginx', 'configuration 1', Env=['A=2']),
    })
    mounted = {'volumes': [{'type': 'bind', 'source': '/qaboard/services/nginx', 'target': '/tmp/etc/nginx'}]}
    self.assertTrue(deployment.same_image('old', 'old', {}))
    self.assertTrue(deployment.same_image('old', 'configuration', mounted))
    for new in ('nginx', 'layer', 'env', 'missing'):
      self.assertFalse(deployment.same_image('old', new, mounted), new)
    # the container reads the image's copy: it needs the new one
    self.assertFalse(deployment.same_image('old', 'configuration', {}))

  def test_the_image_ends_with_the_configuration(self):
    """same_image ignores the last layer"""
    dockerfile = (root_dir / 'services' / 'nginx' / 'Dockerfile').read_text()
    layers = [line for line in dockerfile.splitlines() if line.startswith(('RUN ', 'COPY ', 'ADD ', 'WORKDIR '))]
    self.assertEqual(layers[-1], f'COPY . {deploy.PROXY_CONFIG_DIR}')
    self.assertIn(f':{deploy.PROXY_CONFIG_DIR}\n', (root_dir / 'docker-compose.yml').read_text())

  def switch(self, *codes):
    """What switch_proxy runs in the proxy when its commands exit with those codes"""
    deployment = self.deployment({})
    commands, codes = [], list(codes)

    def compose(*args, **_):
      commands.append(' '.join(args))
      return subprocess.CompletedProcess(args, codes.pop(0) if args[0] == 'exec' else 0)

    deployment.compose = compose
    deployment.containers = lambda *_, **__: ['proxy1']
    deployment.docker = lambda *_, **__: '10.0.0.7 '
    deployment.wait_proxy = lambda: commands.append('wait')
    return deployment.switch_proxy(['proxy'], ['new1', 'new2']), commands

  def test_switch(self):
    server = 'server 10.0.0.7:3000 max_fails=1 fail_timeout=5s;'
    self.assertEqual(self.switch(0), (True, [f'exec -T proxy sh /tmp/etc/nginx/configure.sh --reload {server} {server}']))
    # An invalid configuration: the running one is pointed at the new replicas, no request fails
    switched, commands = self.switch(1, 0)
    self.assertTrue(switched)
    self.assertEqual(len(commands), 2)
    self.assertIn('/etc/nginx/upstreams/backend.conf', commands[1])
    # nginx couldn't reload
    switched, commands = self.switch(2, 0)
    self.assertTrue(switched)
    self.assertEqual(commands[1:3], ['restart proxy', 'wait'])
    self.assertFalse(self.switch(1, 1)[0])


@unittest.skipUnless(shutil.which('nginx'), 'needs nginx')
class TestReload(unittest.TestCase):
  """The end of services/nginx/configure.sh, with nginx: what comes before writes in /etc"""
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.dir = Path(folder.name)
    self.write_config('one')
    script = (root_dir / 'services' / 'nginx' / 'configure.sh').read_text()
    start = script.index('if [ "$1" = "--reload" ]; then')
    script = 'set -e\nstarted=$(date +%s)\n' + script[start:]
    self.script = script.replace('nginx -t -q', f'nginx -t -q -p {self.dir} -c {self.dir}/nginx.conf') \
      .replace('/tmp/nginx.pid', f'{self.dir}/nginx.pid').replace('/etc/nginx', f'{self.dir}/etc')
    nginx = subprocess.Popen(['nginx', '-p', str(self.dir), '-c', f'{self.dir}/nginx.conf', '-g', 'daemon off;'],
                             stderr=subprocess.DEVNULL)
    self.addCleanup(nginx.wait)
    self.addCleanup(nginx.terminate)
    deadline = time.time() + 10
    while self.answer() != 'one':
      self.assertLess(time.time(), deadline, 'nginx did not start')
      time.sleep(0.05)

  def write_config(self, answer):
    (self.dir / 'nginx.conf').write_text(f"""
      worker_processes 2; pid {self.dir}/nginx.pid; error_log {self.dir}/error.log;
      events {{}}
      http {{ access_log off; server {{ listen unix:{self.dir}/socket; return 200 {answer}; }} }}""")

  def answer(self):
    try:
      with socket.socket(socket.AF_UNIX) as s:
        s.connect(f'{self.dir}/socket')
        s.sendall(b'GET / HTTP/1.0\r\n\r\n')
        return b''.join(iter(lambda: s.recv(4096), b'')).decode().rpartition('\r\n\r\n')[2]
    except OSError:
      return None

  def reload(self, *args):
    return subprocess.run(['sh', '-c', self.script, 'configure.sh', '--reload', *args], capture_output=True, text=True, timeout=30)

  def test_waits_for_the_new_workers(self):
    self.write_config('two')
    result = self.reload('server 10.0.0.7:3000;')
    self.assertEqual((result.returncode, 'WARNING' in result.stderr), (0, False), result.stderr)
    # The old workers may still accept a connection until they get the signal to stop
    deadline = time.time() + 5
    while self.answer() != 'two':
      self.assertLess(time.time(), deadline)
      time.sleep(0.05)

  def test_failures(self):
    (self.dir / 'etc.old').mkdir()
    self.write_config('two; nonsense')
    self.assertEqual(self.reload().returncode, 1)
    self.assertEqual(self.answer(), 'one')
    self.write_config('two')
    pid = (self.dir / 'nginx.pid').read_text()
    (self.dir / 'nginx.pid').unlink()
    self.assertEqual(self.reload().returncode, 2)
    (self.dir / 'nginx.pid').write_text(pid)


if __name__ == '__main__':
  unittest.main()
