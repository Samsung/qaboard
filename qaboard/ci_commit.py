"""
The commit, branch and tag a CI job runs on, from its environment variables: `commit_of_ci` (used by config.py).

- **The commit is one that stays in the repository.** Jobs of pull requests often run on a temporary merge commit: we
  give the pull request's last commit, whose results people look for.
- **The branch is the one the commit comes from**, not the one a pull request targets: else its results would be the
  reference branch's. From a fork, it's `owner:branch`, like GitHub writes it (git refuses `:` in names, so it can't
  be a branch of the repository): a fork's `main` isn't ours.
- **No branch rather than a wrong one**: '' when the job doesn't say.
- In jobs of tags, the tag is also the branch: the server finds commits by their branch only.

`GIT_COMMIT` and `GIT_BRANCH` are Jenkins', and what people set in CIs we don't know: they win over other CIs' variables.
Only the standard library.
"""
import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, NamedTuple

Environ = Mapping[str, str]


class CiCommit(NamedTuple):
  commit: str | None = None
  # '': the job says there is no branch, or one that means nothing. None: it doesn't say
  branch: str | None = None
  tag: str | None = None


def first(environ: Environ, *names: str) -> str | None:
  """The first variable that isn't empty: many CIs always define theirs"""
  return next((environ[name] for name in names if environ.get(name)), None)


def short_ref(ref: str | None) -> str | None:
  """refs/heads/feature/x => feature/x. '' for refs that are neither branches nor tags, like refs/pull/3/merge"""
  if not ref or not ref.startswith('refs/'):
    return ref
  for prefix in ('refs/heads/', 'refs/tags/'):
    if ref.startswith(prefix):
      return ref[len(prefix):]
  return ''


def branch_of_fork(branch: str | None, source: str | None, target: str | None) -> str | None:
  """`owner:branch` when a pull request comes from another repository (`source` and `target`: owner/repo)"""
  if not branch or not source or not target or source.lower() == target.lower():
    return branch
  return f"{source.rsplit('/', 1)[0]}:{branch}"


def _gitlab(environ: Environ) -> CiCommit:
  # merged results pipelines and merge trains run on a temporary merge. Only these have this variable
  commit = first(environ, 'CI_MERGE_REQUEST_SOURCE_BRANCH_SHA', 'CI_COMMIT_SHA')
  tag = first(environ, 'CI_COMMIT_TAG')
  branch = branch_of_fork(first(environ, 'CI_COMMIT_REF_NAME'), environ.get('CI_MERGE_REQUEST_SOURCE_PROJECT_PATH'), environ.get('CI_MERGE_REQUEST_PROJECT_PATH'))
  return CiCommit(commit, tag or branch, tag)


def _github(environ: Environ) -> CiCommit:
  tag = first(environ, 'GITHUB_REF_NAME') if environ.get('GITHUB_REF_TYPE') == 'tag' else None
  # '' for refs/pull/3/merge, whose GITHUB_REF_NAME is 3/merge
  branch = short_ref(environ['GITHUB_REF']) if environ.get('GITHUB_REF') else first(environ, 'GITHUB_REF_NAME')
  if branch and branch.startswith('gh-readonly-queue/'):
    # a merge queue's temporary branch. If it passes, this very commit goes to the target branch
    branch = ''
  commit = first(environ, 'GITHUB_SHA')
  if environ.get('GITHUB_EVENT_NAME', '').startswith('pull_request'):
    pull_request = _github_pull_request(environ)
    head, base = _dict(pull_request.get('head')), _dict(pull_request.get('base'))
    commit = head.get('sha') or commit
    source = _dict(head.get('repo')).get('full_name')
    if head and base and not source:
      # the fork was deleted
      source = f"{_dict(head.get('user')).get('login') or 'fork'}/"
    branch = branch_of_fork(first(environ, 'GITHUB_HEAD_REF') or branch, source, _dict(base.get('repo')).get('full_name'))
  return CiCommit(commit, branch, tag)


def _github_pull_request(environ: Environ) -> dict[str, Any]:
  try:
    with open(environ['GITHUB_EVENT_PATH'], encoding='utf-8') as f:
      return _dict(_dict(json.load(f)).get('pull_request'))
  except (KeyError, OSError, ValueError):
    return {}


def _dict(value: Any) -> dict[str, Any]:
  return value if isinstance(value, dict) else {}


def _azure(environ: Environ) -> CiCommit:
  # https://learn.microsoft.com/en-us/azure/devops/pipelines/build/variables
  ref = environ.get('BUILD_SOURCEBRANCH')
  tag = short_ref(ref) if ref and ref.startswith('refs/tags/') else None
  commit = first(environ, 'SYSTEM_PULLREQUEST_SOURCECOMMITID', 'BUILD_SOURCEVERSION')
  branch = short_ref(first(environ, 'SYSTEM_PULLREQUEST_SOURCEBRANCH')) or short_ref(ref)
  if branch and environ.get('SYSTEM_PULLREQUEST_ISFORK', '').lower() == 'true':
    owner = re.search(r'([^/:]+)/[^/]+/?$', environ.get('SYSTEM_PULLREQUEST_SOURCEREPOSITORYURI', ''))
    branch = f"{owner[1] if owner else 'fork'}:{branch}"
  return CiCommit(commit, branch, tag)


def _buildkite(environ: Environ) -> CiCommit:
  # `HEAD` in builds started by hand, until the agent checked the commit out. For forks, BUILDKITE_BRANCH is owner:branch
  commit = first(environ, 'BUILDKITE_COMMIT')
  tag = first(environ, 'BUILDKITE_TAG')
  return CiCommit(commit if commit != 'HEAD' else None, tag or first(environ, 'BUILDKITE_BRANCH'), tag)


def _circleci(environ: Environ) -> CiCommit:
  tag = first(environ, 'CIRCLE_TAG')
  return CiCommit(first(environ, 'CIRCLE_SHA1'), first(environ, 'CIRCLE_BRANCH') or tag, tag)


def _bitbucket(environ: Environ) -> CiCommit:
  tag = first(environ, 'BITBUCKET_TAG')
  return CiCommit(first(environ, 'BITBUCKET_COMMIT'), first(environ, 'BITBUCKET_BRANCH') or tag, tag)


def _travis(environ: Environ) -> CiCommit:
  # in pull requests, TRAVIS_BRANCH is the target's, and TRAVIS_COMMIT a temporary merge
  tag = first(environ, 'TRAVIS_TAG')
  commit = first(environ, 'TRAVIS_PULL_REQUEST_SHA', 'TRAVIS_COMMIT')
  if environ.get('TRAVIS_PULL_REQUEST', 'false') != 'false':
    return CiCommit(commit, branch_of_fork(environ.get('TRAVIS_PULL_REQUEST_BRANCH', ''), environ.get('TRAVIS_PULL_REQUEST_SLUG'), environ.get('TRAVIS_REPO_SLUG')), tag)
  return CiCommit(commit, first(environ, 'TRAVIS_BRANCH') or tag, tag)


def _git_plugin(environ: Environ, remotes: Callable[[], Iterable[str]]) -> CiCommit:
  """Jenkins, and what people set themselves in other CIs"""
  tag = first(environ, 'GIT_TAG_NAME')
  if environ.get('CHANGE_ID') and environ.get('CHANGE_BRANCH'):
    # Jenkins multibranch pipelines: GIT_BRANCH is PR-12. CHANGE_FORK: the owner, or owner/repo
    fork = environ.get('CHANGE_FORK')
    branch: str | None = f"{fork.split('/')[0]}:{environ['CHANGE_BRANCH']}" if fork else environ['CHANGE_BRANCH']
  else:
    branch = short_ref(first(environ, 'GIT_BRANCH', 'gitlabBranch'))
    if branch == 'detached':
      branch = ''
    # <remote>/<branch>
    remote, slash, name = (branch or '').partition('/')
    if slash and (remote == 'origin' or remote in remotes()):
      branch = name
  return CiCommit(first(environ, 'GIT_COMMIT'), branch or tag or branch, tag)


# by the variable that says we're in this CI
PROVIDERS: tuple[tuple[str, Callable[[Environ], CiCommit]], ...] = (
  ('GITHUB_ACTIONS', _github),
  ('TF_BUILD', _azure),
  ('BUILDKITE', _buildkite),
  ('CIRCLECI', _circleci),
  ('BITBUCKET_BUILD_NUMBER', _bitbucket),
  ('TRAVIS', _travis),
)


def commit_of_ci(environ: Environ, remotes: Callable[[], Iterable[str]] = lambda: ()) -> CiCommit:
  """
  What the CI job says of its commit. `remotes`: the names of the clone's git remotes, read only if it's needed.
  What several CIs say is completed in order: a job can set GIT_COMMIT only.
  """
  # Some set a CI's variables without the one that says which CI it is, e.g. in a container: all are read
  detected = [read(environ) for variable, read in PROVIDERS if environ.get(variable)]
  others = [read(environ) for variable, read in PROVIDERS if not environ.get(variable)]
  sources = [_gitlab(environ), _git_plugin(environ, remotes), *detected, *others]
  if environ.get('GITHUB_EVENT_NAME', '').startswith('pull_request') and _github_pull_request(environ):
    # the pull request's last commit, also for jobs that export GIT_COMMIT=$GITHUB_SHA
    sources.insert(0, _github(environ))
  return CiCommit(
    commit=next((s.commit for s in sources if s.commit), None),
    branch=next((s.branch for s in sources if s.branch is not None), None),
    tag=next((s.tag for s in sources if s.tag), None),
  )
