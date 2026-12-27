/**
 * Test reports of other formats than JUnit XML (go test -json, TRX, CTRF, TAP, Allure), read into the JUnit viewer's tests
 * (junit/formats.js). Run with: cd webapp && npm test -- testReports
 */
import fs from 'node:fs';
import path from 'node:path';

import { detectFormat, parseAllure, parseCtrf, parseGo, parseTap, parseTestReport, parseTrx, trxDuration } from '../junit/formats';
import { parseJunit, mergeJunitReports } from '../junit/parse';
import { buildTree, compareTests } from '../junit/model';

// shared with tests/test_test_reports.py: qaboard/test_reports.py reads them the same way
const FIXTURES = path.join(import.meta.dirname, '../../../../tests/fixtures/test-reports');
const fixture = name => fs.readFileSync(path.join(FIXTURES, name), 'utf-8');
const expectations = fs.readdirSync(FIXTURES).filter(name => name.endsWith('.expected.json')).sort().map(name => JSON.parse(fixture(name)));
const round = time => Math.round(time * 1e6) / 1e6;

describe.each(expectations.map(e => [e.report, e]))('%s', (_, expected) => {
  const parsed = parseTestReport(fixture(expected.report));

  it('reads the tests like Python does', () => {
    expect(parsed.error).toBeNull();
    expect(parsed.format).toBe(expected.format);
    expect(parsed.tests.map(({ id, status, time }) => ({ id, status, time: round(time) }))).toEqual(expected.tests);
    const counts = status => parsed.tests.filter(t => t.status === status).length;
    expect({ tests: parsed.tests.length, passed: counts('passed'), failed: counts('failed'), errors: counts('error'), skipped: counts('skipped'), flaky: counts('flaky') }).toEqual(expected.metrics);
  });

  it('gives every test what the viewer shows', () => {
    for (const test of parsed.tests) {
      // go's subtests are a path under their test: TestVarint, large
      expect(test.name.endsWith(test.path[test.path.length - 1])).toBe(true);
      expect(typeof test.message).toBe('string');
    }
    const failing = parsed.tests.filter(test => test.status === 'failed' || test.status === 'error');
    expect(failing.filter(test => !test.message)).toEqual([]);
    // the tree and the comparison with the reference work on them
    expect(buildTree(compareTests(parsed.tests, parsed.tests)).counts.tests).toBe(parsed.tests.length);
  });
});

it('has the five formats', () => expect(expectations.map(e => e.format).sort()).toEqual(['allure', 'ctrf', 'go', 'tap', 'trx']));

describe('go test -json', () => {
  const tests = parseTestReport(fixture('go-test.json')).tests;
  const byName = name => tests.find(t => t.name === name);

  it('groups tests by package then subtest, and says the first error', () => {
    expect(byName('TestVarint/large').path).toEqual(['example.com/kitefin/codec', 'TestVarint', 'large']);
    expect(byName('TestVarint/large').message).toBe('codec_test.go:16: varint(300) = [172], want [172 2]');
    expect(byName('TestVarint/large')).toMatchObject({ file: 'codec_test.go', line: '16' });
    expect(byName('TestConnect').stdout).toBe('');
  });

  it("says why a package didn't build", () => {
    expect(byName('(build failed)').text).toContain('undefined: undefined');
  });

  it('keeps the failure of a flaky test', () => {
    expect(byName('TestRetryFlaky').message).toContain('connection reset by peer');
  });

  it('fails the tests a package left running, and errors packages that failed without a failed test', () => {
    const events = [
      { Action: 'start', Package: 'm/p' },
      { Action: 'run', Package: 'm/p', Test: 'TestA' },
      { Action: 'pass', Package: 'm/p', Test: 'TestA', Elapsed: 0.5 },
      { Action: 'run', Package: 'm/p', Test: 'TestB' },
      { Action: 'output', Package: 'm/p', Test: 'TestB', Output: 'panic: boom\n' },
      { Action: 'fail', Package: 'm/p', Elapsed: 0.6 },
      { Action: 'start', Package: 'm/q' },
      { Action: 'run', Package: 'm/q', Test: 'BenchmarkX' },
      { Action: 'pass', Package: 'm/q', Test: 'BenchmarkX' },
      { Action: 'fail', Package: 'm/q', Elapsed: 0.1 },
    ];
    const parsed = parseGo(`${events.map(e => JSON.stringify(e)).join('\n')}\nnot json\n`);
    expect(parsed.map(({ id, status, time }) => [id, status, time])).toEqual([
      ['m/p::TestA', 'passed', 0.5], ['m/p::TestB', 'failed', 0], ['m/q::(package failed)', 'error', 0],
    ]);
    expect(parsed[1].message).toBe('panic: boom');
  });

  it('makes a package that fails then passes flaky', () => {
    const events = [{ Action: 'start', Package: 'm/p' }, { Action: 'fail', Package: 'm/p' }, { Action: 'start', Package: 'm/p' }, { Action: 'pass', Package: 'm/p' }];
    expect(parseGo(events.map(e => JSON.stringify(e)).join('\n')).map(t => [t.id, t.status])).toEqual([['m/p::(package failed)', 'flaky']]);
  });
});

describe('TRX', () => {
  const tests = parseTestReport(fixture('dotnet.trx')).tests;

  it('names tests by their class, with the error, stack and output', () => {
    const failed = tests.find(t => t.name === 'Varint_Encodes(value: 300)');
    expect(failed.path).toEqual(['Kitefin', 'Tests', 'CodecTests', 'Varint_Encodes(value: 300)']);
    expect(failed.message).toBe('Assert.Equal() Failure: Collections differ');
    expect(failed.text).toContain('CodecTests.cs:line 27');
    expect(failed).toMatchObject({ file: '/src/Kitefin.Tests/CodecTests.cs', line: '27' });
    expect(tests.find(t => t.name === 'Connect_RetriesOnReset').stdout).toContain('retrying after reset');
  });

  it('reads durations and results without definitions', () => {
    expect(trxDuration('00:00:01.5000000')).toBe(1.5);
    expect(trxDuration('1.00:00:02.5')).toBe(86402.5);
    expect(trxDuration('')).toBe(0);
    const trx = '<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results>'
      + '<UnitTestResult testId="1" testName="A" outcome="Error" duration="1.00:00:02.5"/>'
      + '<UnitTestResult testId="2" testName="A" outcome="Inconclusive"/></Results></TestRun>';
    expect(parseTrx(trx).map(({ id, status, time }) => [id, status, time])).toEqual([['A', 'error', 86402.5], ['A #2', 'skipped', 0]]);
    expect(() => parseTrx('<testsuites/>')).toThrow(/TestRun/);
  });
});

describe('CTRF', () => {
  it('shows the failed attempt of a flaky test, and the file of tests without suites', () => {
    const tests = parseTestReport(fixture('ctrf-report.json')).tests;
    expect(tests[0]).toMatchObject({ status: 'flaky', path: ['auth', 'login', 'user can log in'], file: 'tests/auth/login.spec.ts', line: '12' });
    expect(tests[0].message).toMatch(/^Timeout 5000ms exceeded/);
    expect(tests[1].stdout).toBe('submitting the form');
    expect(tests.find(t => t.name === 'renders the dashboard').failure_type).toBe('interrupted');
    expect(tests[tests.length - 1].path).toEqual(['tests/health.spec.ts', 'health check endpoint']);
  });

  it('reads older reporters, without reportFormat and with suites in a string', () => {
    const data = { results: { tool: { name: 'jest' }, tests: [
      { name: 'adds', status: 'passed', duration: 12, suite: 'math.test.js > math' },
      { name: 'retried', status: 'passed', duration: 5, retryAttempts: [{ attempt: 1, status: 'failed' }] },
      { name: 'todo', status: 'pending', duration: 0 },
    ] } };
    expect(detectFormat(JSON.stringify(data))).toBe('ctrf');
    expect(parseCtrf(data).map(({ id, status, time }) => [id, status, time])).toEqual([
      ['math.test.js > math::adds', 'passed', 0.012], ['retried', 'flaky', 0.005], ['todo', 'skipped', 0],
    ]);
    expect(() => parseCtrf({ results: [] })).toThrow(/results.tests/);
  });
});

describe('TAP', () => {
  it('reads directives, subtests and Bail out!, like Python does', () => {
    const tap = [
      'TAP version 14', '1..5',
      'ok 1 - adds',
      'not ok 2 - divides # TODO not yet',
      'ok 3 # skip no GPU',
      '# Subtest: parser',
      '    ok 1 - reads',
      '    1..1',
      'not ok 4 - parser',
      'not ok 5 - writes',
      '  ---',
      '  message: "expected 2"',
      '  ...',
      'Bail out! the database is gone',
    ].join('\n');
    expect(detectFormat(tap)).toBe('tap');
    const tests = parseTap(tap);
    expect(tests.map(t => [t.id, t.status])).toEqual([
      ['adds', 'passed'], ['divides', 'skipped'], ['#3', 'skipped'], ['parser::reads', 'passed'], ['parser', 'failed'],
      ['writes', 'failed'], ['Bail out!', 'error'],
    ]);
    expect(tests[2].message).toBe('no GPU');
    expect(tests[5].message).toBe('expected 2');
  });

  it("reads node:test's errors and locations", () => {
    const failed = parseTestReport(fixture('node.tap')).tests.find(t => t.name === 'encodes 300');
    expect(failed.message).toBe('Expected values to be strictly deep-equal:');
    expect(failed.text).toContain('codec.test.mjs:11:38');
    expect(failed).toMatchObject({ file: '/home/ci/kitefin/test/codec.test.mjs', line: '11', failure_type: 'testCodeFailure' });
  });
});

describe('Allure results', () => {
  const folder = path.join(FIXTURES, 'allure-results');
  const results = fs.readdirSync(folder).filter(name => name.endsWith('-result.json')).sort().map(name => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf-8')));
  const tests = parseTestReport(fixture('allure-results.json')).tests;
  const byName = name => tests.find(t => t.name === name);

  it('reads the allure-results/ folder like the file that holds its results', () => {
    const expected = expectations.find(e => e.format === 'allure');
    expect(parseAllure(results).map(({ id, status, time }) => ({ id, status, time: round(time) }))).toEqual(expected.tests);
  });

  it('shows tests under their suites, with their failure', () => {
    expect(byName('test_large')).toMatchObject({ path: ['tests', 'test_codec', 'TestVarint', 'test_large'], suite: 'test_codec' });
    expect(byName('test_large').message).toMatch(/^AssertionError: varint\(300\) should fit in one byte/);
    expect(byName('test_large').text).toContain('tests/test_codec.py:31: AssertionError');
    expect(byName('test_decode_truncated')).toMatchObject({ status: 'error', failure_type: 'broken', message: 'ValueError: truncated varint' });
    expect(byName('test_gpu_decoder').message).toBe('Skipped: no GPU on this runner');
    // a flaky test's failure is that of its failed run
    expect(byName('test_connect').message).toMatch(/^AssertionError: connection reset by peer/);
    expect(byName('test_roundtrip')).toMatchObject({ message: '', text: '' });
  });

  it('reads a result alone, even with its keys after long steps', () => {
    expect(parseTestReport(JSON.stringify(results[0])).tests).toHaveLength(1);
    const long = { name: 'a', status: 'passed', steps: Array(200).fill({ name: 'step', status: 'passed' }), uuid: 'u', fullName: 'm#a' };
    expect(detectFormat(JSON.stringify(long))).toBe('allure');
    expect(detectFormat(JSON.stringify({ uuid: 'u', results: [] }))).toBe('ctrf');
  });

  it('names tests of other adapters like Python does', () => {
    const others = [
      { fullName: 'com.kitefin.CodecTest.decodes', name: 'decodes()', status: 'passed', start: 1000, stop: 1250,
        labels: [{ name: 'testClass', value: 'com.kitefin.CodecTest' }, { name: 'testMethod', value: 'decodes' }] },
      { fullName: 'com.kitefin.Other.run', name: 'run', status: 'unknown' },
      { fullName: 'test/codec.test.ts#varint encodes 300', name: 'encodes 300', status: 'broken',
        statusDetails: { message: 'ignored', errors: [{ message: 'expected 2 bytes', trace: 'at codec.test.ts:12' }] } },
      { name: 'renders', status: 'failed', labels: [{ name: 'parentSuite', value: 'web' }, { name: 'suite', value: 'dashboard' }] },
      { name: 'loose', status: 'skipped' },
      { fullName: 'm#login', status: 'passed', parameters: [{ name: 'user', value: 'alice' }, { name: 'password', value: 'hunter2', mode: 'masked' }] },
      { fullName: 'm#login', status: 'passed', parameters: [{ name: 'user', value: 'alice' }, { name: 'password', value: 'swordfish', mode: 'masked' }] },
      { fullName: 'm#seeded', status: 'passed', parameters: [{ name: 'seed', value: '1', excluded: true }] },
    ];
    const parsed = parseAllure(others);
    expect(parsed.map(({ id, status, time }) => [id, status, time])).toEqual([
      ['com.kitefin.Other.run', 'skipped', 0],
      ['test/codec.test.ts::varint encodes 300', 'error', 0],
      ['web > dashboard::renders', 'failed', 0],
      ['loose', 'skipped', 0],
      ['m::login[alice]', 'passed', 0],
      ['m::login[alice] #2', 'passed', 0],
      ['m::seeded', 'passed', 0],
      ['com.kitefin.CodecTest::decodes', 'passed', 0.25],
    ]);
    expect(parsed[0].failure_type).toBe('unknown');
    expect(parsed[1]).toMatchObject({ message: 'expected 2 bytes', text: 'expected 2 bytes\nat codec.test.ts:12' });
  });

  it('makes retries one test, by their start', () => {
    const result = (status, start, more = {}) => ({ fullName: 'm#t', status, start, stop: start + 10, ...more });
    expect(parseAllure([result('passed', 200), result('failed', 100)]).map(t => t.status)).toEqual(['flaky']);
    expect(parseAllure([result('broken', 100), result('failed', 200)]).map(t => t.status)).toEqual(['failed']);
    expect(parseAllure([result('skipped', 100), result('passed', 200)]).map(t => t.status)).toEqual(['passed']);
    const history = [{ name: 't', historyId: 'h', status: 'failed', start: 1 }, { name: 't', historyId: 'h', status: 'passed', start: 2 }];
    expect(parseAllure(history).map(t => [t.id, t.status])).toEqual([['t', 'flaky']]);
    const renamed = [{ testCaseId: 'c', fullName: 'm#old', status: 'failed', start: 1 }, { testCaseId: 'c', fullName: 'm#new', status: 'passed', start: 2 }];
    expect(parseAllure(renamed).map(t => [t.id, t.status])).toEqual([['m::new', 'flaky']]);
  });

  it('says what are not results', () => {
    for (const data of [[], [1, 2], [{ a: 1 }], 'text']) expect(() => parseAllure(data)).toThrow(/no Allure results/);
    expect(parseTestReport('[{"a": 1}]').error).toMatch(/not a test report/);
    expect(parseTestReport('[{"status": "passed"}').error).toMatch(/not a valid Allure results file/);
  });
});

describe('parseTestReport', () => {
  it('reads JUnit XML as parseJunit does', () => {
    const xml = fs.readFileSync(path.join(FIXTURES, '../junit/junit.xml'), 'utf-8');
    expect(parseTestReport(xml)).toEqual({ ...parseJunit(xml), format: 'junit' });
  });

  it('says what is not a test report', () => {
    for (const text of ['hello', '{"a": 1}', '[1, 2]'])
      expect(parseTestReport(text).error).toMatch(/not a test report/);
    expect(parseTestReport('').error).toBe('The report is empty');
    expect(parseTestReport('{"Action": "run"').tests).toEqual([]);
    expect(parseTestReport('{"reportFormat": "CTRF", "results": 3}').error).toMatch(/not a valid CTRF report/);
    expect(parseTestReport('<TestRun><Results>').error).toMatch(/not a valid TRX report/);
  });

  it('adds up reports of different formats', () => {
    const reports = ['go-test.json', 'dotnet.trx'].map(name => parseTestReport(fixture(name)).tests);
    expect(mergeJunitReports(reports)).toHaveLength(14);
  });
});
