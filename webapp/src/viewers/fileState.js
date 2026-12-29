// What people do in one viewer, on one file of one run (the part of a sound they loop, where they look at a cloud from),
// kept in the page's link: a control (controls.js) that says whose it is, { run, path, ...state }. The link keeps the
// last one: it's the one people point at, and links stay short. How viewers show things (waveform or spectrogram...) is
// the same for all the runs instead: a control of its own.
import { is_named, ref } from '../publicIds';

export const state_of_file = (control, output, path) =>
  control !== null && typeof control === 'object' && control.path === path && is_named(output, control.run) ? control : null;

export const file_state = (output, path, state) => state ? { run: ref(output), path, ...state } : undefined;
