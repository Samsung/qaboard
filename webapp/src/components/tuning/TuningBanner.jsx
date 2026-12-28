// On the views of a batch's results: which of the parameters it tried are the best, and that Tuning analysis compares them.
// Only when there's a result to say: that a batch tried several parameters, its runs' tags show it, and the sidebar marks
// Tuning analysis. Not for runs started from code, where trying others is the usual: the Runs page compares them.
import { Button, Intent } from "@blueprintjs/core";

import { is_from_code } from "../../comparison/sameInputs";
import { updateSelected } from "../../routing/selection";
import { metric_info } from "../../metrics/metricDefinitions";
import { best_of, tuning_kind } from "./analysis";
import { metric_value, value_text } from "./report";
import { Callout } from "../headings";
import { plural } from "../../utils/plural";

const no_metrics = [];
const goal_of = info => info?.smaller_is_better === true ? 'min' : info?.smaller_is_better === false ? 'max' : null;

const short_label = (available_metrics, key) => metric_info(available_metrics, key).short_label || metric_info(available_metrics, key).label || key;

// "Best for Noise: strength: 2, with 3.1 on average (the worst: 9.4). PSNR prefers others."
const Best = ({ best, analysis, available_metrics }) => {
  const { metric, set, value, worst, wins, tests, another } = best;
  const changed = analysis.parameters.filter(p => p.name in set.params);
  return <> Best for {short_label(available_metrics, metric)}: {set.is_default
    ? 'the defaults'
    : changed.map((p, i) => <span key={p.name}>{i > 0 && ', '}<code>{p.name.split('.').pop()}: {value_text(set.params[p.name], p)}</code></span>)}, with {metric_value(available_metrics, metric, value)}{tests > 1 && ' on average'} (the worst: {metric_value(available_metrics, metric, worst)}).{
    wins !== null && tests >= 3 && wins < tests / 2 && ` It's the best on only ${wins} of ${tests} tests.`}{
    another && ` ${short_label(available_metrics, another)} prefers others.`}</>;
};

// What the banner says, null when there's nothing to: { kind, best }. metrics: the project's, the most important first
export const tuning_result = (batch, metrics, available_metrics) => {
  const kind = tuning_kind(batch);
  if (!kind || is_from_code(batch)) return null;
  const best = kind.kind === 'manual' ? best_of(kind.analysis, metrics, key => goal_of(metric_info(available_metrics, key))) : null;
  return kind.kind === 'manual' && !best ? null : { kind, best };
};
export const open_tuning_analysis = () => updateSelected({ selected_views: 'tuning-analysis' });

const TuningBanner = ({ batch, metrics = no_metrics, available_metrics }) => {
  const result = tuning_result(batch, metrics, available_metrics);
  if (!result) return null;
  const { kind, best } = result;
  return <Callout compact intent={Intent.PRIMARY} icon="predictive-analysis" data-testid="tuning-banner" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 12px' }}>
    <span style={{ flex: 1, minWidth: 240 }}>
      {kind.kind === 'automated'
        ? <>This batch is an <strong>automated tuning</strong>: {plural(kind.evaluations, 'evaluation')}. The runs below are those of its best parameters.</>
        : <>This batch tried <strong>{plural(kind.sets, 'parameter set')}</strong> of {kind.parameters.slice(0, 3).map((name, i) => <span key={name}>{i > 0 && ', '}<code>{name}</code></span>)}{kind.parameters.length > 3 && ` and ${kind.parameters.length - 3} more`}{kind.tests > 1 && <> on {plural(kind.tests, 'test')}</>}.<Best best={best} analysis={kind.analysis} available_metrics={available_metrics}/></>}
    </span>
    <Button size="small" intent={Intent.PRIMARY} endIcon="arrow-right" text={kind.kind === 'automated' ? 'See what it found' : 'Compare them'} onClick={open_tuning_analysis}/>
  </Callout>;
};

export default TuningBanner;
