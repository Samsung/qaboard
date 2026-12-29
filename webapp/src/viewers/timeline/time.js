// How the timeline, and the audio viewer, write times

// 75.5 => 1:15.500
export const formatTime = (seconds, digits = 3) => {
  if (!Number.isFinite(seconds)) return '-:--';
  const scale = 10 ** digits;
  const units = Math.round(Math.max(0, seconds) * scale);
  const total = Math.floor(units / scale);
  const h = Math.floor(total / 3600), m = Math.floor(total / 60) % 60, s = total % 60;
  const fraction = digits > 0 ? `.${String(units % scale).padStart(digits, '0')}` : '';
  const rest = `${String(s).padStart(2, '0')}${fraction}`;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${rest}` : `${m}:${rest}`;
};

const without_zeros = text => text.includes('.') ? text.replace(/\.?0+$/, '') : text;

// As regions are called everywhere (docs/design/annotations-editor.md): 12.4 => 0:12.4, 15 => 0:15
export const shortTime = seconds => without_zeros(formatTime(seconds));
export const shortRange = ({ start, end }) => `${shortTime(start)}–${shortTime(end)}`;

// "1.8 s", "35 ms", "2:05.5"
export const formatLength = seconds => {
  if (seconds < 0.0995) return `${without_zeros((1000 * seconds).toFixed(1))} ms`;
  return seconds < 60 ? `${without_zeros(seconds.toFixed(2))} s` : shortTime(seconds);
};

// Ticks of the time axis over [start, end]: about one every `spacing` pixels, at round times
const STEPS = [0.0001, 0.0002, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];
export function timeTicks(start, end, width, spacing = 90) {
  if (!(end > start) || !(width > 0)) return [];
  const wanted = (end - start) * spacing / width;
  const step = STEPS.find(s => s >= wanted) ?? Math.ceil(wanted / 3600) * 3600;
  const digits = step >= 1 ? 0 : step >= 0.1 ? 1 : step >= 0.01 ? 2 : step >= 0.001 ? 3 : 4;
  const ticks = [];
  for (let i = Math.max(0, Math.ceil(start / step - 1e-9)); i * step <= end + 1e-9; i++)
    ticks.push({ time: i * step, label: formatTime(i * step, digits) });
  return ticks;
}
