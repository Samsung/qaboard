/**
 * What the app of `qa mcp` shows for two files that aren't a run's: the answers of `compare_files`, and the viewers it
 * opens from those of `read_files` (qaboard/evidence_files.py). Run with: cd webapp && npm test -- mcp-app
 */
import fs from 'node:fs';
import path from 'node:path';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { callTool, viewer } = vi.hoisted(() => ({ callTool: vi.fn(), viewer: vi.fn() }));
vi.mock('../host', async original => ({
  ...await original(), callTool, useHost: () => ({ context: { theme: 'light' }, capabilities: { serverTools: {} }, result: null, received: 0 }),
}));
vi.mock('../../image-viewer', () => ({ ImageViewer: props => { viewer(props); return <div>{props.image.label} {props.reference?.label}</div>; } }));

import { OutputResult } from '../outputs';
import { shortNames } from '../format';

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures', name), 'utf8');
const compared = { new: '/mnt/v2/out.png', reference: '/mnt/v1/out.png' };
const PNG = 'iVBORw0KGgo=';
const images = {
  content: [{ type: 'text', text: 'summary' }, ...['new', 'reference'].flatMap(side => [{ type: 'text', text: `${side} — whole image` }, { type: 'image', data: PNG, mimeType: 'image/png' }])],
  structuredContent: { view: 'images', path: 'out.png', names: compared, compared, links: {}, regions: [], size: [300, 200], notes: ['600 pixels differ'] },
};
const shown = () => viewer.mock.lastCall[0];

describe('shortNames', () => {
  it('keeps what tells the two apart', () => {
    expect(shortNames({ new: 'a/after.png', reference: '/x/before.png' })).toEqual({ new: 'after.png', reference: 'before.png' });
    expect(shortNames({ new: '/mnt/v2/run/out.png', reference: '/mnt/v1/run/out.png' })).toEqual({ new: 'v2/run/out.png', reference: 'v1/run/out.png' });
    expect(shortNames({ new: 'out.png', reference: 'out.png' })).toEqual({ new: 'out.png', reference: 'out.png' });
    expect(shortNames({ new: 'out.png', reference: '/mnt/out.png' })).toEqual({ new: 'out.png', reference: 'mnt/out.png' });
    expect(shortNames(undefined)).toEqual({ new: '', reference: '' });
  });
});

describe('two images', () => {
  beforeEach(() => { callTool.mockReset(); viewer.mockReset(); });

  it('are shown from their files', async () => {
    callTool.mockResolvedValue({ structuredContent: { view: 'image_files', new: { mime: 'image/jpeg', data: 'AAAA' }, reference: { mime: 'image/png', data: 'BBBB' } } });
    render(<OutputResult result={images}/>);
    await screen.findByText(/The files themselves/);
    expect(callTool).toHaveBeenCalledExactlyOnceWith('read_files', compared, { fresh: false });
    expect(shown().image).toEqual({ url: 'data:image/jpeg;base64,AAAA', label: 'new · v2/out.png' });
    expect(shown().reference).toEqual({ url: 'data:image/png;base64,BBBB', label: 'reference · v1/out.png' });
    expect(screen.getByText('600 pixels differ')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/\brun\b/);
  });

  it('are the images sent when the files can\'t be had, or aren\'t images', async () => {
    for (const answer of [() => Promise.reject(new Error('too large')), () => Promise.resolve({ structuredContent: { view: 'image_files', new: { mime: 'image/svg+xml', data: 'AAAA' }, reference: { mime: 'image/png', data: '"onerror' } } })]) {
      callTool.mockImplementation(answer);
      const { unmount } = render(<OutputResult result={images}/>);
      await screen.findByText(/A preview, as it was sent/);
      expect(shown().image.url).toBe(`data:image/png;base64,${PNG}`);
      unmount();
    }
  });
});

describe('two files in a format', () => {
  it('open in their viewer, from what compare_files was asked', async () => {
    const junit = fixture('junit/junit.xml');
    const asked = { new: 'a.xml', reference: 'b.xml', type: 'junit/xml' };
    callTool.mockReset();
    callTool.mockResolvedValue({ structuredContent: { view: 'content', kind: 'junit', path: 'a.xml', names: asked, new: junit, reference: junit, links: {} } });
    const { container } = render(<OutputResult result={{ content: [{ type: 'text', text: 'summary' }],
      structuredContent: { view: 'table', kind: 'junit', title: 'Tests', path: 'a.xml', names: { new: 'a.xml', reference: 'b.xml' }, compared: asked, links: {}, rows: [], columns: [], summary: [] } }}/>);
    await vi.waitFor(() => expect(container.querySelector('.qa-junit')).not.toBeNull());
    expect(callTool).toHaveBeenCalledExactlyOnceWith('read_files', asked);
    expect(container.querySelector('h2').textContent).toBe('a.xml vs b.xml');
  });
});
