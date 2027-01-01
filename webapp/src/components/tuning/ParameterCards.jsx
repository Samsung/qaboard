// "By parameters": the Visualizations of a tuning batch, one card per test, with a slider (or a picker) per parameter
// that changed. Moving one shows that run in place: the image viewer keeps its zoom, so people see what the parameter
// does. The values are the same for all the tests unless a card is unlinked. Logic: explore.js.
import { useEffect, useState } from "react";
import { useInView } from "react-intersection-observer";
import { useQueryClient } from "@tanstack/react-query";
import styled from "styled-components";
import {
  Button, Classes, HTMLSelect, Icon, Intent, SegmentedControl, Slider, Tag, Tooltip,
} from "@blueprintjs/core";

import { OutputCard } from "../../viewers/OutputCard";
import { manifestQuery } from "../../api/queries";
import { updateSelected, useSelected } from "../../routing/selection";
import { useLabels } from "../../comparison/useComparison";
import { format } from "../../utils/numbers";
import { differences, initial_values, neighbours, profile, resolve, valid_values, with_value } from "./explore";
import { short_value } from "./analysis";
import { distinct_label, distinct_labels, value_text } from "./report";
import { Callout } from "../headings";
import { key_metrics } from "../../metrics/keyMetrics";
import { plural } from "../../utils/plural";

const choice_text = (value, parameter) => value === undefined ? 'default' : value_text(value, parameter);
const values_text = (values, parameters) => parameters.map(p => `${p.name}: ${choice_text(values[p.name], p)}`).join(', ');
// in a control, long values (a command line...) by what tells them apart, as in Tuning analysis: the full value is in its tooltip
const choice_label = (value, parameter) => value === undefined ? 'default' : distinct_label(value, parameter);
// a segmented control is for a few short values: longer ones would push it out of its card
const fits_segments = labels => labels.every(l => l.length <= 16) && labels.join('').length <= 48;

const parse = text => {
  if (!text) return null;
  try { return JSON.parse(text); } catch { return null; }
};
const url_defaults = { by_parameters: undefined, parameters: undefined, pinned: undefined, test: undefined };
const save = changes => updateSelected(changes, { replace: true, defaults: url_defaults });

// It stays in view while people scroll through the card's images, unless it would hide them (many parameters)
const Controls = styled.div`
  position: ${props => props.$sticky ? 'sticky' : 'static'};
  top: var(--qa-sticky-top, 0px);
  z-index: 5;
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 6px 20px;
  padding: 8px 12px 4px;
  margin-bottom: 4px;
  border-radius: 4px;
  border: 1px solid var(--qa-border);
  background: var(--qa-surface-alt);
  .qa-param { min-width: 180px; max-width: 360px; flex: 1 1 200px; }
  .qa-param-head { display: flex; align-items: baseline; gap: 6px; font-size: 12px; margin-bottom: 2px; min-width: 0; }
  .qa-param-head code { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex-shrink: 0; max-width: 60%; }
  .qa-param-head .${Classes.TAG} { min-width: 0; max-width: 100%; }
  .qa-param .${Classes.HTML_SELECT} select { text-overflow: ellipsis; }
  .qa-closest { flex: 1 0 100%; overflow-wrap: anywhere; }
  .qa-param .${Classes.SLIDER} { margin: 0 8px; width: calc(100% - 16px); min-width: 0; }
  .qa-test-name { flex: 1 0 100%; display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; }
  .qa-test-name .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
`;

const Toolbar = styled.div`
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  margin-bottom: 12px;
  font-size: 13px;
  .qa-pinned { display: inline-block; max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
`;


// The metric along one parameter, the others at the values chosen: dots, the current one bigger
const Sparkline = ({ points, label }) => {
  const defined = points.filter(p => p.metric !== undefined);
  if (defined.length < 2) return null;
  const w = 140, h = 22, pad = 3;
  const lo = Math.min(...defined.map(p => p.metric)), hi = Math.max(...defined.map(p => p.metric));
  // a flat line says nothing: this parameter doesn't change the metric here
  if (hi - lo <= 0.005 * Math.max(Math.abs(hi), Math.abs(lo), 1e-12)) return null;
  const x = i => pad + (points.length === 1 ? 0 : i * (w - 2 * pad) / (points.length - 1));
  const y = v => hi === lo ? h / 2 : h - pad - (v - lo) / (hi - lo) * (h - 2 * pad);
  const path = points.map((p, i) => p.metric === undefined ? null : [x(i), y(p.metric)]).filter(Boolean);
  return <Tooltip content={`${label}: ${format(lo, { precision: 3 })} to ${format(hi, { precision: 3 })} along this parameter, the others as chosen`} hoverOpenDelay={300}>
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, margin: '2px 8px 0' }}>
    <svg width={w} height={h} role="img" aria-label={`${label} along this parameter`} style={{ display: 'block', overflow: 'visible' }}>
      <polyline points={path.map(p => p.join(',')).join(' ')} fill="none" stroke="var(--qa-text-muted)" strokeWidth="1" opacity="0.6"/>
      {points.map((p, i) => p.metric === undefined ? null
        : <circle key={i} cx={x(i)} cy={y(p.metric)} r={p.current ? 3.5 : 2} fill={p.current ? 'var(--qa-intent-primary)' : 'var(--qa-text-muted)'}/>)}
    </svg>
    <span className={`${Classes.TEXT_SMALL} ${Classes.TEXT_MUTED}`}>{label}</span>
    </span>
  </Tooltip>;
};


const ParameterControl = ({ parameter, value, shown, onChange, points, metric_label }) => {
  const { choices } = parameter;
  const index = Math.max(0, choices.findIndex(c => JSON.stringify(c) === JSON.stringify(value)));
  const mismatch = JSON.stringify(shown) !== JSON.stringify(value);
  const label_step = Math.max(1, Math.ceil(choices.length / 5));
  let control;
  if (parameter.type !== 'categorical' && choices.length > 2)
    control = <Slider
      min={0}
      max={choices.length - 1}
      stepSize={1}
      labelStepSize={label_step}
      value={index}
      onChange={i => onChange(choices[i])}
      labelRenderer={(i, opts) => opts?.isHandleTooltip ? choice_text(choices[i], parameter) : <span className={Classes.TEXT_SMALL}>{choice_text(choices[i], parameter)}</span>}
      // its value is the choice's position
      handleHtmlProps={{ 'aria-label': parameter.name, 'aria-valuetext': choice_text(choices[index], parameter) }}
    />;
  else if (choices.length <= 5 && fits_segments(choices.map(c => choice_text(c, parameter))))
    control = <SegmentedControl
      size="small"
      value={String(index)}
      onValueChange={i => onChange(choices[Number(i)])}
      options={choices.map((c, i) => ({ value: String(i), label: choice_text(c, parameter) }))}
      aria-label={parameter.name}
    />;
  else {
    const labels = distinct_labels(parameter);
    control = <HTMLSelect
      fill
      value={String(index)}
      onChange={e => onChange(choices[Number(e.target.value)])}
      options={choices.map((c, i) => ({ value: String(i), label: c === undefined ? 'default' : labels.get(value_text(c, parameter)) }))}
      title={choice_text(value, parameter)}
      aria-label={parameter.name}
    />;
  }
  return <div className="qa-param" data-testid={`parameter-${parameter.name}`}>
    <div className="qa-param-head">
      <code title={parameter.name}>{parameter.name}</code>
      {mismatch && <Tooltip content={`No run of this test has these values: showing ${parameter.name} = ${short_value(choice_text(shown, parameter), 200)}, the closest`} targetProps={{ style: { minWidth: 0 } }}>
        <Tag minimal intent={Intent.WARNING} icon="warning-sign">{choice_label(shown, parameter)}</Tag>
      </Tooltip>}
    </div>
    {control}
    {points && <Sparkline points={points} label={metric_label}/>}
  </div>;
};


// One test: its sliders, and the card of the run they choose. The card stays, only its run changes.
const ParameterCard = ({ test, parameters, total_sets, wanted, moved, onChange, pinned, metric, metric_label, ref_batch, card_props }) => {
  const [own, setOwn] = useState(null);
  const [own_moved, setOwnMoved] = useState(null);
  const values = own ?? wanted;
  const found = resolve(test, parameters, values, own ? own_moved : moved);
  const run = found.run;
  const compared = pinned ? resolve(test, parameters, pinned) : null;
  const output_ref = compared ? compared.run.output : ref_batch?.outputs?.[run.output.reference_id];
  // against pinned values, both images are runs of this batch: the viewers name them by their values, not by the
  // page's new and reference
  const page_labels = useLabels();
  const labels = compared ? {
    ...page_labels,
    new: short_value(values_text(run.params, parameters), 60),
    reference: `pinned: ${short_value(values_text(compared.run.params, parameters), 60)}`,
  } : undefined;

  const change = (name, value) => {
    if (own) {
      setOwn(with_value(own, name, value));
      setOwnMoved(name);
    } else onChange(name, value);
  };

  // the runs one step away along each slider: their files are listed before people move it
  const { ref, inView } = useInView({ rootMargin: '50%', fallbackInView: true });
  const queryClient = useQueryClient();
  useEffect(() => {
    if (!inView) return;
    for (const next of neighbours(test, parameters, values))
      if (next.output.output_dir_url) queryClient.prefetchQuery(manifestQuery(next.output));
  }, [inView, test, parameters, values, queryClient]);

  const shown_differs = differences(run, parameters, values);
  return <div ref={ref} style={{ width: '100%', marginBottom: 24, scrollMarginTop: 'calc(var(--qa-sticky-top, 0px) + 12px)' }} data-testid="parameter-card" data-test={test.name}>
    <Controls $sticky={parameters.length <= 4}>
      <div className="qa-test-name">
        <span className="name" title={test.name}>{test.name}</span>
        {/* only when it's news: this test misses some of the batch's parameter sets */}
        {test.runs.length < total_sets && <Tooltip content="This test didn't run with every parameter set: for the others, the card shows the closest run">
          <Tag minimal round intent={Intent.WARNING}>{test.runs.length} of {total_sets} parameter sets</Tag>
        </Tooltip>}
        {compared && <Tooltip content={`Compared with the run of the pinned values${compared.exact ? '' : ' (the closest this test has)'}: ${values_text(compared.run.params, parameters)}`}>
          <Tag minimal round intent={compared.exact ? Intent.PRIMARY : Intent.WARNING} icon="pin">vs pinned</Tag>
        </Tooltip>}
        <span style={{ flex: 1 }}/>
        <Tooltip content={own ? 'Use the same values as the other tests again' : 'Choose values for this test only'}>
          <Button
            size="small" variant="minimal" icon={own ? 'link' : 'unlink'}
            text={own ? 'Same as the others' : null}
            aria-label={own ? 'Same values as the other tests' : 'Values for this test only'}
            onClick={() => setOwn(own ? null : { ...wanted })}
          />
        </Tooltip>
      </div>
      {parameters.map(p => <ParameterControl
        key={p.name}
        parameter={p}
        value={values[p.name]}
        shown={run.params[p.name]}
        onChange={value => change(p.name, value)}
        points={metric ? profile(test, parameters, values, p, metric) : null}
        metric_label={metric_label}
      />)}
      {shown_differs.length > 0 && <div className={`qa-closest ${Classes.TEXT_SMALL} ${Classes.TEXT_MUTED}`}>
        <Icon icon="info-sign" size={12}/> No run of this test has exactly these values: this is the closest, {short_value(values_text(run.params, parameters), 300)}.
      </div>}
    </Controls>
    {/* flex: its width is a flex item's, like in the lists of cards */}
    <div style={{ display: 'flex' }}>
      <OutputCard
        key="run"
        {...card_props}
        output_type={run.output.output_type}
        output_new={run.output}
        output_ref={output_ref}
        labels={labels ?? card_props?.labels}
        keep_files
      />
    </div>
  </div>;
};


// The list. `outputs`: the runs shown, filtered and sorted like the page's
// `explored`: explore.js's, of the runs shown (filtered and sorted like the page's)
export const ParameterCards = ({ explored, ref_batch, metrics, card_props }) => {
  const { query } = useSelected();
  const from_url = valid_values(parse(query.parameters), explored.parameters);
  const [wanted, setWanted] = useState(() => from_url ?? initial_values(explored));
  const [moved, setMoved] = useState(null);
  const pinned = valid_values(parse(query.pinned), explored.parameters);
  // in the URL, to share what is shown. Writing it re-renders the page: not at each step of a slider
  useEffect(() => {
    if (moved === null) return;
    const timer = setTimeout(() => save({ parameters: JSON.stringify(wanted) }), 400);
    return () => clearTimeout(timer);
  }, [wanted, moved]);

  // opened on a test (Tuning analysis' Test by test): its card, once
  const focus = query.test;
  useEffect(() => {
    if (!focus) return;
    const card = [...document.querySelectorAll('[data-testid=parameter-card]')].find(el => el.dataset.test === focus);
    card?.scrollIntoView({ block: 'start' });
    save({ test: undefined });
  }, [focus]);

  const { parameters, tests, coverage } = explored;
  const onChange = (name, value) => {
    const next = with_value(wanted, name, value);
    setWanted(next);
    setMoved(name);
  };
  const [metric] = key_metrics(metrics, { used: new Set(explored.metrics) });
  const metric_label = metrics?.available_metrics?.[metric]?.label ?? metric;

  return <>
    <Toolbar data-testid="parameter-cards-toolbar">
      <span>
        {plural(tests.length, 'test')}, each with up to {plural(explored.sets.length, 'parameter set')} of {parameters.map((p, i) => <span key={p.name}>{i > 0 && ', '}<code>{p.name}</code></span>)}.
        {' '}<span className={Classes.TEXT_MUTED}>Move a slider: the card shows that run, at the same zoom.</span>
      </span>
      <span style={{ display: 'inline-flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginLeft: 'auto' }}>
      <span>Compare with</span>
      <SegmentedControl
        size="small"
        value={pinned ? 'pinned' : 'reference'}
        onValueChange={v => save({ pinned: v === 'pinned' ? JSON.stringify(wanted) : undefined })}
        options={[
          { value: 'reference', label: 'the reference' },
          { value: 'pinned', label: pinned ? <span className="qa-pinned" title={values_text(pinned, parameters)}>pinned: {values_text(pinned, parameters)}</span> : 'the values chosen now' },
        ]}
        data-testid="compare-with"
      />
      {pinned && JSON.stringify(pinned) !== JSON.stringify(wanted) && <Tooltip content="Compare with the values chosen now instead">
        <Button size="small" icon="pin" text="Pin these" onClick={() => save({ pinned: JSON.stringify(wanted) })}/>
      </Tooltip>}
      </span>
    </Toolbar>
    {coverage < 0.6 && <Callout compact icon="grid" intent={Intent.WARNING} style={{ marginBottom: 12 }}>
      The tests ran with {Math.round(coverage * 100)}% of the parameter sets: a card without a run for the values chosen shows the closest.
    </Callout>}
    {tests.map(test => <ParameterCard
      key={test.test}
      test={test}
      parameters={parameters}
      total_sets={explored.sets.length}
      wanted={wanted}
      moved={moved}
      onChange={onChange}
      pinned={pinned}
      metric={metric}
      metric_label={metric_label}
      ref_batch={ref_batch}
      card_props={card_props}
    />)}
  </>;
};

export default ParameterCards;
