// The icons the code names come with it, and show on the first render (webapp/blueprintIcons.js)
import { render } from '@testing-library/react';
import { Icon, NonIdealState } from '@blueprintjs/core';
import { blueprintIcons, icon_names, inline_icons, named_icons } from '../../blueprintIcons.js';

const names = icon_names();

describe("Blueprint's icons", () => {
  test('the icons a module names', () => {
    const code = `
      <Button icon="add" rightIcon={open ? 'chevron-up' : 'chevron-down'}/>
      const status_icons = { failed: 'error', ok: \`tick\` };
      <Icon icon={IconNames.CARET_DOWN}/>
      // not icons: other cases, parts of names, interpolations
      "Add", 'add-', \`edit-\${kind}\`, 'not-an-icon', "it's 'cross'"
    `;
    expect(named_icons(code, names)).toEqual(['add', 'caret-down', 'chevron-down', 'chevron-up', 'cross', 'error', 'tick']);
  });

  test('modules import the paths of the icons they name, after their code', () => {
    const plugin = blueprintIcons({ include: id => id.startsWith('/app/src/') });
    const code = 'export const A = () => <Button icon="add" text="Add"/>;';
    expect(plugin.transform(code, '/app/src/a.jsx').code).toBe(`${code}\nimport "virtual:blueprint-icon/add";\n`);
    expect(plugin.transform(code, '/app/node_modules/x/a.jsx')).toBeUndefined();
    expect(plugin.transform(code, '/app/other/a.jsx')).toBeUndefined();
    expect(plugin.transform('const a = "no icon";', '/app/src/a.jsx')).toBeUndefined();
  });

  test('icons written in a module (the release notes) are those that exist', () => {
    const code = inline_icons(['clean', 'not-an-icon']);
    expect(code).toMatch(/^import \{ register \} from "virtual:blueprint-icons";\nregister\("clean", \["[mM]/);
    expect(code).not.toContain('not-an-icon');
    expect(inline_icons([])).toBe('');
  });

  // Blueprint shows nothing until it has an icon's paths. These are named here: this module registers them first.
  test('icons are drawn on the first render, in both sizes', () => {
    const { container } = render(<>
      <Icon icon="paperclip"/>
      <NonIdealState icon="satellite" title="Large"/>
    </>);
    const paths = icon => container.querySelector(`svg[data-icon="${icon}"] path`);
    expect(paths('paperclip')).not.toBeNull();
    expect(paths('satellite')).not.toBeNull();
    expect(container.querySelector('svg[data-icon="satellite"]').getAttribute('viewBox')).toBe('0 0 20 20');
  });
});
