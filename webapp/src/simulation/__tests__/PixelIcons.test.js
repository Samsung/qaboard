import { describe, expect, it } from "vitest";

import { icon_svg, ink, pixel_icons, small } from "../PixelIcons";

describe('pixel icons', () => {
  it.each(Object.entries(pixel_icons))('%s is 24 by 24 pixels, in the colors of both palettes', (_name, rows) => {
    expect(rows).toHaveLength(24);
    for (const row of rows) expect(row).toHaveLength(24);
    const colors = new Set(rows.join('').replaceAll('.', ''));
    for (const palette of Object.values(ink)) expect(Object.keys(palette)).toEqual(expect.arrayContaining([...colors]));
  });

  it.each(Object.entries(small))('the sign %s has rows of one width', (_name, rows) => {
    expect(new Set(rows.map(row => row.length)).size).toBe(1);
  });

  it('draws a run of pixels as one rectangle', () => {
    expect(icon_svg(['.dd.w'], ink.pink)).toContain('<path fill="#1a1a1a" d="M1 0h2v1h-2z"/><path fill="#ffffff" d="M4 0h1v1h-1z"/>');
  });
});
