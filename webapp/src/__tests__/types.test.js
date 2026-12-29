import fs from 'node:fs';
import path from 'node:path';

const src = path.resolve(import.meta.dirname, '..');
// The data: what the server answers, and what we make of it. Their .js files are checked by TypeScript (`npm run typecheck`)
// from the types in comments: webapp/CLAUDE.md "Types". Components (.jsx) aren't
const FOLDERS = ['api', 'commitLists', 'comparison', 'hooks', 'matching', 'metrics', 'routing', 'selectors', 'utils'];
const files = FOLDERS.flatMap(folder => fs.readdirSync(path.join(src, folder)).filter(name => name.endsWith('.js')).map(name => `${folder}/${name}`))
  .concat('defaults.js', 'publicIds.js', 'design/sideColors.js', 'runs/runStatus.js');

describe('Types of the data', () => {
  it('are checked in these folders', () => {
    expect(files.length).toBeGreaterThan(60);
    expect(files.filter(file => !fs.readFileSync(path.join(src, file), 'utf-8').startsWith('// @ts-check\n'))).toEqual([]);
  });

  it('say why when a line isn\'t', () => {
    const silenced = files.flatMap(file => fs.readFileSync(path.join(src, file), 'utf-8').split('\n')
      .filter(line => /@ts-(ignore|nocheck)/.test(line) || /@ts-expect-error\s*$/.test(line)).map(line => `${file}: ${line.trim()}`));
    expect(silenced).toEqual([]);
  });
});
