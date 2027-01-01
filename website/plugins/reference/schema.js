// What a JSON schema accepts, as the properties a page lists: types in words, the keys of objects, of the items of lists and
// of every alternative (anyOf...), merged. Used for qaboard.yaml's schemas and the API's.
const {element, details, code, paragraph, text, slug} = require('./nodes');

const plural = count => (count === 1 ? '1 key' : `${count} keys`);

/** resolve(ref, from) => {schema, from, name}: the schema a $ref names. `from` is the document it was in. */
function describe(schema, from, resolve, {nullable = false} = {}) {
  const shape = {types: [], description: null, deprecated: false, keys: new Map(), any: null, list: false, name: null, examples: [], default: undefined};
  const visit = (node, document, inList, names) => {
    if (!node || typeof node !== 'object')
      return;
    if (node.$ref) {
      const target = resolve(node.$ref, document);
      if (names.includes(target.name))
        return shape.types.push(target.name);
      shape.name ??= target.name;
      visit({...target.schema, ...(node.description ? {description: node.description} : {}), ...(node.deprecated ? {deprecated: true} : {})}, target.from, inList, [...names, target.name]);
      return;
    }
    if (!inList) {
      shape.description ??= node.description ?? null;
      shape.deprecated ||= !!node.deprecated;
      shape.default ??= node.default;
      shape.examples.push(...(node.examples ?? []));
    }
    const wrap = type => (inList ? `list of ${type}` : type);
    const types = [node.type ?? (node.properties ? 'object' : [])].flat();
    if (node.enum)
      shape.types.push(...node.enum.filter(v => v !== null || nullable).map(v => wrap(JSON.stringify(v))));
    else if ('const' in node)
      shape.types.push(wrap(JSON.stringify(node.const)));
    else
      for (const type of types) {
        if (type === 'array') {
          const before = shape.types.length;
          visit(node.items, document, true, names);
          shape.list = true;
          if (shape.types.length === before)
            shape.types.push(wrap('list'));
        } else if (type !== 'null' || nullable)
          shape.types.push(wrap(node.format === 'date-time' ? 'date' : type));
      }
    for (const [key, value] of Object.entries(node.properties ?? {}))
      if (!shape.keys.has(key))
        shape.keys.set(key, {schema: value, from: document, required: !inList && !!node.required?.includes(key), names});
    const others = Object.values(node.patternProperties ?? {})[0] ?? node.additionalProperties;
    if (others && typeof others === 'object' && Object.keys(others).length)
      shape.any ??= {schema: others, from: document, names};
    for (const alternative of [...(node.anyOf ?? []), ...(node.oneOf ?? []), ...(node.allOf ?? [])])
      visit(alternative, document, inList, names);
  };
  visit(schema, from, false, []);
  shape.types = [...new Set(shape.types)];
  return shape;
}

const short = types => (types.length > 8 ? `${types.slice(0, 8).join(' | ')} | ...` : types.join(' | '));

/**
 * <Prop> nodes for the keys of a schema, each with its own keys under it (folded).
 * `seen`: the named schemas around, that aren't repeated inside themselves. `depth`: how many levels under this one.
 */
function properties(shape, {md, resolve, path = '', ids, depth = 6, seen = [], nullable = false}) {
  const nodes = [];
  const add = (label, full, {schema, from, required}) => {
    const inner = describe(schema, from, resolve, {nullable});
    const again = inner.name && seen.includes(inner.name);
    const id = ids?.(slug(full));
    const children = [...md(inner.description)];
    const examples = inner.examples.slice(0, 6);
    if (examples.length)
      children.push(paragraph(text(examples.length > 1 ? 'Examples: ' : 'Example: '), ...examples.flatMap((e, i) => [...(i ? [text(', ')] : []), code(typeof e === 'string' ? e : JSON.stringify(e))])));
    const count = inner.keys.size + (inner.any ? 1 : 0);
    if (count && !again && depth > 0) {
      const nested = properties(inner, {md, resolve, path: full + (inner.list ? '[]' : ''), ids, depth: depth - 1, seen: inner.name ? [...seen, inner.name] : seen, nullable});
      if (nested.length)
        children.push(details(plural(nested.length), nested));
    }
    nodes.push(element('Prop', {
      id, name: label, full: full === label ? null : full, type: short(inner.types) || null, required,
      default: inner.default === undefined || inner.default === null ? null : typeof inner.default === 'string' ? inner.default : JSON.stringify(inner.default),
      deprecated: inner.deprecated,
    }, children));
  };
  for (const [key, value] of shape.keys)
    add(key, path ? `${path}.${key}` : key, value);
  if (shape.any)
    add('<name>', path ? `${path}.<name>` : '<name>', shape.any);
  return nodes;
}

module.exports = {describe, properties};
