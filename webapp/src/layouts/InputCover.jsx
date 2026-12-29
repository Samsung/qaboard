// The picture of a run's input, for the runs that have no image of their own: people find the test they look for. It says
// it's the input, and is quieter than an output. The server makes it, or a run sent it: src/inputs/.
import { useEffect, useRef, useState } from "react";

import { file_kind, thumbnail_url } from "../inputs/api";
import { attempt_url, retry_delay_ms, thumbnail_retry } from "../inputs/InputGrid";
import { resetAfterEachTest } from "../testState";
import { Picture } from "./RunCover";
import styles from "./layouts.module.css";

// The folders and formats the server has no picture of: asked for a few runs, not for hundreds
const unreadable = new Set();
resetAfterEachTest(() => unreadable.clear());
const source_of = ({ test_input_database, test_input_path }) => `${test_input_database}\0${/\.[^./]+$/.exec(test_input_path ?? '')?.[0] ?? ''}`;
// of one input only
const own_reasons = new Set(['busy', 'missing_file', 'thumbnail_failed']);

// children: what shows without a picture. state: what shows over it, for runs that failed or wait
export const InputCover = ({ project, output, side, ratio, state = null, children = null }) => {
  const { test_input_id: id, test_input_path } = output;
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [missing, setMissing] = useState(() => (id ?? null) === null || ['text', 'audio'].includes(file_kind(test_input_path)) || unreadable.has(source_of(output)));
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  if (missing) return state ?? children;
  const url = thumbnail_url(project, { id }, side);
  const onFailed = async () => {
    const { retry, reason } = await thumbnail_retry(url, attempt);
    if (retry) {
      timer.current = setTimeout(() => setAttempt(attempt => attempt + 1), retry_delay_ms(attempt));
      return;
    }
    if (!own_reasons.has(reason)) unreadable.add(source_of(output));
    setMissing(true);
  };
  return <>
    <Picture key={attempt} urls={[attempt_url(url, attempt)]} {...{ ratio, onFailed }} className={styles.input} onLoaded={() => setLoaded(true)} data-behind={state ? '' : undefined} data-testid="input-cover"/>
    {loaded && !state && <span className={styles.chip} data-quiet>Input</span>}
    {state}
  </>;
};
