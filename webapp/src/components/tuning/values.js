// What people type as the values to try, read in one place: the table's tags, the range filler and pasted text.
// When the project describes the parameter (its params() hook, params.js), the same function checks the value against
// that description: {type, min, max, categories, shape, readonly}.

import { is_number } from '../../utils/types';

const number_pattern = /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i;
export const is_number_text = text => number_pattern.test(String(text).trim());

// Registers are often pasted as [1 2 3], matrices with a row per line
const register_list = trimmed => {
  if (!/^\[[^[\]{}",]*\]$/.test(trimmed)) return undefined;
  const rows = trimmed.slice(1, -1).split(/\r?\n/).map(row => row.trim().split(/\s+/).filter(Boolean)).filter(row => row.length > 0);
  if (rows.length === 0 || !rows.flat().every(is_number_text)) return undefined;
  return rows.length === 1 ? rows[0].map(Number) : rows.map(row => row.map(Number));
};

/**
 * Reads one value as typed: numbers, true/false and null stay what they are, "1" in quotes is text, a list like
 * [[0, 1], [1, 0]] is one value (a matrix). Returns {value, error}: with an error, `value` is what we keep anyway
 * (the text), like the JSON editor always did, and `error` says what looks wrong.
 * `description`: the parameter as the project describes it ({type, min, max, categories, shape, readonly}): a value it
 * refuses has an `error` too (check_value).
 */
export const parse_value = (text, description = undefined) => {
  const read = typed_value(text, description);
  if (read.error || !description) return read;
  return { value: read.value, error: check_value(read.value, description) };
};

/**
 * parse_value without the project's checks: {value, error}. The description only says how to read what looks like a
 * number: 2.0 is text for a String, and the option "2.0" of a Categorical.
 */
export const typed_value = (text, description = undefined) => {
  const read = read_value(text);
  const { type, categories, shape, mixed } = description ?? {};
  // as Python writes them
  if (type === 'Bool' && !mixed && !shape?.length && /^(True|False)$/.test(read.value)) return { value: read.value === 'True', error: null };
  if (read.error || mixed || shape?.length || !['number', 'boolean'].includes(typeof read.value)) return read;
  const trimmed = String(text).trim();
  if (type === 'String') return { value: trimmed, error: null };
  const option = type === 'Categorical' ? categories?.find(c => String(c) === trimmed) : undefined;
  return option === undefined ? read : { value: option, error: null };
};

const read_value = text => {
  const trimmed = String(text ?? '').trim();
  if (trimmed === '') return { value: '', error: 'Empty value' };
  if (is_number_text(trimmed)) return { value: Number(trimmed), error: null };
  if (trimmed === 'true') return { value: true, error: null };
  if (trimmed === 'false') return { value: false, error: null };
  if (trimmed === 'null') return { value: null, error: null };
  if (/^[[{"]/.test(trimmed)) {
    try {
      return { value: JSON.parse(trimmed), error: null };
    } catch {
      const list = register_list(trimmed);
      if (list !== undefined) return { value: list, error: null };
      return {
        value: trimmed,
        error: trimmed.startsWith('"') ? 'Unclosed quote: it is kept as text' : 'Not a valid list: check the brackets and commas. It is kept as text',
      };
    }
  }
  return { value: trimmed, error: null };
};

const known_types = ['Integer', 'Real', 'Bool', 'String', 'Categorical'];

const cells = (value, shape) => {
  if (shape.length === 0) return [value];
  if (!Array.isArray(value)) return null;
  // a matrix of one row may be written as a flat list: [0, 0, 0] for shape [1, 3]
  if (shape.length === 2 && shape[0] === 1 && value.length === shape[1] && !value.some(Array.isArray)) return value;
  if (value.length !== shape[0]) return null;
  const inner = value.map(row => cells(row, shape.slice(1)));
  return inner.some(row => row === null) ? null : inner.flat();
};

/**
 * Why the project's description of a parameter refuses a value, or null: the type, the range, the options, a matrix's
 * shape, read-only parameters. Basic checks only: whether values go together is the project's code to say.
 */
export const check_value = (value, description) => {
  const { type, min, max, categories, shape, readonly, mixed } = description ?? {};
  if (readonly) return 'read-only: the project sets it';
  // (a type for a later version of this page)
  if (mixed || (type && !known_types.includes(type))) return null;
  if (shape?.length) {
    const flat = cells(value, shape);
    if (flat === null) return `${compact_json(value)} is not a ${shape.join('×')} matrix`;
    for (const cell of flat) {
      const error = check_value(cell, { type, min, max, categories });
      if (error) return `in the matrix: ${error}`;
    }
    return null;
  }
  const shown = typeof value === 'string' ? value : compact_json(value);
  if (type === 'Integer' && !(is_number(value) && Number.isInteger(value))) return `${shown} is not a whole number`;
  if (type === 'Real' && !is_number(value)) return `${shown} is not a number`;
  if (type === 'Bool' && typeof value !== 'boolean') return `${shown} is not true or false`;
  if (type === 'String' && typeof value !== 'string') return `${shown} is not text`;
  if (type === 'Categorical' && Array.isArray(categories) && !categories.some(c => c === value || String(c) === String(value)))
    return `${shown} is not one of ${categories.length > 8 ? `the ${categories.length} options: ${categories.slice(0, 6).join(', ')}…` : categories.join(', ')}`;
  if (is_number(value) && is_number(min) && value < min) return `${shown} is below the minimum, ${min}`;
  if (is_number(value) && is_number(max) && value > max) return `${shown} is above the maximum, ${max}`;
  return null;
};

/** JSON on one line, spaced like people write it: [[0, 1], {"a": 1}] */
export const compact_json = value => {
  if (Array.isArray(value)) return `[${value.map(compact_json).join(', ')}]`;
  if (value !== null && typeof value === 'object') return `{${Object.entries(value).map(([key, v]) => `${JSON.stringify(key)}: ${compact_json(v)}`).join(', ')}}`;
  return JSON.stringify(value) ?? 'null';
};

/** "1, 2, [3, 4], a b" => ["1", "2", "[3, 4]", "a b"]: commas, semicolons and new lines separate values, except inside lists and quotes */
export const split_values = text => {
  const parts = [];
  let current = '';
  let depth = 0;
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (quoted) {
      current += char;
      if (char === '\\') current += text[++i] ?? '';
      else if (char === '"') quoted = false;
      continue;
    }
    if (char === '"') quoted = true;
    if (char === '[' || char === '{') depth++;
    if (char === ']' || char === '}') depth = Math.max(0, depth - 1);
    if (depth === 0 && (char === ',' || char === '\n' || char === '\r' || char === ';')) {
      parts.push(current);
      current = '';
    } else {
      current += char;
    }
  }
  parts.push(current);
  return parts.map(part => part.trim()).filter(Boolean);
};

/** How a value shows in a tag, so that typing it back gives the same value: text as it is, unless it reads as something else ("1") */
export const format_value = value => {
  if (typeof value !== 'string') return compact_json(value);
  const parts = split_values(value);
  return parse_value(value).value !== value || parts.length !== 1 || parts[0] !== value ? JSON.stringify(value) : value;
};

// 0.1 + 0.2 => 0.3
const tidy = number => Number(number.toPrecision(10));

/**
 * Evenly spaced values, ends included: {from, to, count, scale: 'linear' | 'log', integer}.
 * Returns {values} or {error}. A log scale spaces them evenly across orders of magnitude.
 */
export const range_values = ({ from, to, count, scale = 'linear', integer = false }) => {
  if (!Number.isFinite(from) || !Number.isFinite(to)) return { error: 'Give the first and last values.' };
  if (!Number.isInteger(count) || count < 2) return { error: 'At least 2 values.' };
  if (count > 1000) return { error: 'At most 1000 values.' };
  if (from === to) return { error: 'The first and last values are the same.' };
  if (scale === 'log' && (from <= 0 || to <= 0)) return { error: 'A log scale needs values above 0.' };
  const values = Array.from({ length: count }, (_, i) => {
    const t = i / (count - 1);
    const value = scale === 'log' ? Math.exp(Math.log(from) + t * (Math.log(to) - Math.log(from))) : from + t * (to - from);
    return integer ? Math.round(value) : tidy(value);
  });
  // rounding can repeat values
  return { values: [...new Set(values)] };
};
