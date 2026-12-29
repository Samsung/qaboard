/**
 * The viewers of the app of `qa mcp` that are its own: series, tables, logged media, figures. What they read and compare is
 * tested with the web app's viewers. Run with: cd webapp && npm test -- mcp-app
 */
import fs from 'node:fs';
import path from 'node:path';
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { callTool, host } = vi.hoisted(() => ({ callTool: vi.fn(), host: { context: { theme: 'light' }, capabilities: {}, refreshed: 0 } }));
vi.mock('../host', async original => ({ ...await original(), callTool, useHost: () => host }));

import { Content } from '../outputs';
import { LineChart } from '../charts';

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures', name), 'utf8');
const view = (file, kind, content, reference = null, extra = {}) => render(<Content data={{ view: 'content', run_id: 2, reference_run_id: 12, path: file, kind, new: content, reference, ...extra }}/>);
beforeEach(() => {
  callTool.mockReset();
  vi.stubGlobal('ResizeObserver', class { constructor(callback) { this.callback = callback; } observe() { this.callback([{ contentRect: { width: 400 } }]); } disconnect() {} });
});

describe('series', () => {
  it('are charts of the new curves and the reference\'s, dashed', () => {
    const { container } = view('training.series.jsonl', 'series', fixture('series/training.series.jsonl'), fixture('series/training.series.jsonl'));
    expect(container.querySelectorAll('.qa-chart').length).toBeGreaterThan(0);
    expect(container.querySelectorAll('svg.qa-plot path.qa-line-new').length).toBe(container.querySelectorAll('svg.qa-plot path.qa-line-reference').length);
  });
  it('that can\'t be read are shown as text', () => {
    const { container } = view('train.series.json', 'series', 'not series');
    expect(container.querySelector('.qa-text')).not.toBeNull();
  });
});

describe('charts', () => {
  const lines = [{ name: 'new', className: 'qa-line-new', x: [0, 1, 2], y: [1, 2, 3] }, { name: 'reference', className: 'qa-line-reference', x: [0, 1, 2], y: [1, 1, 1] }];
  it('are read with the arrows, and hide a line', () => {
    const { container } = render(<LineChart title="loss" lines={lines} x_title="epoch"/>);
    const plot = screen.getByRole('img', { name: 'loss by epoch' });
    fireEvent.keyDown(plot, { key: 'ArrowRight' });
    fireEvent.keyDown(plot, { key: 'ArrowRight' });
    expect(container.querySelector('.qa-tip')).toHaveTextContent('epoch 12.000 new1.000 reference');
    fireEvent.click(screen.getByRole('button', { name: 'reference' }));
    expect(container.querySelectorAll('svg.qa-plot path')).toHaveLength(1);
    // never the last one
    fireEvent.click(screen.getByRole('button', { name: 'new' }));
    expect(container.querySelectorAll('svg.qa-plot path')).toHaveLength(1);
  });
});

describe('tables', () => {
  it('show what differs from the reference\'s, and curves', async () => {
    const { container } = view('peaks.csv', 'text', 'time,height,name\n0,1.5,a\n1,2.5,b\n2,3,c\n', 'time,height,name\n0,1.5,a\n1,2.0,b\n2,3,c\n');
    fireEvent.click(await screen.findByRole('button', { name: 'Table' }));
    expect(container.querySelectorAll('.qa-other')).toHaveLength(1);
    expect(container.querySelector('.qa-other')).toHaveTextContent('2.5');
    fireEvent.click(screen.getByRole('button', { name: 'Curves' }));
    expect(container.querySelector('svg.qa-plot path.qa-line-reference')).not.toBeNull();
  });
  it('are text when they aren\'t tables', async () => {
    const { container } = view('notes.csv', 'text', 'just a sentence');
    await vi.waitFor(() => expect(container.querySelector('.qa-text')).not.toBeNull());
  });
});

describe('logged media', () => {
  it('shows a step, and asks for its files', async () => {
    callTool.mockImplementation(async (name, args) => ({ structuredContent: name === 'thumbnails'
      ? { view: 'thumbnails', path: args.path, images: args.run_ids.map(run_id => ({ run_id, image: 'data:image/png;base64,iVBORw0KGgo=' })) }
      : { view: 'content', path: args.path, run_id: args.run_id, kind: 'text', new: '<b id="injected">hi</b>', reference: null, links: {} } }));
    const { container } = view('media.jsonl', 'media', fixture('media/run/media.jsonl'), fixture('media/run/media.jsonl'));
    expect(container.querySelector('.qa-media')).not.toBeNull();
    await vi.waitFor(() => expect(callTool).toHaveBeenCalled());
    const slider = screen.getByRole('slider');
    fireEvent.change(slider, { target: { value: '0' } });
    await vi.waitFor(() => expect(container.querySelector('.qa-media img, .qa-media pre')).not.toBeNull());
    expect(container.querySelector('#injected')).toBeNull();
  });
});

describe('figures', () => {
  it('say what they need when Plotly can\'t be loaded', async () => {
    const figure = JSON.stringify({ data: [{ type: 'scatter', x: [1, 2], y: [3, 4] }], layout: {} });
    view('roc.plotly.json', 'plotly', figure, figure, { origin: undefined });
    expect(await screen.findByText(/Plotly couldn't be loaded/)).toBeInTheDocument();
  });
  it('that aren\'t some are text', () => {
    const { container } = view('roc.plotly.json', 'plotly', '{"data": []}');
    expect(container.querySelector('.qa-text')).not.toBeNull();
  });
});

describe('videos and audio', () => {
  it('play what was sent, side by side', () => {
    const { container } = view('clip.webm', 'video', 'data:video/webm;base64,AAAA', 'data:video/webm;base64,AAAA');
    expect(container.querySelectorAll('video')).toHaveLength(2);
    // only what the server encoded: a text file named .webm isn't an address
    const { container: other } = view('clip.webm', 'video', 'https://elsewhere/clip.webm');
    expect(other.querySelector('video')).toBeNull();
  });
});
