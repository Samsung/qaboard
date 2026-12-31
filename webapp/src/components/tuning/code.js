// The values to try written as JavaScript, for people who generate them with code instead of listing them.
// It runs in a worker, stopped after a time limit, in an origin of its own (code_runner.js). What it may be:
// - a function body that returns them: `return {gain: range(0, 10)}`, or a list of parameter sets
// - an expression: an arrow function `() => ({...})`, a list `[...]`, an object with comments or unquoted keys
// Helpers it can call, like numpy's: range, linspace, geomspace (`code_helpers`, described in `code_helpers_dts`).
// The worker runs this file alone, from its text: it must not import anything.

// 0.1 + 0.2 => 0.3
const tidy = number => Number(number.toPrecision(12));
const check_count = (name, count) => {
  if (!Number.isInteger(count) || count < 1) throw new RangeError(`${name}: the number of values must be a positive integer, not ${count}`);
  if (count > 100000) throw new RangeError(`${name}: at most 100000 values, not ${count}`);
};

/** Python's range: range(4) => [0, 1, 2, 3], range(1, 10, 3) => [1, 4, 7]. The stop isn't included. */
const range = (start, stop, step = 1) => {
  if (stop === undefined) [start, stop] = [0, start];
  if (![start, stop, step].every(Number.isFinite)) throw new TypeError('range: start, stop and step must be numbers');
  if (step === 0) throw new RangeError('range: step must not be 0');
  const count = Math.max(0, Math.ceil((stop - start) / step));
  check_count('range', count || 1);
  return Array.from({ length: count }, (_, i) => tidy(start + i * step));
};

/** numpy's linspace: `count` values evenly spaced from `start` to `stop`, both included. linspace(0, 1, 5) => [0, 0.25, 0.5, 0.75, 1] */
const linspace = (start, stop, count = 50) => {
  if (![start, stop].every(Number.isFinite)) throw new TypeError('linspace: start and stop must be numbers');
  check_count('linspace', count);
  if (count === 1) return [start];
  return Array.from({ length: count }, (_, i) => tidy(start + (i / (count - 1)) * (stop - start)));
};

/** numpy's geomspace: `count` values evenly spaced on a log scale, both ends included. geomspace(1, 1000, 4) => [1, 10, 100, 1000] */
const geomspace = (start, stop, count = 50) => {
  if (![start, stop].every(Number.isFinite)) throw new TypeError('geomspace: start and stop must be numbers');
  if (start === 0 || stop === 0 || Math.sign(start) !== Math.sign(stop)) throw new RangeError('geomspace: start and stop must be non-zero, with the same sign');
  check_count('geomspace', count);
  if (count === 1) return [start];
  const sign = Math.sign(start);
  const [from, to] = [Math.log(Math.abs(start)), Math.log(Math.abs(stop))];
  return Array.from({ length: count }, (_, i) => tidy(sign * Math.exp(from + (i / (count - 1)) * (to - from))));
};

export const code_helpers = { range, linspace, geomspace };

// For the editor's completions and hovers
export const code_helpers_dts = `
/** Python's range: the stop isn't included. range(4) => [0, 1, 2, 3], range(1, 10, 3) => [1, 4, 7] */
declare function range(stop: number): number[];
declare function range(start: number, stop: number, step?: number): number[];
/** numpy's linspace: count values evenly spaced, both ends included. linspace(0, 1, 5) => [0, 0.25, 0.5, 0.75, 1] */
declare function linspace(start: number, stop: number, count?: number): number[];
/** numpy's geomspace: count values evenly spaced on a log scale, both ends included. geomspace(1, 1000, 4) => [1, 10, 100, 1000] */
declare function geomspace(start: number, stop: number, count?: number): number[];
`;

const helper_names = Object.keys(code_helpers);
const helper_values = Object.values(code_helpers);

// `new Function` adds 2 lines before the code: "function anonymous(...\n) {\n"
const HEADER_LINES = 2;
// The line of the code where it threw, from the stack: "<anonymous>:5:3" in Chrome, "> Function:5:3" in Firefox. Safari's
// doesn't say, but its errors have the line where they were made, and a sourceURL when it's in a file, e.g. a helper's.
export const error_line = (error, offset = 0) => {
  const match = String(error?.stack ?? '').match(/(?:<anonymous>|> Function):(\d+):\d+/);
  const at = match ? Number(match[1]) : Number.isInteger(error?.line) && !error.sourceURL ? error.line : null;
  if (at === null) return null;
  const line = at - HEADER_LINES - offset;
  return line >= 1 ? line : null;
};

// Code that declares a helper's name (`const range = ...`) can't also get it as an argument: it runs without them
const compile = body => {
  try {
    return { run: Function(...helper_names, body), with_helpers: true };
  } catch (error) {
    try {
      return { run: Function(body), with_helpers: false };
    } catch {
      return { error };
    }
  }
};

const call = (compiled, offset) => {
  try {
    let value = compiled.with_helpers ? compiled.run(...helper_values) : compiled.run();
    // `() => ({...})`: the function's result
    if (typeof value === 'function') value = value();
    return { value };
  } catch (error) {
    return { error, line: error_line(error, offset) };
  }
};

const message_of = error => error?.message ? `${error.name && error.name !== 'Error' ? `${error.name}: ` : ''}${error.message}` : String(error);

// this file runs alone in a worker: it imports nothing
const is_object = value => value !== null && typeof value === 'object' && !Array.isArray(value);

// What the code must return: {key: value or [values]}, or a list of those
const shape_error = value => {
  if (is_object(value) || (Array.isArray(value) && value.every(is_object))) return null;
  if (value === undefined) return 'The code returns nothing: end it with return {"parameter": [values]}, or a list of those';
  const shown = (() => { try { return JSON.stringify(value)?.slice(0, 80); } catch { return String(value); } })();
  return `The code returns ${shown}: return {"parameter": [values]}, or a list of those`;
};

// Runs the code: {value} or {error, line}
const run = text => {
  // a function body: `... return {...}`
  const body = compile(text);
  const as_body = body.run ? call(body, 0) : null;
  if (as_body && !as_body.error && as_body.value !== undefined) return { value: as_body.value };
  // an expression: `{a: [1, 2]}`, `[...]`, `() => ({...})`
  const expression = compile(`return (\n${text}\n);`);
  const as_expression = expression.run ? call(expression, 1) : null;
  if (as_expression && !as_expression.error && as_expression.value !== undefined) return { value: as_expression.value };
  // say what's wrong with what they most likely meant
  const meant_body = /\breturn\b/.test(text) || !as_expression;
  const failed = meant_body ? (as_body ?? body) : (as_expression ?? expression);
  if (failed.error) return { error: message_of(failed.error), line: failed.line ?? null };
  return { value: undefined };
};

/**
 * Runs the code people wrote, here and now: only in the worker of code_runner.js, never in the page. Returns {value}
 * with what it returns, if it has the expected shape, or {error, line}: the message, and the line of the code where
 * it threw when the browser says.
 */
export const run_code = text => {
  const { value, error, line = null } = run(text);
  if (error) return { error, line };
  const wrong_shape = shape_error(value);
  return wrong_shape ? { error: wrong_shape, line: null } : { value };
};

/** Whether the code compiles, without running it (that can't hang): null, or {error} */
export const check_code = text => {
  const body = compile(text);
  if (body.run) return null;
  if (compile(`return (\n${text}\n);`).run) return null;
  return { error: message_of(body.error), line: null };
};

/** run_code, for the worker: what the code returns goes back as data (functions or cycles in it would not) */
export const run_code_as_data = text => {
  const result = run_code(text);
  if (result.error) return result;
  try {
    return { value: JSON.parse(JSON.stringify(result.value)) };
  } catch (error) {
    return { error: `The code returns something that isn't data: ${error.message}`, line: null };
  }
};

let monaco_ready = false;
/** For Monaco's `beforeMount`: completions and hovers for the helpers */
export const setup_code_editor = monaco => {
  if (monaco_ready) return;
  const defaults = (monaco?.typescript ?? monaco?.languages?.typescript)?.javascriptDefaults;
  if (!defaults) return;
  monaco_ready = true;
  defaults.addExtraLib(code_helpers_dts, 'ts:qaboard-tuning-helpers.d.ts');
};
