"""
Checks QA-Board's `qa batch` on real job schedulers, each in a small cluster of containers (lab.py): see README.md.
"""
import argparse
import json
import re
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

from lab import CLUSTERS, HERE, HOME, PROJECT, WORK, Cluster, Server, make_shared_folder, owned_by_alice, say, sh

QUIET = {'QA_BATCH_QUIET': '1'}
# Dask starts the runs of jobs that end 4 times: here once, to see soon what happens when it gives up
ONE_TRY = {'DASK_DISTRIBUTED__SCHEDULER__ALLOWED_FAILURES': '0'}


class Lab:
  """A cluster, the server, and alice's projects"""
  def __init__(self, cluster: Cluster, server: Server):
    self.cluster = cluster
    self.server = server

  def project(self, path: Path, **settings) -> Path:
    """The project in a new git repository, with the scheduler's settings of the docs (<scheduler>/runner.yaml)"""
    runner = (HERE / self.cluster.name / 'runner.yaml').read_text()
    for key, value in settings.items():
      # YAML reads JSON
      runner, replaced = re.subn(rf'^( +){key}:.*', lambda match: f"{match.group(1)}{key}: {json.dumps(value)}", runner, count=1, flags=re.MULTILINE)
      if not replaced:
        runner = runner.replace("    cluster:\n", f"    cluster:\n      {key}: {json.dumps(value)}\n")
    owned_by_alice(HOME)
    folder = shlex.quote(str(path))
    self.cluster.alice(f"rm -rf {folder} && cp -r {shlex.quote(str(WORK / 'project'))} {folder}", cwd='/', check=True)
    config = path / 'qaboard.yaml'
    config.write_text((HERE / 'project/qaboard.yaml').read_text() + '\n' + runner)
    self.cluster.alice("printf 'output/\\n__pycache__/\\ncore*\\n' > .gitignore && git init -q -b main && git remote add origin https://git.example.com/realworld/image-pipeline.git && "
                       "git add . && git -c user.name=Alice -c user.email=alice@example.com commit -qm 'The pipeline'", cwd=path, check=True)
    return path

  def qa(self, command, project=PROJECT, env=None, timeout=420, **kwargs) -> tuple[int, str]:
    result = self.cluster.alice(f"{command} 2>&1", cwd=project, env={**QUIET, **(env or {})}, timeout=timeout, **kwargs)
    return result.returncode, result.stdout

  def start_qa(self, command, project=PROJECT, env=None) -> subprocess.Popen:
    return subprocess.Popen(self.cluster.alice_command(f"exec {command} 2>&1", cwd=project, env={**QUIET, **(env or {})}), stdout=subprocess.PIPE, text=True)

  def batch(self, label, project=PROJECT) -> dict:
    sha = sh('git', '-c', 'safe.directory=*', '-C', project, 'rev-parse', 'HEAD').stdout.strip()
    batches = self.server.api(f'commit/{sha}?project=realworld/image-pipeline')['batches']
    if batch := next((b for name, b in batches.items() if name.split()[-1] == label), None):
      return batch
    raise RuntimeError(f"QA-Board doesn't have the batch {label} yet")

  def runs(self, label, project=PROJECT) -> list[dict]:
    """The batch's runs as QA-Board has them: `state`, `why` it failed, `params`"""
    runs = []
    for o in self.batch(label, project)['outputs'].values():
      data = o.get('data') or {}
      state = 'running' if o.get('is_running') else 'waiting' if o['is_pending'] else 'failed' if o['is_failed'] else 'done'
      params = {k: v for c in o['configurations'] if isinstance(c, dict) for k, v in c.items()}
      runs.append({"input": o['test_input_path'], "state": state, "why": data.get('failed_reason') or data.get('stopped') or data.get('error') or '',
                   "params": params, "resources": data.get('resources') or {}})
    return runs

  def states(self, label, project=PROJECT) -> list[str]:
    return sorted(run['state'] for run in self.runs(label, project))

  def wait_running(self, label, count, project=PROJECT, timeout=120):
    self.cluster.wait_for(lambda: self.states(label, project).count('running') >= count, f"{count} runs of {label} to run", timeout, every=2)

  def clean(self):
    self.cluster.root(self.cluster.login, "pkill -KILL -x qa", check=False)
    for job in self.cluster.jobs():
      self.cluster.root(self.cluster.login, self.cluster.cancel_job.format(job), check=False)

  def no_jobs_left(self, timeout=60):
    self.cluster.wait_for(lambda: not self.cluster.jobs(), "the scheduler to have no job left", timeout)


def expect(condition, message, output=''):
  if not condition:
    raise AssertionError(f"{message}\n{output[-3500:]}")


# --- the checks ---------------------------------------------------------------------------------------------------------
def doctor(lab: Lab):
  """`qa doctor --test-job` starts a worker job, and says it all works"""
  code, out = lab.qa("qa doctor --runner dask --test-job")
  expect(code == 0 and 'All good' in out and re.search(r'A worker on node\d ran', out), "qa doctor found problems", out)


def runs(lab: Lab):
  """runs run on the nodes, with alice's environment; files with a space and an apostrophe in their names"""
  code, out = lab.qa("qa --label runs batch ci", env={'MY_SETTING': """it's "quoted" $HOME""", 'DISPLAY': ':0'})
  expect(code == 0 and '3 runs passed' in out, "the batch failed", out)
  expect(lab.states('runs') == ['done'] * 3, "QA-Board says otherwise", str(lab.runs('runs')))
  reports = [json.loads(p.read_text()) for p in (PROJECT / 'output').glob('*runs/linux/*/report.json')]
  expect(len(reports) == 3 and {r['host'] for r in reports} <= set(lab.cluster.nodes), "not on the nodes", str(reports))
  for report in reports:
    expect(report['env'].get('MY_SETTING') == """it's "quoted" $HOME""" and 'DISPLAY' not in report['env'], "another environment", str(report))
    expect(lab.cluster.job_id_variable in report['env'], "not in a job of the scheduler", str(report))


def many_runs(lab: Lab):
  """120 short runs share 4 worker jobs, 8 runs at a time"""
  started = time.time()
  code, out = lab.qa("qa --label many batch many")
  expect(code == 0 and '120 runs passed' in out and 'Starting 4 dask worker(s)' in out, "the batch failed", out)
  expect(lab.states('many') == ['done'] * 120, "QA-Board says otherwise")
  return f"{time.time() - started:.0f} s"


def failures(lab: Lab):
  """a run that raises, one that exits with 3, one that segfaults: failed, with why, and `qa batch` exits with 1"""
  code, out = lab.qa("qa --label failures batch failures")
  expect(code == 1 and '3 of 4 runs failed' in out, "not the 3 failures", out)
  check_failures(lab, 'failures')


def check_failures(lab, label):
  why = {run['params'].get('fails'): (run['state'], run['why']) for run in lab.runs(label)}
  expect(why[None][0] == 'done' and all(why[k][0] == 'failed' for k in ('exception', 'exit', 'segfault')), "wrong states", str(why))
  expect('this input has no pixels' in why['exception'][1] and 'SIGSEGV' in why['segfault'][1], "it doesn't say why", str(why))


def too_much_memory(lab: Lab):
  """a run over its job's memory is failed, and says it's the memory"""
  code, out = lab.qa("qa --label memory batch too-much-memory", env=ONE_TRY)
  run, = lab.runs('memory')
  expect(code == 1 and run['state'] == 'failed', "the run wasn't stopped", f"{run}\n{out}")
  expect(re.search(lab.cluster.says_memory, run['why']), "it doesn't say it's the memory", f"{run}\n{out}")
  return run['why']


def time_limit(lab: Lab):
  """worker jobs that reach their time limit before the end of the batch are replaced, all the runs end, and none is done twice"""
  project = HOME / 'short jobs'
  code, out = lab.qa("qa --label time batch longer-than-a-job --dask-concurrency 2", project=project, timeout=600)
  expect(code == 0 and '8 runs passed' in out, "the batch failed", out)
  expect(re.search(r'Worker job \d+ ended before the batch did', out) and 'worker job(s) instead' in out, "no job was replaced", out)
  ended = [line for line in (project / 'output/ended.txt').read_text().splitlines() if '-time/' in line]
  expect(len(set(ended)) == 8, "not all the runs ended", '\n'.join(sorted(ended)))
  # A job can be killed after a run's code ended, while `qa run` still sends its results: that run hadn't ended, and must start
  # again. The worker jobs' logs say it: two starts, one end. Without the first start (a log is missing) we can't tell: it fails
  logs = '\n'.join(path.read_text(errors='replace') for path in (project / 'output').glob('*-time/dask/*/*') if path.is_file())
  for run in {run for run in ended if ended.count(run) > 1}:
    starts, ends = (len(re.findall(pattern + re.escape(f'{run}/log.dask.txt'), logs)) for pattern in (r'\[qaboard\] start: .*\n\s*logs: ', r'\[qaboard\] end \(return code 0\): '))
    expect(starts == ended.count(run) and ends == 1, f"a run that had ended was done again ({starts} starts, {ends} ends in the worker jobs' logs)", f"{run}\n{logs}")
  return re.search(r'ended before the batch did: (.*)', out).group(1)


def run_over_time_limit(lab: Lab):
  """a run longer than its job's time limit is failed, and says why"""
  project = HOME / 'short jobs'
  code, out = lab.qa("qa --label overtime batch one-long", project=project, env=ONE_TRY)
  run, = lab.runs('overtime', project)
  expect(code == 1 and run['state'] == 'failed' and 'worker job ended' in run['why'], "it doesn't say why", f"{run}\n{out}")
  return run['why']


def cancelled_by_hand(lab: Lab):
  """a worker job that someone cancels: its runs start again on another one"""
  batch = lab.start_qa("qa --label cancelled batch medium")
  lab.wait_running('cancelled', 3)
  lab.cluster.cancel(sorted(lab.cluster.jobs())[0])
  out, _ = batch.communicate(timeout=300)
  expect(batch.returncode == 0 and lab.states('cancelled') == ['done'] * 4, "the batch failed", out)


def node_dies(lab: Lab):
  """a node that dies: its runs start again on another one"""
  batch = lab.start_qa("qa --label node batch medium")
  lab.wait_running('node', 4)
  lab.cluster.kill_node('node2')
  try:
    out, _ = batch.communicate(timeout=600)
    expect(batch.returncode == 0 and lab.states('node') == ['done'] * 4, "the batch failed", out)
  finally:
    lab.cluster.start_node('node2')
    # Grid Engine keeps the dead node's job, "being deleted", until the node is back and says that it's gone
    lab.no_jobs_left(timeout=180)
  replaced = re.search(r'Starting \d+ worker job\(s\) instead', out)
  return replaced.group(0) if replaced else 'its runs went to the other worker job'


def ctrl_c(lab: Lab):
  """Ctrl-C stops the runs and the jobs, QA-Board knows, and `qa batch` exits with 1"""
  batch = lab.start_qa("qa --label ctrl-c batch long")
  lab.wait_running('ctrl-c', 2)
  lab.cluster.root(lab.cluster.login, "pkill -INT -x qa")
  out, _ = batch.communicate(timeout=60)
  expect(batch.returncode == 1, f"it exited with {batch.returncode}", out)
  lab.no_jobs_left()
  runs = lab.runs('ctrl-c')
  expect(all(run['state'] == 'failed' and 'stopped' in run['why'] for run in runs), "QA-Board doesn't know", str(runs))


def qa_batch_dies(lab: Lab):
  """`qa batch` is killed with SIGKILL, or its machine dies: the worker jobs end by themselves"""
  batch = lab.start_qa("qa --label killed batch long")
  lab.wait_running('killed', 2)
  lab.cluster.root(lab.cluster.login, "pkill -KILL -x qa")
  batch.communicate(timeout=60)
  started = time.time()
  lab.no_jobs_left(timeout=240)
  return f"no job left after {time.time() - started:.0f} s"


def no_wait(lab: Lab):
  """--no-wait: `qa batch` returns, a driver job goes on, and tells QA-Board about the runs that were killed"""
  started = time.time()
  code, out = lab.qa("qa --label no-wait batch --no-wait failures")
  expect(code == 0 and 'Sent the dask driver' in out and time.time() - started < 30, "it didn't return", out)
  lab.cluster.wait_for(lambda: not {'waiting', 'running'} & set(lab.states('no-wait')), "the runs to end", 180, every=3)
  check_failures(lab, 'no-wait')
  lab.no_jobs_left()


def stop_from_the_web_app(lab: Lab):
  """Stop runs, in the web app: the server cancels all the batch's jobs. While they run, nobody else can read alice's token"""
  code, out = lab.qa("qa --label web batch --no-wait long")
  expect(code == 0, "it didn't start", out)
  lab.wait_running('web', 5)
  jobs = sh('docker', 'exec', '-u', 'nobody', lab.cluster.container(lab.cluster.login), 'bash', '-lc', f'PATH=$PATH:{lab.cluster.path} {lab.cluster.show_jobs}').stdout
  expect('_drv' in jobs and lab.server.token not in jobs, "the scheduler shows alice's token to everyone")
  answer = lab.server.api('batch/stop', method='POST', body={'id': lab.batch('web')['id']})
  expect('error' not in answer and not answer.get('warnings'), "the server couldn't", str(answer))
  lab.no_jobs_left()
  expect(set(lab.states('web')) == {'failed'}, "QA-Board doesn't know", str(lab.runs('web')))


def stop_while_qa_batch_waits(lab: Lab):
  """Stop runs, in the web app, a batch whose `qa batch` waits in a terminal: it doesn't start other jobs, and exits with 1"""
  batch = lab.start_qa("qa --label waits batch long")
  lab.wait_running('waits', 5)
  answer = lab.server.api('batch/stop', method='POST', body={'id': lab.batch('waits')['id']})
  expect('error' not in answer and not answer.get('warnings'), "the server couldn't", str(answer))
  out, _ = batch.communicate(timeout=120)
  expect(batch.returncode == 1 and 'stopped from QA-Board' in out and 'instead' not in out, "it went on", out)
  lab.no_jobs_left()
  expect(set(lab.states('waits')) == {'failed'}, "QA-Board doesn't know", str(lab.runs('waits')))


def bad_queue(lab: Lab):
  """a queue that doesn't exist: `qa batch` stops at once, with the scheduler's error"""
  project = lab.project(HOME / 'bad-queue', **lab.cluster.bad_settings)
  started = time.time()
  code, out = lab.qa("qa --label bad batch ci", project=project)
  expect(code == 1 and 'Could not submit dask worker jobs' in out and time.time() - started < 60, "it didn't say so", out)
  return re.search(lab.cluster.says_refused, out).group(0)


def folder_with_spaces(lab: Lab):
  """a project in a folder with spaces and parentheses, also with --no-wait, whose runs get the environment"""
  project = lab.project(HOME / 'my project (v2)')
  code, out = lab.qa("qa --label spaces batch ci", project=project)
  expect(code == 0 and '3 runs passed' in out, "the batch failed", out)
  code, out = lab.qa("qa --label spaces-no-wait batch --no-wait ci", project=project, env={'MY_SETTING': """it's "quoted", $HOME"""})
  lab.cluster.wait_for(lambda: lab.states('spaces-no-wait', project) == ['done'] * 3, "the runs of --no-wait", 120, every=3)
  for path in (project / 'output').glob('*spaces-no-wait/linux/*/report.json'):
    expect(json.loads(path.read_text())['env'].get('MY_SETTING') == """it's "quoted", $HOME""", "--no-wait lost the environment", path.read_text())


def job_that_cannot_start(lab: Lab):
  """jobs whose script fails before the worker starts: `qa batch` says why, tries 3 times, and stops"""
  project = lab.project(HOME / 'bad-start', job_script_prologue=["cd /no/such/folder || exit 1"])
  code, out = lab.qa("qa --label bad-start batch ci", project=project)
  expect(code == 1 and 'in a row ended before their worker started' in out and '/no/such/folder' in out, "it didn't say so", out)


# --- on Slurm only ------------------------------------------------------------------------------------------------------
def jobs_that_end_together(lab: Lab):
  """6 worker jobs that reach their time limit at the same moment: no run fails for it"""
  project = lab.project(HOME / 'together', walltime='00:01:00', cores=1, memory='500MB')
  code, out = lab.qa("qa --label together batch together --dask-concurrency 6", project=project)
  expect(code == 0 and '12 runs passed' in out and len(re.findall(r'Worker job \d+ ended before the batch did', out)) >= 6, "the batch failed", out)


def gpu_and_modules(lab: Lab):
  """a GPU (a fake one, that Slurm hands out like a real one), and an environment module loaded in the worker jobs"""
  project = lab.project(HOME / 'gpu', queue='gpu', job_extra_directives=['--gres=gpu:1'],
                        job_script_prologue=['source /etc/profile.d/modules.sh', 'module use /opt/modulefiles', 'module load denoiser'])
  code, out = lab.qa("qa --label gpu batch ci", project=project)
  expect(code == 0, "the batch failed", out)
  for path in (project / 'output').glob('*gpu/linux/*/report.json'):
    env = json.loads(path.read_text())['env']
    expect(env.get('CUDA_VISIBLE_DEVICES') == '0' and env.get('DENOISER_VERSION') == '2.4', "no GPU, or no module", str(env))


def system_metrics(lab: Lab):
  """the runs' system metrics: the cores of their job, and not the memory of the other runs of the same worker job"""
  code, out = lab.qa("qa --label neighbours batch hog-and-neighbour")
  runs = {run['params'].get('allocate_mb'): run for run in lab.runs('neighbours')}
  expect(runs[3000]['state'] == 'failed' and 'out of memory' in runs[3000]['why'], "the hog wasn't stopped", str(runs))
  neighbour = runs[None]
  memory = neighbour['resources'].get('memory') or {}
  expect(neighbour['state'] == 'done' and neighbour['resources']['host']['allocated_cpus'] == 2, "wrong cores", str(neighbour))
  expect(memory['peak_mb'] < 300 and not memory.get('oom_kills') and not memory.get('cgroup_peak_mb'), "it has the hog's memory", str(memory))


def without_a_shared_folder(lab: Lab):
  """each machine has its own copy of the project, at the same path: the runs send their files to QA-Board"""
  folder = '/scratch/image-pipeline'
  machines = [lab.cluster.login, *lab.cluster.nodes]
  lab.project(HOME / 'to-copy')
  for machine in machines:
    lab.cluster.root(machine, f"mkdir -p /scratch && rm -rf {folder} && cp -a '{HOME}/to-copy' {folder}")
  code, out = lab.qa("qa --label not-shared batch ci failures", project=folder)
  expect(code == 1 and '3 of 7 runs failed' in out, "not the 3 failures", out)
  runs = lab.runs('not-shared', HOME / 'to-copy')
  expect([run['state'] for run in runs].count('done') == 4, "QA-Board says otherwise", str(runs))
  expect(not lab.cluster.root(lab.cluster.login, f"find {folder}/output -name report.json").stdout, "the login node has the runs' files")
  outputs = lab.batch('not-shared', HOME / 'to-copy')['outputs'].values()
  done = next(o for o in outputs if not o['is_failed'])
  report = lab.server.file(f"{done['output_dir_url']}/report.json")
  expect(report['host'] in lab.cluster.nodes, "the server doesn't have the files", str(report))


def tuning(lab: Lab):
  """`qa optimize`: each of its 3 evaluations is a batch on the cluster"""
  code, out = lab.qa("qa --label tuned optimize --batch ci --config-file qa/tune.yaml")
  expect(code == 0, "it failed", out)
  expect(set(lab.states('tuned')) == {'done'}, "QA-Board doesn't have the best runs", out)


OWN_CHECKS = {'slurm': [jobs_that_end_together, gpu_and_modules, system_metrics, without_a_shared_folder, tuning]}

CHECKS = [doctor, runs, many_runs, failures, too_much_memory, cancelled_by_hand, node_dies, ctrl_c, qa_batch_dies, no_wait, stop_from_the_web_app,
          stop_while_qa_batch_waits, bad_queue, folder_with_spaces, job_that_cannot_start]
# they wait for jobs of a minute to end: in the background of the others
SLOW_CHECKS = [time_limit, run_over_time_limit]


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('schedulers', nargs='*', metavar='scheduler', help=f"among {', '.join(CLUSTERS)}. Default: all, one after the other")
  parser.add_argument('--keep', action='store_true', help="leave the last cluster and the server up, to look around")
  parser.add_argument('--only', action='append', help="only this check, e.g. node_dies (several times for several)")
  args = parser.parse_args()
  if unknown := set(args.schedulers) - set(CLUSTERS):
    parser.error(f"no scheduler named {', '.join(unknown)}: {', '.join(CLUSTERS)}")

  tools = WORK / 'tools'
  tools.mkdir(parents=True, exist_ok=True)
  server = Server(tools)
  results = []
  try:
    make_shared_folder()
    server.up()
    names = args.schedulers or list(CLUSTERS)
    for name in names:
      cluster = CLUSTERS[name]()
      cluster.token = server.token
      cluster.make_server_tools(tools)
      try:
        cluster.up()
        results += check(Lab(cluster, server), args.only)
      finally:
        if not (args.keep and name == names[-1]):
          cluster.down()
  finally:
    if not args.keep:
      server.down()
  print(f"\n{'scheduler':<22} {'check':<24} {'':<5} {'s':>4}")
  for version, name, passed, seconds, note in results:
    print(f"{version:<22} {name:<24} {'ok' if passed else 'FAIL':<5} {seconds:>4.0f}  {str(note or '').splitlines()[0][:150] if note else ''}")
  if args.keep:
    print(f"\nStill up. As alice on the login node:\n  {shlex.join(cluster.alice_command('bash', tty=True)).replace(' -t ', ' -it ', 1).replace(server.token, '...')}\n"
          "To remove it all: docker rm -f $(docker ps -aq --filter name=rw-sched-); uv run tests/scripts/dev.py down")
  sys.exit(0 if results and all(r[2] for r in results) else 1)


def check(lab: Lab, only) -> list:
  version = lab.cluster.version()
  say(f"{version} is ready")
  sh('rm', '-rf', WORK / 'project')
  sh('cp', '-r', HERE / 'project', WORK / 'project')
  owned_by_alice(WORK / 'project')
  lab.project(PROJECT)
  lab.project(HOME / 'short jobs', **{lab.cluster.time_setting: lab.cluster.short_time})
  results, slow_results = [], []

  def run(checks, results):
    for function in checks:
      name, started = function.__name__, time.time()
      if (only and name not in only) or name in lab.cluster.skipped:
        continue
      try:
        note, passed = function(lab), True
      except Exception as e:
        note, passed = f"{type(e).__name__}: {e}", False
        # what it left would be in the way of the next ones
        if not slow.is_alive():
          lab.clean()
      results.append((version, name, passed, time.time() - started, note))
      say(f"{'ok  ' if passed else 'FAIL'} {name}: {function.__doc__}" + (f"\n         {note}" if note else ''))

  slow = threading.Thread(target=run, args=(SLOW_CHECKS, slow_results))
  # the first check says if it works at all, and node_dies, ctrl_c... count the jobs: after the slow ones
  before = [doctor, runs, many_runs, failures, too_much_memory]
  run(before[:1], results)
  slow.start()
  run(before[1:], results)
  slow.join()
  run([c for c in [*CHECKS, *OWN_CHECKS.get(lab.cluster.name, [])] if c not in before], results)
  return results + slow_results


if __name__ == '__main__':
  main()
