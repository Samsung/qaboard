// Test reports of other formats than JUnit XML, read into the same tests as parse.js's parseJunit, so that the viewer,
// its comparison with the reference and Trends work the same for all of them:
// - go test -json: Go's test2json events, one JSON object per line (also gotestsum --jsonfile)
// - TRX: .NET's reports (dotnet test --logger trx: VSTest, MSTest, xUnit.net, NUnit)
// - CTRF: the Common Test Report Format (ctrf.io), that reporters of Jest, Playwright, Cypress, Vitest... write
// - TAP: the Test Anything Protocol (node:test, tape, Perl, bats...)
// - Allure results: the <uuid>-result.json files Allure's adapters write in allure-results/, one per test, in one file
//   (allure-results.json: `qa upload allure-results/` makes it), or one of them
// qaboard/test_reports.py reads the same formats into the same tests (id, status, time): both are tested on
// tests/fixtures/test-reports/, whose *.expected.json files are the expected result. Change one, change the other.
import { mergedStatus, parseJunit, parseXml, summary, textContent, XmlError } from './parse';

export const FORMATS = ['junit', 'go', 'trx', 'ctrf', 'tap', 'allure'];

const seconds = value => typeof value === 'number' && Number.isFinite(value) ? value : 0;

// A test of the viewer's model: like parseJunit's
const makeTest = ({ classname = '', name, path, status, time = 0, message = '', failure_type = '', text = '', stdout = '', stderr = '', file = '', line = '', suite = '' }) => ({
  id: classname ? `${classname}::${name}` : name,
  path: path ?? [name],
  name,
  classname,
  suite,
  file,
  line: line === '' || line === undefined || line === null ? '' : String(line),
  status,
  time,
  message: status === 'passed' ? '' : summary(message, text),
  failure_type,
  text: text.trim(),
  stdout: stdout.trim(),
  stderr: stderr.trim(),
});

// Tests listed twice get a suffix, " #2", like parseJunit
function numbered(tests) {
  const seen = new Map();
  for (const test of tests) {
    const count = (seen.get(test.id) || 0) + 1;
    seen.set(test.id, count);
    if (count > 1) {
      test.id = `${test.id} #${count}`;
      test.path = [...test.path.slice(0, -1), `${test.path[test.path.length - 1]} #${count}`];
    }
  }
  return tests;
}

// ---------------------------------------------------------------------------- go test -json

// `go test -bench` reports benchmarks like tests: they are benchmark files, not tests
const GO_BENCHMARK = /^Benchmark($|[^a-z])/;
// what go test prints around a test's own output
const GO_FRAME = /^\s*(=== (RUN|PAUSE|CONT|NAME)|--- (PASS|FAIL|SKIP))\b/;

// A test per Package and Test, subtests included ("TestVarint/large"). A test that runs several times in the stream
// (gotestsum --rerun-fails) is one test, flaky when it failed then passed. A package that failed without a failed test
// (it didn't build, it panicked) is a test that errored, "(build failed)" or "(package failed)"; tests it left running failed.
export function parseGo(text) {
  const order = [];
  const tests = new Map();   // "package\0test" -> {package, test, statuses, time, output}
  const running = new Map(); // package -> Set of the tests started and not ended, in order
  const failed = new Set();  // the packages with a failed test in their last run
  const package_output = new Map();
  const build_output = new Map();
  const add = (pkg, test, status, time = 0) => {
    const key = `${pkg}\u0000${test}`;
    let entry = tests.get(key);
    if (!entry) {
      entry = { pkg, test, statuses: [], time, output: [] };
      tests.set(key, entry);
      order.push(entry);
    }
    entry.statuses.push(status);
    return entry;
  };
  const outputs = new Map(); // "package\0test" -> lines of the test's last run
  for (const raw of text.split('\n')) {
    const line = raw.trim();
    if (!line.startsWith('{')) continue;
    let event;
    try { event = JSON.parse(line); } catch { continue; }
    if (!event || typeof event !== 'object') continue;
    const { Action: action, Package: pkg, Test: test } = event;
    if (action === 'build-output' && typeof event.ImportPath === 'string') {
      const pkg_of = event.ImportPath.split(' ')[0];
      build_output.set(pkg_of, (build_output.get(pkg_of) ?? '') + (event.Output ?? ''));
    }
    if (!pkg || typeof pkg !== 'string' || typeof action !== 'string') continue;
    if (!test) {
      if (action === 'start') {
        running.set(pkg, new Set());
        failed.delete(pkg);
        package_output.set(pkg, '');
      } else if (action === 'output') {
        package_output.set(pkg, (package_output.get(pkg) ?? '') + (event.Output ?? ''));
      } else if (action === 'pass' || action === 'fail') {
        for (const left of running.get(pkg) ?? []) {
          const entry = add(pkg, left, 'failed');
          entry.output = [...(outputs.get(`${pkg}\u0000${left}`) ?? []), package_output.get(pkg) ?? ''];
          failed.add(pkg);
        }
        running.delete(pkg);
        const name = event.FailedBuild ? '(build failed)' : '(package failed)';
        if (action === 'fail' && !failed.has(pkg)) {
          const entry = add(pkg, name, 'error');
          entry.output = [build_output.get(pkg) || build_output.get(event.FailedBuild?.split(' ')[0]) || '', package_output.get(pkg) ?? ''];
        } else if (action === 'pass') {
          for (const known of ['(build failed)', '(package failed)'])
            if (tests.has(`${pkg}\u0000${known}`)) add(pkg, known, 'passed');
        }
      }
      continue;
    }
    if (typeof test !== 'string' || GO_BENCHMARK.test(test)) continue;
    const key = `${pkg}\u0000${test}`;
    if (action === 'run') {
      if (!running.has(pkg)) running.set(pkg, new Set());
      running.get(pkg).add(test);
      outputs.set(key, []);
    } else if (action === 'output') {
      if (!outputs.has(key)) outputs.set(key, []);
      outputs.get(key).push(event.Output ?? '');
    } else if (action === 'pass' || action === 'fail' || action === 'skip') {
      running.get(pkg)?.delete(test);
      if (action === 'fail') failed.add(pkg);
      const status = { pass: 'passed', fail: 'failed', skip: 'skipped' }[action];
      const entry = add(pkg, test, status, seconds(event.Elapsed));
      // what it printed the last time it failed, else its last run
      if (status !== 'passed' || !entry.statuses.some(s => s === 'failed')) entry.output = outputs.get(key) ?? [];
    }
  }
  const failing = new Set(order.filter(e => e.statuses.includes('failed')).map(e => `${e.pkg}\u0000${e.test}`));
  return order.map(({ pkg, test, statuses, time, output }) => {
    const status = mergedStatus(statuses);
    const lines = output.join('').split('\n').filter(l => l.trim() && !GO_FRAME.test(l));
    const text = lines.map(l => l.replace(/^ {4}/, '')).join('\n');
    // the first error it printed: "    codec_test.go:16: varint(300) = ..."; a test fails with its subtests
    const failed_subtest = [...failing].some(key => key.startsWith(`${pkg}\u0000${test}/`));
    const message = (lines.find(l => /^\s+\S+\.go:\d+: /.test(l)) ?? lines[0] ?? (failed_subtest ? 'A subtest failed' : '')).trim();
    const location = message.match(/^(\S+\.go):(\d+): /);
    return makeTest({
      classname: pkg, name: test, path: [pkg, ...test.split('/')], status, time, message, text,
      file: location ? location[1] : '', line: location ? location[2] : '',
    });
  });
}

// ---------------------------------------------------------------------------- TRX

const TRX_STATUSES = {
  passed: 'passed', passedbutrunaborted: 'passed', warning: 'passed', completed: 'passed',
  failed: 'failed', timeout: 'failed', aborted: 'failed',
  error: 'error', disconnected: 'error',
  notexecuted: 'skipped', notrunnable: 'skipped', inconclusive: 'skipped', pending: 'skipped', inprogress: 'skipped',
};

// "00:00:01.2345670" (or "1.00:00:00") in seconds
export function trxDuration(value) {
  const match = String(value ?? '').trim().match(/^(?:(\d+)\.)?(\d+):(\d+):(\d+(?:\.\d+)?)$/);
  if (!match) return 0;
  const [, days, hours, minutes, secs] = match;
  return parseInt(days || '0', 10) * 86400 + parseInt(hours, 10) * 3600 + parseInt(minutes, 10) * 60 + parseFloat(secs);
}

const local = tag => tag.slice(tag.lastIndexOf(':') + 1);
const child = (element, tag) => element?.children.find(c => local(c.tagName) === tag);
function* descendants(element) {
  for (const c of element.children) {
    yield c;
    yield* descendants(c);
  }
}

// A test per <UnitTestResult>, its class from its <UnitTest>'s <TestMethod className>, its name without the class
// (xUnit.net names tests "Namespace.Class.Method"). Passed, failed (also Timeout, Aborted), error, skipped (NotExecuted...)
export function parseTrx(xml) {
  const root = parseXml(xml);
  if (local(root.tagName) !== 'TestRun') throw new XmlError(`its root is <${root.tagName}>, not <TestRun>`);
  const classes = new Map();
  const results = [];
  for (const element of descendants(root)) {
    const tag = local(element.tagName);
    if (tag === 'UnitTest') {
      const method = child(element, 'TestMethod');
      if (method) classes.set(element.attrs.id ?? '', method.attrs.className ?? '');
    } else if (tag === 'UnitTestResult') results.push(element);
  }
  return numbered(results.map(element => {
    // "Kitefin.Tests.Codec, Kitefin.Tests, Version=1.0.0.0": the assembly-qualified name of older MSTest
    const classname = (classes.get(element.attrs.testId ?? '') ?? '').split(',')[0].trim();
    let name = element.attrs.testName ?? '';
    if (classname && name.startsWith(`${classname}.`)) name = name.slice(classname.length + 1);
    const status = TRX_STATUSES[(element.attrs.outcome ?? '').toLowerCase()] ?? 'error';
    const output = child(element, 'Output');
    const error = child(output, 'ErrorInfo');
    const message = error ? textContent(child(error, 'Message') ?? { children: [], text: '' }) : '';
    const stack = error ? textContent(child(error, 'StackTrace') ?? { children: [], text: '' }) : '';
    const location = stack.match(/ in (.+):line (\d+)/);
    const out = name => { const c = child(output, name); return c ? textContent(c) : ''; };
    return makeTest({
      classname, name, path: classname ? [...classname.split('.').filter(Boolean), name] : [name],
      status, time: trxDuration(element.attrs.duration), message: message.trim(), text: [message.trim(), stack.trim()].filter(Boolean).join('\n'),
      stdout: out('StdOut'), stderr: out('StdErr'), file: location ? location[1] : '', line: location ? location[2] : '',
    });
  }));
}

// ---------------------------------------------------------------------------- CTRF

// CTRF 0.3's suites are a list; older reporters wrote "file > describe" in a string
const ctrfSuites = test => Array.isArray(test.suite) ? test.suite.filter(s => s !== null && s !== undefined && s !== '').map(String)
  : typeof test.suite === 'string' && test.suite ? test.suite.split(' > ').map(s => s.trim()).filter(Boolean)
  : [];

// passed, flaky (`flaky`, or a failed attempt before the final pass), failed, skipped (also pending and other: CTRF says
// neither passed nor failed)
export function ctrfStatus(test) {
  if (test.status === 'passed') {
    const attempts = Array.isArray(test.retryAttempts) ? test.retryAttempts : [];
    return test.flaky === true || attempts.some(a => a?.status === 'failed') ? 'flaky' : 'passed';
  }
  return test.status === 'failed' ? 'failed' : 'skipped';
}

const lines = value => Array.isArray(value) ? value.map(String).join('\n') : typeof value === 'string' ? value : '';

// A test per entry of results.tests, its class its suites ("auth > login"), else its file. Durations are in ms.
export function parseCtrf(data) {
  const tests = data?.results?.tests;
  if (!Array.isArray(tests)) throw new Error('no results.tests');
  return numbered(tests.filter(t => t && typeof t === 'object').map(test => {
    const suites = ctrfSuites(test);
    const file = typeof test.filePath === 'string' ? test.filePath : '';
    const classname = suites.length ? suites.join(' > ') : file;
    const name = String(test.name ?? '');
    const status = ctrfStatus(test);
    // a flaky test's failure is that of its last failed attempt
    const failure = status === 'flaky' ? [...(test.retryAttempts ?? [])].reverse().find(a => a?.status === 'failed') ?? {} : test;
    const message = typeof failure.message === 'string' ? failure.message : '';
    const trace = typeof failure.trace === 'string' ? failure.trace : '';
    return makeTest({
      classname, name, path: [...(suites.length ? suites : file ? [file] : []), name], suite: suites[0] ?? '',
      status, time: seconds(test.duration) / 1000, message, text: [message, trace].filter(Boolean).join('\n'),
      failure_type: typeof test.rawStatus === 'string' && test.rawStatus !== test.status ? test.rawStatus : '',
      stdout: lines(test.stdout), stderr: lines(test.stderr), file, line: test.line ?? '',
    });
  }));
}

// ---------------------------------------------------------------------------- TAP

const TAP_POINT = /^(not ok|ok)\b\s*(\d+)?\s*(?:-\s*)?(.*)$/;
const TAP_DIRECTIVE = /(?<!\\)#\s*(skip\S*|todo)\b\s*(.*)$/i;

const tapValue = value => {
  const v = value.trim();
  if (v.length >= 2 && v[0] === "'" && v[v.length - 1] === "'") return v.slice(1, -1).replace(/''/g, "'");
  if (v.length >= 2 && v[0] === '"' && v[v.length - 1] === '"') return v.slice(1, -1);
  return v;
};

// The top-level keys of a test point's YAML block: scalars, and the text of block scalars (`error: |-`)
function tapYaml(block) {
  const values = {};
  if (!block.length) return values;
  const indent = Math.min(...block.filter(l => l.trim()).map(l => l.length - l.trimStart().length));
  let key = null;
  for (const line of block) {
    const own = line.length - line.trimStart().length;
    const match = own === indent && line.trim().match(/^([\w.-]+):\s*(.*)$/);
    if (match) {
      key = match[1];
      values[key] = /^[|>][+-]?$/.test(match[2]) ? '' : tapValue(match[2]);
      if (match[2] !== '' && !/^[|>][+-]?$/.test(match[2])) key = null;
    } else if (key) {
      values[key] += (values[key] ? '\n' : '') + line.slice(indent + 2);
    }
  }
  return values;
}

// A test per test point, "ok", "not ok", with SKIP (skipped) and TODO (skipped when not ok: an expected failure)
// directives. Subtests (indented by 4 spaces) are grouped under the test point that ends them, which isn't a test
// itself unless it failed when none of its subtests did. node:test's duration_ms is the time. "Bail out!" is a test
// that errored.
export function parseTap(text) {
  const pending = new Map(); // level -> test points waiting for the test point that ends their subtest
  const push = (level, ...points) => {
    if (!pending.has(level)) pending.set(level, []);
    pending.get(level).push(...points);
  };
  let in_yaml = null;
  let last = null;
  for (const line of text.split(/\r?\n/)) {
    const stripped = line.replace(/^ +/, '');
    const indent = line.length - stripped.length;
    if (in_yaml !== null) {
      if (stripped.startsWith('...') && indent <= in_yaml) in_yaml = null;
      else if (last) last.yaml.push(line);
      continue;
    }
    if (stripped.startsWith('---') && last && indent >= last.indent) {
      in_yaml = indent;
      continue;
    }
    const level = Math.floor(indent / 4);
    if (stripped.startsWith('Bail out!')) {
      push(level, { path: ['Bail out!'], status: 'error', yaml: [], indent, reason: stripped.slice('Bail out!'.length).trim() });
      last = null;
      continue;
    }
    const match = stripped.match(TAP_POINT);
    if (!match) continue;
    let [, ok, number, description] = match;
    let status = ok === 'ok' ? 'passed' : 'failed';
    let reason = '';
    const directive = description.match(TAP_DIRECTIVE);
    if (directive) {
      description = description.slice(0, directive.index);
      reason = directive[2].trim();
      if (directive[1].toLowerCase().startsWith('skip')) status = 'skipped';
      else if (status === 'failed') status = 'skipped';
    }
    const name = description.trim().replace(/\\#/g, '#') || `#${number ?? (pending.get(level)?.length ?? 0) + 1}`;
    const children = pending.get(level + 1) ?? [];
    pending.delete(level + 1);
    for (const deeper of [...pending.keys()].filter(l => l > level + 1).sort((a, b) => a - b)) {
      children.push(...pending.get(deeper));
      pending.delete(deeper);
    }
    const point = { path: [name], status, yaml: [], indent, reason };
    if (children.length) {
      for (const c of children) c.path = [name, ...c.path];
      push(level, ...children);
      if (status === 'failed' && !children.some(c => c.status === 'failed' || c.status === 'error')) push(level, point);
    } else push(level, point);
    last = point;
  }
  const points = [...pending.keys()].sort((a, b) => a - b).flatMap(level => pending.get(level));
  return numbered(points.map(point => {
    const yaml = tapYaml(point.yaml);
    const duration = parseFloat(yaml.duration_ms);
    const message = yaml.error ?? yaml.message ?? point.reason ?? '';
    const location = (yaml.location ?? yaml.at ?? '').match(/^(.*?):(\d+)(?::\d+)?$/);
    return makeTest({
      classname: point.path.slice(0, -1).join(' > '), name: point.path[point.path.length - 1], path: point.path,
      status: point.status, time: Number.isFinite(duration) ? duration / 1000 : 0,
      message: point.status === 'skipped' ? point.reason || message : message,
      failure_type: yaml.failureType ?? yaml.name ?? '',
      text: point.status === 'failed' || point.status === 'error' ? [message, yaml.stack].filter(Boolean).join('\n') : '',
      file: location ? location[1] : '', line: location ? location[2] : '',
    });
  }));
}

// ---------------------------------------------------------------------------- Allure results

// broken: the test itself failed (an exception other than an assertion's); unknown: the adapter didn't say, e.g. it was
// interrupted: neither passed nor failed, like CTRF's other
const ALLURE_STATUSES = { passed: 'passed', failed: 'failed', broken: 'error', skipped: 'skipped', unknown: 'skipped' };

const allureLabel = (result, name) => (Array.isArray(result.labels) ? result.labels : [])
  .find(label => label && label.name === name && typeof label.value === 'string' && label.value)?.value ?? '';

// The parameters that tell tests apart: not those `excluded` from the test's identity
const allureParameters = result => Array.isArray(result.parameters) ? result.parameters.filter(p => p && typeof p === 'object' && !p.excluded) : [];

// {classname, name} of an Allure result, from its fullName, like allure_names in qaboard/test_reports.py: pytest's
// "tests.test_codec.TestVarint#test_large", JUnit's "com.example.CodecTest.decodes" whose testClass label is the
// class, Allure-JS's "test/codec.test.ts#varint large". Without a fullName: its suites labels, and its name. Parameters
// are added to the name, like pytest's ids, "test_sizes[300]" (not masked or hidden ones: their values are secrets).
export function allureNames(result) {
  const full_name = typeof result.fullName === 'string' ? result.fullName : '';
  let classname, name;
  if (full_name.includes('#')) {
    const at = full_name.indexOf('#');
    [classname, name] = [full_name.slice(0, at), full_name.slice(at + 1)];
  } else if (full_name) {
    const test_class = allureLabel(result, 'testClass');
    [classname, name] = test_class && full_name.startsWith(`${test_class}.`) ? [test_class, full_name.slice(test_class.length + 1)] : ['', full_name];
  } else {
    const suites = ['parentSuite', 'suite', 'subSuite'].map(label => allureLabel(result, label)).filter(Boolean);
    classname = suites.join(' > ') || allureLabel(result, 'testClass') || allureLabel(result, 'package');
    name = String(result.name || '');
  }
  const values = allureParameters(result).filter(p => p.mode !== 'masked' && p.mode !== 'hidden').map(p => String(p.value ?? ''));
  return { classname, name: values.length ? `${name}[${values.join('-')}]` : name };
}

// What makes results the same test, run again (retries): like Allure, its testCaseId (else its fullName) and its
// parameters. Results without either aren't grouped, unless they have the same historyId (what Allure 2 used)
function allureKey(result, index) {
  const identity = result.testCaseId || result.fullName;
  if (typeof identity === 'string' && identity)
    return JSON.stringify(['test', identity, allureParameters(result).map(p => [String(p.name ?? ''), String(p.value ?? '')])]);
  if (typeof result.historyId === 'string' && result.historyId) return JSON.stringify(['history', result.historyId]);
  return JSON.stringify(['result', index]);
}

const isNumber = value => typeof value === 'number' && Number.isFinite(value);
const allureTime = ({ start, stop }) => isNumber(start) && isNumber(stop) && stop >= start ? (stop - start) / 1000 : 0;
const isAllureResult = item => !!item && typeof item === 'object' && !Array.isArray(item)
  && ['status', 'fullName', 'uuid', 'historyId', 'testCaseId'].some(key => key in item);
// the failure Allure shows: the first of `errors`, else the message and trace
const allureFailure = result => {
  const details = result.statusDetails && typeof result.statusDetails === 'object' ? result.statusDetails : {};
  const error = Array.isArray(details.errors) && details.errors[0] && typeof details.errors[0] === 'object' ? details.errors[0] : details;
  return { message: typeof error.message === 'string' ? error.message : '', trace: typeof error.trace === 'string' ? error.trace : '' };
};

// A list of the results Allure's adapters write (<uuid>-result.json files), or one of them: a test per testCaseId (or
// fullName) and parameters, its results its retries, flaky when one failed and another passed (mergedStatus). Statuses:
// passed, failed, broken (error), skipped and unknown (skipped). The time and details are those of its last run, the
// failure of a flaky test that of its last failed run. Steps, attachments and containers aren't read.
export function parseAllure(data) {
  const results = (Array.isArray(data) ? data : [data]).filter(isAllureResult);
  if (!results.length) throw new Error('no Allure results: expected objects like those of <uuid>-result.json files');
  // by their start, the results without one first; then in their order
  const ordered = results.map((result, index) => [result, index])
    .sort(([a, i], [b, j]) => (isNumber(a.start) ? a.start : 0) - (isNumber(b.start) ? b.start : 0) || i - j)
    .map(([result]) => result);
  const runs = new Map();
  ordered.forEach((result, index) => {
    const key = allureKey(result, index);
    if (!runs.has(key)) runs.set(key, []);
    runs.get(key).push(result);
  });
  return numbered([...runs.values()].map(attempts => {
    const last = attempts[attempts.length - 1];
    const statuses = attempts.map(attempt => Object.hasOwn(ALLURE_STATUSES, attempt.status) ? ALLURE_STATUSES[attempt.status] : 'skipped');
    const status = mergedStatus(statuses);
    const failed = attempts.filter((_, i) => statuses[i] === 'failed' || statuses[i] === 'error');
    const { message, trace } = allureFailure(status === 'passed' || status === 'skipped' ? last : failed[failed.length - 1] ?? last);
    const { classname, name } = allureNames(last);
    const suites = ['parentSuite', 'suite', 'subSuite'].map(label => allureLabel(last, label)).filter(Boolean);
    const raw = typeof last.status === 'string' && !['passed', 'failed', 'skipped'].includes(last.status) ? last.status : '';
    return makeTest({
      classname, name, path: [...(suites.length ? suites : classname ? [classname] : []), name], suite: allureLabel(last, 'suite'),
      status, time: allureTime(last), message, failure_type: raw,
      text: status === 'passed' ? '' : [message, trace].filter(Boolean).join('\n'),
    });
  }));
}

// ---------------------------------------------------------------------------- any of them

// keys of an Allure result: they can come after its steps, far into the file
const ALLURE_KEYS = /"(historyId|testCaseId|fullName)"\s*:/;

// The format of a test report, from its content: junit, trx, go, ctrf, tap, allure, or null
export function detectFormat(text) {
  const all = String(text ?? '');
  const start = all.replace(/^[\ufeff \t\r\n]+/, '').slice(0, 2048);
  if (start.startsWith('<')) return /<TestRun[\s>]/.test(start) ? 'trx' : 'junit';
  if (start.startsWith('[')) return all.includes('"status"') || ALLURE_KEYS.test(all) ? 'allure' : null;
  if (start.startsWith('{')) {
    const first = start.split('\n', 1)[0];
    if (first.includes('"Action"')) return 'go';
    if (start.includes('"reportFormat"')) return 'ctrf';
    if (all.includes('"uuid"') && ALLURE_KEYS.test(all)) return 'allure';
    if (start.includes('"results"')) return 'ctrf';
    return null;
  }
  if (/^\s*(TAP version \d+|1\.\.\d+|(not )?ok\b)/m.test(start)) return 'tap';
  return null;
}

const NAMES = { go: 'go test -json', trx: 'TRX', ctrf: 'CTRF', tap: 'TAP', allure: 'Allure results' };

// {tests, error, format}: the tests of a report of any of FORMATS, detected from its content, like parseJunit's
export function parseTestReport(text) {
  if (typeof text !== 'string' || !text.trim()) return { tests: [], error: 'The report is empty', format: null };
  const format = detectFormat(text);
  if (format === null)
    return { tests: [], error: 'This is not a test report: expected JUnit XML, go test -json, TRX, CTRF, TAP or Allure results', format };
  if (format === 'junit') return { ...parseJunit(text), format };
  try {
    const tests = format === 'go' ? parseGo(text)
      : format === 'trx' ? parseTrx(text)
      : format === 'ctrf' ? parseCtrf(JSON.parse(text))
      : format === 'allure' ? parseAllure(JSON.parse(text))
      : parseTap(text);
    return { tests, error: null, format };
  } catch (e) {
    // invalid XML or JSON, or not the shape of the format
    return { tests: [], error: `This is not a valid ${NAMES[format]}${format === 'allure' ? ' file' : ' report'}: ${e.message}`, format };
  }
}
