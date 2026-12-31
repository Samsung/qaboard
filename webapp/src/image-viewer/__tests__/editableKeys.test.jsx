// The keys and the toolbar of the editable regions, in the whole viewer. What needs the image drawn is in regionEditor.test.jsx
import { useEffect, useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import OpenSeadragon from 'openseadragon';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ImageViewer } from '../index';

const regions = [
  { id: 1, x: 100, y: 100, w: 100, h: 50, label: 'car' },
  { id: 2, x: 300, y: 100, w: 40, h: 40, label: 'sign' },
  { id: 3, x: 0, y: 0, w: 40, h: 40, label: 'truth', readOnly: true },
];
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

const said = {};
const Viewer = ({ initial = null, ...props }) => {
  const [selected, setSelected] = useState(initial);
  const [drawing, setDrawing] = useState(false);
  useEffect(() => { Object.assign(said, { selected, drawing }); });
  return <ImageViewer
    image="/a.png" reference="/b.png" editableRegions={regions} selectedRegion={selected} onRegionSelect={setSelected} drawing={drawing} onDrawingChange={setDrawing}
    onRegionCreate={vi.fn()} onRegionChange={vi.fn()} onRegionDelete={vi.fn()} {...props}
  />;
};
const show = async props => {
  const result = render(<Viewer {...props} />);
  await act(async () => {});
  // as after a click on it: the keys are for it
  document.querySelector('.qiv').focus();
  return result;
};
// true: the browser does what it does with it
const press = (key, more, target = document.querySelector('.qiv')) => fireEvent.keyDown(target, { key, ...more });

describe('the keys of editable regions', () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(fakeContext);
    HTMLElement.prototype.scrollIntoView ??= () => {};
  });
  afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

  it('[ and ] go through them, Esc unselects, then stops drawing, then is the browser\'s', async () => {
    await show();
    press(']');
    expect(said.selected).toBe(1);
    press(']');
    press('[');
    press('[');
    expect(said.selected).toBe(3);
    press('r');
    expect(said).toEqual({ selected: 3, drawing: true });
    press('Escape');
    expect(said).toEqual({ selected: null, drawing: true });
    press('Escape');
    expect(said).toEqual({ selected: null, drawing: false });
    expect(press('Escape')).toBe(true);
  });

  it('copy, paste, duplicate, edit, delete', async () => {
    const calls = { onRegionCopy: vi.fn(), onRegionPaste: vi.fn(() => true), onRegionDuplicate: vi.fn(), onRegionEdit: vi.fn(), onRegionDelete: vi.fn() };
    await show({ initial: 1, ...calls });
    press('c', { ctrlKey: true });
    expect(calls.onRegionCopy).toHaveBeenCalledWith(1);
    press('v', { metaKey: true });
    expect(calls.onRegionPaste).toHaveBeenCalledOnce();
    // no bookmark
    expect(press('d', { ctrlKey: true })).toBe(false);
    expect(calls.onRegionDuplicate).toHaveBeenCalledWith(1, expect.objectContaining({ w: 100, h: 50 }));
    press('Enter');
    expect(calls.onRegionEdit).toHaveBeenCalledWith(1);
    press('Backspace');
    expect(calls.onRegionDelete).toHaveBeenCalledWith(1);
  });

  it("Ctrl+C is the browser's when text is selected, and so are the keys typed in a field", async () => {
    const onRegionCopy = vi.fn(), onRegionDelete = vi.fn(), onRegionLabelKey = vi.fn(() => true);
    await show({ initial: 1, onRegionCopy, onRegionDelete, onRegionLabelKey });
    vi.spyOn(window, 'getSelection').mockReturnValue({ isCollapsed: false, toString: () => 'some text', rangeCount: 1, type: 'Range' });
    expect(press('c', { ctrlKey: true })).toBe(true);
    const field = document.body.appendChild(document.createElement('input'));
    press('Backspace', {}, field);
    press('1', {}, field);
    field.remove();
    for (const call of [onRegionCopy, onRegionDelete, onRegionLabelKey]) expect(call).not.toHaveBeenCalled();
  });

  it('digits label when the app uses them, else pick the mode', async () => {
    const onModeChange = vi.fn();
    const onRegionLabelKey = vi.fn(digit => digit < 3);
    await show({ onRegionLabelKey, onModeChange });
    press('2');
    expect(onRegionLabelKey).toHaveBeenCalledWith(2);
    expect(onModeChange).not.toHaveBeenCalled();
    press('3');
    expect(onModeChange).toHaveBeenCalledWith('single');
  });

  it('undo and redo, with keys and buttons; the keys are for the regions after a click on a button', async () => {
    const onUndo = vi.fn(), onRedo = vi.fn();
    await show({ onUndo, onRedo, canRedo: false });
    press('z', { ctrlKey: true });
    press('Z', { ctrlKey: true, shiftKey: true });
    press('y', { ctrlKey: true });
    expect([onUndo.mock.calls.length, onRedo.mock.calls.length]).toEqual([1, 2]);
    const button = screen.getByRole('button', { name: 'Undo' });
    expect(screen.getByRole('button', { name: 'Redo' })).toBeDisabled();
    button.focus();
    fireEvent.click(button, { detail: 1 });
    expect(onUndo).toHaveBeenCalledTimes(2);
    expect(document.activeElement).toHaveClass('qiv');
  });

  it('the shortcuts listed are those of the callbacks', async () => {
    await show({ onUndo: vi.fn(), onRegionDuplicate: vi.fn() });
    fireEvent.click(screen.getByRole('button', { name: 'Keyboard shortcuts' }));
    const keys = [...document.querySelectorAll('.qiv-shortcuts kbd')].map(e => e.textContent);
    expect(keys).toEqual(expect.arrayContaining(['r', 'Ctrl+Z', 'Ctrl+D']));
    for (const key of ['Ctrl+Shift+Z', 'Shift+click', '1 … 9']) expect(keys).not.toContain(key);
  });
});
