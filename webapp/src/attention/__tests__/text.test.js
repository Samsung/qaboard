// Why runs need a look, in words. Run with: cd webapp && npm test -- attention
import { attention_of } from '../../selectors/attention';
import { attention_sentence, attention_text } from '../text';

const metrics = {
  psnr: { key: 'psnr', label: 'PSNR', short_label: 'PSNR', scale: 1, suffix: ' dB', smaller_is_better: false, target: 30 },
  halo: { key: 'halo', label: 'Halo around edges', short_label: 'Halo', scale: 100, suffix: '%', smaller_is_better: true },
};
const run = (values, rest) => ({ id: 1, metrics: values, ...rest });
const text = (values, ref_values, rest, ref_rest) =>
  attention_text(attention_of(run(values, rest), ref_values && run(ref_values, ref_rest), ['psnr', 'halo', 'files'], metrics), metrics, 'main');

test('the change that decided, then its size, the target and the other metrics', () => {
  expect(text({ psnr: 34.2 }, { psnr: 36 })).toMatchObject({ label: 'Regressed', text: 'PSNR -1.8 dB', detail: '-5%' });
  expect(text({ psnr: 29, halo: 0.2 }, { psnr: 31, halo: 0.1 })).toMatchObject({
    label: 'Regressed', text: 'PSNR -2 dB', detail: '-6%, now misses its target ≥ 30 dB, also worse: Halo +10 pts',
  });
  // from 0 too, and the largest two when there are more
  expect(text({ psnr: 29, halo: 0.5 }, { psnr: 31, halo: 0 }).detail).toBe('-6%, now misses its target ≥ 30 dB, also worse: Halo +50 pts');
  expect(attention_text(attention_of(run({ a: 9, b: 3, c: 4, d: 5 }), run({ a: 1, b: 2, c: 2, d: 2 }), ['a', 'b', 'c', 'd'], {}), {}).more).toBe('also changed: d +3, c +2 and 1 more');
  expect(text({ psnr: 40.04 }, { psnr: 40 })).toMatchObject({ label: 'Small changes', text: 'PSNR +0.04 dB', detail: '+0.1%' });
});

test("doesn't say again the changes shown next to it", () => {
  const without = (shown, values, ref_values, rest) =>
    attention_text(attention_of(run(values, rest), run(ref_values), ['psnr', 'halo'], metrics), metrics, 'main', new Set(shown));
  expect(without(['psnr', 'halo'], { psnr: 34, halo: 0.2 }, { psnr: 36, halo: 0.1 })).toMatchObject({ text: '', more: '' });
  expect(without(['halo'], { psnr: 34, halo: 0.2 }, { psnr: 36, halo: 0.1 })).toMatchObject({ text: '', more: 'also worse: PSNR -2 dB' });
  expect(without(['psnr'], { psnr: 29 }, { psnr: 31 })).toMatchObject({ text: '', more: 'PSNR now misses its target ≥ 30 dB' });
  const missed = [{ metric: 'psnr', value: 28, target: 30, smaller_is_better: false }];
  expect(without(['psnr'], { psnr: 28 }, { psnr: 34 }, { missed })).toMatchObject({ text: 'PSNR 28 dB, target ≥ 30 dB', more: '' });
});

test('says what the project tolerates', () => {
  const tolerant = tolerance => {
    const definitions = { ...metrics, psnr: { ...metrics.psnr, tolerance } };
    return attention_text(attention_of(run({ psnr: 39.8 }), run({ psnr: 40 }), ['psnr'], definitions), definitions, 'main');
  };
  expect(tolerant('1%')).toMatchObject({ label: 'Small changes', text: 'PSNR -0.2 dB', detail: '-0.5%, within the tolerance of 1%' });
  expect(tolerant(0.25).detail).toBe('-0.5%, within the tolerance of 0.25 dB');
});

test('percentages change by points', () => {
  expect(text({ halo: 0.09 }, { halo: 0.05 })).toMatchObject({ text: 'Halo +4 pts', detail: '+80%' });
});

test('from 0, no relative change; undeclared metrics by their key', () => {
  expect(text({ files: 3 }, { files: 0 })).toMatchObject({ label: 'Changed', text: 'files +3', detail: '' });
});

test('failures, fixes, and runs where the label says it all', () => {
  expect(text({}, { psnr: 40 }, { is_failed: true })).toMatchObject({ label: 'Failed', text: '', detail: '' });
  expect(text({}, {}, { is_failed: true }, { is_failed: true }).text).toBe('Fails in main too');
  expect(text({ psnr: 40 }, {}, {}, { is_failed: true })).toMatchObject({ label: 'Fixed', text: 'Failed in main' });
  expect(text({ psnr: 40 }, { psnr: 40 })).toMatchObject({ label: 'Same metrics', text: '', detail: '' });
});

test('what runs miss: the target or the reason, then the change and the rest', () => {
  const psnr = { metric: 'psnr', value: 28.1, target: 30, smaller_is_better: false };
  const halo = { metric: 'halo', value: 0.07, target: 0.05, smaller_is_better: true };
  expect(text({ psnr: 28.1 }, { psnr: 34 }, { missed: [psnr] })).toMatchObject({ label: 'Misses its targets', text: 'PSNR 28.1 dB, target ≥ 30 dB', more: '-5.9 dB' });
  expect(text({ psnr: 28.1 }, { psnr: 28.1 }, { missed: [psnr] }).more).toBe('misses it in main too');
  expect(text({ psnr: 28.1, halo: 0.07 }, null, { missed: [psnr, halo] }).more).toBe('Halo 7%, target ≤ 5%');
  expect(text({ halo: 0.09 }, { halo: 0.05 }, { missed: [{ reason: 'no face found' }] })).toMatchObject({ text: 'no face found', more: 'Halo +4 pts' });
  expect(text({}, {}, { missed: [{ reason: 'no face found' }] }, { is_failed: true }).more).toBe('failed in main');
  // nothing is under 0 failed tests
  expect(text({}, null, { missed: [{ metric: 'files', value: 3, target: 0, smaller_is_better: true }] }).text).toBe('files 3, target 0');
});

test('in one sentence', () => {
  const attention = attention_of(run({ psnr: 34.2 }), run({ psnr: 36 }), ['psnr'], metrics);
  expect(attention_sentence(attention, metrics)).toBe('Regressed: PSNR -1.8 dB (-5%)');
  expect(attention_sentence(attention_of(run({ psnr: 36 }), run({ psnr: 36 }), ['psnr'], metrics), metrics)).toBe('Same metrics');
});
