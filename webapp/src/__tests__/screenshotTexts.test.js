// The docs' screenshots (docs-media/shots/) click and wait for the app's texts, but aren't taken in pull requests: this
// says when one of those texts isn't in the web app's source anymore (not when it's only written somewhere else). The Playwright tests (webapp/e2e/) run, they need no such check.
import fs from 'fs';
import path from 'path';

const root = path.join(import.meta.dirname, '../../..');

const files_in = (folder, extensions, skipped = ['node_modules']) => fs.readdirSync(path.join(root, folder), { withFileTypes: true, recursive: true })
  .filter(file => file.isFile() && extensions.includes(path.extname(file.name)))
  .map(file => path.join(file.parentPath, file.name))
  .filter(file => !file.split(path.sep).some(part => skipped.includes(part)));
const read = file => fs.readFileSync(file, 'utf8');
// Playwright ignores the case, and spaces are one
const plain = text => text.replace(/\s+/g, ' ').toLowerCase();

// Texts that are neither in the app nor in the demo's files, with why
const elsewhere = {
  '0.900000000000': "a value of the demo's metrics, computed",
  'TotalCount': 'the name of a counter in a file of the demo, made by a benchmark',
  "doesn't know their Unix account": "the server's answer to an export (api/export_files.py)",
  'build-linux': "the shot's own GitLab job, in the answer it gives the page",
};

// {text, file}: getByText('Runs'), getByRole('button', { name: /^Delete/ }), locator(…, { hasText: 'Kept' })
const quoted = String.raw`'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"`;
const looked_for = new RegExp(String.raw`(?:getBy(?:Text|Label|Placeholder|Title|AltText)\(\s*|\bname:\s*|\bhasText:\s*)(?:${quoted}|/((?:[^/\\\n]|\\.)+)/[a-z]*)`, 'g');
const texts_of = file => [...read(file).matchAll(looked_for)].map(([, single, double, pattern]) => {
  const text = single ?? double;
  // of a regular expression, its longest plain part
  return text !== undefined ? text.replace(/\\(.)/g, '$1')
    : pattern.replace(/\\[dwsbDWS]/g, '\0').replace(/\\(.)/g, '$1').split(/[\0.*+?^$()|[\]{}]/).sort((a, b) => b.length - a.length)[0].trim();
});

// Texts with values in them, as lists of what's written around the values: `Leave out ${name}`, f"star {size} px" in the
// demo, <b>Evolution of {key}</b>. A value that chooses between texts, `${is_open ? 'Fold' : 'Unfold'} ${name}`, gives one list each
const value = /\$?\{((?:[^{}]|\{[^{}]*\})*)\}/;
const pieces_of = (text, before = []) => {
  const found = value.exec(text);
  if (!found) return [[...before, text]];
  const [start, end] = [text.slice(0, found.index), text.slice(found.index + found[0].length)];
  const choices = [...found[1].matchAll(/[?:] (?:'([^']*)'|"([^"]*)")/g)].map(match => match[1] ?? match[2]);
  if (choices.length === 2 && before.length < 3) return choices.flatMap(choice => pieces_of(`${start}${choice}${end}`, before));
  return pieces_of(end, [...before, start]);
};
const with_values = source => [...source.matchAll(/`((?:[^`\\]|\\.)*)`|>([^<>`]*\{[^<>`]*)<|\bf(?:'([^'\n]*)'|"([^"\n]*)")/g)]
  .map(([, ...groups]) => groups.find(group => group !== undefined))
  .filter(text => text.includes('{')).flatMap(text => pieces_of(text));
// Whether `text` can be what's written with its values, or its start. At least a third of it is written, not values, or its
// values are texts of the app too (`is_known`): `Start: ${action.title}`
const is_like = (text, [first, ...others], is_known = () => false) => {
  if (!text.startsWith(first)) return first.startsWith(text);
  let at = first.length;
  let written = first.length;
  const values = [];
  for (const piece of others) {
    if (!piece) continue;
    const found = text.indexOf(piece, at);
    if (found < 0) {
      // the text stops in this piece: "Delete all runs" of `Delete ${what} runs that match`
      const stops = Array.from({ length: text.length - at }, (_, i) => at + i).find(from => piece.startsWith(text.slice(from)));
      if (stops === undefined) return false;
      values.push(text.slice(at, stops));
      written += text.length - stops;
      at = text.length;
      break;
    }
    values.push(text.slice(at, found));
    at = found + piece.length;
    written += piece.length;
  }
  // (the last piece is empty when a value ends the text)
  if (others.at(-1) === '' && at < text.length) values.push(text.slice(at));
  return written >= 4 && (written >= text.length / 3 || values.every(is_known));
};

it("the texts the docs' screenshots look for are in the web app", () => {
  const sources = files_in('webapp/src', ['.js', '.jsx'], ['node_modules', '__tests__']).map(read);
  // names of runs, files, parameters...: the demo's projects
  const demo = [...files_in('docs-media', ['.py', '.yaml', '.json', '.js'], ['node_modules', 'shots']), ...files_in('examples', ['.py', '.yaml', '.md']), path.join(root, 'docs-media/shots/demoState.ts')].map(read);
  const all = plain([...sources, ...demo].join('\n'));
  const templates = [...sources, ...demo].flatMap(with_values).map(pieces => pieces.map(plain));

  const is_whole_text = found => found !== '' && [`'${found}'`, `"${found}"`, `>${found}<`].some(written => all.includes(written));
  const shots = files_in('docs-media/shots', ['.ts']);
  const texts = shots.flatMap(file => texts_of(file).map(text => ({ text, file: path.relative(root, file) })));
  expect(texts.length).toBeGreaterThan(250);
  const missing = texts.filter(({ text }) => !Object.hasOwn(elsewhere, text) && !all.includes(plain(text)) && !templates.some(pieces => is_like(plain(text), pieces, is_whole_text)));
  expect([...new Set(missing.map(({ text, file }) => `${file}: "${text}"`))],
    "the docs' screenshots look for texts that aren't in the web app anymore: change them there too, or say in `elsewhere` where they come from").toEqual([]);
});

it('knows texts with values in them', () => {
  const like = (source, text) => with_values(source).some(pieces => is_like(plain(text), pieces.map(plain)));
  expect(like('`Leave out ${name}`', 'Leave out scene night')).toBe(true);
  expect(like("`${is_open ? 'Fold' : 'Unfold'} ${name}`", 'Unfold detector')).toBe(true);
  expect(like("`Delete all ${mine ? 'your ' : ''}runs that match…`", 'Delete all runs that match')).toBe(true);
  expect(like("`Remove all ${mine ? 'your ' : ''}runs that match…`", 'Delete all runs that match')).toBe(false);
  expect(like('`Delete all ${n} files`', 'Delete all runs that match')).toBe(false);
  expect(like('`${n} runs`', 'Delete all runs that match')).toBe(false);
});
