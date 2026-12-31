import { run_step, stepSection } from '../runKeys';
import { stepCard } from '../../viewers/runCards';
import { goToRun, useCurrentRunStore } from '../../routing/currentRun';

const at = (element, top, height = 300) => {
  element.getBoundingClientRect = () => ({ top, bottom: top + height, height });
  return element;
};
const press = (key, rest) => run_step({ key, target: document.body, ...rest });
afterEach(() => { document.body.innerHTML = ''; });

test('j and k step, not while people type, in dialogs, nor when a viewer takes the key', () => {
  expect([press('j'), press('k'), press('J', { shiftKey: true }), press('l')]).toEqual([1, -1, 1, null]);
  expect(press('k', { ctrlKey: true })).toBeNull();
  expect(press('k', { defaultPrevented: true })).toBeNull();
  document.body.innerHTML = '<input id="text">';
  expect(press('j', { target: document.getElementById('text') })).toBeNull();
  document.body.innerHTML = '<div class="bp6-dialog"></div>';
  expect(press('j')).toBeNull();
});

describe('run cards', () => {
  const cards = tops => {
    document.body.innerHTML = tops.map((_, i) => `<div class="output-card" data-run="${i + 1}"></div>`).join('');
    tops.forEach((top, i) => at(document.querySelector(`[data-run="${i + 1}"]`), top));
    useCurrentRunStore.setState({ run: null, shown: tops.map((_, i) => i + 1) });
  };
  const current = () => useCurrentRunStore.getState().run;

  test('start with the card people see', () => {
    cards([100, 400, 700]);
    stepCard(1, 80);
    expect(current()).toBe(1);
    stepCard(1, 80);
    expect(current()).toBe(2);
    stepCard(-1, 80);
    stepCard(-1, 80);
    expect(current()).toBe(1);
  });

  test('go on from where people scrolled, not from the run they left', () => {
    // in the middle of the 2nd card, the 1st one is far above
    cards([-400, -100, 200]);
    goToRun(1);
    stepCard(1, 80);
    expect(current()).toBe(3);
    cards([-400, -100, 200]);
    stepCard(-1, 80);
    expect(current()).toBe(2);
  });
});

test('Shift+j and k go to the next and previous section, and focus its header', () => {
  document.body.innerHTML = [1, 2, 3].map(i => `<div class="start"></div><h3 class="qa-runs-section-header"><button class="qa-runs-section-toggle" id="s${i}"></button></h3>`).join('');
  [-500, 80, 600].forEach((top, i) => at(document.querySelectorAll('.start')[i], top));
  window.scrollBy = vi.fn();
  stepSection(1, 80);
  expect(window.scrollBy).toHaveBeenLastCalledWith({ top: 520, behavior: 'instant' });
  expect(document.activeElement.id).toBe('s3');
  // the page can't scroll any further: on from there, not from the section at the top
  at(document.getElementById('s3'), 600, 30);
  stepSection(-1, 80);
  expect(document.activeElement.id).toBe('s2');
  // people scrolled away from it: from what they see
  at(document.getElementById('s2'), -900, 30);
  stepSection(1, 80);
  expect(document.activeElement.id).toBe('s3');
});
