"""
Which git repository the server reads for a project, with its own tokens (git_utils.named_after): the one it's named
after. What clients say of it decides nothing.
"""
import sys

import pytest

from .conftest import new_token, bearer
from .test_projects import commit, policy, project_row, ORIGIN

GITLAB = 'https://gitlab.example.com'


@pytest.fixture(autouse=True)
def git_host(monkeypatch):
  from backend.git_hosts import git_hosts, GitHosts
  from backend.git_hosts.gitlab import GitLabHost
  host = GitLabHost(url=GITLAB, token='server-token')
  monkeypatch.setattr(git_hosts, 'current', lambda: GitHosts([host], host))


@pytest.fixture
def opened(monkeypatch):
  """The repositories the server opens"""
  paths = []
  monkeypatch.setattr(sys.modules['backend.models.Project'].repos, 'get', lambda path, **kwargs: paths.append(path))
  return paths


def push(repo_path):
  from backend.database import db_session
  from backend.models.Project import update_project
  update_project({"ref": "refs/heads/main", "checkout_sha": "e" * 40, "project": {
    "path_with_namespace": repo_path, "host": GITLAB, "hosting_type": "gitlab", "web_url": f"{GITLAB}/{repo_path}", "default_branch": "main",
  }}, db_session)


def refused_ci(project_id, repo_path, monkeypatch):
  from backend.api import integrations
  monkeypatch.setattr(integrations, 'can', lambda permission, project_id: True)
  with pytest.raises(integrations.IntegrationError, match=f"The repository of {project_id} is {project_id}"):
    integrations.gitlab_project({"project": project_id, "project_id": repo_path}, 'runs.act')


def test_the_repository_that_results_name(client, logged_in, opened, monkeypatch):
  policy(monkeypatch, 'anywhere', 'anyone')
  headers = bearer(new_token(logged_in('mallory'))["token"])
  body = commit('mallory/x')
  body["project_root"] = 'acme/secret'
  body["qaboard_config"]["project"]["url"] = f"{GITLAB}/acme/secret.git"
  assert client.post('/api/v1/commit/', json=body, headers=headers).status_code == 200
  project = project_row('mallory/x')
  assert project.id_git == 'mallory/x' and 'path_with_namespace' not in (project.data.get('git') or {})
  project.repo
  assert opened == ['mallory/x']
  refused_ci('mallory/x', 'acme/secret', monkeypatch)
  # its push events don't reach the project either
  push('acme/secret')
  assert 'web_url' not in (project_row('mallory/x').data.get('git') or {})


def test_the_repository_given_when_creating_the_project(logged_in, opened, monkeypatch):
  policy(monkeypatch, 'anywhere', 'anyone')
  response = logged_in('mallory').post('/api/v1/projects', json={"project": "mallory/x", "repository": {"git_host": GITLAB, "repo_path": "acme/secret"}}, headers=ORIGIN)
  assert response.status_code == 201
  push('acme/secret')
  project = project_row('mallory/x')
  project.repo
  assert opened[-1] == 'mallory/x' and 'web_url' not in (project.data.get('git') or {})
  assert project_row('acme/secret').data['git']['web_url'] == f"{GITLAB}/acme/secret"


def test_projects_that_already_name_another_repository(opened, monkeypatch):
  """What older versions saved"""
  from backend.database import db_session
  from backend.models import Project
  db_session.add(Project(id='mallory/x', data={"git": {"path_with_namespace": "acme/secret", "web_url": f"{GITLAB}/acme/secret"}}))
  db_session.commit()
  project = project_row('mallory/x')
  project.repo
  assert opened == ['mallory/x'] and project.id_git == 'mallory/x' and project.id_relative == ''
  refused_ci('mallory/x', 'acme/secret', monkeypatch)


def test_sub_projects_are_in_their_parents_repository(client, logged_in, opened, monkeypatch):
  policy(monkeypatch, 'anywhere', 'anyone')
  headers = bearer(new_token(logged_in('alice'))["token"])
  for project_id, root, relative in (('acme/isp/libs/raw', 'acme/isp', 'libs/raw'), ('group/team/isp/raw', 'group/team/isp', 'raw')):
    body = commit(project_id)
    body["project_root"] = root
    assert client.post('/api/v1/commit/', json=body, headers=headers).status_code == 200
    project = project_row(project_id)
    project.repo
    assert (opened[-1], project.id_git, project.id_relative) == (root, root, relative)


def test_pushes_that_remove_the_metrics_file(client, logged_in, monkeypatch, tmp_path):
  """The project's metrics are those its reference branch declares now: they used to stay forever"""
  import git
  repo = git.Repo.init(tmp_path, initial_branch='main')
  repo.git.config('user.name', 'ci')
  repo.git.config('user.email', 'ci@example.com')
  module = sys.modules['backend.models.Project']
  monkeypatch.setattr(module.repos, 'get', lambda path, **kwargs: repo)
  monkeypatch.setattr(module, 'git_pull', lambda repo: None)
  policy(monkeypatch, projects_create='anywhere')

  def push_files(**files):
    from backend.database import db_session
    for name in ('qaboard.yaml', 'metrics.yaml'):
      (tmp_path / name).unlink(missing_ok=True)
    for name, content in files.items():
      (tmp_path / f'{name}.yaml').write_text(content)
    repo.git.add('--all')
    repo.git.commit('-m', 'x')
    module.update_project({"ref": "refs/heads/main", "checkout_sha": repo.head.commit.hexsha, "project": {
      "path_with_namespace": "camera/isp", "host": GITLAB, "hosting_type": "gitlab", "web_url": f"{GITLAB}/camera/isp", "default_branch": "main",
    }}, db_session)
    db_session.remove()
    return project_row("camera/isp").data["qatools_metrics"]
  config = "project: {name: camera/isp, reference_branch: main}\n"
  assert push_files(qaboard=config + "outputs: {metrics: metrics.yaml}\n", metrics="main_metrics: [psnr]\n") == {"main_metrics": ["psnr"]}
  assert push_files(qaboard=config) == {}


@pytest.mark.parametrize('folder', ['', 'code/'])
@pytest.mark.parametrize('root', [False, True])
def test_pushes_read_the_metrics_file_where_qa_does(client, logged_in, monkeypatch, tmp_path, folder, root):
  """
  `outputs.metrics` is relative to the folder of the top qaboard.yaml, also for the sub-projects that inherit it, wherever
  that file is in the repository. `root: true` ignores the qaboard.yaml above it (find_configs, qaboard/config.py)
  """
  import git
  repo = git.Repo.init(tmp_path, initial_branch='main')
  repo.git.config('user.name', 'ci')
  repo.git.config('user.email', 'ci@example.com')
  module = sys.modules['backend.models.Project']
  monkeypatch.setattr(module.repos, 'get', lambda path, **kwargs: repo)
  monkeypatch.setattr(module, 'git_pull', lambda repo: None)
  policy(monkeypatch, projects_create='anywhere')
  top = tmp_path / folder
  files = {
    'qaboard.yaml': "project: {name: camera/isp, reference_branch: main}\noutputs: {metrics: ./qa/metrics.yaml}\n",
    'qa/metrics.yaml': "main_metrics: [top]\n",
    'denoise/qaboard.yaml': "",
    'sharpen/qaboard.yaml': "root: true\noutputs: {metrics: metrics.yaml}\nproject: {reference_branch: main}\n" if root else "outputs: {metrics: sharpen/metrics.yaml}\n",
    'sharpen/metrics.yaml': "main_metrics: [sharpen]\n",
  }
  for name, content in files.items():
    (top / name).parent.mkdir(parents=True, exist_ok=True)
    (top / name).write_text(content)
  repo.git.add('--all')
  repo.git.commit('-m', 'x')
  # what `qa` reads
  from qaboard.config import find_configs
  for name in ('', 'denoise', 'sharpen'):
    configs = find_configs(top / name)
    metrics = next(config['outputs']['metrics'] for config, _ in reversed(configs) if (config.get('outputs') or {}).get('metrics'))
    assert (configs[0][1].parent / metrics).exists()

  from backend.database import db_session
  module.update_project({"ref": "refs/heads/main", "checkout_sha": repo.head.commit.hexsha, "project": {
    "path_with_namespace": "camera/isp", "host": GITLAB, "hosting_type": "gitlab", "web_url": f"{GITLAB}/camera/isp", "default_branch": "main",
  }}, db_session)
  db_session.remove()
  project = f"camera/isp/{folder}".rstrip('/')
  assert project_row(project).data["qatools_metrics"] == {"main_metrics": ["top"]}
  assert project_row(f"{project}/denoise").data["qatools_metrics"] == {"main_metrics": ["top"]}
  sharpen = project_row(f"{project}/sharpen").data
  assert sharpen["qatools_metrics"] == {"main_metrics": ["sharpen"]}
  assert sharpen["qatools_config"]["outputs"]["metrics"] == files['sharpen/qaboard.yaml'].split('metrics: ')[1].split('}')[0]
