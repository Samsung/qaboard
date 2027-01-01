// A docs page as Markdown, from the HTML the build wrote: components (tabs, cards, files of the repository, the generated
// reference) are in it as readers see them, so nothing has to know about them one by one.
const loaded = Promise.all([import('unified'), import('rehype-parse'), import('rehype-remark'), import('remark-gfm'), import('remark-stringify')]);

const classes = node => [node.properties?.className ?? []].flat();
const has = (node, name) => classes(node).includes(name);
const textOf = node => (node.type === 'text' ? node.value : (node.children ?? []).map(textOf).join(''));
const el = (tagName, children, properties = {}) => ({type: 'element', tagName, properties, children});
const txt = value => ({type: 'text', value});

function find(node, test) {
  if (node.type === 'element' && test(node))
    return node;
  for (const child of node.children ?? []) {
    const found = find(child, test);
    if (found)
      return found;
  }
  return null;
}

/** What isn't content: live viewers, buttons, links to headings, icons */
const isNoise = node => ['button', 'script', 'style', 'noscript', 'iframe', 'track'].includes(node.tagName)
  || node.properties?.dataNosearch !== undefined || has(node, 'hash-link') || has(node, 'theme-edit-this-page');

/** The site's HTML to plain HTML, which converts well. Returns a list of nodes */
function simplify(node, absolute) {
  // comments: React's, between texts
  if (node.type !== 'element')
    return node.type === 'comment' ? [] : [node];
  if (isNoise(node))
    return [];
  if (node.tagName === 'svg') {
    // diagrams are described for screen readers: the same words do here
    const about = find(node, n => n.tagName === 'desc');
    return about ? [el('p', [txt(`[Diagram: ${textOf(about).trim()}]`)])] : [];
  }
  if (has(node, 'theme-code-block')) {
    const code = find(node, n => n.tagName === 'code');
    const lines = (code?.children ?? []).filter(n => n.type === 'element').map(line => textOf(line).replace(/\n$/, ''));
    const language = classes(node).find(name => name.startsWith('language-'));
    const title = find(node, n => classes(n).some(name => name.startsWith('codeBlockTitle')));
    return [
      ...(title ? [el('p', [el('code', [txt(textOf(title))]), txt(':')])] : []),
      el('pre', [el('code', [txt(`${lines.join('\n')}\n`)], {className: language && language !== 'language-text' ? [language] : []})]),
    ];
  }
  if (has(node, 'tabs-container')) {
    const labels = [];
    const panels = [];
    const visit = n => (n.properties?.role === 'tab' ? labels.push(textOf(n)) : n.properties?.role === 'tabpanel' ? panels.push(n) : (n.children ?? []).forEach(visit));
    visit(node);
    return panels.flatMap((panel, i) => [el('p', [el('strong', [txt(labels[i] ?? '')])]), ...simplifyAll(panel.children, absolute)]);
  }
  if (has(node, 'theme-admonition')) {
    const [heading, ...content] = node.children;
    return [el('blockquote', [el('p', [el('strong', [txt(textOf(heading).trim())])]), ...simplifyAll(content, absolute)])];
  }
  if (node.tagName === 'summary')
    return [el('p', [el('strong', simplifyAll(node.children, absolute))])];
  if (node.tagName === 'video') {
    const {poster, ariaLabel} = node.properties;
    return [el('p', [el('img', [], {src: poster, alt: `Video: ${ariaLabel ?? ''}`})])];
  }
  if (node.properties?.dataProp !== undefined) {
    // a key, an option: an item of a list, its facts on its first line
    const [head, about] = node.children;
    const [name, ...facts] = head.children.filter(n => n.type === 'element' && !isNoise(n));
    return [el('li', [el('p', [name, ...(facts.length ? [txt(` (${facts.map(textOf).join(', ')})`)] : [])]), ...simplifyAll(about?.children ?? [], absolute)])];
  }
  const properties = {...node.properties};
  for (const attribute of ['href', 'src'])
    if (properties[attribute])
      properties[attribute] = absolute(properties[attribute]);
  return [{...node, properties, children: simplifyAll(node.children, absolute)}];
}

/** Of siblings: items next to each other are one list */
function simplifyAll(nodes, absolute) {
  const out = [];
  for (const node of nodes) {
    const isItem = node.properties?.dataProp !== undefined;
    const simple = simplify(node, absolute);
    const last = out[out.length - 1];
    if (isItem && last?.items)
      last.children.push(...simple);
    else if (isItem)
      out.push({...el('ul', simple), items: true});
    else
      out.push(...simple);
  }
  return out;
}

/** @returns the page's content as Markdown, or null for a page without docs content */
async function toMarkdown(html, url) {
  const [{unified}, {default: parse}, {default: rehypeRemark}, {default: gfm}, {default: stringify}] = await loaded;
  const page = unified().use(parse).parse(html);
  const content = find(page, node => has(node, 'theme-doc-markdown'));
  if (!content)
    return null;
  const absolute = href => (/^(#|data:)/.test(href) ? href : new URL(href, url).href);
  const processor = unified().use(rehypeRemark).use(gfm).use(stringify, {bullet: '-', emphasis: '*', rule: '-', listItemIndent: 'one'});
  const tree = await processor.run({type: 'root', children: simplifyAll(content.children, absolute)});
  return processor.stringify(tree);
}

module.exports = {toMarkdown};
