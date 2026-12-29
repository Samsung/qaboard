// How the audio viewer writes times, levels and rates
export { formatTime, timeTicks } from '../timeline/time';

export const formatDb = db => db === -Infinity ? '-∞ dBFS' : `${db.toFixed(1)} dBFS`;
export const formatLufs = lufs => Number.isFinite(lufs) ? `${lufs.toFixed(1)} LUFS` : 'silent';
// a gain: "−2.4 dB", "+1.0 dB"
export const formatGain = db => `${db < 0 ? '−' : '+'}${Math.abs(db).toFixed(1)} dB`;

// "37 samples (0.77 ms)"
export const formatDelay = (samples, rate) => `${samples.toLocaleString('en')} sample${samples === 1 ? '' : 's'} (${+(1000 * samples / rate).toPrecision(2)} ms)`;

// 48000 => 48 kHz, 44100 => 44.1 kHz
export const formatRate = rate => rate >= 1000 ? `${+(rate / 1000).toFixed(3)} kHz` : `${rate} Hz`;

export const formatFrequency = hz => hz >= 1000 ? `${+(hz / 1000).toFixed(1)}k` : `${Math.round(hz)}`;
