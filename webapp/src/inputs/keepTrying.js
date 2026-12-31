// What people mark is never lost because the server didn't answer: it stays on the image, and is sent again until it's saved, sooner when
// people ask or the network is back. What's refused (403, 409...) is the caller's to say: sending it again wouldn't help.
import { create } from "zustand";

import { errorMessage, errorStatus, isRetryable } from "../api/http";
import { resetAfterEachTest } from "../testState";

// between two tries, the last one from then on
const delays = [1000, 2000, 4000, 8000, 15000, 30000];

// how many changes wait for another try, and why
export const useUnsavedStore = create()(() => ({ waiting: 0, why: '' }));

// what ends the pauses
const paused = new Set();
export const try_now = () => [...paused].forEach(go => go());
resetAfterEachTest(() => paused.clear());
const pause = delay => new Promise(resolve => {
  const go = () => {
    clearTimeout(timer);
    paused.delete(go);
    window.removeEventListener('online', go);
    resolve();
  };
  const timer = setTimeout(go, delay);
  paused.add(go);
  window.addEventListener('online', go);
});

// closing the page would lose them: browsers ask
const warn = event => event.preventDefault();
const count = (change, why) => {
  const { waiting } = useUnsavedStore.getState();
  const next = Math.max(0, waiting + change);
  useUnsavedStore.setState({ waiting: next, ...(why ? { why } : next === 0 ? { why: '' } : {}) });
  if (next > 0) window.addEventListener('beforeunload', warn);
  else window.removeEventListener('beforeunload', warn);
};

// `task(again)`: `again` when a try failed before: the server may have done it, and its answer got lost
export const keep_trying = async task => {
  let failed = 0;
  try {
    for (;;) {
      try {
        return await task(failed > 0);
      } catch (error) {
        // signed out meanwhile: once they sign in, in another tab
        if (!isRetryable(error) && errorStatus(error) !== 401) throw error;
        count(failed === 0 ? 1 : 0, errorStatus(error) === null ? "QA-Board doesn't answer." : errorMessage(error));
        failed++;
        await pause(delays[Math.min(failed, delays.length) - 1]);
      }
    }
  } finally {
    if (failed > 0) count(-1);
  }
};
