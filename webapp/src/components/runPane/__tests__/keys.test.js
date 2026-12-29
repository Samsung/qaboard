// When the arrows and Esc are the run pane's
import { takes_key } from '../keys';

let body;
beforeEach(() => {
  document.body.innerHTML = `
    <p id="text"></p><input id="filter"/><input id="range" type="range"/><input id="switch" type="checkbox"/>
    <div role="menu"><button id="item"></button></div>
    <section id="body"><button id="button"></button><pre id="log"><button id="line"></button></pre><div role="slider" id="slider" tabindex="0"></div></section>`;
  body = document.getElementById('body');
});
afterEach(() => { document.body.innerHTML = ''; });

const takes = (id, key, options) => {
  let taken;
  const listen = event => { taken = takes_key(event, body); };
  window.addEventListener('keydown', listen);
  document.getElementById(id).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...options }));
  window.removeEventListener('keydown', listen);
  return taken;
};

test('steps from the page and from the pane', () => {
  expect(['text', 'button', 'switch'].map(id => takes(id, 'ArrowDown'))).toEqual([true, true, true]);
  expect(takes('text', 'Escape')).toBe(true);
});

test('not while people type, or when what has the focus uses the arrows', () => {
  expect(['filter', 'range', 'item', 'slider'].map(id => takes(id, 'ArrowDown'))).toEqual([false, false, false, false]);
  expect(takes('filter', 'Escape')).toBe(false);
  expect(takes('slider', 'Escape')).toBe(true);
  expect(takes('text', 'ArrowDown', { ctrlKey: true })).toBe(false);
});

test('not in a log that scrolls, nor when a viewer used the key', () => {
  const log = document.getElementById('log');
  log.style.overflowY = 'auto';
  Object.defineProperty(log, 'scrollHeight', { value: 900 });
  Object.defineProperty(log, 'clientHeight', { value: 300 });
  expect(takes('line', 'ArrowDown')).toBe(false);
  expect(takes('line', 'Escape')).toBe(true);
  document.getElementById('button').addEventListener('keydown', event => event.preventDefault());
  expect(takes('button', 'ArrowDown')).toBe(false);
  expect(takes('button', 'Escape')).toBe(false);
});

test('not behind a dialog', () => {
  document.body.insertAdjacentHTML('beforeend', '<div aria-modal="true"></div>');
  expect(takes('text', 'ArrowDown')).toBe(false);
  expect(takes('text', 'Escape')).toBe(false);
});
