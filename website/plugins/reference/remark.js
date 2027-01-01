// The reference pages, made from what the code reads, so they can't drift from it:
// - <SchemaReference file="qaboard.schema.json" first="project" />: every key of a file (qaboard/schemas/), `first` ones first
// - <CliReference />: every command of `qa` and its options (website/reference/qa-cli.json, from tests/scripts/cli_reference.py)
// - <ApiReference tag="Commits" />: the endpoints of a tag of backend/backend/openapi.yaml; <ApiIndex />: all of them, one line each
// Each is replaced by Markdown nodes (./nodes.js) before Docusaurus makes the table of contents.
const fs = require('fs');
const path = require('path');
const yaml = require('js-yaml');
const {loadMarkdown, text, code, paragraph, block, link, heading, element, details, slug} = require('./nodes');
const {describe, properties} = require('./schema');

const REPO_ROOT = path.resolve(__dirname, '..', '..', '..');
const SCHEMAS = path.join(REPO_ROOT, 'qaboard', 'schemas');
const CLI = path.join(REPO_ROOT, 'website', 'reference', 'qa-cli.json');
const OPENAPI = path.join(REPO_ROOT, 'backend', 'backend', 'openapi.yaml');
const METHODS = ['get', 'post', 'put', 'patch', 'delete'];

const cache = new Map();
/** A file's content, read again when it changes (yarn start) */
function read(file) {
  const {mtimeMs} = fs.statSync(file);
  if (cache.get(file)?.mtimeMs !== mtimeMs) {
    const source = fs.readFileSync(file, 'utf8');
    cache.set(file, {mtimeMs, value: file.endsWith('.json') ? JSON.parse(source) : yaml.load(source)});
  }
  return cache.get(file).value;
}

const at = (document, pointer) => pointer.split('/').filter(Boolean).reduce((node, key) => node?.[key.replace(/~1/g, '/').replace(/~0/g, '~')], document);

/** Ids are unique in a page: a second "name" is "name-2" */
function uniqueIds() {
  const used = new Map();
  return id => {
    used.set(id, (used.get(id) ?? 0) + 1);
    return used.get(id) === 1 ? id : `${id}-${used.get(id)}`;
  };
}

// --- files: qaboard.yaml, batches.yaml, metrics.yaml

function schemaReference({file, skip, first}, md) {
  const resolve = (ref, from) => {
    const [other, pointer] = ref.split('#');
    const document = other || from;
    return {schema: at(read(path.join(SCHEMAS, document)), pointer), from: document, name: pointer.split('/').pop()};
  };
  const shape = describe(read(path.join(SCHEMAS, file)), file, resolve);
  const ids = uniqueIds();
  const nodes = [];
  const skipped = skip?.split(',') ?? [];
  const section = (title, key, {schema, from}) => {
    const inner = describe(schema, from, resolve);
    const types = inner.types.join(' | ');
    nodes.push(heading(2, ids(slug(key)), code(title)));
    if (types || inner.deprecated)
      nodes.push(element('Facts', {type: types || null, deprecated: inner.deprecated}));
    nodes.push(...md(inner.description));
    nodes.push(...properties(inner, {md, resolve, path: key + (inner.list ? '[]' : ''), ids, seen: inner.name ? [inner.name] : []}));
  };
  // in the order of the schema, after those most people write
  const order = first?.split(',') ?? [];
  const unknown = [...skipped, ...order].filter(key => !shape.keys.has(key));
  if (unknown.length)
    throw new Error(`<SchemaReference file="${file}">: no such key: ${unknown.join(', ')}`);
  const rank = key => (order.includes(key) ? order.indexOf(key) : order.length);
  const keys = [...shape.keys].filter(([key]) => !skipped.includes(key)).sort(([a], [b]) => rank(a) - rank(b));
  // what's deprecated, last
  for (const wanted of [false, true])
    for (const [key, value] of keys)
      if (!!describe(value.schema, value.from, resolve).deprecated === wanted)
        section(key, key, value);
  if (shape.any)
    nodes.unshift(...(() => { const before = nodes.splice(0); section('<name>', '<name>', shape.any); return nodes.splice(0).concat(before); })());
  return nodes;
}

// --- qa

/** Click's help: paragraphs, with blocks (\b) kept as they are */
function helpNodes(help, md) {
  return (help ?? '').split(/\n\s*\n|\n(?=\x08)/).flatMap(part => {
    const lines = part.split('\n');
    if (!lines[0].startsWith('\b'))
      return md(part);
    const rows = [lines[0].slice(1), ...lines.slice(1)].filter(line => line.trim());
    // sentences, each on its line: neither commands nor columns
    if (rows.every(row => /^[A-Z]/.test(row) && !/ {2}/.test(row)))
      return rows.flatMap(row => md(row));
    const title = /^\S.*:$/.test(rows[0] ?? '') ? rows.shift() : null;
    const indent = Math.min(...rows.map(row => row.match(/^ */)[0].length));
    return [...(title ? [paragraph(text(title))] : []), ...(rows.length ? [block(rows.every(row => /^\s*(qa|cd|#|export|eval)\b|^\s*#/.test(row)) ? 'bash' : 'text', rows.map(row => row.slice(indent)).join('\n'))] : [])];
  });
}

const commandId = name => name.replace(/ /g, '-');

function cliReference(md) {
  const nodes = [];
  const command = (c, depth) => {
    nodes.push(heading(depth, commandId(c.name), code(c.name)));
    const usage = [c.name, c.options?.length && '[OPTIONS]', ...(c.arguments ?? []).map(a => a.names[0]), c.commands && 'COMMAND'].filter(Boolean).join(' ');
    if (!c.commands || c.name === 'qa')
      nodes.push(block('text', usage));
    nodes.push(...helpNodes(c.help, md));
    const ids = uniqueIds();
    const options = (c.options ?? []).filter(o => !o.names.includes('--help')).map(o => element('Prop', {
      id: ids(`${commandId(c.name)}${o.names.find(n => n.startsWith('--')) ?? o.names[0]}`),
      name: o.names.join(', '), type: o.type, default: o.default, required: o.required, repeat: o.multiple, env: o.env,
    }, md(o.help)));
    // a screen of options is folded: the examples above are what most people came for
    if (options.length > 8)
      nodes.push(details(`${options.length} options`, options));
    else
      nodes.push(...options);
    for (const sub of c.commands ?? [])
      if (c.name !== 'qa')
        command(sub, 3);
  };
  const qa = read(CLI);
  command(qa, 2);
  qa.commands.forEach(c => command(c, 2));
  return nodes;
}

function cliIndex() {
  const rows = [];
  const walk = c => (c.commands && c.name !== 'qa' ? c.commands.forEach(walk) : rows.push(c));
  read(CLI).commands.forEach(walk);
  const cell = (...children) => ({type: 'tableCell', children});
  return [{
    type: 'table', align: ['left', 'left'],
    children: [
      {type: 'tableRow', children: [cell(text('Command')), cell(text('What it does'))]},
      ...rows.map(c => ({type: 'tableRow', children: [
        cell(link(`#${commandId(c.name)}`, code(c.name))),
        // its first sentence
        cell(text((c.help ?? '').split(/\n/)[0].replace(/`/g, '').split(/(?<=[.:]) (?=[A-Z])/)[0].replace(/:$/, '.'))),
      ]})),
    ],
  }];
}

// --- the HTTP API

const apiPage = tag => `/docs/reference/api/${slug(tag)}`;

function operations(tag) {
  const document = read(OPENAPI);
  return Object.entries(document.paths).flatMap(([url, item]) => METHODS.filter(m => item[m]).map(method => ({
    method, url, ...item[method], parameters: [...(item.parameters ?? []), ...(item[method].parameters ?? [])],
  }))).filter(o => !tag || o.tags?.[0] === tag);
}

function exampleOf(param) {
  const value = param.example ?? Object.values(param.examples ?? {})[0]?.value ?? param.schema?.example ?? param.schema?.examples?.[0];
  return value === undefined ? `<${param.name}>` : typeof value === 'object' ? JSON.stringify(value) : String(value);
}

/** The request, as a command to paste: what it needs, with the examples of the API's description */
function curl(o, body) {
  const url = o.url.replace(/\{(\w+)\}/g, (_, name) => exampleOf(o.parameters.find(p => p.name === name && p.in === 'path') ?? {name}));
  const query = o.parameters.filter(p => p.in === 'query' && (p.required || p.example !== undefined)).map(p => `${p.name}=${exampleOf(p)}`).join('&');
  const lines = [`curl ${o.method === 'get' ? '' : `-X ${o.method.toUpperCase()} `}"$QABOARD_URL/api/v1${url}${query ? `?${query}` : ''}"`, `-H "Authorization: Bearer $QABOARD_TOKEN"`];
  if (body !== undefined)
    lines.push('--json @- <<\'JSON\'');
  return lines.join(' \\\n  ') + (body === undefined ? '' : `\n${JSON.stringify(body, null, 2)}\nJSON`);
}

function apiReference({tag}, md) {
  const document = read(OPENAPI);
  const resolve = (ref, from) => ({schema: at(document, ref.slice(1)), from, name: ref.split('/').pop()});
  const deref = node => (node?.$ref ? resolve(node.$ref).schema : node);
  const described = document.tags.find(t => t.name === tag);
  const found = operations(tag);
  if (!described || !found.length)
    throw new Error(`<ApiReference tag="${tag}">: no such tag in openapi.yaml; use one of ${document.tags.map(t => t.name).join(', ')}`);
  const nodes = [...md(described.description)];
  for (const o of found) {
    o.parameters = o.parameters.map(deref);
    nodes.push(heading(2, o.operationId, text(o.summary)));
    nodes.push(element('Endpoint', {method: o.method.toUpperCase(), path: `/api/v1${o.url}`}));
    nodes.push(...md(o.description));
    const parameters = o.parameters.map(p => {
      const shape = describe(p.schema ?? {}, null, resolve);
      return element('Prop', {name: p.name, where: p.in, type: shape.types.join(' | ') || null, required: p.required, default: shape.default === undefined ? null : JSON.stringify(shape.default)}, md(p.description));
    });
    if (parameters.length)
      nodes.push(element('Group', {title: 'Parameters'}, parameters));
    const request = deref(o.requestBody);
    const [type, content] = Object.entries(request?.content ?? {})[0] ?? [];
    const sent = content?.example ?? Object.values(content?.examples ?? {})[0]?.value;
    if (content) {
      const shape = describe(content.schema, null, resolve, {nullable: true});
      const fields = properties(shape, {md, resolve, depth: 2, seen: shape.name ? [shape.name] : [], nullable: true});
      const about = md(request.description);
      if (type !== 'application/json')
        about.push(paragraph(text('Sent as '), code(type), text('.')));
      if (fields.length || about.length)
        nodes.push(element('Group', {title: request.required ? 'Body' : 'Body, optional'}, [...about, ...fields]));
    }
    if (!content || sent !== undefined || type !== 'application/json')
      nodes.push(block('bash', curl(o, type === 'application/json' ? sent : undefined)));
    const answers = Object.entries(o.responses).map(([status, r]) => [status, deref(r)]);
    for (const [status, answer] of answers.filter(([status]) => status.startsWith('2'))) {
      const json = answer.content?.['application/json'];
      const inside = [...md(answer.description)];
      const example = json?.example ?? Object.values(json?.examples ?? {})[0]?.value;
      if (example !== undefined)
        inside.push(block('json', JSON.stringify(example, null, 2)));
      if (json?.schema) {
        const shape = describe(json.schema, null, resolve, {nullable: true});
        inside.push(...properties(shape, {md, resolve, depth: 1, seen: shape.name ? [shape.name] : [], nullable: true}));
      }
      nodes.push(details(`Answer ${status}${example !== undefined ? ', with an example' : ''}`, inside));
    }
    const errors = answers.filter(([status]) => !status.startsWith('2'));
    if (errors.length)
      nodes.push(details(`Errors: ${errors.map(([status]) => status).join(', ')}`, errors.map(([status, r]) => element('Prop', {name: status}, md(r.description)))));
  }
  return nodes;
}

function apiIndex(md) {
  return read(OPENAPI).tags.flatMap(tag => {
    const found = operations(tag.name);
    return found.length ? [
      heading(2, slug(tag.name), text(tag.name)),
      ...md(tag.description),
      ...found.map(o => element('EndpointLink', {method: o.method.toUpperCase(), path: o.url, to: `${apiPage(tag.name)}#${o.operationId}`, summary: o.summary})),
      paragraph(link(apiPage(tag.name), text(`${tag.name}: parameters, bodies and answers`))),
    ] : [];
  });
}

// --- the plugin

const MAKERS = {
  SchemaReference: schemaReference,
  CliReference: (_, md) => cliReference(md),
  CliIndex: () => cliIndex(),
  ApiReference: apiReference,
  ApiIndex: (_, md) => apiIndex(md),
};

module.exports = function remarkReference() {
  return async tree => {
    if (!tree.children.some(node => MAKERS[node.name]))
      return;
    const md = await loadMarkdown();
    tree.children = tree.children.flatMap(node => {
      const make = node.type === 'mdxJsxFlowElement' && MAKERS[node.name];
      return make ? make(Object.fromEntries(node.attributes.map(a => [a.name, a.value])), md) : [node];
    });
  };
};
Object.assign(module.exports, {SCHEMAS, CLI, OPENAPI, MAKERS, operations, slug, read});
