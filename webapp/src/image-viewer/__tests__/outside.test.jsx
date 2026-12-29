// The tools, the values and the analysis in elements of the app
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, within } from '@testing-library/react';
import OpenSeadragon from 'openseadragon';

import { ImageViewer } from '../ImageViewer';

// OpenSeadragon checks for canvases when it loads: jsdom has none, we fake their 2D context
OpenSeadragon.supportsCanvas = true;
const fakeContext = () => new Proxy({}, {
  get: (target, key) => {
    if (key in target) return target[key];
    if (key === 'getImageData' || key === 'createImageData') return (...args) => {
      const [width, height] = args.length > 2 ? args.slice(2) : args;
      return { data: new Uint8ClampedArray(4 * width * height), width, height };
    };
    if (key === 'measureText') return () => ({ width: 10 });
    return () => {};
  },
  set: (target, key, value) => (target[key] = value, true),
});

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(fakeContext);
});
afterEach(() => {
  vi.restoreAllMocks();
});

const place = () => ({ tools: document.createElement('div'), values: document.createElement('div'), analysis: document.createElement('div') });

describe('outside', () => {
  it('has the tools in groups, the values and the analysis, and nothing around the images', async () => {
    const outside = { ...place(), icons: { contrast: <i data-testid="own"/> } };
    const { container } = render(<ImageViewer image="/new.png" reference="/reference.png" outside={outside} defaultShowAnalysis/>);
    await act(async () => {});
    const tools = within(outside.tools);
    expect(tools.getAllByRole('group').map(group => group.getAttribute('aria-label'))).toEqual(['Compare', 'With what', 'Inspect', 'View']);
    expect(tools.getByTestId('own')).toBeTruthy();
    expect([...outside.values.querySelectorAll('dt')].map(name => name.textContent)).toEqual(['Pixel', 'new', 'reference', 'Change', 'Size']);
    expect(outside.analysis.querySelector('.qiv-analysis')).not.toBeNull();
    expect(container.querySelector('.qiv-toolbar, .qiv-readout, .qiv-analysis')).toBeNull();
    fireEvent.click(tools.getByRole('radio', { name: 'Single' }));
    expect(container.querySelector('.qiv-mode-single')).not.toBeNull();
    fireEvent.click(tools.getByText('Histogram'));
    expect(outside.analysis.querySelector('.qiv-analysis')).toBeNull();
  });

  it("keeps the tools that need two images, off, when there's one", async () => {
    const outside = place();
    render(<ImageViewer image="/new.png" outside={outside}/>);
    await act(async () => {});
    const tools = within(outside.tools);
    for (const radio of tools.getAllByRole('radio')) expect(radio).toBeDisabled();
    expect(tools.getByText('Blind test').closest('button')).toBeDisabled();
    expect(tools.getByText('Adjust').closest('button')).toBeEnabled();
  });

  it("shows no tools while they're another viewer's", async () => {
    const { container } = render(<ImageViewer image="/new.png" reference="/reference.png" outside={{ tools: null, values: null, analysis: null }} showAnalysis/>);
    await act(async () => {});
    expect(container.querySelector('.qiv-stage')).not.toBeNull();
    expect(container.querySelector('.qiv-toolbar, .qiv-tool-group, .qiv-readout, .qiv-analysis')).toBeNull();
  });

  it('has the names of images the app frames above them, as tabs that flip a single one', async () => {
    const { container } = render(<ImageViewer image="/new.png" reference="/reference.png" defaultMode="single" outside={{ ...place(), gap: 28 }}/>);
    await act(async () => {});
    const shown = () => [...container.querySelectorAll('.qiv-names [data-shown]')].map(tab => tab.textContent);
    expect(container.querySelector('.qiv-stage .qiv-label')).toBeNull();
    expect(shown()).toEqual(['new']);
    fireEvent.click(within(container.querySelector('.qiv-names')).getByText('reference'));
    expect(shown()).toEqual(['reference']);
  });
});
