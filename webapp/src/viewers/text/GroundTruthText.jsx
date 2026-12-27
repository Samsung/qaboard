// A text and the reference's, each against the ground truth (`path_groundtruth`): the words that are wrong, missing or
// extra, those that only one of the two gets wrong in color. words.js compares. The usual diff is a click away.
import { useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, SegmentedControl } from "@blueprintjs/core";

import { fileQuery } from "../../api/queries";
import { useLabels } from "../../hooks";
import { is_running } from "../../runStatus";
import { ViewerError, ViewerLoading } from "../ViewerStates";
import GenericTextViewer from "../text";
import { compare_to_truth } from "./words";
import styles from "./GroundTruthText.module.css";

const count = (n, word) => `${n.toLocaleString('en')} ${word}${n === 1 ? '' : 's'}`;
// "12 errors in 340 words (3.5%)"
const describe = (errors, words) => `${count(errors, 'error')} in ${count(words, 'word')}${words > 0 && errors > 0 ? ` (${+(100 * errors / words).toPrecision(2)}%)` : ''}`;

// What the version wrote is struck out, what the truth says follows it
const Segment = ({ segment: { text, wrote, truth, only, spaced }, side }) => <>
  {spaced && ' '}
  {text ?? <span className={only ? styles.only : styles.shared} data-only={only ? side : undefined} title={`${truth || 'nothing'} in the ground truth`}>
    {wrote && <del>{wrote}</del>}{wrote && truth && ' '}{truth && <ins>{truth}</ins>}
  </span>}
</>;

const Text = ({ root, comparison, labels, max_lines }) => {
  const sides = Object.keys(comparison.sides);
  return <>
    <div className={styles.columns}>
      {sides.map(side => {
        const { errors, only } = comparison.sides[side];
        return <div key={side} className={styles.side}>
          <span aria-hidden style={{ color: labels.colors[side].css }}>●</span> <strong>{labels[side]}</strong>
          {' '}<span>{describe(errors, comparison.words)}</span>
          {sides.length > 1 && only > 0 && <span className={styles.muted}> · {only.toLocaleString('en')} only here</span>}
        </div>;
      })}
    </div>
    {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- people scroll it with the keyboard too */}
    <div ref={root} className={styles.text} style={{ maxHeight: 18 * max_lines + 10 }} role="region" aria-label="Differences with the ground truth" tabIndex={0}>
      {comparison.lines.map(line => <div key={line.line} className={styles.columns}>
        {sides.map(side => <p key={side}>{line[side].map((segment, k) => <Segment key={k} segment={segment} side={side}/>)}</p>)}
      </div>)}
    </div>
    <div className={styles.legend}>
      <span className={styles.only}><del>wrong or extra</del> <ins>in the ground truth</ins></span>
      {sides.length > 1 && <span className={styles.shared}><del>wrong</del> <ins>in both</ins></span>}
      <span className={styles.muted}>Case and punctuation count.</span>
    </div>
  </>;
};

const url_of = (output, path) => output?.output_dir_url && path ? `${output.output_dir_url}/${path}` : undefined;

const GroundTruthText = ({ output_new, output_ref, path, path_ref, path_groundtruth, max_lines = 40, ...props }) => {
  const labels = useLabels(props.labels);
  const [view, setView] = useState('truth');
  const root = useRef(null);
  const current = useRef(-1);
  const goToNext = () => {
    const errors = root.current?.querySelectorAll('[data-only="new"]') ?? [];
    if (errors.length === 0) return;
    current.current = (current.current + 1) % errors.length;
    errors.forEach((error, i) => error.classList.toggle(styles.current, i === current.current));
    // only the text scrolls, not the page
    const box = root.current.getBoundingClientRect(), at = errors[current.current].getBoundingClientRect();
    root.current.scrollTop += at.top - box.top - box.height / 3;
  };
  const text = (output, file) => fileQuery(url_of(output, file), { is_running: is_running(output), responseType: 'text' });
  const query_new = useQuery(text(output_new, path));
  // without the reference's file, we show the new one alone
  const query_ref = useQuery(text(output_ref, path_ref ?? path));
  const query_truth = useQuery(text(output_new, path_groundtruth));
  const [truth, text_new, text_ref] = [query_truth.data, query_new.data, query_ref.data];
  const comparison = useMemo(
    () => typeof truth === 'string' && typeof text_new === 'string' ? compare_to_truth(truth, { new: text_new, reference: text_ref }) : undefined,
    [truth, text_new, text_ref]);

  const diff = <GenericTextViewer
    {...props}
    text_url_new={url_of(output_new, path)} text_url_ref={url_of(output_ref, path_ref ?? path)}
    filename={path} filename_ref={path_ref} max_lines={max_lines}
    is_running={is_running(output_new) || is_running(output_ref)}
  />;
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  if (query_truth.isError) return <><ViewerError path={path_groundtruth} error={query_truth.error}/>{diff}</>;
  if ([query_new, query_truth, query_ref].some(query => query.isPending && query.isFetching)) return <ViewerLoading/>;
  if (comparison === undefined) return null;
  if (comparison === null) return <>
    <p className={styles.note}>The text is too long, and too different from <code>{path_groundtruth}</code>, to compare them word by word.</p>
    {diff}
  </>;
  const has_reference = !!comparison.sides.reference;
  return <div>
    <div className={styles.toolbar}>
      <SegmentedControl
        size="small" aria-label="Compare the text with" value={view} onValueChange={setView}
        options={[{ value: 'truth', label: 'Ground truth' }, { value: 'diff', label: has_reference ? `Diff with ${labels.reference}` : 'The text' }]}
      />
      {view === 'truth' && <strong>{path}</strong>}
      {view === 'truth' && comparison.sides.new.only > 0 && <Button size="small" variant="minimal" icon="double-chevron-right" onClick={goToNext}>
        {has_reference ? 'Next new error' : 'Next error'}
      </Button>}
    </div>
    {view === 'truth' ? <Text root={root} comparison={comparison} labels={labels} max_lines={max_lines}/> : diff}
  </div>;
};

export default GroundTruthText;
