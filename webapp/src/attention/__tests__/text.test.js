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
    label: 'Regressed', text: 'PSNR -2 dB', detail: '-6%, now misses its target ≥ 30 dB, 1 other metric worse',
  });
  expect(text({ psnr: 40.04 }, { psnr: 40 })).toMatchObject({ label: 'Small changes', text: 'PSNR +0.04 dB', detail: '+0.1%' });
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

test('in one sentence', () => {
  const attention = attention_of(run({ psnr: 34.2 }), run({ psnr: 36 }), ['psnr'], metrics);
  expect(attention_sentence(attention, metrics)).toBe('Regressed: PSNR -1.8 dB (-5%)');
  expect(attention_sentence(attention_of(run({ psnr: 36 }), run({ psnr: 36 }), ['psnr'], metrics), metrics)).toBe('Same metrics');
});
