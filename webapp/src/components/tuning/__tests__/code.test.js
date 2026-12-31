/**
 * The values to try written as JavaScript (code.js), and the register lines people paste (registers.js).
 * Run with: cd webapp && npm test -- tuning/__tests__/code
 */
import { renderHook, waitFor, act, cleanup } from '@testing-library/react';

import { run_code, error_line, code_helpers, setup_code_editor } from '../code';
import { useCodeResult, reset_code_runner, TIMEOUT_MS, timeout_error, worker_url, no_worker_error } from '../code_runner';
// oxlint-disable-next-line import/default -- Vite gives the file's text
import code_source from '../code.js?raw';
import { model_from_text, model_to_parameters, count_combinations, is_code, with_code_result } from '../model';
import { looks_like_registers, convert_register_pastes } from '../registers';
import templates from '../templates';

const { range, linspace, geomspace } = code_helpers;

describe('code that returns the values to try', () => {
  it('runs a function body, like the text editor always did', () => {
    expect(run_code('return {a: [1, 2]}')).toEqual({ value: { a: [1, 2] } });
    // implicit globals and several returns, like the previous example
    expect(run_code('samples = 3;\nreturn [...Array(samples).keys()].map(i => ({a: i}))\nreturn {b: 1}')).toEqual({ value: [{ a: 0 }, { a: 1 }, { a: 2 }] });
    const loop = 'const search = []\nfor (let i = 0; i <= 2; i++) {\n  search.push({a: i})\n}\nreturn search';
    expect(run_code(loop).value).toEqual([{ a: 0 }, { a: 1 }, { a: 2 }]);
  });

  it('takes expressions: objects with comments and unquoted keys, lists, arrow functions', () => {
    expect(run_code('{\n  a: [1, 2], // two\n  "b.c": "x",\n}').value).toEqual({ a: [1, 2], 'b.c': 'x' });
    expect(run_code('[{a: 1}, {a: 2},]').value).toEqual([{ a: 1 }, { a: 2 }]);
    expect(run_code('() => ({a: range(3)})').value).toEqual({ a: [0, 1, 2] });
  });

  it('has helpers like numpy, and works without them when the code declares the same names', () => {
    expect(range(4)).toEqual([0, 1, 2, 3]);
    expect(range(1, 10, 3)).toEqual([1, 4, 7]);
    expect(range(1, 0, -0.25)).toEqual([1, 0.75, 0.5, 0.25]);
    expect(range(0, 0.3, 0.1)).toEqual([0, 0.1, 0.2]);
    expect(linspace(0, 1, 5)).toEqual([0, 0.25, 0.5, 0.75, 1]);
    expect(linspace(0, 0.3, 4)).toEqual([0, 0.1, 0.2, 0.3]);
    expect(geomspace(1, 1000, 4)).toEqual([1, 10, 100, 1000]);
    expect(() => range(0, 1, 0)).toThrow(/step/);
    expect(() => geomspace(0, 1, 3)).toThrow(/non-zero/);
    expect(run_code('return {a: linspace(0, 1, 3)}').value).toEqual({ a: [0, 0.5, 1] });
    expect(run_code('const range = [5, 6]\nreturn {a: range}').value).toEqual({ a: [5, 6] });
  });

  it('says why it fails, and on which line', () => {
    const thrown = run_code('const a = 1\nconst b = 2\nreturn {x: [a, b, missing]}');
    expect(thrown.error).toMatch(/ReferenceError: missing is not defined/);
    expect(thrown.line).toBe(3);
    expect(run_code('return {a: [1, 2]').error).toMatch(/SyntaxError/);
    expect(run_code('const a = 1').error).toMatch(/returns nothing/);
    expect(run_code('return 5').error).toMatch(/returns 5/);
    expect(run_code('return [1, 2]').error).toMatch(/returns \[1,2\]/);
  });

  it('says on which line in Firefox and Safari too, from their errors', () => {
    const firefox = { stack: 'anonymous@blob:null/1ef1 line 2 > Function:4:16\n@blob:null/1ef1:3:8\n', lineNumber: 4 };
    expect(error_line(firefox)).toBe(2);
    expect(error_line(firefox, 1)).toBe(1);
    const safari = { stack: 'anonymous@\nglobal code@blob:null/525b:3:9', line: 4, column: 23 };
    expect(error_line(safari)).toBe(2);
    // thrown by a helper: the line where people called it, or none
    expect(error_line({ stack: 'range@blob:null/1ef1:12:5\nanonymous@blob:null/1ef1 line 2 > Function:5:16\n' })).toBe(3);
    expect(error_line({ ...safari, sourceURL: 'blob:null/525b' })).toBe(null);
  });

  it('the example runs', () => {
    const model = with_code_result(model_from_text(templates.function), run_code(templates.function));
    expect(model.reason).toBe('function');
    expect(count_combinations(model)).toBe(30);
    expect(model_to_parameters(model)).toEqual({ 'my_block.enable': [0, 1], 'my_block.strength': [0, 0.25, 0.5, 0.75, 1], 'my_block.kernel': [3, 5, 7] });
  });

  it('the model keeps the error, and the editor shows code as JavaScript', () => {
    // code isn't run to read the text: it runs in a worker, and its result or error comes after
    const code = model_from_text('return {a: [x]}');
    expect(code).toEqual({ sets: null, text: 'return {a: [x]}', reason: 'function' });
    expect(model_to_parameters(code)).toBe(null);
    expect(count_combinations(code)).toBe(null);
    expect(with_code_result(code, { pending: true })).toMatchObject({ reason: 'function', pending: true });
    expect(model_to_parameters(with_code_result(code, { pending: true }))).toBe(null);
    expect(with_code_result(code, run_code(code.text))).toMatchObject({ sets: null, reason: 'invalid', error: expect.stringMatching(/x is not defined/), line: 1 });
    expect(model_to_parameters(with_code_result(code, { value: { a: 1 } }))).toEqual({ a: [1] });
    // code that doesn't compile says so at once
    expect(model_from_text('return {a: [1, 2}')).toMatchObject({ reason: 'invalid', error: expect.stringMatching(/SyntaxError/) });
    expect(model_from_text('{"a": [1, ')).toMatchObject({ reason: 'invalid', error: expect.stringMatching(/^Not valid JSON/) });
    expect(is_code(model_from_text('{"a": [1, '))).toBe(false);
    expect(is_code(model_from_text('return {a: [x]}'))).toBe(true);
    expect(is_code(model_from_text('{a: [1, 2]}'))).toBe(true);
    expect(is_code(model_from_text('{"a": [1, 2]}'))).toBe(false);
  });

  it('declares the helpers to the editor', () => {
    const defaults = { addExtraLib: vi.fn() };
    setup_code_editor({ typescript: { javascriptDefaults: defaults } });
    expect(defaults.addExtraLib.mock.calls[0][0]).toMatch(/declare function linspace/);
  });
});

describe('code runs in a worker, stopped when it takes too long', () => {
  // a Worker that runs the script of its URL, as a classic script with its own `self`, and answers, or never: like
  // code that loops forever
  const fake_worker = ({ answers }) => {
    const workers = [];
    class FakeWorker extends EventTarget {
      constructor(url) {
        super();
        this.url = url;
        this.terminated = false;
        workers.push(this);
        const listeners = [];
        const scope = {
          addEventListener: (type, listener) => listeners.push(listener),
          postMessage: data => setTimeout(() => !this.terminated && this.dispatchEvent(new MessageEvent('message', { data })), 10),
        };
        Function('self', decodeURIComponent(url.slice(url.indexOf(',') + 1)))(scope);
        this.receive = data => listeners.forEach(listener => listener({ data }));
      }
      postMessage(data) {
        if (answers) this.receive(data);
      }
      terminate() { this.terminated = true; }
    }
    vi.stubGlobal('Worker', FakeWorker);
    return workers;
  };
  afterEach(() => {
    // unmounted first: without the fake Worker, they would run the endless code here
    cleanup();
    reset_code_runner();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('gives what the code returns, after a moment', async () => {
    fake_worker({ answers: true });
    const { result, rerender } = renderHook(({ text }) => useCodeResult(text), { initialProps: { text: 'return {a: range(2)}' } });
    expect(result.current).toEqual({ pending: true });
    await waitFor(() => expect(result.current).toEqual({ value: { a: [0, 1] } }));
    rerender({ text: null });
    expect(result.current).toBe(null);
  });

  it("runs the code in an origin of its own, without the person's session", async () => {
    const workers = fake_worker({ answers: true });
    const { result } = renderHook(() => useCodeResult('const a = {}\na.self = a\nreturn {x: [a]}'));
    // a data: URL: a worker loaded from QA-Board's URLs would have its origin, and send its cookies
    expect(workers[0].url).toBe(worker_url);
    expect(worker_url).toMatch(/^data:text\/javascript/);
    // what isn't data doesn't go back to the page
    await waitFor(() => expect(result.current.error).toMatch(/isn't data/));
    // the worker runs code.js alone
    expect(code_source).not.toMatch(/^\s*import\b/m);
  });

  it("doesn't run the code in the page when the worker can't start", async () => {
    vi.stubGlobal('Worker', class { constructor() { throw new Error('blocked'); } });
    const { result } = renderHook(() => useCodeResult('return {a: [1]}'));
    await waitFor(() => expect(result.current).toEqual({ error: no_worker_error, line: null }));
  });

  it('stops code that runs too long, and the page goes on', async () => {
    vi.useFakeTimers();
    const workers = fake_worker({ answers: false });
    const { result } = renderHook(() => useCodeResult('while (true) {}\nreturn {a: 1}'));
    expect(result.current).toEqual({ pending: true });
    await act(async () => { vi.advanceTimersByTime(TIMEOUT_MS + 1); });
    expect(result.current).toEqual({ error: timeout_error, line: null });
    expect(workers[0].terminated).toBe(true);
  });

  it('stops the run of text people already changed', async () => {
    vi.useFakeTimers();
    const workers = fake_worker({ answers: false });
    const { result, rerender } = renderHook(({ text }) => useCodeResult(text), { initialProps: { text: 'while (true) {} // 1' } });
    rerender({ text: 'while (true) {} // 2' });
    expect(workers[0].terminated).toBe(true);
    expect(workers).toHaveLength(2);
    await act(async () => { vi.advanceTimersByTime(TIMEOUT_MS + 1); });
    expect(result.current.error).toBe(timeout_error);
  });
});

describe('pasted registers', () => {
  it('converts register lines, not code', () => {
    expect(looks_like_registers('block.a=1000\nblock.hal|b="text"\nblock.def|c=on')).toBe(true);
    expect(looks_like_registers('// from CDE\nmixer.hal|gain=[1 2\n 0 0 ]\nblock.a=-1.5e3')).toBe(true);
    for (const code of [
      templates.function,
      'samples = 10;',
      'const values = [1, 2, 4];\nreturn values.map(v => ({"block.gain": v}))',
      'for (let i = 0; i <= 3; i++) {\n  search.push({a: i})\n}',
      'a = b + 1',
      'x == 1',
      '"a": [1, 2]',
    ]) expect(looks_like_registers(code)).toBe(false);
  });

  // a Monaco editor, enough for convert_register_pastes
  const fake_editor = text => {
    let value = text;
    const listeners = [];
    return {
      onDidPaste: listener => { listeners.push(listener); return { dispose() {} }; },
      getModel: () => ({ getValueInRange: ({ start, end }) => value.slice(start, end) }),
      executeEdits: (_, [{ range, text: replacement }]) => { value = value.slice(0, range.start) + replacement + value.slice(range.end); },
      paste: (start, end) => listeners.forEach(listener => listener({ range: { start, end } })),
      value: () => value,
    };
  };

  it('converts only what is pasted, and leaves pasted code as it is', () => {
    const editor = fake_editor('{\nblock.a=1\nblock.hal|b=2\n}');
    convert_register_pastes(editor);
    editor.paste(2, 25);
    expect(editor.value()).toBe('{\n"block.a": [1],\n"block.b": [2]\n}');
    const code = 'samples = 10;\nreturn {a: range(samples)}';
    const other = fake_editor(code);
    convert_register_pastes(other);
    other.paste(0, code.length);
    expect(other.value()).toBe(code);
  });
});
