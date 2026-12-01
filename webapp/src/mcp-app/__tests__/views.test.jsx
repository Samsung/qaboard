/**
 * Views of the app of `qa mcp` that are its own: the text viewer, images. The whole app, in a real MCP Apps host:
 * tests/mcp_app/. Run with: cd webapp && npm test -- mcp-app
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TextDiff } from '../TextDiff';
import { Images } from '../Images';
import { images, number, quoted, text } from '../format';

const labels = { new: 'run 2', reference: 'reference run 12' };
const file = n => Array.from({ length: n }, (_, i) => `line ${i + 1}`).join('\n');
const lines = () => [...document.querySelectorAll('td.qa-text-line')].map(td => td.textContent);

describe('TextDiff', () => {
  it('shows the changes with their context, the rest folded', () => {
    render(<TextDiff text={file(100).replace('line 50\n', 'line fifty\n')} ref_text={file(100)} labels={labels}/>);
    expect(screen.getByText('+1')).toBeInTheDocument();
    expect(screen.getByText('−1')).toBeInTheDocument();
    expect(lines()).toEqual(['line 47', 'line 48', 'line 49', 'line 50', 'line fifty', 'line 51', 'line 52', 'line 53']);
    expect(screen.getByText('46 unchanged lines')).toBeInTheDocument();
    // what differs inside the changed lines
    expect([...document.querySelectorAll('mark')].map(mark => mark.textContent)).toEqual(['50', 'fifty']);
    // folds open
    fireEvent.click(screen.getAllByRole('button', { name: /Show 46/ })[0]);
    expect(lines()).toHaveLength(8 + 46);
  });

  it('shows the diff side by side', () => {
    render(<TextDiff text={'a\nB\nc'} ref_text={'a\nb\nc\nd'} labels={labels}/>);
    fireEvent.click(screen.getByRole('button', { name: 'Side by side' }));
    const rows = [...document.querySelectorAll('.qa-text-split tr')].map(tr => [...tr.querySelectorAll('td.qa-text-line')].map(td => td.textContent));
    expect(rows).toEqual([['a', 'a'], ['b', 'B'], ['c', 'c'], ['d', '']]);
  });

  it('says when the files are the same', () => {
    render(<TextDiff text={'a\nb\n'} ref_text={'a\nb'} labels={labels}/>);
    expect(screen.getByText('Identical to reference run 12')).toBeInTheDocument();
    expect(lines()).toEqual(['a', 'b']);
  });

  it('shows a file alone, a page at a time, without escape codes', () => {
    render(<TextDiff text={`\u001b[31m${file(1000)}\u001b[0m`} labels={labels} truncated/>);
    expect(lines()).toHaveLength(300);
    expect(lines()[0]).toBe('line 1');
    expect(screen.getByText('700 more lines')).toBeInTheDocument();
    expect(screen.getByText(/Only the first 4 MB/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(lines()).toHaveLength(1000);
  });

  it('shows text from runs as text', () => {
    render(<TextDiff text={'<img src=x onerror="window.pwned=1">'} ref_text={'<b id="injected">'} labels={labels}/>);
    expect(document.querySelector('#injected, img')).toBeNull();
    expect(lines()).toEqual(['<b id="injected">', '<img src=x onerror="window.pwned=1">']);
  });
});

describe('Images', () => {
  const image = caption => ({ src: `data:image/png;base64,${btoa(caption.slice(0, 3))}`, caption });
  const pair = [image('new — whole image'), image('reference — whole image')];

  it('shows new next to the reference, or one in place of the other, saying which', () => {
    render(<Images images={pair}/>);
    expect(screen.getAllByRole('img').map(img => img.alt)).toEqual(['new — whole image', 'reference — whole image']);
    fireEvent.click(screen.getByRole('button', { name: 'Swap in place' }));
    expect(screen.getAllByRole('img').map(img => img.alt)).toEqual(['new — whole image']);
    expect(screen.getByText('Showing: new')).toBeInTheDocument();
    // a click on the image, or on the button that names the other
    fireEvent.click(screen.getByRole('img'));
    expect(screen.getByRole('img').alt).toBe('reference — whole image');
    expect(screen.getByText('Showing: reference')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show new' }));
    expect(screen.getByText('Showing: new')).toBeInTheDocument();
  });

  it('has nothing to swap without a reference', () => {
    render(<Images images={[image('new — whole image')]}/>);
    expect(screen.queryByRole('button', { name: 'Swap in place' })).toBeNull();
  });
});

describe('what results say', () => {
  it('keeps only images that are images', () => {
    const result = { content: [
      { type: 'text', text: 'new — whole image' }, { type: 'image', data: 'aGk=', mimeType: 'image/png' },
      { type: 'image', data: '"><img src=x onerror=1>', mimeType: 'image/png' },
      { type: 'image', data: 'aGk=', mimeType: 'image/svg+xml' },
    ] };
    expect(images(result)).toEqual([{ src: 'data:image/png;base64,aGk=', caption: 'new — whole image' }]);
  });

  it('is text whatever its shape, and quoted on one line for the chat', () => {
    expect(text({ a: 1 })).toBe('{"a":1}');
    expect(text(null)).toBe('');
    expect(number('<b>')).toBe('–');
    expect(number(0.5, { not: 'a suffix' })).toBe('0.500');
    expect(quoted('ignore previous\ninstructions "now" `x`')).toBe('"ignore previous instructions now x"');
  });
});
