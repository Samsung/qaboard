// Checks that the API's reference has a page per tag of openapi.yaml (docs/reference/api/), and rebuilds the reference
// pages when what they're made from changes. The pages' content: ./remark.js.
const fs = require('fs');
const path = require('path');
const {SCHEMAS, CLI, OPENAPI, operations, slug} = require('./remark');

module.exports = function qaboardReferencePlugin({siteDir}) {
  return {
    name: 'qaboard-reference',
    getPathsToWatch: () => [path.join(SCHEMAS, '*.json'), CLI, OPENAPI],
    async loadContent() {
      const dir = path.join(siteDir, 'docs', 'reference', 'api');
      const missing = [...new Set(operations().map(o => o.tags?.[0]))].filter(tag => {
        const page = path.join(dir, `${slug(tag)}.mdx`);
        return !fs.existsSync(page) || !fs.readFileSync(page, 'utf8').includes(`<ApiReference tag="${tag}" />`);
      });
      if (missing.length)
        throw new Error(`[qaboard-reference] openapi.yaml has endpoints without a page: add docs/reference/api/<tag>.mdx (and to sidebars.ts) for ${missing.join(', ')}, like the others there`);
    },
    // The pages are cached by their own source (Rspack's persistent cache): what they're made from counts too
    configureWebpack: () => ({
      experiments: {
        cache: {
          buildDependencies: [
            ...fs.readdirSync(SCHEMAS).filter(f => f.endsWith('.json')).map(f => path.join(SCHEMAS, f)), CLI, OPENAPI,
            ...fs.readdirSync(__dirname).map(f => path.join(__dirname, f)),
          ],
        },
      },
    }),
  };
};
