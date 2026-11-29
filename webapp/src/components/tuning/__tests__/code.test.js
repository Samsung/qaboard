/**
 * The values to try written as JavaScript (code.js), and the register lines people paste (registers.js).
 * Run with: cd webapp && npm test -- tuning/__tests__/code
 */
import { evaluate_code, code_helpers, setup_code_editor } from '../code';
import { model_from_text, model_to_parameters, count_combinations, is_code } from '../model';
import { looks_like_registers, convert_register_pastes } from '../registers';
import templates from '../templates';

const { range, linspace, geomspace } = code_helpers;

describe('code that returns the values to try', () => {
  afterEach(() => localStorage.clear());

  it('runs a function body, like the text editor always did', () => {
    expect(evaluate_code('return {a: [1, 2]}')).toEqual({ value: { a: [1, 2] } });
    // implicit globals and several returns, like the previous example
    expect(evaluate_code('samples = 3;\nreturn [...Array(samples).keys()].map(i => ({a: i}))\nreturn {b: 1}')).toEqual({ value: [{ a: 0 }, { a: 1 }, { a: 2 }] });
    const loop = 'const search = []\nfor (let i = 0; i <= 2; i++) {\n  search.push({a: i})\n}\nreturn search';
    expect(evaluate_code(loop).value).toEqual([{ a: 0 }, { a: 1 }, { a: 2 }]);
  });

  it('takes expressions: objects with comments and unquoted keys, lists, arrow functions', () => {
    expect(evaluate_code('{\n  a: [1, 2], // two\n  "b.c": "x",\n}').value).toEqual({ a: [1, 2], 'b.c': 'x' });
    expect(evaluate_code('[{a: 1}, {a: 2},]').value).toEqual([{ a: 1 }, { a: 2 }]);
    expect(evaluate_code('() => ({a: range(3)})').value).toEqual({ a: [0, 1, 2] });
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
    expect(evaluate_code('return {a: linspace(0, 1, 3)}').value).toEqual({ a: [0, 0.5, 1] });
    expect(evaluate_code('const range = [5, 6]\nreturn {a: range}').value).toEqual({ a: [5, 6] });
  });

  it('says why it fails, and on which line', () => {
    const thrown = evaluate_code('const a = 1\nconst b = 2\nreturn {x: [a, b, missing]}');
    expect(thrown.error).toMatch(/ReferenceError: missing is not defined/);
    expect(thrown.line).toBe(3);
    expect(evaluate_code('return {a: [1, 2]').error).toMatch(/SyntaxError/);
    expect(evaluate_code('const a = 1').error).toMatch(/returns nothing/);
    expect(evaluate_code('return 5').error).toMatch(/returns 5/);
    expect(evaluate_code('return [1, 2]').error).toMatch(/returns \[1,2\]/);
  });

  it("doesn't run again code that didn't finish: it would freeze the page each time the form opens", () => {
    // code that froze the page: its marker stayed, since the page was closed while it ran
    const text = 'return {a: 1} // as if it looped forever';
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    expect(evaluate_code(text).value).toEqual({ a: 1 });
    const [key, id] = setItem.mock.calls.at(-1);
    setItem.mockRestore();
    expect(localStorage.getItem(key)).toBe(null);
    // the page opens again
    expect(evaluate_code('return {b: 1}').value).toEqual({ b: 1 });
    localStorage.setItem(key, id);
    expect(evaluate_code(text).error).toMatch(/didn't finish the last time/);
    // other code runs
    expect(evaluate_code('return {a: 2}').value).toEqual({ a: 2 });
  });

  it('the example runs', () => {
    const model = model_from_text(templates.function);
    expect(model.reason).toBe('function');
    expect(count_combinations(model)).toBe(30);
    expect(model_to_parameters(model)).toEqual({ 'my_block.enable': [0, 1], 'my_block.strength': [0, 0.25, 0.5, 0.75, 1], 'my_block.kernel': [3, 5, 7] });
  });

  it('the model keeps the error, and the editor shows code as JavaScript', () => {
    expect(model_from_text('return {a: [x]}')).toMatchObject({ sets: null, reason: 'invalid', error: expect.stringMatching(/x is not defined/), line: 1 });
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
