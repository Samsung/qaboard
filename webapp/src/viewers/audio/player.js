// Plays tracks together, in sync, hearing one: A/B comparisons switch what's heard without restarting.
// All tracks play from the same position, each through its trim (loudness matching) and its A/B gain: only the
// heard one is up, and switching crossfades in a few ms, without clicks.
// The players of a page share one AudioContext, created on the first play (browsers only allow sound after a user
// gesture, and tests have no Web Audio), and one plays at a time: starting one pauses the others, like in a grid of sounds.
import { regionIn, sameRegion } from './regions';

let shared = null;
let active = null;
const audioContext = () => {
  if (!shared) {
    const Context = globalThis.AudioContext ?? globalThis.webkitAudioContext;
    shared = new Context();
  }
  return shared;
};
const CROSSFADE = 0.004;

export function createPlayer(tracks) {
  const sides = Object.keys(tracks).filter(side => tracks[side]);
  const duration = Math.max(0, ...sides.map(side => tracks[side].duration));
  let context = null, master = null, trims = {}, gains = {}, buffers = {}, sources = [];
  let playing = false, offset = 0, started_at = 0;
  // where it stops, for playOnce, instead of the end
  let until = null;
  // the context's resume() that play() waits for: playing once it resolved
  let pending = null;
  let heard = sides[0], volume = 1, loop = null, trim_db = {};

  // A buffer of its own (Firefox detaches the arrays of a buffer that plays: the track's stay usable), as long as the
  // longest track, silent after the track's end: all the sources loop over the same times, and stay in sync after
  // the loop wraps, even when it starts after the end of a shorter track
  const toBuffer = track => {
    const length = Math.max(track.length, Math.round(duration * track.sample_rate));
    const buffer = context.createBuffer(track.channels.length, length, track.sample_rate);
    track.channels.forEach((samples, c) => buffer.copyToChannel(samples, c));
    return buffer;
  };
  const setup = () => {
    if (context) return;
    context = audioContext();
    master = context.createGain();
    master.gain.value = volume;
    master.connect(context.destination);
    for (const side of sides) {
      trims[side] = context.createGain();
      trims[side].gain.value = 10 ** ((trim_db[side] ?? 0) / 20);
      gains[side] = context.createGain();
      gains[side].gain.value = side === heard ? 1 : 0;
      trims[side].connect(gains[side]);
      gains[side].connect(master);
      buffers[side] = toBuffer(tracks[side]);
    }
  };
  const stopSources = () => {
    for (const source of sources) {
      try { source.stop(); } catch { /* not started */ }
      source.disconnect();
    }
    sources = [];
  };
  const start = () => {
    // the same start time for all: they stay sample-aligned
    const when = context.currentTime + 0.02;
    for (const side of sides) {
      const buffer = buffers[side];
      const source = context.createBufferSource();
      source.buffer = buffer;
      if (loop) {
        source.loop = true;
        source.loopStart = loop.start;
        source.loopEnd = Math.min(loop.end, buffer.duration);
      }
      source.connect(trims[side]);
      if (loop || offset < buffer.duration) {
        if (until !== null) source.start(when, offset, until - offset);
        else source.start(when, Math.min(offset, buffer.duration));
      }
      sources.push(source);
    }
    started_at = when;
  };
  const position = () => {
    if (!playing) return offset;
    const t = offset + Math.max(0, context.currentTime - started_at);
    if (loop && t >= loop.end) return loop.start + (t - loop.start) % (loop.end - loop.start);
    return t;
  };

  const player = {
    duration,
    // also while the context resumes
    get playing() { return playing || !!pending; },
    get heard() { return heard; },
    // the position, in seconds. Stops at the end.
    time() {
      const t = position();
      if (playing && until !== null && t >= until) {
        stopSources();
        playing = false;
        offset = until;
        until = null;
        return offset;
      }
      if (playing && !loop && t >= duration) {
        stopSources();
        playing = false;
        offset = 0;
        return duration;
      }
      return t;
    },
    async play() {
      if (playing || pending) return;
      setup();
      if (active && active !== player) active.pause();
      active = player;
      if (loop && (offset < loop.start || offset >= loop.end)) offset = loop.start;
      if (!loop && offset >= duration) offset = 0;
      start();
      if (context.state === 'suspended') {
        const resuming = pending = Promise.resolve(context.resume());
        try {
          await resuming;
        } catch (error) {
          // not playing: it can be tried again
          if (pending === resuming) {
            pending = null;
            stopSources();
          }
          throw error;
        }
        // paused, or disposed, meanwhile
        if (pending !== resuming) return;
        pending = null;
      }
      playing = true;
    },
    // a region, then it stops at its end: without the loop, if any
    playOnce(region) {
      player.pause();
      const once = regionIn(region, duration);
      if (!once) return Promise.resolve();
      loop = null;
      offset = once.start;
      until = once.end;
      return player.play();
    },
    pause() {
      if (pending) {
        pending = null;
        until = null;
        stopSources();
        return;
      }
      if (playing) {
        offset = until === null ? position() : Math.min(until, position());
        stopSources();
        playing = false;
      }
      until = null;
    },
    seek(t) {
      const was_playing = playing || !!pending;
      player.pause();
      offset = Math.max(0, Math.min(duration, t));
      if (was_playing) player.play().catch(() => {});
    },
    hear(side) {
      if (!tracks[side]) return;
      heard = side;
      if (context) for (const s of sides) gains[s].gain.setTargetAtTime(s === side ? 1 : 0, context.currentTime, CROSSFADE);
    },
    // { side: dB }: the gains that match the tracks' loudness
    setTrims(db) {
      trim_db = db ?? {};
      if (context) for (const s of sides) trims[s].gain.setTargetAtTime(10 ** ((trim_db[s] ?? 0) / 20), context.currentTime, CROSSFADE);
    },
    setVolume(value) {
      volume = value;
      if (master) master.gain.setTargetAtTime(value, context.currentTime, 0.01);
    },
    // { start, end } in seconds, or null
    setLoop(region) {
      const next = regionIn(region, duration);
      if (next === loop || sameRegion(next, loop)) return;
      const t = position();
      const was_playing = playing || !!pending;
      player.pause();
      loop = next;
      offset = t;
      if (was_playing) player.play().catch(() => {});
    },
    dispose() {
      stopSources();
      playing = false;
      pending = null;
      master?.disconnect();
      if (active === player) active = null;
    },
  };
  return player;
}
