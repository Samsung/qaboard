// Layers: regions that show together (layers.js), their menu and list, and in the viewer
import { useState } from 'react';
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import OpenSeadragon from 'openseadragon';

import { ImageViewer } from '../index';
import { coloredLayers, filterChoices, hiddenRegions, hiddenText, layerRegions, layerSections, shownState } from '../layers';
import { RegionOutlines, labeledRegions } from '../overlays';
import { LayersMenu, RegionsStrip } from '../panels';

const region = (label, fields) => ({ x: 0, y: 0, w: 10, h: 10, label, ...fields });
const truth = { id: 'gt', label: 'truth/cars', owner: 'by Bob', group: 'truth/', color: 'green', line: 'dotted', regions: [region('car', { description: 'Behind the tree' }), region('bus', { color: 'red' })] };
const detected = { id: 'new', label: 'Boxes of new', color: 'blue', regions: [region('car 0.9', { labelColor: 'orange' })] };
const empty = { id: 'none', label: 'noise/flat', regions: [] };

describe('what is drawn', () => {
  it("an image's only layer: a color per label. Several: a color per layer, whatever shows, but for the regions that have their own", () => {
    const colors = (layers, shown) => layerRegions(coloredLayers(layers), shown).map(r => r.color);
    // a layer without regions isn't one more
    expect(colors([detected, empty], ['new', 'none'])).toEqual(['orange']);
    const all = [truth, detected, empty];
    expect(colors(all, ['gt', 'new'])).toEqual(['green', 'red', 'blue']);
    expect(colors(all, ['new'])).toEqual(['blue']);
    expect(colors(all, [])).toEqual([]);
  });

  it("the swatch has the regions' color, when they all have the same", () => {
    const swatch = (regions, more = []) => coloredLayers([{ ...detected, regions }, ...more])[0].color;
    expect(swatch([region('a', { color: 'red' }), region('b', { color: 'red' })], [truth])).toBe('red');
    expect(swatch([region('a', { color: 'red' }), region('b')], [truth])).toBe('blue');
    // a color per label
    expect(swatch([region('a', { labelColor: 'red' }), region('b', { labelColor: 'green' })])).toBeUndefined();
    expect(swatch([region('a', { labelColor: 'red' })])).toBe('red');
  });

  it('knows the layer and the place of each region', () => {
    expect(layerRegions([truth, detected], ['new', 'gt']).map(r => [r.layer.id, r.layer_index, r.line])).toEqual([['gt', 0, 'dotted'], ['gt', 1, 'dotted'], ['new', 0, undefined]]);
  });

  it('groups: together where the first one is, a layer alone shows without its group', () => {
    const noise = id => ({ id, label: `noise/${id}`, group: 'noise/', section: 'Annotations' });
    const layers = [detected, noise('a'), { id: 'x', label: 'x', section: 'Annotations' }, noise('b'), { ...truth, section: 'Annotations' }];
    const shape = kept => layerSections(layers, kept).map(({ section, items }) => [section, items.map(item => item.group ? [item.group, ...item.layers.map(l => l.id)] : item.layer.id)]);
    expect(shape()).toEqual([['Layers', ['new']], ['Annotations', [['noise/', 'a', 'b'], 'x', 'gt']]]);
    // one that users turned on as a group
    expect(shape(['truth/'])[1][1].at(-1)).toEqual(['truth/', 'gt']);
    expect([[], ['a'], ['a', 'b']].map(shown => shownState([noise('a'), noise('b')], shown))).toEqual(['none', 'some', 'all']);
  });
});

describe('what users hide', () => {
  const people = { id: 'new', label: 'Boxes of new', expected: true, regions: [region('car', { labels: ['car'], score: 0.9 }), region('person', { labels: ['person'], score: 0.9 }), region('car', { labels: ['car'], score: 0.2 })] };
  const main = { ...people, id: 'ref', label: 'Boxes of main' };
  const truth = { id: 'gt', label: 'truth', regions: [region('person, far', { labels: ['person', 'far'] }), region('?')] };
  const layers = [people, main, truth];
  const filters = { hiddenLabels: ['person'], minScore: 0.5 };

  it('labels and scores filter all the layers; regions without them stay', () => {
    const left = layerRegions(layers, ['new', 'gt'], filters);
    expect(left.map(r => [r.layer.id, r.layer_index, r.label, r.layer_shown])).toEqual([['new', 0, 'car', 1], ['gt', 1, '?', 1]]);
  });
  it('is said: the layers people look for that are off, then the filters', () => {
    expect(hiddenRegions(layers, ['new', 'gt'], filters).map(hiddenText)).toEqual(['Boxes of main (3)', 'person (2)', 'score under 0.50 (1)']);
    // a set of annotations that's off isn't hidden: people turn on those they want
    expect(hiddenRegions(layers, ['new', 'ref'])).toEqual([]);
  });
  it("what can be hidden: a label that's hidden stays in the list, even without regions", () => {
    expect(filterChoices(layers, ['gt'], { hiddenLabels: ['bus'], minScore: 0 })).toEqual({ labels: [{ label: 'bus', count: 0 }, { label: 'far', count: 1 }, { label: 'person', count: 1 }], scored: false });
    expect(filterChoices([], [], { hiddenLabels: [], minScore: 0.5 }).scored).toBe(true);
  });
});

describe('the menu', () => {
  it('checks layers and groups, says how many regions each has, and stays open', () => {
    const onChange = vi.fn(), close = vi.fn(), onReset = vi.fn();
    const layers = [detected, truth, { ...truth, id: 'gt2', label: 'truth/buses' }, empty];
    render(<LayersMenu layers={layers} shown={['new', 'gt']} onChange={onChange} onReset={onReset} sets={[{ id: 'auto', label: 'Where they differ', load: () => {} }]} selected={null} onSelect={() => {}} onCopy={() => {}} close={close} />);
    expect(screen.getByRole('checkbox', { name: /Boxes of new 1/ })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /noise\/flat 0/ })).not.toBeChecked();
    fireEvent.click(screen.getByRole('checkbox', { name: /truth\/buses/ }));
    expect(onChange).toHaveBeenLastCalledWith(true, { layer: 'gt2' });
    const group = screen.getByRole('checkbox', { name: 'truth/' });
    expect(group).toBePartiallyChecked();
    fireEvent.click(group);
    expect(onChange).toHaveBeenLastCalledWith(true, { group: 'truth/' });
    fireEvent.click(screen.getByRole('menuitem', { name: 'Back to the default' }));
    expect(onReset).toHaveBeenCalled();
    expect(close).not.toHaveBeenCalled();
    // searches: one at a time
    expect(screen.getByText('Find regions')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: /Where they differ/ }));
    expect(close).toHaveBeenCalled();
  });
});

describe('the list of regions', () => {
  const strip = (regions, props) => <RegionsStrip set={{ regions }} layers index={null} onSelect={() => {}} outlines onOutlinesChange={() => {}} {...props} />;
  it("says each one's layer, and its description once selected", () => {
    const regions = layerRegions([truth, detected], ['gt', 'new']);
    const { rerender, container } = render(strip(regions));
    expect([...container.querySelector('.qiv-regions-list').children].map(e => e.textContent)).toEqual(['truth/cars 2', 'car', 'bus', 'Boxes of new 1', 'car 0.9']);
    expect(screen.queryByText('Behind the tree')).toBeNull();
    rerender(strip(regions, { index: 0 }));
    expect(screen.getByText('Behind the tree')).toBeInTheDocument();
    expect(screen.getByText('truth/cars · by Bob')).toBeInTheDocument();
  });

  it('lists those around the one shown, when there are hundreds', () => {
    const many = layerRegions([{ ...detected, regions: Array.from({ length: 200 }, (_, i) => region(`r${i}`)) }], ['new']);
    const { rerender } = render(strip(many));
    expect(screen.getByText('r39')).toBeInTheDocument();
    expect(screen.getByText('160 more')).toBeInTheDocument();
    rerender(strip(many, { index: 100 }));
    expect(screen.getByRole('button', { name: 'r100' })).toHaveAttribute('aria-current', 'true');
    expect(screen.getByText('80 before')).toBeInTheDocument();
  });
});

describe('the labels on the image', () => {
  const box = (index, x, y, w = 100, h = 80) => ({ index, x, y, w, h });
  const layered = (layer, corner, label, name) => ({ label, labels: [name], layer, corner });
  const NEW = { id: 'new' }, REF = { id: 'ref' };
  const labeled = (boxes, regions, active = null) => [...labeledRegions(boxes, regions, active)].sort((a, b) => a - b);

  it('one for a box that new and the reference both found', () => {
    const regions = [layered(NEW, 0, 'car 0.99', 'car'), layered(REF, 1, 'car 0.97', 'car')];
    expect(labeled([box(0, 100, 100), box(1, 102, 101)], regions)).toEqual([0]);
    // the one selected, whichever it is
    expect(labeled([box(0, 100, 100), box(1, 102, 101)], regions, 1)).toEqual([1]);
    // another place, or another label: both
    expect(labeled([box(0, 100, 100), box(1, 260, 101)], regions)).toEqual([0, 1]);
    expect(labeled([box(0, 100, 100, 200), box(1, 102, 101, 200)], [regions[0], layered(REF, 1, 'truck 0.5', 'truck')])).toEqual([0, 1]);
  });

  it('never over another, also with 30 boxes', () => {
    // a row of parked cars, each over half of the one before
    const boxes = Array.from({ length: 30 }, (_, i) => box(i, 30 * i, 200, 60, 50));
    const shown = labeled(boxes, boxes.map(() => layered(NEW, 0, 'car 0.99', 'car')));
    expect(shown.length).toBeGreaterThan(8);
    expect(shown.every((index, n) => n === 0 || 30 * (index - shown[n - 1]) >= 60)).toBe(true);
    // too narrow for a label: under the pointer
    expect(labeled([box(0, 0, 200, 20)], [layered(NEW, 0, 'car', 'car')])).toEqual([]);
  });
});

describe('under the pointer', () => {
  const controller = pointer => ({
    onDraw: () => () => {}, subscribePointer: () => () => {}, getPointer: () => pointer, geometry: () => 'a',
    imageTransform: () => ({ origin: { x: 0, y: 0 }, scale: 1 }), screenPoint: (pane, point) => point,
  });
  const size = { width: 100, height: 100 };
  const outlines = pointer => render(<RegionOutlines controller={controller(pointer)} pane="a" regions={layerRegions([truth, detected], ['gt', 'new'])} active={null} size={size} paneSize={size} onSelect={() => {}} />);
  const here = { point: { x: 5, y: 5 } };
  it('the layer and the description', () => {
    outlines(here);
    expect(screen.getByText('truth/cars · by Bob')).toBeInTheDocument();
    expect(screen.getByText('Behind the tree')).toBeInTheDocument();
  });
  it('on touch screens, a tap says it: on the image tapped', () => {
    const { container, rerender } = outlines({ ...here, pinned: true, pane: 'a' });
    expect(container.querySelector('.qiv-outline-tip')).toHaveClass('qiv-tapped');
    rerender(<RegionOutlines controller={controller({ ...here, pinned: true, pane: 'b' })} pane="a" regions={layerRegions([truth, detected], ['gt', 'new'])} active={null} size={size} paneSize={size} onSelect={() => {}} />);
    expect(container.querySelector('.qiv-outline-tip')).not.toHaveClass('qiv-tapped');
  });
  it("not for another viewer's pointer", () => {
    outlines({ ...here, remote: true });
    expect(screen.queryByText('Behind the tree')).toBeNull();
  });
  it("not on an image of another shape, e.g. a crop next to the whole image: they'd be at a wrong place", () => {
    const at = (pane, paneSize) => render(<RegionOutlines controller={controller(null)} pane={pane} regions={layerRegions([detected], ['new'])} active={null} size={size} paneSize={paneSize} onSelect={() => {}} />).container.querySelectorAll('.qiv-outline-line');
    expect(at('b', { width: 100, height: 40 })).toHaveLength(0);
    // the same image, smaller
    expect(at('b', { width: 50, height: 50 })).toHaveLength(1);
  });
  it('the lines differ, not only the colors', () => {
    const { container } = outlines(null);
    // those with gaps are over the solid ones: at the same place, both show
    expect([...container.querySelectorAll('.qiv-outline-line')].map(e => e.getAttribute('stroke-dasharray'))).toEqual([null, '3 2.5', '3 2.5']);
  });
});

// OpenSeadragon checks for canvases when it loads: jsdom has none, we fake their 2D context
OpenSeadragon.supportsCanvas = true;
const fakeContext = () => new Proxy({}, {
  get: (target, key) => key in target ? target[key]
    : key === 'getImageData' || key === 'createImageData' ? (...args) => {
      const [width, height] = args.slice(-2);
      return { data: new Uint8ClampedArray(4 * width * height), width, height };
    }
    : key === 'measureText' ? () => ({ width: 10 }) : () => {},
  set: (target, key, value) => (target[key] = value, true),
});

describe('the viewer', () => {
  beforeEach(() => { vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(fakeContext); });
  afterEach(() => vi.restoreAllMocks());

  const layers = [detected, truth, empty];
  const Viewer = props => {
    const [shown, setShown] = useState(['new']);
    return <ImageViewer image="/new.png" layers={layers} shownLayers={shown} onShownLayersChange={(ids, details) => { props.onChange?.(ids, details); setShown(ids); }} {...props} />;
  };
  const menu = () => fireEvent.click(screen.getByRole('button', { name: /^Layers/ }));

  it('says what is hidden over the image, also when nothing is left, and shows it again', async () => {
    const labeled = [{ ...detected, expected: true, regions: [region('car 0.9', { labels: ['car'], score: 0.9 }), region('bus 0.3', { labels: ['bus'], score: 0.3 })] }];
    render(<Viewer layers={labeled} />);
    await act(async () => {});
    expect(screen.queryByRole('status')).toBeNull();
    menu();
    fireEvent.click(within(screen.getByRole('group', { name: 'Labels' })).getByRole('button', { name: 'bus 1' }));
    expect(screen.getByRole('checkbox', { name: /Boxes of new 1 of 2/ })).toBeChecked();
    expect(screen.getByRole('status')).toHaveTextContent('Hidden: bus (1)');
    fireEvent.click(screen.getByRole('checkbox', { name: /Boxes of new/ }));
    expect(screen.getByRole('status')).toHaveTextContent('Hidden: Boxes of new (2)');
    fireEvent.click(within(screen.getByRole('status')).getByRole('button', { name: 'Show' }));
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByRole('checkbox', { name: /Boxes of new 2/ })).toBeChecked();
  });

  it('shows several together, and steps through what shows', async () => {
    const onChange = vi.fn();
    const { container } = render(<Viewer onChange={onChange} />);
    await act(async () => {});
    const listed = () => [...container.querySelectorAll('.qiv-region')].map(e => e.textContent);
    expect(screen.getByRole('button', { name: 'Layers: 1 of 2 shown' })).toBeInTheDocument();
    expect(listed()).toEqual(['car 0.9']);
    menu();
    fireEvent.click(screen.getByRole('checkbox', { name: /truth\/cars/ }));
    expect(onChange).toHaveBeenLastCalledWith(['new', 'gt'], { shown: true, layers: ['gt'], group: undefined });
    expect(listed()).toEqual(['car 0.9', 'car', 'bus']);
    fireEvent.click(screen.getByText('bus'));
    const current = () => container.querySelector('.qiv-region.qiv-active')?.textContent;
    expect(current()).toBe('bus');
    // turning another layer off doesn't move people
    fireEvent.click(screen.getByRole('checkbox', { name: /Boxes of new/ }));
    expect(current()).toBe('bus');
    fireEvent.click(screen.getByRole('button', { name: 'Next region (])' }));
    expect(current()).toBe('car');
    // its own layer off: all of what's left
    fireEvent.click(screen.getByRole('checkbox', { name: /truth\/cars/ }));
    expect(listed()).toEqual([]);
  });

  it("says what the layers are in the app's words", async () => {
    render(<Viewer layersText="1 of 2 sets of annotations" />);
    await act(async () => {});
    expect(screen.getByRole('button', { name: 'Layers: 1 of 2 sets of annotations' })).toHaveTextContent(/^1 of 2 sets of annotations$/);
  });

  it('opens on the first region of a layer to look into, when it shows alone', async () => {
    const presets = { id: 'presets', label: 'Presets', focus: true, regions: [region('Corner'), region('Center')] };
    const { container, rerender } = render(<ImageViewer image="/new.png" layers={[presets, detected]} shownLayers={['presets']} />);
    await act(async () => {});
    expect(container.querySelector('.qiv-region.qiv-active')).toHaveTextContent('Corner');
    rerender(<ImageViewer image="/new.png" layers={[presets, detected]} shownLayers={['presets', 'new']} />);
    expect(container.querySelector('.qiv-region.qiv-active')).toBeNull();
  });

  it('a search shows over the layers, and is left from the same menu', async () => {
    const found = { id: 'auto', label: 'Where they differ', regions: [region('#1')] };
    const { container } = render(<Viewer regionSets={[found]} />);
    await act(async () => {});
    menu();
    fireEvent.click(screen.getByRole('menuitem', { name: /Where they differ/ }));
    expect([...container.querySelectorAll('.qiv-region')].map(e => e.textContent)).toEqual(['#1']);
    menu();
    expect(screen.getByRole('checkbox', { name: /Boxes of new/ })).toBeChecked();
    fireEvent.click(screen.getByRole('menuitem', { name: 'Close the search' }));
    expect([...container.querySelectorAll('.qiv-region')].map(e => e.textContent)).toEqual(['car 0.9']);
  });

  it('without layers, the regions are as they were', async () => {
    render(<ImageViewer image="/new.png" regionSets={[{ id: 'charts', label: 'Charts', regions: [region('Checker')] }]} />);
    await act(async () => {});
    fireEvent.click(screen.getByRole('button', { name: 'Regions of interest' }));
    expect(within(screen.getByRole('menu')).getByRole('menuitem', { name: /Full image/ })).toBeInTheDocument();
  });

  it('Ctrl+Z: the app undoes, after the move with the arrows that waits to be reported; not while typing', async () => {
    const done = [];
    const region = { id: 1, x: 10, y: 10, w: 20, h: 20, imageWidth: 100, imageHeight: 100 };
    const { container } = render(<>
      <ImageViewer image="/new.png" editableRegions={[region]} selectedRegion={1} onRegionChange={(id, { x }) => done.push(`moved to ${x}`)} onUndo={() => done.push('undo')} />
      <input aria-label="Labels" />
    </>);
    await act(async () => {});
    fireEvent.pointerEnter(container.firstChild);
    fireEvent.keyDown(document.body, { key: 'z' });
    fireEvent.keyDown(document.body, { key: 'z', ctrlKey: true, shiftKey: true });
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Labels' }), { key: 'z', ctrlKey: true });
    expect(done).toEqual([]);
    fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    fireEvent.keyDown(document.body, { key: 'z', ctrlKey: true });
    expect(done).toEqual(['moved to 11', 'undo']);
    fireEvent.keyDown(document.body, { key: 'z', metaKey: true });
    expect(done).toHaveLength(3);
  });

  it('Alt with the arrows resizes the region selected; without one, it is for the browser', async () => {
    const changed = vi.fn();
    const viewer = selected => <ImageViewer image="/new.png" editableRegions={[{ id: 1, x: 10, y: 10, w: 20, h: 20, imageWidth: 100, imageHeight: 100 }]} selectedRegion={selected} onRegionChange={changed} />;
    const { container, rerender } = render(viewer(1));
    await act(async () => {});
    fireEvent.pointerEnter(container.firstChild);
    expect(fireEvent.keyDown(document.body, { key: 'ArrowRight', altKey: true })).toBe(false);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(changed).toHaveBeenCalledExactlyOnceWith(1, expect.objectContaining({ x: 10, w: 21, h: 20 }), { reason: 'nudge' });
    rerender(viewer(null));
    expect(fireEvent.keyDown(document.body, { key: 'ArrowLeft', altKey: true })).toBe(true);
  });
});
