// The tools, the values and the analysis in elements of the app
import { useState } from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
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
    expect(tools.getAllByRole('group').map(group => group.getAttribute('aria-label'))).toEqual(['Compare', 'With what', 'Inspect', 'Region', 'View']);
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

  it('shows the image alone, without its reference, when users pick it, and brings the reference back', async () => {
    const outside = place();
    document.body.append(outside.tools);
    const App = () => {
      const [alone, setAlone] = useState(false);
      return <ImageViewer image={{ url: '/new.png', label: 'Run 1' }} reference={{ url: '/reference.png', label: 'original' }} outside={outside} withoutReference={alone} onWithoutReferenceChange={setAlone}/>;
    };
    render(<App/>);
    await act(async () => {});
    const tools = within(outside.tools);
    const names = () => [...outside.values.querySelectorAll('dt')].map(name => name.textContent);
    fireEvent.click(tools.getByText('original').closest('button'));
    fireEvent.click(screen.getByRole('option', { name: /Only Run 1/ }));
    await act(async () => {});
    expect(names()).not.toContain('original');
    expect(tools.getByRole('radio', { name: 'Wipe' })).toBeDisabled();
    fireEvent.click(tools.getByText('only Run 1').closest('button'));
    expect(screen.getByRole('option', { name: /Only Run 1/ })).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByRole('option', { name: /original/, selected: false }));
    await act(async () => {});
    expect(names()).toContain('original');
    outside.tools.remove();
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

  it('has the tools of more than two images', async () => {
    const outside = place();
    const { container } = render(<ImageViewer image="/new.png" reference="/reference.png" more={['/input.png']} details={false} outside={outside}/>);
    await act(async () => {});
    fireEvent.click(within(outside.tools).getByText('Flip through'));
    expect(container.querySelector('.qiv-mode-single')).not.toBeNull();
  });

  it('gets the keys, also when the pointer is over another viewer', async () => {
    const { container } = render(<>
      <div id="input"><ImageViewer image="/input.png" outside={{ tools: null, values: null, analysis: null }}/></div>
      <div id="output"><ImageViewer image="/new.png" reference="/reference.png" outside={place()}/></div>
    </>);
    await act(async () => {});
    for (const viewer of container.querySelectorAll('.qiv')) viewer.getBoundingClientRect = () => ({ width: 100, height: 100, top: 0, bottom: 100, left: 0, right: 100 });
    fireEvent.pointerEnter(container.querySelector('#input .qiv'));
    fireEvent.keyDown(document.body, { key: '3' });
    expect(container.querySelector('#output .qiv-mode-single')).not.toBeNull();
  });

  it("asks the app for its own full screen, with the button and the key", async () => {
    const onChange = vi.fn();
    const outside = place();
    document.body.append(outside.tools);
    const { rerender } = render(<ImageViewer image="/new.png" outside={{ ...outside, fullScreen: { on: false, onChange } }}/>);
    await act(async () => {});
    const button = () => within(outside.tools).getByText('Full screen').closest('button');
    fireEvent.click(button());
    expect(onChange).toHaveBeenLastCalledWith(true);
    rerender(<ImageViewer image="/new.png" outside={{ ...outside, fullScreen: { on: true, onChange } }}/>);
    expect(button()).toHaveAttribute('title', 'Exit full screen (f or Esc)');
    // tools are in the page: the keys find them where they show
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue({ width: 100, height: 100, top: 0, bottom: 100, left: 0, right: 100 });
    fireEvent.keyDown(document.body, { key: 'f' });
    expect(onChange).toHaveBeenLastCalledWith(false);
    outside.tools.remove();
  });

  it('has the regions in the place of the analysis, not above the images', async () => {
    const outside = place();
    const regionSets = [{ id: 'presets', label: 'Presets', regions: [{ x: 0, y: 0, w: 10, h: 10, label: 'Sky' }, { x: 5, y: 5, w: 10, h: 10, label: 'Wall' }] },
      { id: 'auto', label: 'Where they differ', difference: true, regions: [{ x: 0, y: 5, w: 10, h: 10, label: '#1' }] }];
    const { container } = render(<ImageViewer image="/new.png" reference="/reference.png" outside={outside} defaultShowAnalysis regionSets={regionSets} defaultRegionSet="presets"/>);
    await act(async () => {});
    expect(container.querySelector('.qiv-regions')).toBeNull();
    fireEvent.click(within(outside.tools).getByText('Presets'));
    expect(within(outside.analysis).getByText('Wall')).toBeTruthy();
    expect(within(outside.analysis).queryByText('Where they differ')).toBeNull();
    fireEvent.click(within(outside.tools).getByText('Diffs'));
    expect(within(outside.analysis).getByText('#1')).toBeTruthy();
    expect(within(outside.analysis).queryByText('Wall')).toBeNull();
    expect(within(outside.analysis).queryByText('Statistics')).toBeNull();
    fireEvent.click(within(outside.tools).getByText('Histogram'));
    expect(within(outside.analysis).queryByText('Wall')).toBeNull();
    expect(within(outside.analysis).getByText('Statistics')).toBeTruthy();
  });

  it('has the layers of regions in their page, each on or off', async () => {
    const outside = place();
    const layers = [{ id: 'roi', label: 'Prepared', section: 'This run', regions: [{ x: 0, y: 0, w: 10, h: 10, label: 'Sky' }, { x: 5, y: 5, w: 10, h: 10, label: 'Wall' }] }];
    render(<ImageViewer image="/new.png" reference="/reference.png" outside={outside} layers={layers} defaultShownLayers={['roi']}/>);
    await act(async () => {});
    fireEvent.click(within(outside.tools).getByText('Presets'));
    const page = within(outside.analysis);
    expect(page.getByText('Wall')).toBeTruthy();
    fireEvent.click(page.getByRole('checkbox', { name: /Prepared/ }));
    expect(page.queryByText('Wall')).toBeNull();
  });

  it('has a button for the sensor before the tools, also without the analysis', async () => {
    const outside = place();
    render(<ImageViewer image="/new.png" outside={outside} getPixels={() => new Promise(() => {})}/>);
    await act(async () => {});
    expect(outside.tools.querySelector('button').textContent).toBe('Sensor');
    fireEvent.click(within(outside.tools).getByText('Sensor'));
    expect(within(outside.tools).getByRole('dialog')).toBeTruthy();
  });

  it("has another viewer's sensor in its place, when the app says so", async () => {
    const outside = place();
    const element = document.createElement('div');
    const place_of = vi.fn();
    const getPixels = () => new Promise(() => {});
    render(<ImageViewer image="/out.png" outside={{ ...outside, sensor: { place: place_of } }} getPixels={getPixels}/>);
    render(<ImageViewer image="/raw.png" outside={{ tools: null, values: null, analysis: null, sensor: { place: place_of, element } }} getPixels={getPixels}/>);
    await act(async () => {});
    expect(within(outside.tools).queryByText('Sensor')).toBeNull();
    expect(place_of).toHaveBeenCalledTimes(1);
    fireEvent.click(within(element).getByText('Sensor'));
    expect(within(element).getByRole('dialog')).toBeTruthy();
  });

  it('has a page for how more than two images compare, instead of a table above them', async () => {
    const outside = place();
    const { container } = render(<ImageViewer image="/new.png" reference="/reference.png" more={['/other.png']} outside={outside} defaultShowAnalysis/>);
    await act(async () => {});
    const page = within(outside.analysis);
    expect(container.querySelector('.qiv-compare')).toBeNull();
    expect(page.getByText('How far apart')).toBeTruthy();
    expect(outside.values.querySelector('dt')).toBeNull();
    fireEvent.click(page.getByRole('radio', { name: 'Statistics' }));
    expect(page.queryByText('How far apart')).toBeNull();
    // their values are then on the line under it
    expect([...outside.values.querySelectorAll('dt')].map(name => name.textContent)).toEqual(['Pixel', '1', '2', '3', 'Size']);
    fireEvent.click(page.getByRole('radio', { name: '3 images' }));
    expect(page.getByText('How far apart')).toBeTruthy();
  });

  it('adds images next to those compared, up to maxImages', async () => {
    const outside = place();
    const others = ['one', 'two', 'three'].map(id => ({ id, image: { url: `/${id}.png` }, label: `${id}.png` }));
    render(<ImageViewer image="/new.png" reference="/reference.png" compareWith={others} maxImages={4} outside={outside} defaultShowAnalysis/>);
    await act(async () => {});
    const tools = within(outside.tools);
    fireEvent.click(outside.tools.querySelector('.qiv-compare-button'));
    fireEvent.click(tools.getByRole('button', { name: 'Add one.png' }));
    fireEvent.click(tools.getByRole('button', { name: 'Add two.png' }));
    expect(within(outside.analysis).getByRole('radio', { name: '4 images' })).toBeTruthy();
    expect(tools.getByRole('button', { name: 'Add three.png' }).disabled).toBe(true);
    fireEvent.click(tools.getByRole('button', { name: 'Remove one.png' }));
    expect(within(outside.analysis).getByRole('radio', { name: '3 images' })).toBeTruthy();
    fireEvent.click(tools.getByRole('button', { name: 'Without the images added' }));
    expect(within(outside.analysis).queryByRole('radio', { name: /images$/ })).toBeNull();
  });
});
