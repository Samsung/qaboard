// The `${...}` templates of qaboard.yaml's integrations (links, badges, webhooks, CI jobs) and of the run panel's links,
// filled with what the page shows: `${commit.id}`, `${encodeURIComponent(branch)}`, `${commit.id.slice(0, 8)}`...
//
// They used to be evaluated as JavaScript template literals (`new Function`): any commit's or batch's qaboard.yaml
// then ran its code as whoever opened the page, with their session. Templates are now expressions over the page's
// values only: variables and their fields, literals, `+ - ! && || ?? ?: === !== == != < <= > >=`, parentheses, the
// global functions in FUNCTIONS and the methods in STRING_METHODS / ARRAY_METHODS / NUMBER_METHODS. Nothing else
// is reachable: no globals, no prototypes, no constructors, no functions people write.
//
// The page's values are data (JSON from the API): fields are read only when they are the value's own.
// A template that uses something else throws, like one whose variable is missing: the integration is hidden.
// Docs: website/docs/triggering-external-ci-tools.mdx ("Every variable").

export class TemplateError extends Error {}

const FUNCTIONS = {
  encodeURIComponent, encodeURI, decodeURIComponent, decodeURI,
  String: value => String(value),
  Number: value => Number(value),
  parseInt: (value, radix) => parseInt(value, radix),
  parseFloat: value => parseFloat(value),
};

// methods that only read or make strings and arrays, called with values (never with functions: there are none)
const STRING_METHODS = new Set([
  'slice', 'substring', 'substr', 'toLowerCase', 'toUpperCase', 'trim', 'trimStart', 'trimEnd', 'padStart', 'padEnd',
  'startsWith', 'endsWith', 'includes', 'indexOf', 'lastIndexOf', 'at', 'charAt', 'split', 'replace', 'replaceAll',
  'repeat', 'concat', 'toString', 'normalize',
]);
const ARRAY_METHODS = new Set(['join', 'slice', 'at', 'includes', 'indexOf', 'lastIndexOf', 'concat', 'toString']);
const NUMBER_METHODS = new Set(['toString', 'toFixed', 'toPrecision']);
// so that a template can't allocate gigabytes, e.g. "x".repeat(1e9) or padStart(1e9)
const MAX_LENGTH = 100_000;

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);

// ---- tokenizer
const PUNCTUATORS = ['===', '!==', '?.', '??', '&&', '||', '==', '!=', '<=', '>=', '.', '[', ']', '(', ')', ',', '?', ':', '+', '-', '!', '<', '>'];

const tokenize = source => {
  const tokens = [];
  let i = 0;
  while (i < source.length) {
    const c = source[i];
    if (/\s/.test(c)) { i++; continue; }
    if (/[A-Za-z_$]/.test(c)) {
      let j = i + 1;
      while (j < source.length && /[A-Za-z0-9_$]/.test(source[j])) j++;
      tokens.push({ type: 'name', value: source.slice(i, j) });
      i = j;
      continue;
    }
    if (/[0-9]/.test(c) || (c === '.' && /[0-9]/.test(source[i + 1] ?? ''))) {
      const match = /^(?:0[xX][0-9a-fA-F]+|[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)/.exec(source.slice(i));
      tokens.push({ type: 'value', value: Number(match[0]) });
      i += match[0].length;
      continue;
    }
    if (c === '"' || c === "'") {
      let j = i + 1;
      let text = '';
      while (j < source.length && source[j] !== c) {
        if (source[j] === '\\') {
          text += unescape_char(source, j + 1);
          j += escape_length(source, j + 1) + 1;
        } else {
          text += source[j++];
        }
      }
      if (j >= source.length) throw new TemplateError('A string is not closed');
      tokens.push({ type: 'value', value: text });
      i = j + 1;
      continue;
    }
    const punctuator = PUNCTUATORS.find(p => source.startsWith(p, i));
    // `?.` followed by a digit is `? .5`
    if (punctuator && !(punctuator === '?.' && /[0-9]/.test(source[i + 2] ?? ''))) {
      tokens.push({ type: 'punctuator', value: punctuator });
      i += punctuator.length;
      continue;
    }
    throw new TemplateError(`Templates can't use "${c}"`);
  }
  return tokens;
};

const ESCAPES = { n: '\n', t: '\t', r: '\r', b: '\b', f: '\f', v: '\v', 0: '\0' };
const escape_length = (source, i) => {
  if (source[i] === 'u' && source[i + 1] === '{') return source.indexOf('}', i) - i + 1;
  if (source[i] === 'u') return 5;
  if (source[i] === 'x') return 3;
  return 1;
};
const unescape_char = (source, i) => {
  const c = source[i];
  if (c === undefined) return '\\';
  if (c === 'u' || c === 'x') {
    const hex = c === 'u' && source[i + 1] === '{' ? source.slice(i + 2, source.indexOf('}', i)) : source.slice(i + 1, i + escape_length(source, i));
    const code = parseInt(hex, 16);
    if (!/^[0-9a-fA-F]+$/.test(hex) || code > 0x10FFFF) throw new TemplateError(`Invalid escape: \\${c}${hex}`);
    return String.fromCodePoint(code);
  }
  return ESCAPES[c] ?? c;
};

// ---- parser: expressions as nested arrays, evaluated below
const parse = tokens => {
  let position = 0;
  const peek = () => tokens[position];
  const is = value => peek()?.type === 'punctuator' && peek().value === value;
  const take = value => {
    if (!is(value)) throw new TemplateError(`Expected "${value}"`);
    position++;
  };

  const expression = () => {
    const test = binary(0);
    if (!is('?')) return test;
    position++;
    const yes = expression();
    take(':');
    return ['?:', test, yes, expression()];
  };
  // lowest precedence first
  const LEVELS = [['??'], ['||'], ['&&'], ['===', '!==', '==', '!='], ['<', '<=', '>', '>='], ['+', '-']];
  const binary = level => {
    if (level === LEVELS.length) return unary();
    let left = binary(level + 1);
    while (peek()?.type === 'punctuator' && LEVELS[level].includes(peek().value)) {
      const operator = tokens[position++].value;
      left = [operator, left, binary(level + 1)];
    }
    return left;
  };
  const unary = () => {
    if (is('!') || is('-') || is('+')) {
      const operator = tokens[position++].value;
      return ['unary' + operator, unary()];
    }
    return postfix();
  };
  const postfix = () => {
    let node = primary();
    for (;;) {
      if (is('.') || is('?.')) {
        const optional = tokens[position++].value === '?.';
        if (optional && is('[')) {
          position++;
          const key = expression();
          take(']');
          node = ['member', node, key, true];
          continue;
        }
        const name = peek();
        if (name?.type !== 'name') throw new TemplateError('Expected a field name after "."');
        position++;
        node = ['member', node, ['value', name.value], optional];
      } else if (is('[')) {
        position++;
        const key = expression();
        take(']');
        node = ['member', node, key, false];
      } else if (is('(')) {
        position++;
        const args = [];
        while (!is(')')) {
          args.push(expression());
          if (!is(')')) take(',');
        }
        position++;
        node = ['call', node, args];
      } else {
        return node;
      }
    }
  };
  const primary = () => {
    const token = peek();
    if (!token) throw new TemplateError('The template ends too early');
    position++;
    if (token.type === 'value') return ['value', token.value];
    if (token.type === 'name') {
      const literals = { true: true, false: false, null: null, undefined };
      if (own(literals, token.value)) return ['value', literals[token.value]];
      return ['variable', token.value];
    }
    if (token.value === '(') {
      const node = expression();
      take(')');
      return node;
    }
    throw new TemplateError(`Unexpected "${token.value}"`);
  };

  const node = expression();
  if (position < tokens.length) throw new TemplateError(`Unexpected "${peek().value}"`);
  return node;
};

// ---- evaluation
const read = (object, key) => {
  if (object === null || object === undefined) throw new TemplateError(`Can't read ${String(key)} of ${object}`);
  if (typeof key !== 'string' && typeof key !== 'number') throw new TemplateError('Fields are names or numbers');
  if ((typeof object === 'string' || Array.isArray(object)) && key === 'length') return object.length;
  if (typeof object === 'string') return typeof key === 'number' || /^\d+$/.test(key) ? object[key] : undefined;
  // data only: its own fields, never what objects inherit (constructor, __proto__, functions...)
  if (typeof object !== 'object' || !own(object, key)) return undefined;
  const value = object[key];
  if (typeof value === 'function') throw new TemplateError(`${String(key)} is a function`);
  return value;
};

const capped = value => {
  if (typeof value === 'string' && value.length > MAX_LENGTH) throw new TemplateError('The value is too long');
  return value;
};

const call = (node, scope) => {
  const [, callee, arg_nodes] = node;
  const args = arg_nodes.map(arg => evaluate(arg, scope));
  if (args.some(arg => typeof arg === 'function' || (arg !== null && typeof arg === 'object' && !Array.isArray(arg))))
    throw new TemplateError('Functions take text, numbers or lists');
  if (callee[0] === 'variable') {
    if (!own(FUNCTIONS, callee[1])) throw new TemplateError(`Templates can't call ${callee[1]}()`);
    return capped(FUNCTIONS[callee[1]](...args));
  }
  if (callee[0] === 'member') {
    const [, object_node, key_node, optional] = callee;
    const object = evaluate(object_node, scope);
    if (optional && (object === null || object === undefined)) return undefined;
    const name = evaluate(key_node, scope);
    const allowed = typeof object === 'string' ? STRING_METHODS : Array.isArray(object) ? ARRAY_METHODS : typeof object === 'number' ? NUMBER_METHODS : null;
    if (!allowed || typeof name !== 'string' || !allowed.has(name)) throw new TemplateError(`Templates can't call ${String(name)}()`);
    if ((name === 'repeat' || name === 'padStart' || name === 'padEnd') && Number(args[0]) > MAX_LENGTH) throw new TemplateError('The value is too long');
    return capped(object[name](...args));
  }
  throw new TemplateError('Templates can only call functions and methods by name');
};

const evaluate = (node, scope) => {
  switch (node[0]) {
    case 'value': return node[1];
    case 'variable': {
      if (!own(scope, node[1])) return undefined;
      return scope[node[1]];
    }
    case 'member': {
      const object = evaluate(node[1], scope);
      if (node[3] && (object === null || object === undefined)) return undefined;
      return read(object, evaluate(node[2], scope));
    }
    case 'call': return call(node, scope);
    case '?:': return evaluate(node[1], scope) ? evaluate(node[2], scope) : evaluate(node[3], scope);
    case '??': { const left = evaluate(node[1], scope); return left ?? evaluate(node[2], scope); }
    case '||': return evaluate(node[1], scope) || evaluate(node[2], scope);
    case '&&': return evaluate(node[1], scope) && evaluate(node[2], scope);
    case 'unary!': return !evaluate(node[1], scope);
    case 'unary-': return -evaluate(node[1], scope);
    case 'unary+': return +evaluate(node[1], scope);
    default: {
      const left = evaluate(node[1], scope);
      const right = evaluate(node[2], scope);
      for (const side of [left, right])
        if (side !== null && typeof side === 'object' && !Array.isArray(side)) throw new TemplateError(`Templates can't ${node[0]} objects`);
      switch (node[0]) {
        case '+': return capped(left + right);
        case '-': return left - right;
        case '===': return left === right;
        case '!==': return left !== right;
        // eslint-disable-next-line eqeqeq
        case '==': return left == right;
        // eslint-disable-next-line eqeqeq
        case '!=': return left != right;
        case '<': return left < right;
        case '<=': return left <= right;
        case '>': return left > right;
        case '>=': return left >= right;
        default: throw new TemplateError(`Unknown operator ${node[0]}`);
      }
    }
  }
};

// The end of the `${...}` that starts at `start` (its "}"), skipping strings and nested braces
const expression_end = (template, start) => {
  let depth = 0;
  for (let i = start; i < template.length; i++) {
    const c = template[i];
    if (c === '"' || c === "'") {
      i++;
      while (i < template.length && template[i] !== c) i += template[i] === '\\' ? 2 : 1;
    } else if (c === '`') {
      throw new TemplateError("Templates can't nest backquoted templates");
    } else if (c === '{') {
      depth++;
    } else if (c === '}') {
      if (depth === 0) return i;
      depth--;
    }
  }
  throw new TemplateError('A "${" is not closed');
};

// What a value looks like in the text, like JavaScript's template literals did
const as_text = value => {
  if (Array.isArray(value)) return value.map(v => v === null || v === undefined ? '' : as_text(v)).join(',');
  if (value !== null && typeof value === 'object') return '[object Object]';
  return String(value);
};

const cache = new Map();
const compile = template => {
  let parts = cache.get(template);
  if (parts) return parts;
  parts = [];
  let text = '';
  for (let i = 0; i < template.length;) {
    const c = template[i];
    if (c === '\\') {
      text += unescape_char(template, i + 1);
      i += escape_length(template, i + 1) + 1;
    } else if (c === '$' && template[i + 1] === '{') {
      const end = expression_end(template, i + 2);
      if (text) parts.push(text);
      text = '';
      parts.push(parse(tokenize(template.slice(i + 2, end))));
      i = end + 1;
    } else if (c === '`') {
      // it ended the template literal: never valid
      throw new TemplateError('Templates contain no backquotes');
    } else {
      text += c;
      i++;
    }
  }
  if (text) parts.push(text);
  if (cache.size > 1000) cache.clear();
  cache.set(template, parts);
  return parts;
};

// `${secrets.NAME}`: a secret of the project, that only the server knows (backend/project_secrets.py). It stays as it
// is in what the web app sends, written the same way whatever spaces the template had; the server puts the value in.
// Anything else made from a secret (`${secrets.X.slice(1)}`) can't be: it fails like a missing value.
const SECRET_NAME = /^[A-Z][A-Z0-9_]{0,63}$/;
const secret_reference = part => Array.isArray(part) && part[0] === 'member' && !part[3]
  && part[1][0] === 'variable' && part[1][1] === 'secrets' && part[2][0] === 'value'
  && typeof part[2][1] === 'string' && SECRET_NAME.test(part[2][1]) ? part[2][1] : null;

// The names of the secrets a template uses
export const secrets_in = template => {
  if (typeof template !== 'string' || !template.includes('${')) return [];
  try {
    return compile(template).map(secret_reference).filter(Boolean);
  } catch {
    return [];
  }
};

// ( "${key}", {key: "value"} ) => "value". Strings without templates are returned as they are, other values too.
// Throws TemplateError for templates that use what they can't, and when a value is missing ("undefined" in the
// text): callers hide what they can't fill.
export const fill_template = (template_string, parameters) => {
  if (typeof template_string !== 'string') return template_string;
  if (!template_string.includes('${') && !template_string.includes('\\') && !template_string.includes('`')) return template_string;
  const filled = compile(template_string).map(part => {
    if (typeof part === 'string') return part;
    const secret = secret_reference(part);
    if (secret) return `\${secrets.${secret}}`;
    return as_text(evaluate(part, parameters));
  }).join('');
  // Many errors are git.web_url not being loaded yet: better hidden than a link to ".../undefined/..."
  if (filled.includes('undefined')) throw new TemplateError(`A template parameter was not found: ${filled}`);
  return filled;
};
