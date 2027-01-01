// llms.txt (https://llmstxt.org): the docs pages, one section per sidebar (audience), each with its frontmatter
// `description`, for coding agents and other LLM tools that read the docs. Written to <baseUrl>llms.txt at build time,
// from the docs plugin's own data, so it can't drift: a new page with a `description` is in it.
// Each page is also written as Markdown, next to it (docs/inputs/ => docs/inputs.md): what llms.txt links to, and what the
// pages' "Copy page" copies (src/components/PageActions).
// Only for the public site (docusaurus.config.ts): the web app's docs build doesn't add it.
const fs = require('fs');
const path = require('path');
const {toMarkdown} = require('./markdown');

// The doc ids of a sidebar, in order: docs, and categories' own pages. Links to other sidebars are skipped.
function sidebarDocIds(items) {
  const ids = [];
  for (const item of items) {
    if (item.type === 'doc' || item.type === 'ref')
      ids.push(item.id);
    else if (item.type === 'category') {
      if (item.link?.type === 'doc')
        ids.push(item.link.id);
      ids.push(...sidebarDocIds(item.items));
    }
  }
  return ids;
}

// One line, no Markdown links or line breaks: llms.txt list items are "- [title](url): notes"
const oneLine = text => String(text ?? '').replace(/\s+/g, ' ').trim();

module.exports = function llmsTxtPlugin(context, options) {
  const {siteConfig, outDir} = context;
  const {title, summary, details = [], sections, optional = []} = options;
  // The URLs the site serves and its canonical links use (siteConfig.trailingSlash)
  const absoluteUrl = permalink => siteConfig.url + (siteConfig.trailingSlash && !permalink.endsWith('/') ? `${permalink}/` : permalink);
  const markdownUrl = permalink => `${siteConfig.url}${permalink.replace(/\/$/, '')}.md`;
  let text = null;
  let pages = [];

  return {
    name: 'qaboard-llms-txt',
    async allContentLoaded({allContent}) {
      const docsContent = allContent['docusaurus-plugin-content-docs']?.default;
      const version = docsContent?.loadedVersions?.[0];
      if (!version)
        throw new Error('[qaboard-llms-txt] no docs found');
      const docs = new Map(version.docs.filter(doc => !doc.unlisted && !doc.draft).map(doc => [doc.id, doc]));
      pages = [...docs.values()];
      const listed = new Set();
      const item = doc => `- [${oneLine(doc.title)}](${markdownUrl(doc.permalink)})${doc.description ? `: ${oneLine(doc.description)}` : ''}`;

      const lines = [`# ${title}`, '', `> ${oneLine(summary)}`, ''];
      for (const paragraph of details)
        lines.push(oneLine(paragraph), '');
      for (const {sidebar, label} of sections) {
        const items = version.sidebars[sidebar];
        if (!items)
          throw new Error(`[qaboard-llms-txt] unknown sidebar: ${sidebar}`);
        lines.push(`## ${label}`, '');
        for (const id of sidebarDocIds(items)) {
          const doc = docs.get(id);
          if (!doc || listed.has(id))
            continue;
          listed.add(id);
          lines.push(item(doc));
        }
        lines.push('');
      }
      // Docs outside the sidebars (the roadmap), then the extra links: what agents can skip
      lines.push('## Optional', '');
      for (const doc of docs.values())
        if (!listed.has(doc.id))
          lines.push(item(doc));
      for (const {title: linkTitle, href, description} of optional)
        lines.push(`- [${linkTitle}](${siteConfig.url}${siteConfig.baseUrl}${href.replace(/^\//, '')}): ${oneLine(description)}`);
      text = lines.join('\n') + '\n';
    },
    async postBuild() {
      if (!text)
        return;
      fs.writeFileSync(path.join(outDir, 'llms.txt'), text);
      await Promise.all(pages.map(async ({permalink, description}) => {
        const route = decodeURIComponent(permalink.slice(siteConfig.baseUrl.length)).replace(/\/$/, '');
        const html = await fs.promises.readFile(path.join(outDir, route, 'index.html'), 'utf8');
        const url = absoluteUrl(permalink);
        const markdown = await toMarkdown(html, url);
        if (!markdown)
          throw new Error(`[qaboard-llms-txt] no content found in ${route}/index.html: did the theme's markup change?`);
        // under the title: what the page is about, and its address
        const about = `${description ? `> ${oneLine(description)}\n>\n` : ''}> ${url}\n`;
        await fs.promises.writeFile(path.join(outDir, `${route}.md`), markdown.replace(/^(# .*\n)?\n?/, (_, h1 = '') => `${h1}${h1 && '\n'}${about}\n`));
      }));
    },
  };
};
