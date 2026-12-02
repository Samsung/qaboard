import { describe, expect, it } from 'vitest';

import { footer_parts } from '../Footer';

describe('footer_parts', () => {
  it('reads [label](url) links between texts', () => {
    expect(footer_parts('© Acme · [Terms](https://acme.example/terms) · [Help](mailto:help@acme.example)')).toEqual([
      { text: '© Acme · ' },
      { text: 'Terms', href: 'https://acme.example/terms' },
      { text: ' · ' },
      { text: 'Help', href: 'mailto:help@acme.example' },
    ]);
  });

  it('keeps other links as text', () => {
    expect(footer_parts('[x](javascript:alert(1))')).toEqual([{ text: '[x](javascript:alert(1)' }, { text: ')' }]);
    expect(footer_parts('[x](/relative)')).toEqual([{ text: '[x](/relative)' }]);
  });

  it('shows nothing without a footer', () => {
    expect(footer_parts(null)).toEqual([]);
    expect(footer_parts('')).toEqual([]);
  });
});
