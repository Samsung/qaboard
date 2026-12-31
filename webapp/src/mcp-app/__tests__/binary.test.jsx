/**
 * Binary files in the app of `qa mcp`: read by parts through the tools (qaboard/evidence/answers.py output_part, files.py
 * files_part), opened how the model read them. Run with: cd webapp && npm test -- mcp-app
 */
import { Buffer } from 'node:buffer';
import fs from 'node:fs';
import path from 'node:path';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

const { callTool } = vi.hoisted(() => ({ callTool: vi.fn() }));
vi.mock('../host', async original => ({
  ...await original(), callTool, useHost: () => ({ context: { theme: 'light' }, capabilities: { serverTools: {} }, result: null, received: 0 }),
}));
vi.mock('../../image-viewer', () => ({ ImageViewer: props => <div data-testid="image">{props.image.label} {props.image.tiles.width}x{props.image.tiles.height}, {props.reference?.label}</div> }));

import { OutputResult } from '../outputs';

const file = fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures/binary/sensor.u12.bin'));
const answers = (content, size = file.length) => (_name, { part }) => Promise.resolve({ structuredContent: part
  ? { view: 'bytes', start: part[0], size, bytes: (size === file.length ? file.subarray(...part) : Buffer.alloc(part[1] - part[0], 7)).toString('base64') } : content });
const parts = () => callTool.mock.calls.filter(([, args]) => args.part);
const said = { content: [{ type: 'text', text: 'It looks like an image' }], structuredContent: { view: 'binary', path: 'sensor.bin', run_id: 2, reference_run_id: 12, layout: 'uint16 80x240', links: {} } };
beforeEach(() => { callTool.mockReset(); });

it("shows a run's file next to the reference's, how the model read it", async () => {
  callTool.mockImplementation(answers({ view: 'content', kind: 'binary', path: 'sensor.bin', run_id: 2, reference_run_id: 12, sizes: { new: file.length, reference: file.length }, options: { layout: 'uint16 160x120' }, links: {} }));
  render(<OutputResult result={said}/>);
  expect(screen.getByText('It looks like an image')).toBeTruthy();
  await waitFor(() => expect(screen.getByTestId('image').textContent).toBe('this run 80x240, reference'));
  // each part once, and not remembered twice: the viewer keeps them
  expect(parts()).toEqual([
    ['read_output', { run_id: 2, path: 'sensor.bin', part: [0, file.length] }, { keep: false }],
    ['read_output', { run_id: 12, path: 'sensor.bin', part: [0, file.length] }, { keep: false }],
  ]);
});

it('shows two files, and opens structs as records', async () => {
  const compared = { new: 'a/x.bin', reference: 'b/x.bin' };
  callTool.mockImplementation(answers({ view: 'content', kind: 'binary', path: 'x.bin', names: compared, sizes: { new: file.length, reference: file.length }, links: {} }));
  render(<OutputResult result={{ content: said.content, structuredContent: { view: 'binary', path: 'x.bin', names: compared, compared, layout: 'struct {\n  float x;\n  uint32_t id;\n}', links: {} } }}/>);
  expect(await screen.findByText('4,800 records')).toBeTruthy();
  expect(parts().map(([name, { side }]) => [name, side])).toEqual([['read_files', 'new'], ['read_files', 'reference']]);
});

it('reads little of large files, in parts a tool can answer', async () => {
  const size = 50_000_000;
  callTool.mockImplementation(answers({ view: 'content', kind: 'binary', path: 'large.bin', run_id: 2, sizes: { new: size, reference: null }, links: {} }, size));
  render(<OutputResult result={{ ...said, structuredContent: { ...said.structuredContent, path: 'large.bin', layout: '' } }}/>);
  const button = await screen.findByRole('button', { name: /Read the whole file/ });
  expect(parts().reduce((sum, [, { part: [from, to] }]) => sum + to - from, 0)).toBeLessThan(2_000_000);
  fireEvent.click(button);
  await waitFor(() => expect(screen.queryByText(/of 50 MB/)).toBeNull(), { timeout: 15_000 });
  expect(Math.max(...parts().map(([, { part: [from, to] }]) => to - from))).toBeLessThanOrEqual(4_000_000);
}, 20_000);

it('keeps the summary when the server is too old to send parts, or refuses', async () => {
  callTool.mockRejectedValue(new Error('it is a binary file'));
  render(<OutputResult result={said}/>);
  expect(await screen.findByText(/The viewer can't open this file/)).toBeTruthy();
  expect(screen.getByText('It looks like an image')).toBeTruthy();
});
