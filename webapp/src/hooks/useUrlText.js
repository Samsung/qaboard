// @ts-check
import { useEffect, useRef, useState } from "react";

/** @import { RefObject } from "react" */

// For text inputs that edit the URL, e.g. filters: [text, onChange].
// Navigation happens in a React transition: an input bound to the URL directly would lose keystrokes.
// Instead, we keep what users type, and update the URL when they pause.
/**
 * @param {string | undefined} url_value
 * @param {(value: string) => void} commit
 * @param {number} [delay]
 * @returns {[string, (event: string | { target: { value: string } }) => void]}
 */
export function useUrlText(url_value = '', commit, delay = 200) {
  const [text, setText] = useState(url_value);
  // the last value from the URL we know about, to catch changes made elsewhere (back button, links...)
  const [known, setKnown] = useState(url_value);
  // what we wrote in the URL, until it gets there
  const [pending, setPending] = useState(/** @type {string | null} */ (null));
  if (url_value !== known) {
    setKnown(url_value);
    // While our own updates are on their way, users' text wins
    if (pending === null) setText(url_value);
    else if (url_value === pending) setPending(null);
  }
  /** @type {RefObject<number | null>} */
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(/** @type {number} */ (timer.current)), []);
  /** @param {any} event  a string, or the event of an input */
  const onChange = event => {
    const value = event?.target ? event.target.value : event;
    setText(value);
    clearTimeout(/** @type {number} */ (timer.current));
    // if users go to another page in the meantime, the text was meant for this one
    const pathname = window.location.pathname;
    timer.current = setTimeout(() => {
      if (window.location.pathname !== pathname) return;
      // when the URL already has it, nothing will change
      setPending(value === known ? null : value);
      commit(value);
    }, delay);
  };
  return [text, onChange];
}
