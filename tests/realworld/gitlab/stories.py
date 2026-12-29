"""
What run.py checks: each story is what a team does, on a GitLab project of its own. `World.check` records what must be true.
"""
import json
import os
import re
import secrets
import subprocess
import time
import urllib.parse
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional, Tuple

import urllib.error
import urllib.request

import lab
from lab import GITLAB, QABOARD, QABOARD_PORT, REPO, STATE, GitLab, QABoard, http, opener, sh, wait_for
from projects import DEVELOPER, GUEST, MAINTAINER, OVER, REPORTER, Admin, Project, new_project, person, quoted, snippet

GATE = '    - qa gate --post-status gitlab --post-comment gitlab\n'
FINE, FASTER = '{"psnr": 0, "slower": 1.0}\n', '{"psnr": 0.2, "slower": 0.99}\n'
SLOW, SLOWER = '{"psnr": 0.2, "slower": 1.2}\n', '{"psnr": 0.2, "slower": 1.3}\n'
# https://docs.gitlab.com/ci/yaml/workflow/#workflowrules-templates, Workflows/MergeRequest-Pipelines
MERGE_REQUEST_PIPELINES = '''
workflow:
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    - if: $CI_COMMIT_TAG
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
'''


class World:
  def __init__(self, root: GitLab, qaboard: QABoard):
    self.root, self.qaboard, self.admin = root, qaboard, Admin()
    self.results: List[Tuple[str, str, bool, str]] = []
    # Maya owns the groups, Dan is a developer, Fay a stranger
    self.maya, self.dan, self.fay = (person(root, name) for name in ('maya', 'dan', 'fay'))
    self.ci_token = self.admin('POST', 'user/tokens', {'name': f'ci-{secrets.token_hex(3)}', 'scopes': ['read', 'ingest']})['token']

  def check(self, story: str, what: str, ok: Any, got: Any = '') -> None:
    self.results.append((story, what, bool(ok), '' if ok else str(got)))
    lab.say(f"{'✓' if ok else '✗'} {story}: {what}" + ('' if ok else f"\n    got: {str(got)[:1500]}"))

  def project(self, name: str, ci: str, visibility: str = 'private', level: int = DEVELOPER, **files) -> Project:
    """A project of ours in a new group, that QA-Board's docs were followed for"""
    group = f'{name}-{secrets.token_hex(2)}'
    self.maya('POST', 'groups', {'name': group, 'path': group, 'visibility': visibility})
    project = new_project(self.maya, group, 'app', ci, files, {'only_allow_merge_if_pipeline_succeeds': True, 'visibility': visibility})
    project('POST', 'members', {'user_id': self.dan.id, 'access_level': DEVELOPER})
    project.variable('QABOARD_TOKEN', self.ci_token)
    project.variable('GITLAB_ACCESS_TOKEN', project.token('qaboard', ['api'], level).token)
    return project

  def qa(self, project: Project, sha: str, *args: str, **env: str) -> subprocess.CompletedProcess:
    """`qa` on this machine, in a clone of the project, with the variables of a CI job that we choose"""
    folder = STATE / 'clones' / f'{project.id}'
    base = {**{k: v for k, v in os.environ.items() if not k.startswith(('CI', 'QA', 'GIT'))}, 'GIT_SSL_CAINFO': str(lab.CA), 'NO_PROXY': 'localhost', 'no_proxy': 'localhost'}
    if not folder.exists():
      folder.parent.mkdir(exist_ok=True)
      # the token goes through the environment, not the command line or the clone's config
      helper = '!f() { echo username=oauth2; echo "password=$RW_TOKEN"; }; f'
      sh('git', '-c', f'credential.helper={helper}', 'clone', '--quiet', f'{GITLAB}/{project.path}.git', folder, env={**base, 'RW_TOKEN': self.maya.token, 'GIT_TERMINAL_PROMPT': '0'})
    sh('git', 'checkout', '--quiet', sha, cwd=folder, env=base)
    return subprocess.run([str(REPO / '.venv' / 'bin' / 'qa'), *args], cwd=folder, capture_output=True, text=True, timeout=180,
                          env={**base, 'QABOARD_URL': QABOARD, 'QABOARD_TOKEN': self.qaboard.token, 'REQUESTS_CA_BUNDLE': str(lab.CA), 'QA_NO_CHECK_FOR_UPDATES': '1', 'QA_NO_ANALYTICS': '1', **env})


def gate_notes(project: Project, iid: int) -> List[dict]:
  return [note for note in project.notes(iid) if note['body'].startswith('<!-- qaboard/gate')]


def status_of(project: Project, sha: str, name: str = 'qaboard/gate') -> Optional[dict]:
  """The commit's last status with this name"""
  return next((s for s in sorted(project.statuses(sha), key=lambda s: -s['id']) if s['name'] == name), None)


def states(project: Project, pipeline: dict) -> Dict[str, str]:
  return {name: job['status'] for name, job in project.jobs(pipeline).items()}


# --- the gate on merge requests -----------------------------------------------------------------------------------------
def gate(world: World) -> None:
  """The docs' pipeline, as it is, with pipelines of branches: a regression, its fix, and the ways around the gate"""
  check = lambda *args: world.check('gate', *args)
  project = world.project('gate', snippet('gitlab-ci-gate.yml'))
  first = project.commit('main', 'First version', project.first_files)
  pipeline = project.pipeline(first)
  gate_job = project.jobs(pipeline)['quality-gate']
  check("the first commit has nothing to compare with: the gate fails, with exit code 2", gate_job['status'] == 'failed' and 'exit code 2' in project.log(gate_job), project.log(gate_job)[-1500:])
  check("a Developer's token can't post statuses on the protected main, and the job says why",
        status_of(project, first) is None and 'Maintainer on a protected branch' in project.log(gate_job), project.log(gate_job)[-1500:])

  # a regression
  slower = project.commit('faster', 'Stronger denoiser', {'settings.json': SLOWER}, start='main', by=world.dan)
  iid = project.merge_request('faster', 'Stronger denoiser', by=world.dan)
  pipeline = project.pipeline(slower)
  check("a regression fails the gate's job, not the runs' one", states(project, pipeline) == {'qaboard': 'success', 'quality-gate': 'failed'}, states(project, pipeline))
  status = status_of(project, slower) or {}
  check("its commit status is failed, in the same pipeline, and says why", (status.get('status'), status.get('pipeline_id')) == ('failed', pipeline['id']) and '30.0% worse' in status['description'], status)
  check("and links to the Metrics diff", str(status.get('target_url')).startswith(f'{QABOARD}/{project.path}/commit/{slower}?reference={first}'), status)
  check("GitLab doesn't merge it", project.mergeable(iid) == 'ci_must_pass' and world.maya.ask('PUT', f'projects/{project.id}/merge_requests/{iid}/merge')[0] == 405, project.mergeable(iid))
  notes = gate_notes(project, iid)
  check("the merge request has one comment, from the token's bot", len(notes) == 1 and 'Quality gate: fail' in notes[0]['body'] and '_bot_' in notes[0]['author']['username'], notes)
  html = world.root('POST', 'markdown', {'text': notes[0]['body'], 'gfm': True, 'project': project.path})['html']
  item = next((line for line in html.splitlines() if 'low' in line and '<li' in line), '')
  check("GitLab renders its table, the folded part and links to the commits", html.count('<table') == 2 and '<details>' in html and 'gfm-commit' in html, html)
  check("a test named @root !1 #1 stays text: nobody is mentioned, nothing linked", item and '<a ' not in item, item)
  shown = notes[0]

  # the next push
  fixed = project.commit('faster', 'As fast as before', {'settings.json': FASTER}, by=world.dan)
  pipeline = project.pipeline(fixed)
  notes = gate_notes(project, iid)
  check("the fix passes, and updates the same comment", pipeline['status'] == 'success' and [n['id'] for n in notes] == [shown['id']] and 'Quality gate: pass' in notes[0]['body'], notes)
  check("GitLab merges it", project.mergeable(iid) == 'mergeable' and project('PUT', f'merge_requests/{iid}/merge', by=world.maya)['state'] == 'merged', project.mergeable(iid))

  # what gets around it. Not one after the other: they don't depend on each other
  ci = snippet('gitlab-ci-gate.yml')
  assert GATE in ci, "website/snippets/ci/gitlab-ci-gate.yml changed: update stories.py"
  without_gate = ci[:ci.index('quality-gate:')].replace('- qa batch ci', '- echo tested')
  def branch(name: str, settings: str, pipeline_file: Optional[str]) -> Tuple[str, int]:
    sha = project.commit(name, name, {'settings.json': settings, '.gitlab-ci.yml': pipeline_file}, start='main', by=world.dan)
    return sha, project.merge_request(name, name, by=world.dan)
  allowed = branch('allowed', SLOWER, ci.replace(GATE, GATE + '  allow_failure: true\n'))
  allowed_quiet = branch('allowed-quiet', SLOWER, ci.replace(GATE, '    - qa gate --post-comment gitlab\n  allow_failure: true\n'))
  code = branch('exit-code', FASTER, ci.replace(GATE, '    - qa gate --reference nothing\n  allow_failure:\n    exit_codes: 2\n'))
  undecided = branch('undecided', FASTER, ci.replace(GATE, GATE.replace('\n', ' --reference nothing --allow-undecidable\n')))
  retried = branch('retried', SLOWER, ci.replace(GATE, GATE.replace('\n', ' --reference $GATE_REFERENCE\n') + '  variables: {GATE_REFERENCE: main}\n'))
  removed = branch('removed', SLOWER, without_gate)
  no_file = branch('no-file', SLOWER, None)
  skipped = (project.commit('skipped', 'Slower [skip ci]', {'settings.json': SLOWER}, start='main', by=world.dan), project.merge_request('skipped', 'skipped', by=world.dan))

  pipeline = project.pipeline(allowed[0], seconds=900)
  check("`allow_failure: true` isn't enough with --post-status: the failed status fails the pipeline", pipeline['status'] == 'failed' and project.mergeable(allowed[1]) == 'ci_must_pass', pipeline['status'])
  pipeline = project.pipeline(allowed_quiet[0], seconds=900)
  check("without --post-status, the job may fail and the comment is there", pipeline['status'] == 'success' and 'Quality gate: fail' in gate_notes(project, allowed_quiet[1])[0]['body'], pipeline['status'])
  pipeline = project.pipeline(code[0], seconds=900)
  check("`allow_failure: exit_codes: 2` lets an undecidable gate through", pipeline['status'] == 'success' and states(project, pipeline)['quality-gate'] == 'failed', states(project, pipeline))
  pipeline = project.pipeline(undecided[0], seconds=900)
  status = status_of(project, undecided[0]) or {}
  check("--allow-undecidable keeps it green, and its status says that nothing was checked", pipeline['status'] == 'success' and status['status'] == 'success' and status['description'].startswith('Undecided'), status)

  pipeline = project.pipeline(retried[0], seconds=900)
  before = project.mergeable(retried[1])
  project.variable('GATE_REFERENCE', 'allowed', masked=False)
  world.dan('POST', f"projects/{project.id}/jobs/{project.jobs(pipeline)['quality-gate']['id']}/retry")
  time.sleep(3)
  pipeline = wait_for("the job done again", lambda: (p := project('GET', f"pipelines/{pipeline['id']}"))['status'] in OVER and p, 300)
  check("the gate's job done again replaces its status: the pipeline passes, GitLab can merge", (before, pipeline['status'], project.mergeable(retried[1])) == ('ci_must_pass', 'success', 'mergeable'), (before, pipeline['status']))

  check("a commit that removes the gate's job can be merged", project.pipeline(removed[0], seconds=900)['status'] == 'success' and project.mergeable(removed[1]) == 'mergeable', project.mergeable(removed[1]))
  check("without a pipeline, GitLab doesn't merge", not project.pipelines(no_file[0]) and project.mergeable(no_file[1]) == 'ci_must_pass', (project.pipelines(no_file[0]), project.mergeable(no_file[1])))
  check("nor when it's skipped", project.pipelines(skipped[0])[0]['status'] == 'skipped' and project.mergeable(skipped[1]) == 'ci_must_pass', project.mergeable(skipped[1]))

  # the pipeline's file, where commits don't reach
  other = world.maya('POST', 'projects', {'name': 'ci', 'path': 'ci', 'namespace_id': world.maya('GET', f"namespaces/{quoted(project.path.split('/')[0])}")['id']})
  other = Project(world.maya, other['path_with_namespace'], other['id'])
  other.commit('main', 'The pipeline', {'app.yml': ci})
  other('POST', 'members', {'user_id': world.dan.id, 'access_level': REPORTER})
  project('PUT', '', {'ci_config_path': f'app.yml@{other.path}'})
  sha = project.commit('removed', 'Again', {'a.md': 'a'}, by=world.dan)
  pipeline = project.pipeline(sha)
  check("...unless the pipeline's file is in another project", states(project, pipeline) == {'qaboard': 'success', 'quality-gate': 'failed'} and project.mergeable(removed[1]) == 'ci_must_pass', states(project, pipeline))


def merge_request_pipelines(world: World) -> None:
  """Pipelines of merge requests, with a test report. And a tag"""
  check = lambda *args: world.check('merge-request-pipelines', *args)
  report = GATE.replace('\n', ' --junit gate.xml --allow-undecidable\n') + '  artifacts:\n    when: always\n    reports:\n      junit: gate.xml\n'
  project = world.project('mr', snippet('gitlab-ci-gate.yml').replace(GATE, report) + MERGE_REQUEST_PIPELINES, level=MAINTAINER)
  first = project.commit('main', 'First version', project.first_files)
  pipeline = project.pipeline(first)
  check("with --allow-undecidable the first commit passes", pipeline['status'] == 'success', pipeline['status'])
  check("a Maintainer's token posts statuses on main", (status_of(project, first) or {}).get('pipeline_id') == pipeline['id'], project.statuses(first))
  slower = project.commit('faster', 'Stronger denoiser', {'settings.json': SLOWER}, start='main', by=world.dan)
  iid = project.merge_request('faster', 'Stronger denoiser', by=world.dan)
  pipeline = project.pipeline(slower, 'merge_request_event')
  check("the pipeline is the merge request's", pipeline['ref'] == f'refs/merge-requests/{iid}/head', pipeline['ref'])
  for name in ('qaboard/gate', 'QA '):
    check(f"the status {name.strip()} is in it, not in a pipeline of its own", (status_of(project, slower, name) or {}).get('pipeline_id') == pipeline['id'] and len(project.pipelines(slower)) == 1, project.statuses(slower))
  check("GitLab doesn't merge, and there's one comment", project.mergeable(iid) == 'ci_must_pass' and len(gate_notes(project, iid)) == 1, project.mergeable(iid))
  tests = project('GET', f"pipelines/{pipeline['id']}/test_report")
  failed = [case for suite in tests['test_suites'] for case in suite['test_cases'] if case['status'] == 'failed']
  check("its tests are the gate's checks, with links to the runs", (tests['total_count'], tests['failed_count']) == (4, 2) and '?batch=default&filter=' in failed[0]['system_output'], tests)
  project('POST', 'repository/tags', {'tag_name': 'v1.0', 'ref': 'main'})
  tagged = wait_for("the tag's pipeline", lambda: [p for p in project.pipelines(first) if p['ref'] == 'v1.0' and p['status'] in OVER], 300)[0]
  check("a tag's pipeline has its own status", tagged['id'] in [s['pipeline_id'] for s in project.statuses(first) if s['name'] == 'qaboard/gate'], project.statuses(first))
  status, commit = world.qaboard.ask('GET', f'api/v1/commit/v1.0?project={quoted(project.path)}')
  check("QA-Board opens the commit by the tag's name", status == 200 and commit['id'] == first, (status, str(commit)[:300]))


def forks(world: World) -> None:
  """A stranger's merge request, from their fork of a public project"""
  check = lambda *args: world.check('forks', *args)
  project = world.project('open', snippet('gitlab-ci-gate.yml') + MERGE_REQUEST_PIPELINES, visibility='public')
  project.pipeline(project.commit('main', 'First version', project.first_files))
  name = f'fork-{secrets.token_hex(2)}'
  made = world.fay('POST', f'projects/{project.id}/fork', {'path': name, 'name': name})
  fork = Project(world.fay, made['path_with_namespace'], made['id'])
  wait_for("the fork", lambda: fork('GET')['import_status'] == 'finished', 60)
  sha = fork.commit('slow', 'From a fork', {'settings.json': SLOWER}, start='main')
  iid = fork('POST', 'merge_requests', {'source_branch': 'slow', 'target_branch': 'main', 'target_project_id': project.id, 'title': 'From a fork'})['iid']
  pipeline = fork.pipeline(sha, 'merge_request_event')
  log = fork.log(fork.jobs(pipeline)['qaboard'])
  check("its pipeline runs in the fork, without our variables: QA-Board refuses the results", pipeline['status'] == 'failed' and not project.pipelines(sha) and 'Set QABOARD_TOKEN' in log, log[-1500:])
  check("so GitLab doesn't merge", project.mergeable(iid) == 'ci_must_pass', project.mergeable(iid))
  started = world.maya('POST', f'projects/{project.id}/merge_requests/{iid}/pipelines')
  pipeline = wait_for("our pipeline", lambda: (p := project('GET', f"pipelines/{started['id']}"))['status'] in OVER and p, 300)
  check("a member runs it in our project, where the gate fails", states(project, pipeline) == {'qaboard': 'success', 'quality-gate': 'failed'}, states(project, pipeline))
  check("with its status and its comment", (status_of(project, sha) or {}).get('pipeline_id') == pipeline['id'] and len(gate_notes(project, iid)) == 1, project.statuses(sha))
  # the results are on fay:slow: a fork's branch isn't ours
  owner = fork.path.split('/')[0]
  branch = world.qaboard('GET', f'commit/{sha}?project={quoted(project.path)}')['branch']
  check("QA-Board has the commit on the fork's branch", branch == f'{owner}:slow', branch)


def tokens(world: World) -> None:
  """Which tokens can post, and what `qa gate` says of the others"""
  check = lambda *args: world.check('tokens', *args)
  probe = '''
probe:
  stage: gate
  when: always
  script:
    - |
      ask() { echo "$1 $2 $(curl -s -o /dev/null -w '%{http_code}' --cacert "$CI_SERVER_TLS_CA_FILE" --header "JOB-TOKEN: $CI_JOB_TOKEN" -X $1 "$CI_API_V4_URL/projects/$CI_PROJECT_ID/$2")"; }
    - ask GET merge_requests/1/notes
    - ask POST "merge_requests/1/notes?body=probe"
    - ask POST "statuses/$CI_COMMIT_SHA?state=success"
    - ask GET members/all
    - ask POST "jobs/$CI_JOB_ID/retry"
    - GITLAB_ACCESS_TOKEN=$CI_JOB_TOKEN qa gate --post-status gitlab --post-comment gitlab
'''
  project = world.project('tokens', snippet('gitlab-ci-gate.yml'))
  main = project.commit('main', 'First version', project.first_files)
  project.pipeline(main)
  sha = project.commit('faster', 'Faster', {'settings.json': FASTER, '.gitlab-ci.yml': snippet('gitlab-ci-gate.yml') + probe}, start='main', by=world.dan)
  iid = project.merge_request('faster', 'Faster', by=world.dan)
  pipeline = project.pipeline(sha)
  log = project.log(project.jobs(pipeline)['probe'])
  answers = dict(re.findall(r'^((?:GET|POST) [a-z_/]+)\S* (\d{3})$', re.sub(r'(statuses|jobs)/[0-9a-f]+', r'\1', log), re.M))
  check("CI_JOB_TOKEN reads a merge request's comments", answers.get('GET merge_requests//notes') == '200' or 'GET merge_requests/1/notes 200' in log, log[-2500:])
  check("but can't comment, post a status, list the members or run a job again", all(re.search(rf'^POST {what}\S* 401$', log, re.M) for what in ('merge_requests/1/notes', 'statuses/', 'jobs/')) and 'GET members/all 401' in log, log[-2500:])
  check("and `qa gate` says so", "CI_JOB_TOKEN can't post one" in log and "CI_JOB_TOKEN can't comment" in log, log[-2500:])

  def gate_with(token: str, commit: str, ref: str) -> str:
    ours = project.pipelines(commit)[0]
    job = {'CI': 'true', 'GITLAB_CI': 'true', 'CI_SERVER_URL': GITLAB, 'CI_API_V4_URL': f'{GITLAB}/api/v4', 'CI_PROJECT_ID': str(project.id), 'CI_PROJECT_PATH': project.path,
           'CI_PIPELINE_ID': str(ours['id']), 'CI_COMMIT_SHA': commit, 'CI_COMMIT_REF_NAME': ref, 'GITLAB_ACCESS_TOKEN': token}
    return world.qa(project, commit, 'gate', '--allow-undecidable', '--post-status', 'gitlab', '--post-comment', 'gitlab', **job).stderr
  posted, commented = "could not post the commit status", f'Commented on !{iid}'
  for name, scopes, level, on_branch, on_main, can_comment in (
    ('Maintainer', ['api'], MAINTAINER, True, True, True), ('Developer', ['api'], DEVELOPER, True, False, True), ('Reporter', ['api'], REPORTER, False, False, True),
    ('Guest', ['api'], GUEST, False, False, False), ('read_api', ['read_api'], DEVELOPER, False, False, False)):
    token = project.token(name, scopes, level).token
    output, on_main_output = gate_with(token, sha, 'faster'), gate_with(token, main, 'main')
    ok = (posted not in output, posted not in on_main_output, commented in output) == (on_branch, on_main, can_comment)
    hinted = all('GITLAB_ACCESS_TOKEN needs the `api` scope' in line for line in (output + on_main_output).splitlines() if 'could not' in line)
    check(f"{name}: status on a branch {'yes' if on_branch else 'no'}, on the protected main {'yes' if on_main else 'no'}, comment {'yes' if can_comment else 'no'}; refusals say what it needs",
          ok and hinted and token not in output + on_main_output, output + on_main_output)


def bit_accuracy(world: World) -> None:
  """The docs' pipeline with `qa check-bit-accuracy`"""
  check = lambda *args: world.check('bit-accuracy', *args)
  ci = snippet('gitlab-ci-bit-accuracy.yml')
  # the reference's pipeline: a job that lasts until we make the branch `go`, and one that only a person starts
  slow = """
slow:
  stage: bit-accuracy
  timeout: 15 minutes
  before_script: []
  script:
    - until git ls-remote origin refs/heads/go | grep go; do sleep 3; done
by-hand:
  stage: bit-accuracy
  script: [echo]
  rules: [{when: manual}]
"""
  project = world.project('exact', ci + slow, level=DEVELOPER)
  project.first_files['qa/batches.yaml'] = 'bitexact:\n  inputs:\n    - "*.txt"\n'  # type: ignore[index]
  project.commit('main', 'First version', project.first_files)
  same = project.commit('same', 'Same results', {'.gitlab-ci.yml': ci, 'a.md': 'a'}, start='main', by=world.dan)
  other = project.commit('other', 'Other results', {'.gitlab-ci.yml': ci, 'settings.json': FASTER}, start='main', by=world.dan)
  def waits() -> bool:
    jobs = project.jobs(project.pipelines(same)[0]) if project.pipelines(same) else {}
    return 'bit-accuracy' in jobs and (jobs['bit-accuracy']['status'] in OVER or 'is not over yet' in project.log(jobs['bit-accuracy']))
  wait_for("the check to start", waits, 600, 5)
  project.commit('go', 'Go [skip ci]', {'b.md': 'b'}, start='main')
  jobs = {name: project.jobs(project.pipeline(sha, seconds=600))['bit-accuracy'] for name, sha in (('same', same), ('other', other))}
  log = project.log(jobs['same'])
  check("the same files pass", jobs['same']['status'] == 'success' and '@manifest.outputs.json' in log, log[-2500:])
  check("it waited for the reference's pipeline, on another branch", 'is not over yet' in log, log[-2500:])
  check("and not for a manual job, that only a person starts", 'waits for someone to start a manual job' in log, log[-2500:])
  log = project.log(jobs['other'])
  check("other files fail, and it says which", jobs['other']['status'] == 'failed' and 'report.txt' in log and 'not bit-accurate' in log, log[-2500:])


# --- QA-Board's server and GitLab -----------------------------------------------------------------------------------------
def server(world: World) -> None:
  """Push events, the repository, manual jobs, batches run by a CI job"""
  check = lambda *args: world.check('server', *args)
  guide = (REPO / 'website' / 'docs' / 'backend-admin' / 'agents.mdx').read_text()
  guide = guide[guide.index('### With GitLab CI'):]
  agent_job = guide[guide.index('```yaml'):guide.index('# your other jobs')].split('\n', 1)[1].replace('https://qaboard.example.com', QABOARD)
  ci = snippet('gitlab-ci.yml').replace('  stage: test\n', '  stage: test\n  rules: [{if: $QABOARD_AGENT != "1"}]\n', 1)
  manual = '\nflash:\n  rules: [{if: $QABOARD_AGENT != "1", when: manual, allow_failure: true}]\n  script: [echo flashed]\nother:\n  extends: flash\n'
  # the agent installs what the project needs, like the other jobs
  agent_job = agent_job.replace('pip install qaboard\n', 'pip install qaboard -r requirements.txt\n')
  project = world.project('server', ci + manual + '\n' + agent_job)
  integrations = '\nintegrations:\n  - text: Flash the board\n    gitlabCI: {job_name: flash}\n'
  secret = secrets.token_hex(16)
  def connect(token: GitLab) -> None:
    world.qaboard('POST', 'admin/settings', {'git.hosts': [{'type': 'gitlab', 'url': GITLAB, 'token': token.token, 'webhook_secret': secret}], 'git.clones': True})
    time.sleep(6)  # other processes read the settings every few seconds
  connect(project.token('read', ['read_api', 'read_repository'], REPORTER))
  sha = project.commit('main', 'First version', project.first_files)
  pipeline = project.pipeline(sha)
  check("the docs' pipeline without the gate passes", states(project, pipeline)['qaboard'] == 'success', states(project, pipeline))

  # push events
  wrong = project('POST', 'hooks', {'url': f'{QABOARD}/webhook/gitlab', 'push_events': True, 'token': 'not-the-secret'})['id']
  project('POST', 'hooks', {'url': f'{QABOARD}/webhook/gitlab', 'push_events': True, 'token': secret})
  text = project.first_files['qaboard.yaml'].replace('The checks of tests/realworld/gitlab', 'Read from the repository') + integrations
  project.commit('main', 'Another description [skip ci]', {'qaboard.yaml': text})
  def known() -> dict:
    projects = world.qaboard('GET', 'projects')
    return (projects.get(project.path) if isinstance(projects, dict) else next((p for p in projects if json.dumps(p).find(f'"{project.path}"') >= 0), None)) or {}
  def described():
    data = known().get('data') or {}
    return ((data.get('qatools_config') or {}).get('project') or {}).get('description') == 'Read from the repository' and data
  data = wait_for("the push event", described, 60)
  check("a push event has QA-Board read qaboard.yaml in the private repository", data['git']['hosting_type'] == 'gitlab' and data['git']['host'] == GITLAB, data.get('git'))
  events = wait_for("the refused event", lambda: project('GET', f'hooks/{wrong}/events'), 30)
  check("an event with another secret is refused", events[0]['response_status'] == '401', events[0]['response_status'])
  configs = list((STATE / 'dev' / 'data' / 'git').rglob('.git/config'))
  check("the server's clone doesn't have its token", configs and not any('glpat' in c.read_text() or '@' in c.read_text().split('url =')[1].split('\n')[0] for c in configs), configs)

  # manual jobs
  job = {'project': project.path, 'gitlab_host': GITLAB, 'project_id': project.path, 'commit_id': sha, 'job_name': 'flash'}
  play = lambda **more: world.qaboard.ask('POST', 'api/v1/gitlab/job/play', {**job, **more})
  status, answer = world.qaboard.ask('POST', 'api/v1/gitlab/job', job)
  check("the web app shows a manual job", status == 200 and answer['status'] == 'manual', answer)
  check("it can't be started with a read_api token", play()[0] == 403, play())
  connect(project.token('developer', ['api', 'read_repository'], DEVELOPER))
  check("nor a Developer's on the protected main", play()[0] == 403, play())
  connect(project.token('maintainer', ['api', 'read_repository'], MAINTAINER))
  status, answer = play()
  check("a Maintainer's starts it", status == 200 and answer['status'] in ('pending', 'running'), answer)
  check("only jobs that qaboard.yaml lists", play(job_name='other')[0] == 403, play(job_name='other'))
  done = wait_for("the manual job", lambda: (j := world.qaboard.ask('POST', 'api/v1/gitlab/job', job)[1]).get('status') in OVER - {'manual'} and j, 90)
  check("and it runs", done['status'] == 'success', done['status'])

  # batches run by a CI job
  account = world.admin('POST', 'service-accounts', {'name': 'agent', 'project': project.path, 'role': 'developer'})
  project.variable('QABOARD_AGENT_TOKEN', world.admin('POST', f"service-accounts/{account['id']}/tokens", {'name': 'ci', 'scopes': ['agent']})['token'])
  trigger = project('POST', 'triggers', {'description': 'QA-Board'})['token']
  workflow = lambda **more: world.admin.ask('PUT', f'agents/dispatch?project={quoted(project.path)}', {'provider': 'gitlab', 'host': GITLAB, 'repo': project.path, 'ref': 'main', 'token': trigger, **more})
  start = lambda label: world.qa(project, sha, '--label', label, 'batch', '--commit', sha, 'ci')
  workflow(token='glptt-' + '0' * 20)
  refused = start('wrong-token')
  check("a wrong trigger token: the first batch says it", refused.returncode != 0 and "isn't one of its own" in refused.stdout + refused.stderr, refused.stdout + refused.stderr)
  workflow(ref='no-such-branch')
  refused = start('wrong-branch')
  check("and so for a branch that doesn't exist", refused.returncode != 0 and 'Reference not found' in refused.stdout + refused.stderr, refused.stdout + refused.stderr)
  workflow()
  for label in ('night', 'right-after'):
    started = start(label)
    request = wait_for(f"the batch {label}", lambda: next((r for r in world.qaboard('GET', f'agents?project={quoted(project.path)}')['requests'] if r['batch_label'] == label and r['status'] not in ('waiting', 'claimed', 'running')), None), 240)
    check(f"QA-Board starts a pipeline that runs the batch{'' if label == 'night' else ', also just after another one'}", request['status'] == 'done' and 'CI job runs it' in started.stdout + started.stderr, (request, started.stderr))
  batches = world.qaboard('GET', f'commit/{sha}?project={quoted(project.path)}')['batches']
  valid = {str(name).rsplit('| ')[-1]: batch['valid_outputs'] for name, batch in batches.items()}
  check("their results are on the commit, next to the CI's", [valid.get(label) for label in ('default', 'night', 'right-after')] == [6, 6, 6], valid)


def identity(world: World) -> None:
  """CI jobs that sign in as themselves, and people who sign in with GitLab"""
  check = lambda *args: world.check('identity', *args)
  audience = f'http://localhost:{QABOARD_PORT + 5}'  # the server's URL: the web app's
  ci = snippet('gitlab-ci.yml').replace('  script:\n', f'  id_tokens:\n    QABOARD_ID_TOKEN:\n      aud: {audience}\n  script:\n', 1)
  project = world.project('identity', ci)
  project('DELETE', 'variables/QABOARD_TOKEN')
  account = world.admin('POST', 'service-accounts', {'name': f'ci-{secrets.token_hex(2)}', 'role': 'developer'})
  world.admin('POST', f"service-accounts/{account['id']}/ci-trust", {'provider': 'gitlab', 'issuer': GITLAB, 'repository': project.path, 'ref': 'main'})
  sha = project.commit('main', 'First version', project.first_files)
  job = project.jobs(project.pipeline(sha))['qaboard']
  check("a job sends its results with its ID token, without a secret", job['status'] == 'success', project.log(job)[-1500:])
  job = project.jobs(project.pipeline(project.commit('other', 'Another branch', {'a.md': 'a'}, start='main')))['qaboard']
  log = project.log(job)
  check("not from a branch that isn't trusted, and it says why", job['status'] == 'failed' and 'No service account trusts this job' in log, log[-1500:])

  name, password = f'sam{secrets.token_hex(2)}', secrets.token_urlsafe(18)
  world.root('POST', 'users', {'username': name, 'name': 'Sam Doe', 'email': f'{name}@example.com', 'password': password, 'skip_confirmation': True})
  app = world.root('POST', 'applications', {'name': 'QA-Board', 'redirect_uri': f'{audience}/api/v1/auth/oidc/gitlab/callback', 'scopes': 'openid profile email', 'confidential': True})
  fields = {'client_id': app['application_id'], 'client_secret': app['secret']}
  status, answer = world.admin.ask('POST', 'admin/sign-in/providers', {'id': 'gitlab', 'preset': 'gitlab', 'base_url': GITLAB, 'enabled': True, **fields})
  if status == 409:
    world.admin('POST', 'admin/sign-in/providers/gitlab', fields)
  tested = world.admin('POST', 'admin/sign-in/providers/gitlab/test')
  check("the connection test of Admin → Sign-in passes", tested['ok'] and len(tested['checks']) >= 5, tested)
  me = sign_in_with_gitlab(name, password)
  check("someone signs in with GitLab, with their name there", me.get('user_name') == name, me)


class NoRedirect(urllib.request.HTTPRedirectHandler):
  def redirect_request(self, *args): return None


class Forms(HTMLParser):
  def __init__(self, text: str):
    super().__init__()
    self.forms: List[Tuple[str, Dict[str, str]]] = []
    self.feed(text)

  def handle_starttag(self, tag, attrs):
    values = dict(attrs)
    if tag == 'form':
      self.forms.append((values.get('action') or '', {}))
    elif tag == 'input' and self.forms and values.get('name'):
      self.forms[-1][1][values['name']] = values.get('value') or ''


def sign_in_with_gitlab(name: str, password: str) -> dict:
  """What a browser does. The web app isn't started: QA-Board's own addresses are asked at its server"""
  browser = opener(urllib.request.HTTPCookieProcessor(), NoRedirect())
  def go(url: str, form: Optional[Dict[str, str]] = None) -> str:
    for _ in range(12):
      url = url.replace(f'http://localhost:{QABOARD_PORT + 5}/', f'{QABOARD}/')
      if urllib.parse.urlsplit(url).path == '/':
        return ''
      try:
        answer: Any = browser.open(urllib.request.Request(url, data=urllib.parse.urlencode(form).encode() if form else None), timeout=60)
      except urllib.error.HTTPError as e:
        answer = e
      body = answer.read().decode(errors='replace')
      if not answer.headers.get('Location'):
        return body
      url, form = urllib.parse.urljoin(url, answer.headers['Location']), None
    raise RuntimeError(f"too many redirects: {url.split('?')[0]}")
  action, fields = next(f for f in Forms(go(f'{QABOARD}/api/v1/auth/oidc/gitlab/start')).forms if 'user[login]' in f[1])
  page = go(urllib.parse.urljoin(GITLAB, action), {**fields, 'user[login]': name, 'user[password]': password})
  action, fields = next(f for f in Forms(page).forms if 'oauth/authorize' in f[0] and f[1].get('_method') != 'delete')
  go(urllib.parse.urljoin(GITLAB, action), fields)
  with browser.open(f'{QABOARD}/api/v1/user/me/', timeout=60) as answer:
    return json.loads(answer.read())


# --- what `/qa accept` could rely on (docs/todo/cli-sdk.md) -------------------------------------------------------------------
def comments(world: World) -> None:
  """What GitLab says of comments and of who wrote them, that `/qa accept` relies on"""
  check = lambda *args: world.check('comments', *args)
  project = world.project('comments', 'nothing:\n  script: [echo]\n  rules: [{if: $NEVER}]\n', visibility='public')
  project('PUT', '', {'only_allow_merge_if_pipeline_succeeds': False})
  project.commit('main', 'First version', project.first_files)
  project.commit('faster', 'Faster', {'settings.json': FASTER}, start='main', by=world.dan)
  iid = project.merge_request('faster', 'Faster', by=world.dan)
  notes = f'projects/{project.id}/merge_requests/{iid}/notes'
  command = '/qa accept latency up to 30%: worth it'
  written = {who: by('POST', notes, {'body': command}) for who, by in {
    'dan': world.dan, 'maya': world.maya, 'fay': world.fay, 'bot': project.token('bot', ['api'], DEVELOPER), 'edited': world.dan, 'reaction': world.dan}.items()}
  check("GitLab keeps /qa accept as text: it isn't one of its quick actions", all(note['body'] == command for note in written.values()), written['dan'])
  time.sleep(1.5)
  status, edited = world.maya.ask('PUT', f"{notes}/{written['edited']['id']}", {'body': command.replace('30%', '90%')})
  check("a maintainer can edit someone else's comment, which still says that its author wrote it", status == 200 and edited['author']['username'] == 'dan', edited)
  world.maya('POST', f"{notes}/{written['reaction']['id']}/award_emoji", {'name': 'thumbsup'})
  after = world.maya('GET', f"{notes}/{written['reaction']['id']}")
  check("a reaction changes `updated_at`, like an edit", after['updated_at'] != after['created_at'], after)
  query = '{project(fullPath:"%s"){mergeRequest(iid:"%s"){notes{nodes{id system lastEditedBy{username} author{username bot} maxAccessLevelOfAuthor}}}}}' % (project.path, iid)
  answer = http('POST', f'{GITLAB}/api/graphql', {'PRIVATE-TOKEN': project.token('reads', ['read_api'], REPORTER).token}, {'query': query})[1]
  said = {int(node['id'].rsplit('/', 1)[1]): node for node in answer['data']['project']['mergeRequest']['notes']['nodes']}
  of = lambda who: said[written[who]['id']]
  check("GraphQL tells them apart, with a Reporter's read_api token", (of('edited')['lastEditedBy'], of('reaction')['lastEditedBy'], of('dan')['lastEditedBy']) == ({'username': 'maya'}, None, None), said)
  check("and says who is a bot", of('bot')['author']['bot'] is True and of('dan')['author']['bot'] is False, said)
  check("and the role of each author", [of(who)['maxAccessLevelOfAuthor'] for who in ('dan', 'maya', 'fay')] == ['Developer', 'Owner', None], said)

  project('PUT', '', {'only_allow_merge_if_all_discussions_are_resolved': True})
  bot = project.token('gate', ['api'], DEVELOPER)
  thread = f"projects/{project.id}/merge_requests/{iid}/discussions/" + bot('POST', f'projects/{project.id}/merge_requests/{iid}/discussions', {'body': 'The gate fails'})['id']
  check("a thread can block the merge until it's resolved", project.mergeable(iid) == 'discussions_not_resolved', project.mergeable(iid))
  check("a stranger can't resolve it", world.fay.ask('PUT', thread, {'resolved': True})[0] in (401, 403, 404), world.fay.ask('PUT', thread, {'resolved': True}))
  resolved = world.dan('PUT', thread, {'resolved': True})['notes'][0]
  check("the merge request's author can, and GitLab says who did", resolved['resolved_by']['username'] == 'dan', resolved)
  check("approvals have no rules in this edition", world.maya.ask('GET', f'projects/{project.id}/approval_rules')[0] == 404, world.maya.ask('GET', f'projects/{project.id}/approval_rules'))


def accept(world: World) -> None:
  """`/qa accept` on a merge request: who may, what gets around it, and the merge"""
  check = lambda *args: world.check('accept', *args)
  project = world.project('accept', snippet('gitlab-ci-gate.yml'))
  project.pipeline(project.commit('main', 'First version', project.first_files))
  # main is protected: maintainers merge into it. Developers merge into develop
  project('POST', 'repository/branches?branch=develop&ref=main')
  slower = project.commit('slower', 'A better denoiser [slower]', {'settings.json': SLOWER}, start='main', by=world.dan)
  iid = project.merge_request('slower', 'A better denoiser', by=world.dan)
  easier = project.merge_request('slower', 'The same, for develop', target='develop', by=world.dan)
  pipeline = project.pipeline(slower, seconds=900)
  shown = gate_notes(project, iid)[0]['body']
  # one for the limit on the median, one for the limit on each test
  lines = [line for line in shown.splitlines() if line.startswith('/qa accept ')]
  check("the gate's comment has a line to copy for each check, and says who can accept", len(lines) == 2 and all(line.endswith('<why>') for line in lines) and 'someone who can merge into the target branch can accept each' in shown, shown)

  def comment(by: GitLab, text: str, on: int = iid) -> dict:
    return by('POST', f'projects/{project.id}/merge_requests/{on}/notes', {'body': text})
  def gate_again() -> Tuple[str, str]:
    """The gate's job done again, by the developer: the pipeline's status, and the gate's comment"""
    before = project.jobs(pipeline)['quality-gate']['id']
    world.dan('POST', f'projects/{project.id}/jobs/{before}/retry')
    status = wait_for("the job done again", lambda: (job := project.jobs(pipeline)['quality-gate'])['id'] != before and job['status'] in OVER and job['status'], 400)
    return status, gate_notes(project, iid)[0]['body']

  yes = '\n'.join(lines).replace('<why>', 'the images are much better')
  comment(world.dan, yes)
  comment(world.dan, yes, on=easier)
  comment(project.token('robot', ['api'], MAINTAINER), yes)
  edited = comment(world.maya, 'Looks good')
  world.maya('PUT', f"projects/{project.id}/merge_requests/{iid}/notes/{edited['id']}", {'body': yes})
  status, body = gate_again()
  check("a developer who can't merge into main can't accept, nor with another merge request to develop", status == 'failed' and "of dan wasn't accepted: they can't merge into the target branch" in body, body)
  check("nor can a bot, even a maintainer's", 'it was posted by an app' in body, body)
  check("nor does an edited comment", "of maya wasn't accepted: it was edited" in body, body)
  check("GitLab doesn't merge it", project.mergeable(iid) == 'ci_must_pass', project.mergeable(iid))

  comment(world.maya, yes.splitlines()[0])
  status, body = gate_again()
  check("accepting one of the two isn't enough", status == 'failed' and 'fail, with 1 regression accepted' in body, body)
  accepted = comment(world.maya, yes)
  world.dan('POST', f"projects/{project.id}/merge_requests/{iid}/notes/{accepted['id']}/award_emoji", {'name': 'thumbsup'})
  status, body = gate_again()
  check("a maintainer accepts it, also with a reaction on the comment", status == 'success' and 'pass, with 2 regressions accepted' in body and 'by maya: the images are much better' in body, body)
  said = status_of(project, slower) or {}
  check("the commit's status says so", said.get('status') == 'success' and 'accepted by maya' in said.get('description', ''), said)
  check("GitLab merges it", project.mergeable(iid) == 'mergeable' and project('PUT', f'merge_requests/{iid}/merge', by=world.maya)['state'] == 'merged', project.mergeable(iid))
  merged = wait_for("the merge commit", lambda: project('GET', f'merge_requests/{iid}')['merge_commit_sha'], 60)
  job = project.jobs(project.pipeline(merged, seconds=900))['quality-gate']
  check("after the merge, the gate of main's new commit reads what was accepted", merged != slower and job['status'] == 'success' and 'by maya: the images' in project.log(job), project.log(job)[-1500:])

  # what decides who can merge, read with a Reporter's token
  reads = project.token('reads', ['read_api'], REPORTER)
  def says(name: str, **levels: int) -> Tuple[bool, bool]:
    project('POST', 'protected_branches', {'name': name, **levels})
    project('POST', f'repository/branches?branch={quoted(name.replace("*", "1"))}&ref=main')
    branch = reads('GET', f'projects/{project.id}/repository/branches/{quoted(name.replace("*", "1"))}')
    return branch['protected'], branch['developers_can_merge']
  got = (says('for-developers', merge_access_level=DEVELOPER), says('release/*', merge_access_level=MAINTAINER), says('nobody', merge_access_level=0))
  check("GitLab says who merges into a branch: developers, maintainers through a pattern, nobody", got == ((True, True), (True, False), (True, False)), got)


STORIES: Dict[str, Callable[[World], None]] = {
  'gate': gate, 'merge-request-pipelines': merge_request_pipelines, 'forks': forks, 'tokens': tokens, 'bit-accuracy': bit_accuracy, 'server': server, 'identity': identity, 'comments': comments, 'accept': accept,
}
