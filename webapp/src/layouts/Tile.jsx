// A run in Tiles: its cover, its name, and what changed. The whole tile opens the run.
import { memo, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { useIsCurrentRun } from "../routing/currentRun";
import { ref } from "../publicIds";
import { is_running } from "../runs/runStatus";
import { distinctSummary } from "../configurations/tokens";
import { RunName, runLabel, useRunNameShown } from "../components/runNames";
import { metric_cell } from "./metrics";
import { OpenButton, Why } from "./parts";
import { InputCover } from "./InputCover";
import { useIsPeeked } from "./peek";
import { RunCover } from "./RunCover";
import styles from "./layouts.module.css";

// the image's size, for the image server: tiles are 180 to 380 px wide
const side = 360;
const ratio = 3 / 2;
const max_facts = 4;

const State = ({ icon, text, danger }) => <div className={styles.state} data-danger={danger || undefined}>
  <Icon icon={icon} size={20} aria-hidden/>
  {text && <span>{text}</span>}
</div>;

const state_of = output => output.is_failed ? <State icon="error" danger/> // the caption says it
  : is_running(output) ? <State icon="play" text="Running"/>
  : output.is_pending ? <State icon="time" text="Waiting to start"/>
  : null;

// A run without any image, nor a picture of its input: its metrics
const Facts = ({ output, output_ref, metrics, reference }) => {
  const cells = metrics.map(metric => [metric, metric_cell(output, output_ref, metric, reference)]).filter(([, cell]) => cell).slice(0, max_facts);
  if (cells.length === 0) return <State icon="media" text="No image"/>;
  return <dl className={styles.facts}>
    {cells.map(([metric, cell]) => <div key={metric.key} title={cell.title}>
      <dt>{metric.short_label}</dt>
      <dd data-misses={cell.misses || undefined}>{cell.value}</dd>
      <dd data-change data-tone={cell.tone ?? undefined}>{cell.change}</dd>
    </div>)}
  </dl>;
};

export const Tile = memo(function Tile({ list, output, output_ref, attention, in_kind }) {
  const run = ref(output);
  const is_current = useIsCurrentRun(run);
  const name = runLabel(output, useRunNameShown(output));
  // with a mouse: touching a tile opens it
  const [hovered, setHovered] = useState(false);
  const peeked = useIsPeeked(run);
  const settings = list.has_settings ? distinctSummary(output, list.shared) : '';
  const reference = list.labels?.reference;
  const no_cover = <InputCover {...{ output, side, ratio }} project={list.project} state={state_of(output)}>
    <Facts output={output} output_ref={output_ref} metrics={list.metrics} reference={reference}/>
  </InputCover>;
  return <li
    className={`qa-kind ${styles.tile}`}
    data-kind={attention?.kind}
    data-run={run}
    data-output-id={output.id}
    aria-current={is_current || undefined}
    onPointerEnter={event => { if (event.pointerType === 'mouse') setHovered(true); }}
    onPointerLeave={() => setHovered(false)}
  >
    <OpenButton output={output} className={styles.tileButton}/>
    <RunCover
      className={styles.cover}
      {...{ output, output_ref, side, ratio, hovered, peeked }}
      config={list.config} facts={list.cover_facts} controls={list.controls} views_order={list.views_order} labels={list.labels} onRegisterOutputOptions={list.onRegisterOutputOptions}
      fallback={no_cover}
    />
    <div className={styles.caption}>
      <span className={styles.name} title={name}><RunName output={output} hover={false}/></span>
      {list.has_settings && <span className={styles.settings} title={settings || undefined}>{settings || '\u00a0'}</span>}
      <Why className={styles.why} {...{ output, attention, reference, in_kind }} available_metrics={list.available_metrics}/>
    </div>
  </li>;
});
