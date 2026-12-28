/**
 * The app has one of each of these helpers. The standalone viewers have their own: they can't import the app (CLAUDE.md).
 * Run with: cd webapp && npm test -- sharedHelpers
 */
import { expect, test } from 'vitest';

const sources = import.meta.glob([
  '../../**/*.{js,jsx,ts,tsx}', '!../../**/__tests__/**', '!../../**/playground*/**', '!../../**/playground.jsx',
  '!../../image-viewer/**', '!../../trends/**', '!../../mcp-app/**', '!../../viewers/*/**',
  '!../../components/tuning/code.js', // runs alone in a worker
], { query: '?raw', import: 'default', eager: true });

// what a copy looks like, and what to use instead
const helpers = [
  { use: 'plural or plural_number, utils/plural.js', copy: /=> `\$\{[^`]*\}\$\{\w+ === 1 \? '' : 's'\}`;?$|\(\w+, \w+(, \w+ = `\$\{\w+\}s`)?\) => `\$\{.*=== 1 \?/m },
  { use: 'is_number, utils/types.js', copy: /= (\w+) => typeof \1 === 'number' && Number\.isFinite\(\1\);/ },
  { use: 'is_object, utils/types.js', copy: /= (\w+) => \1 !== null && typeof \1 === 'object' && !Array\.isArray\(\1\);/ },
  { use: 'useDebounced, utils/useDebounced.js', copy: /const useDebounced\w* =|function useDebounced/ },
  { use: 'useMediaQuery, utils/useMediaQuery.js', copy: /window\.matchMedia\(\w+\) : null/ },
  { use: 'modal_open, utils/keyboard.js', copy: /const modal_open =/ },
  { use: 'showSuccess or showError, utils/toasts.js', copy: /const showSuccess =/ },
];

test.each(helpers)('$use', ({ use, copy }) => {
  const [file] = use.split(', ')[1].split(' ');
  const found = Object.entries(sources).filter(([, source]) => copy.test(source)).map(([path]) => path.replace(/^(\.\.\/)+/, ''));
  expect(found.filter(path => path !== file.split('/').pop() && path !== file), `import ${use} instead`).toEqual([]);
});
