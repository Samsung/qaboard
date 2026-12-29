/**
 * styled-components forwards every prop to the DOM, except those starting with $: the styles may read only those.
 * An `isOpen` read by a template would also be an attribute of the element, and React warns about it.
 */
import { parseSync, traverse } from '@babel/core';
import { expect, it } from 'vitest';

const sources = import.meta.glob(['../**/*.{js,jsx,ts,tsx}', '!../**/__tests__/**'], { query: '?raw', import: 'default', eager: true });

// as: styled-components' own. theme: from a ThemeProvider
const allowed = name => name.startsWith('$') || ['as', 'theme'].includes(name);

// the props that the functions in a file's styled, css, keyframes... templates read
const props_read = (code, filename) => {
  const read = [];
  const add = (key, node) => read.push(`${key.name ?? key.value}, line ${node.loc.start.line}`);
  traverse(parseSync(code, { filename, babelrc: false, configFile: false, parserOpts: { plugins: ['jsx', ...(/\.tsx?$/.test(filename) ? ['typescript'] : [])] } }), {
    Function(path) {
      if (!path.parentPath.isTemplateLiteral() || !path.parentPath.parentPath.isTaggedTemplateExpression()) return;
      const [props] = path.get('params');
      if (props?.isObjectPattern())
        props.node.properties.forEach(p => p.key && !allowed(p.key.name ?? p.key.value) && add(p.key, p));
      if (props?.isIdentifier())
        path.scope.getBinding(props.node.name).referencePaths.forEach(({ parent }) => {
          if (parent.type.endsWith('MemberExpression') && !parent.computed && !allowed(parent.property.name)) add(parent.property, parent);
        });
    },
  });
  return read;
};

it('finds the props that styles read', () => {
  const code = 'const A = styled.div`${p => p.$ok && p.isOpen} ${({ $ok, wide }) => wide} ${p => css`${q => q.size}`}`';
  expect(props_read(code, 'a.jsx')).toEqual(['isOpen, line 1', 'wide, line 1', 'size, line 1']);
});

it('styled components read only transient props ($name)', () => {
  const styled = Object.entries(sources).filter(([, code]) => code.includes('styled-components'));
  expect(styled.length).toBeGreaterThan(50);
  expect(styled.flatMap(([file, code]) => props_read(code, file).map(prop => `${file}: ${prop}`))).toEqual([]);
});
