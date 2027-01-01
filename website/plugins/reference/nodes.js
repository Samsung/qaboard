// Builds the Markdown of the reference pages as a tree (mdast), for ./remark.js: real headings, paragraphs and code, so
// that the table of contents, the anchors, the broken-links check and the search see them like those people write.
const {createRequire} = require('module');
const {pathToFileURL} = require('url');

const PUBLIC_DOCS = 'https://samsung.github.io/qaboard';

let parser = null;
/** Markdown to nodes. Not MDX: descriptions are for --help, editors and the API's document, with `<` and `{` in them */
async function loadMarkdown() {
  if (!parser) {
    const loader = createRequire(require.resolve('@docusaurus/mdx-loader'));
    const load = (name, from = loader) => import(pathToFileURL(from.resolve(name)).href);
    const [{unified}, {default: remarkParse}, {default: gfm}] = await Promise.all([
      load('unified'), load('remark-parse', createRequire(loader.resolve('@mdx-js/mdx'))), load('remark-gfm'),
    ]);
    parser = unified().use(remarkParse).use(gfm);
  }
  return source => clean(parser.parse(source ?? '').children);
}

function clean(nodes) {
  return nodes.flatMap(node => {
    // where it was in the description, not in the page
    delete node.position;
    if (node.type === 'html')
      return [text(node.value)];
    if (node.type === 'link' && node.url.startsWith(`${PUBLIC_DOCS}/docs/`)) {
      // the docs' own pages: a link the build checks
      const bare = node.children.length === 1 && node.children[0].value === node.url;
      node.url = node.url.slice(PUBLIC_DOCS.length).replace(/^\/docs\/$/, '/docs/get-started/overview');
      if (bare)
        node.children = [text('the guide')];
    }
    if (node.children)
      node.children = clean(node.children);
    return [node];
  });
}

const text = value => ({type: 'text', value: String(value)});
const code = value => ({type: 'inlineCode', value: String(value)});
const paragraph = (...children) => ({type: 'paragraph', children});
const block = (lang, value, meta = null) => ({type: 'code', lang, meta, value});
const link = (url, ...children) => ({type: 'link', url, children});
const heading = (depth, id, ...children) => ({type: 'heading', depth, children, data: {id, hProperties: {id}}});

/** A component: string attributes, true for those without a value. Null and undefined ones are left out */
function element(name, attributes, children = []) {
  return {
    type: 'mdxJsxFlowElement',
    name,
    attributes: Object.entries(attributes)
      .filter(([, value]) => value !== null && value !== undefined && value !== false)
      .map(([attribute, value]) => ({type: 'mdxJsxAttribute', name: attribute, value: value === true ? null : String(value)})),
    children,
  };
}

const details = (summary, children) => element('Fold', {summary}, children);

/** An id for a key: outputs.visualizations[].name => outputs-visualizations-name */
const slug = name => name.replace(/[^\w]+/g, '-').replace(/^-+|-+$/g, '').toLowerCase() || 'any';

module.exports = {loadMarkdown, text, code, paragraph, block, link, heading, element, details, slug};
